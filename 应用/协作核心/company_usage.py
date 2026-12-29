"""Read native host meters without retaining prompts, responses or credentials."""
from concurrent.futures import Future
from contextlib import closing
from datetime import date, datetime, time, timedelta
from typing import NamedTuple
from urllib.parse import unquote, urlsplit
import math
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading

from v6_store import ZONE
from memory_flow import _unlinked


def company(model):
    families = (
        ("Anthropic", r"claude|mythos"), ("OpenAI", r"gpt|codex|o[134](?:$|[-.])"),
        ("Google", r"gemini|gemma|orchestrator"), ("腾讯", r"hunyuan|hy[0-9]|混元"),
        ("阿里巴巴", r"qwen|qwq|通义"), ("DeepSeek", r"deepseek"),
        ("智谱", r"glm|chatglm"), ("月之暗面", r"kimi|moonshot"),
        ("MiniMax", r"minimax"), ("xAI", r"grok"), ("Meta", r"llama"),
        ("小米", r"mimo"), ("字节跳动", r"doubao|seedance|seed-code"),
    )
    # Ignore gateway and host prefixes such as codex/claude or openrouter/google/.
    leaf = model.rsplit("/", 1)[-1].lower()
    return next((name for name, pattern in families if re.match(pattern, leaf)), "未识别公司")


def counter(value):
    return value if type(value) is int and value >= 0 else None


def inclusive_input(value, *separate_cache):
    """Only use for hosts whose input excludes the listed cache buckets."""
    base = counter(value)
    return None if base is None else base + sum(counter(part) or 0 for part in separate_cache)


def timestamp(value):
    if type(value) in (float, int):
        return datetime.fromtimestamp(value / 1000, ZONE)
    if isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo:
            return dt.astimezone(ZONE)
    return None


class Reading(NamedTuple):
    stamp: datetime
    project: str
    model: str
    inp: int | None
    out: int | None
    cache: int | None = None
    reasoning: int | None = None
    duration: int | None = None
    amount: float | None = None
    unit: str = ""
    outcome: str = "已记录"
    cache_write: int | None = None


def import_reading(ledger, identity, reading, *, task_id, plan, account_alias, attempt=1, outcome="completed"):
    """Import a selected, already normalized host reading. Never scan the user's home here."""
    host, session, request = identity
    # Native request IDs must match direct imports. Codex meter events and
    # AntiGravity step indexes are synthetic identities local to a session.
    scope = session if session and host in {"Codex", "AntiGravity"} else None
    metadata = dict(task_id=task_id, phase="unknown", attempt=attempt, agent=host,
                    model=reading.model, billing_plan=plan, account_alias=account_alias,
                    usage_profile="inclusive-native-v1")
    counts = dict(input_tokens=reading.inp, output_tokens=reading.out, reasoning_tokens=reading.reasoning,
                  cache_read_tokens=reading.cache, cache_write_tokens=reading.cache_write)
    # OpenCode cost is a host observation, not a statement of payment.
    charges = None
    if reading.amount is not None and reading.unit == "WorkBuddy 积分":
        charges = {"subscription": {"amount": str(reading.amount), "unit": reading.unit}}
    return ledger.import_native(request, metadata, reading.stamp.isoformat(), counts, outcome=outcome,
                                charges=charges, session_id=scope)


def amount(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


# Match only the outer event in a native envelope. A compacted history can span MBs.
_COMPACTED = re.compile(rb'^\s*\{\s*(?:"timestamp"\s*:\s*"[^"]*"\s*,\s*)?(?:"ordinal"\s*:\s*\d+\s*,\s*)?"type"\s*:\s*"compacted"')


def read_file(path, host, start=None, end=None):
    rows = {}
    sid = path.parent.name if host != "AntiGravity" else path.parents[2].name
    model = ""
    previous = None
    guardian_history = False
    inherited_compaction = False
    claude_requests = {}
    claude_with_responses = set()
    project = ""
    if host == "Gemini CLI":
        marker = path.parents[1] / ".project_root"
        if marker.is_file():
            _unlinked(marker)
            project = marker.read_text(encoding="utf-8-sig").strip()


    def add(identity, stamp, label, inp, out, cache=None, reasoning=None, fee=None, unit="", cache_write=None):
        dt = timestamp(stamp)
        if identity is not None and dt:
            key = (host, sid, str(identity))
            if (start is not None and dt < start) or (end is not None and dt >= end):
                rows.pop(key, None)
                return
            rows[key] = Reading(dt, project, str(label or "未知型号"), counter(inp), counter(out),
                                                       counter(cache), counter(reasoning), amount=amount(fee), unit=unit,
                                                       cache_write=counter(cache_write))

    with path.open("rb") as stream:
        if path.suffix == ".json":
            doc = json.load(stream)
            sid = doc.get("sessionId") or sid
            records = doc.get("messages", [])
        else:
            def records_from_stream():
                while raw := stream.readline(2400):
                    compacted = guardian_history and b'"compacted"' in raw and _COMPACTED.match(raw)
                    if compacted or (host == "Codex" and not (
                            b'"token_count"' in raw or b'"turn_context"' in raw or b'"session_meta"' in raw
                            or (guardian_history and (b'"task_started"' in raw or b'"compacted"' in raw)))):
                        # Discard long conversation bodies without allocating the whole line.
                        while raw and not raw.endswith(b"\n"):
                            raw = stream.readline(65536)
                        if compacted and raw.endswith(b"\n"):
                            yield {"type": "compacted"}
                        continue
                    if not raw.endswith(b"\n"):
                        raw += stream.readline()
                    if not raw.strip():
                        continue
                    try:
                        yield json.loads(raw)
                    except ValueError:
                        if raw.endswith(b"\n"):
                            raise
                        break  # Incomplete final record will be retried after the next write.
            records = records_from_stream()
        for row in records:
            project = row.get("cwd") or project
            kind = row.get("type")
            stamp = row.get("timestamp")
            if host == "Codex":
                data = row.get("payload") or {}
                if kind == "session_meta":
                    project = data.get("cwd") or project
                    sid = data.get("id") or path.stem
                    model = data.get("model") or ""
                    guardian_history = (data.get("source") == {"subagent": {"other": "guardian"}}
                                        and "subagent_history_start_ordinal" in data)
                    inherited_compaction = False
                elif guardian_history and kind == "compacted":
                    inherited_compaction = True
                elif guardian_history and kind == "event_msg" and data.get("type") == "task_started":
                    guardian_history = inherited_compaction = False
                elif kind == "turn_context":
                    project = data.get("cwd") or project
                    model = data.get("model") or model
                elif kind == "event_msg" and data.get("type") == "token_count":
                    info = data.get("info") or {}
                    total = info.get("total_token_usage") or {}
                    last = info.get("last_token_usage") or {}
                    # Forked approval histories replay a meter snapshot before the first task.
                    # Keep its cumulative baseline, but never count that history as new work.
                    if inherited_compaction and total and last:
                        previous = total
                        continue
                    if not (total or last) or (total and previous == total):
                        continue
                    def delta(metric):
                        cur = counter(total.get(metric))
                        prior = counter((previous or {}).get(metric))
                        if cur is not None and prior is not None and cur >= prior:
                            return cur - prior
                        return last.get(metric, cur)
                    ident = (stamp, tuple(sorted((total or last).items())))
                    add(ident, stamp, model, delta("input_tokens"), delta("output_tokens"), delta("cached_input_tokens"), delta("reasoning_output_tokens"))
                    previous = total
            elif host == "AntiGravity":
                if row.get("source") == "MODEL" and row.get("status") == "DONE" and (
                        kind == "PLANNER_RESPONSE" or counter(row.get("input_tokens")) is not None
                        or counter(row.get("output_tokens")) is not None):
                    add(row.get("step_index"), row.get("created_at"), row.get("model"),
                        inclusive_input(row.get("input_tokens"), row.get("cache_read_tokens")),
                        row.get("output_tokens"), row.get("cache_read_tokens"), row.get("reasoning_tokens"))
            elif host == "Gemini CLI":
                sid = row.get("sessionId") or sid
                for msg in (row.get("$set") or {}).get("messages", [row]):
                    if msg.get("type") == "gemini":
                        u = msg.get("tokens") or {}
                        inp, out, thoughts, tool, total = (counter(u.get(key)) for key in
                                                          ("input", "output", "thoughts", "tool", "total"))
                        if inp is not None and out is not None and total == inp + out + (thoughts or 0) + (tool or 0):
                            # Gemini's tool prompt and hidden output may be separate; reconcile with the host total.
                            inp += tool or 0
                            out += thoughts or 0
                        add(msg.get("id"), msg.get("timestamp"), msg.get("model"), inp, out, u.get("cached"), thoughts)
            elif host == "Claude Code" and kind == "api-request":
                session = row.get("sessionId") or sid
                if row.get("id") and stamp:
                    claude_requests[(host, session, str(row["id"]))] = Reading(timestamp(stamp), project,
                        (row.get("params") or {}).get("model") or "未知型号", None, None, outcome="已发起")
            elif host == "Claude Code" and kind == "assistant":
                msg = row.get("message") or {}
                if msg.get("model") != "<synthetic>" and msg.get("id"):
                    sid = row.get("sessionId") or sid
                    claude_with_responses.add(sid)
                    u = msg.get("usage") or {}
                    inp = inclusive_input(u.get("input_tokens"), u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"))
                    add(msg["id"], stamp, msg.get("model"), inp, u.get("output_tokens"), u.get("cache_read_input_tokens"),
                        cache_write=u.get("cache_creation_input_tokens"))
            elif host == "WorkBuddy":
                data = row.get("providerData") or {}
                u = data.get("usage") or {}
                raw = data.get("rawUsage") or {}
                if (u or raw) and data.get("messageId"):
                    sid = row.get("sessionId") or sid
                    add(data["messageId"], stamp, data.get("model") or data.get("requestModelName"),
                        u.get("inputTokens", raw.get("prompt_tokens")), u.get("outputTokens", raw.get("completion_tokens")),
                        raw.get("cache_read_input_tokens"), raw.get("completion_thinking_tokens"), raw.get("credit"), "WorkBuddy 积分")
    for key, reading in claude_requests.items():
        if (key[1] not in claude_with_responses and reading.stamp
                and (start is None or reading.stamp >= start) and (end is None or reading.stamp < end)):
            rows[key] = reading if reading.project else reading._replace(project=project)
    return rows


def opencode_paths(home):
    default = home / ".local/share/opencode"
    data = Path(os.environ["XDG_DATA_HOME"]) / "opencode" if os.environ.get("XDG_DATA_HOME") else default
    override = os.environ.get("OPENCODE_DB")
    paths = [data / override] if override and override != ":memory:" else []
    return dict.fromkeys([*paths, data / "opencode.db", default / "opencode.db"])


def opencode_rows(path, start, end):
    """Use OpenCode's normalized TokenUsage fields; a message ID survives schema migrations."""
    records = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables.intersection({"session_message", "message"}):
            raise ValueError("未找到 OpenCode 消息表")
        for table, session in (("session_message", "session_v2"), ("message", "session")):
            if table not in tables:
                continue
            modern = table == "session_message"
            role = "type" if modern else "json_extract(data,'$.role')"
            session_columns = {c[1] for c in db.execute(f"pragma table_info({session})")}
            directory = (f"(SELECT directory FROM {session} s WHERE s.id=m.session_id)"
                         if "directory" in session_columns else "NULL")
            query = f"""SELECT id, coalesce(json_extract(data,'$.model.id'), json_extract(data,'$.modelID')),
                time_created, {directory}, json_extract(data,'$.tokens'), json_extract(data,'$.cost'),
                (json_type(data,'$.time.completed')='integer' OR json_type(data,'$.finish')='text'
                 OR ({role}='compaction' AND json_extract(data,'$.status')='completed')) AS finished
                FROM {table} m WHERE {role} IN ('assistant','compaction') AND time_created>=? AND time_created<?"""
            for rid, model, ts, cwd, raw, cost, finished in db.execute(query,
                    (int(start.timestamp()*1000), int(end.timestamp()*1000))):
                tokens = json.loads(raw) if raw is not None else {}
                cache = tokens.get("cache") or {}
                inp, out, reasoning = (counter(tokens.get(key)) for key in ("input", "output", "reasoning"))
                read, write = counter(cache.get("read")), counter(cache.get("write"))
                reported_total = counter(tokens.get("total"))
                if not finished and not any((inp, out, reasoning, read, write, reported_total)):
                    continue
                inp = inclusive_input(inp, read, write)
                if out is not None and reasoning:
                    # V2 records visible output separately. Older V1 records may already include reasoning;
                    # a matching API total disambiguates those rows without double counting.
                    if modern or (inp is not None and reported_total == inp + out + reasoning):
                        out += reasoning
                key = ("OpenCode", "", rid)
                if key not in records:
                    records[key] = Reading(timestamp(ts), cwd or "", model or "未知型号", inp, out, read, reasoning,
                                           amount=amount(cost), unit="USD（OpenCode 记录）", cache_write=write)
    return records


def agy_projects(root):
    index = root.parent / "conversation_summaries.db"
    if not index.is_file():
        return {}
    _unlinked(index)
    result = {}
    with closing(sqlite3.connect(index.as_uri()+"?mode=ro", uri=True)) as db:
        for sid, raw in db.execute("SELECT conversation_id,workspace_uris FROM conversation_summaries"):
            paths = json.loads(raw or "[]") or []
            if len(paths) == 1:
                uri = urlsplit(paths[0])
                if uri.scheme == "file" and not uri.netloc:
                    result[sid] = unquote(uri.path).lstrip("/") if os.name == "nt" else unquote(uri.path)
    return result


class CompanyUsage:
    def __init__(self, home=None, codex_root=None, roots=None):
        self.roots = roots
        self.home = Path(home or Path.home())
        self.codex = Path(codex_root or Path(os.environ.get("CODEX_HOME") or self.home / ".codex") / "sessions")
        self.files = {}
        self._file_range = None
        self.agy_files = {}
        self.lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending = {}

    def today(self, day=None):
        # The tray and the usage page can request the same scan concurrently.
        selected = day or datetime.now(ZONE).date()
        with self._pending_lock:
            pending = self._pending.get(selected)
            if pending is None:
                self._pending[selected] = future = Future()
        if pending is not None:
            return pending.result()
        try:
            with self.lock:
                rows, errors = self._records(selected, selected + timedelta(days=1))
                result = self._summary(rows, errors, selected)
        except BaseException as exc:
            future.set_exception(exc)
            raise
        else:
            future.set_result(result)
            return result
        finally:
            with self._pending_lock:
                del self._pending[selected]

    def native_generations(self, errors):
        plugin = self.home / ".gemini/config/plugins/agy-powertools/lib"
        if not (plugin / "analytics.mjs").is_file():
            self.agy_files.clear()
            return {}
        databases = {}
        for name in ("antigravity", "antigravity-cli"):
            for path in (self.home / ".gemini" / name / "conversations").glob("*.db"):
                _unlinked(path)
                wal = path.with_name(path.name + "-wal")
                signatures = []
                for item in (path, wal):
                    try:
                        st = item.stat()
                        signatures.append((st.st_size, st.st_mtime_ns, st.st_ino))
                    except FileNotFoundError:
                        signatures.append(None)
                databases[path] = tuple(signatures)
        # A stale cache entry would hide a valid transcript when readDatabase fails.
        for path, (signature, _) in list(self.agy_files.items()):
            if databases.get(path) != signature:
                del self.agy_files[path]
        changed = [p for p in databases if p not in self.agy_files]
        if changed:
            output = subprocess.run(["node", str(Path(__file__).with_name("agy_meter.mjs")), str(plugin)],
                input=json.dumps([str(p) for p in changed]), capture_output=True, encoding="utf-8", timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
            for path, events in zip(changed, json.loads(output.stdout), strict=True):
                if events is None:
                    errors.add("AntiGravity 数据库")
                    continue
                parsed = {}
                for rid, stamp, project, model, inp, out, cache, reasoning, duration, status in events:
                    if stamp is not None:
                        parsed[rid] = Reading(timestamp(stamp), project or "", model or "未知型号",
                            inclusive_input(inp, cache), counter(out), counter(cache), counter(reasoning), counter(duration),
                            outcome={"success":"完成","error":"失败"}.get(status,"已记录"))
                self.agy_files[path] = (databases[path], parsed)
        return {p: self.agy_files[p][1] for p in databases if p in self.agy_files}

    def _records(self, first, until):
        start = datetime.combine(first, time.min, ZONE)
        end = datetime.combine(until, time.min, ZONE)
        if self._file_range is None or not (self._file_range[0] <= start and end <= self._file_range[1]):
            self.files.clear()
            self._file_range = (start, end)
        cache_start, cache_end = self._file_range
        seen = set()
        home = self.home
        sources = [
            ("Codex", self.codex, "*/*/*/*.jsonl"),
            ("Codex", self.codex.parent/"archived_sessions", "**/*.jsonl"),
            ("AntiGravity", home/".gemini/antigravity/brain", "*/.system_generated/logs/transcript.jsonl"),
            ("AntiGravity", home/".gemini/antigravity-cli/brain", "*/.system_generated/logs/transcript.jsonl"),
            ("Gemini CLI", home/".gemini/tmp", "*/chats/session-*.json*"),
            ("Claude Code", Path(os.environ.get("CLAUDE_CONFIG_DIR") or home/".claude")/"projects", "**/*.jsonl"),
            ("WorkBuddy", home/".workbuddy/projects", "*/*.jsonl"),
        ]
        rows = {}
        errors = set()
        covered = set()
        try:
            project_indexes = {}
            for db_path, events in self.native_generations(errors).items():
                if events:
                    covered.add(db_path.stem)
                for rid, reading in events.items():
                    if start <= reading.stamp < end:
                        if not reading.project:
                            data_dir = db_path.parent.parent
                            if data_dir not in project_indexes:
                                try:
                                    project_indexes[data_dir] = agy_projects(data_dir / "brain")
                                except (ValueError, OSError, sqlite3.Error):
                                    project_indexes[data_dir] = {}
                            reading = reading._replace(project=project_indexes[data_dir].get(db_path.stem, ""))
                        rows.setdefault(("AntiGravity", "", rid), reading)
        except (ValueError, OSError, subprocess.SubprocessError):
            errors.add("AntiGravity 数据库")
        # PowerTools retains metering for conversations whose live database was removed.
        archive_sessions = set()
        for folder in ("antigravity", "antigravity-cli"):
            archive = home / ".gemini" / folder / "plugin_data/agy-powertools/usage-history-cache.json"
            try:
                if not archive.is_file():
                    continue
                seen.add(archive)
                _unlinked(archive)
                st = archive.stat()
                signature = (st.st_ino, st.st_size, st.st_mtime_ns)
                saved = self.files.get(archive)
                if not saved or saved[0] != signature:
                    readings = {}
                    for e in json.loads(archive.read_bytes()):
                        if not e.get("id") or not e.get("conversationId") or e.get("timestampMs") is None:
                            continue
                        readings[(e["conversationId"], e["id"])] = Reading(timestamp(e["timestampMs"]),
                            e.get("projectPath") or "", e.get("model") or "未知型号",
                            inclusive_input(e.get("inputTokens"), e.get("cacheReadTokens")),
                            counter(e.get("outputTokens")), counter(e.get("cacheReadTokens")),
                            counter(e.get("thinkingTokens")), counter(e.get("durationMs")),
                            outcome={"success":"完成","error":"失败"}.get(e.get("status"),"已记录"))
                    readings = {key: row for key, row in readings.items() if cache_start <= row.stamp < cache_end}
                    saved = self.files[archive] = (signature, readings)
                for (sid, rid), reading in saved[1].items():
                    if sid not in covered and start <= reading.stamp < end:
                        rows.setdefault(("AntiGravity", "", rid), reading)
                        archive_sessions.add((sid, reading.stamp.date()))
            except (OSError, ValueError, AttributeError, TypeError, OverflowError):
                errors.add("AntiGravity 历史索引")
        for host, root, pattern in sources:
            try:
                try:
                    next(root.iterdir(), None)
                except FileNotFoundError:
                    continue
                try:
                    projects = agy_projects(root) if host == "AntiGravity" else {}
                except (ValueError, OSError, sqlite3.Error):
                    projects = {}
                    errors.add("AntiGravity 项目索引")
                for path in root.glob(pattern):
                    if host == "AntiGravity" and path.parents[2].name in covered:
                        continue
                    if path.suffix not in (".json", ".jsonl"):
                        continue
                    seen.add(path)
                    try:
                        st = path.stat()
                        signature = (st.st_ino, st.st_size, st.st_mtime_ns)
                        saved = self.files.get(path)
                        if not saved or saved[0] != signature:
                            _unlinked(path)
                            saved = (signature, read_file(path, host, cache_start, cache_end))
                        self.files[path] = saved
                        for key, reading in saved[1].items():
                            if host == "AntiGravity" and (key[1], reading.stamp.date()) in archive_sessions:
                                continue
                            if start <= reading.stamp < end:
                                if not reading.project and key[1] in projects:
                                    reading = reading._replace(project=projects[key[1]])
                                if key not in rows or not rows[key].project:
                                    rows[key] = reading
                    except (ValueError, OSError, TypeError, AttributeError, OverflowError):
                        errors.add(host)
            except (OSError, sqlite3.Error, ValueError):
                errors.add(host)
        for db in opencode_paths(home):
            try:
                if db.is_file():
                    _unlinked(db)
                    for key, reading in opencode_rows(db, start, end).items():
                        rows.setdefault(key, reading)
            except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
                errors.add("OpenCode")
        # Local runners without a host log are measured by the workbench itself.
        # For the other hosts the native log is authoritative; never also add its imported copy.
        for root in self.roots() if self.roots else ():
            path = Path(root["path"]) / ".workbench-connector/exchange.sqlite3"
            try:
                if not path.is_file():
                    continue
                _unlinked(path)
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
                    for rid, model, result, stamp in conn.execute("""
                        SELECT id,json_extract(metadata,'$.model'),result,recorded_at FROM call_records
                        WHERE json_extract(metadata,'$.agent')='local'
                          AND json_extract(result,'$.outcome')='completed'
                          AND date(recorded_at,'+8 hours')>=? AND date(recorded_at,'+8 hours')<?""", (str(first),str(until))):
                        obs = {o["metric"]: counter(o.get("value")) for o in json.loads(result).get("observations", [])
                               if o.get("quality") == "actual"}
                        rows["工作台本地执行", str(path), rid] = Reading(timestamp(stamp),root["path"],model or "未知型号", obs.get("input_tokens"), obs.get("output_tokens"))
            except (OSError, ValueError, sqlite3.Error):
                errors.add("工作台本地执行")
        for path in self.files.keys() - seen:
            del self.files[path]
        return rows, errors

    def _summary(self, rows, errors, day):
        buckets = {}
        for (host, _, _), reading in rows.items():
            model, inp, out = reading.model, reading.inp, reading.out
            bucket = buckets.setdefault(company(model), {})
            key = (model, host)
            item = bucket.setdefault(key, dict(model=model, host=host, calls=0, input=0, output=0,
                                               input_known=0, output_known=0, complete=0))
            item["calls"] += 1
            item["input"] += inp or 0
            item["output"] += out or 0
            item["input_known"] += inp is not None
            item["output_known"] += out is not None
            item["complete"] += inp is not None and out is not None
        def totals(items):
            return {k:sum(i[k] for i in items) for k in ("calls","input","output","input_known","output_known","complete")}
        companies = []
        for name, models in buckets.items():
            items = sorted(models.values(), key=lambda i:(-i["calls"], i["model"], i["host"]))
            companies.append(dict(company=name, models=items, **totals(items)))
        companies.sort(key=lambda c:(-c["calls"], c["company"]))
        return dict(day=str(day), companies=companies, errors=sorted(errors), **totals(companies))

