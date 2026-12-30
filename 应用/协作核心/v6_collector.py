"""Read-only native usage ingestion. No conversation payload enters the ledger."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sqlite3
import sys
from contextlib import closing, ExitStack
from functools import lru_cache
from heapq import merge
from itertools import groupby
from operator import itemgetter
from urllib.parse import unquote

from benefits.matching import PREFIX, user_input
from memory_flow import _unlinked
from stage_executors import resolve_opencode_cli
from system_paths import normalize_system_prefix
from v6_store import V6Store, digest, dumps, now

_HEADER = re.compile(rb'"type"\s*:\s*"([^"]+)"')
_COUNTERS = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
             "reasoning_output_tokens": "reasoning_tokens",
             "cached_input_tokens": "cache_read_tokens"}


def _project_key(path):
    if sys.platform == "darwin":
        # Do not resolve arbitrary paths supplied by session metadata. Only verified
        # system aliases may identify the same project as its physical store path.
        if not isinstance(path, (str, Path)):
            return None
        native = Path(path)
        if not native.is_absolute() or ".." in native.parts:
            return None
        return str(normalize_system_prefix(native))
    value = os.path.normcase(os.path.abspath(path))
    if value.startswith("\\\\?\\unc\\"):
        return "\\\\" + value[8:]
    return value.removeprefix("\\\\?\\")


def _workspace_uri_key(uri):
    if sys.platform != "darwin":
        return unquote(uri).casefold()
    # Only local file URIs may supply a macOS workspace. Decode once, without
    # folding case on potentially case-sensitive volumes or resolving user links.
    scheme, _, path = uri.partition("://")
    if (scheme.lower() != "file" or not path.startswith("/") or path.startswith("//")
            or re.search(r"[?#\x00-\x1f]|%(?:00|2[fF]|(?![a-fA-F0-9]{2}))", path)):
        return None
    try:
        return _project_key(unquote(path, errors="strict"))
    except UnicodeDecodeError:
        return None


def _counter(value):
    return value if type(value) is int and value >= 0 else None


def _envelope_type(raw):
    """Locate only a top-level type key, without decoding nested message bodies."""
    depth, quoted, escaped = 0, False, False
    for i, char in enumerate(raw):
        if quoted:
            if escaped:
                escaped = False
            elif char == 92:
                escaped = True
            elif char == 34:
                quoted = False
        elif char == 34:
            if depth == 1:
                match = _HEADER.match(raw, i)
                if match:
                    return match.group(1)
            quoted = True
        elif char in (123, 91):
            depth += 1
        elif char in (125, 93):
            depth -= 1
    return b""


_DAMAGED_ROW = object()


def _bad_google_line(issues, number):
    if issues.get("last_bad") != number:
        issues["bad"] = issues.get("bad", 0) + 1
        issues.setdefault("first", number)
        issues["last_bad"] = number


def _google_jsonl_rows(stream, issues):
    for number, raw in enumerate(stream, 1):
        if not raw.strip():
            continue
        try:
            text = raw.decode("utf-8-sig" if number == 1 else "utf-8")
            yield number, json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError):
            if raw.endswith(b"\n"):
                _bad_google_line(issues, number)
            else:
                issues["tail"] = number
            yield number, _DAMAGED_ROW


def _scan_notes(warnings):
    if not warnings:
        return ""
    extra = f"；另有 {len(warnings) - 5} 份" if len(warnings) > 5 else ""
    return "；" + "；".join(warnings[:5]) + extra


class NativeCollector:
    def __init__(self, store, *, sessions_root=None, stats_runner=None):
        self.store = store if isinstance(store, V6Store) else V6Store(store)
        self.root = Path(sessions_root) if sessions_root else Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
        self.stats_runner = stats_runner
        self.google_root = Path.home() / ".gemini"
        self.codex_sessions = 0

    def _record(self, event_id, model, timestamp, values, session_id, agent="codex", db=None):
        datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        source = agent + "-native-jsonl"
        ledger = self.store.ledger
        metadata = dict(task_id=("native:" + session_id)[:200], phase="unknown", attempt=1,
                        agent=agent, model=model or "unknown", usage_profile=source,
                        record_origin=source)
        observations = [dict(id=event_id, metric=k, value=v, quality="actual" if v is not None else "unknown",
                             source=source) for k, v in values.items()]
        observations.append(dict(id=event_id, metric="requests", value=1, quality="actual", source=source))
        # One SQLite commit includes identity, terminal measurements and occurrence time.
        # This is CallLedger's validated schema; only fixed allowlisted metadata is used.
        result = dict(outcome="completed", duration_ms=None, cost=None, provider_request_count=None,
                      observations=observations)
        sql = "INSERT OR IGNORE INTO call_records(id,metadata,recorded_at,result) VALUES (?,?,?,?)"
        fields = (event_id, dumps(metadata), timestamp, dumps(result))
        if db is not None:
            return db.execute(sql, fields).rowcount
        with ledger.exchange.connect() as conn:
            return conn.execute(sql, fields).rowcount

    def collect_codex(self):
        self.codex_sessions = 0
        if not self.root.is_dir():
            return 0
        _unlinked(self.root)
        imported = 0
        with self.store.lock:
            for directory, folders, names in os.walk(self.root, followlinks=False):
                folders[:] = [n for n in folders if not (Path(directory) / n).is_symlink()
                              and not (Path(directory) / n).is_junction()]
                for name in names:
                    if not name.endswith(".jsonl"):
                        continue
                    path = Path(directory) / name
                    try:
                        _unlinked(path)
                        if path.stat().st_nlink > 1:
                            continue
                        imported += self._file(path)
                    except (OSError, ValueError):
                        continue
        return imported

    def _file(self, path):
        key = "native_scope_cursor_v2:" + digest(str(path))
        state = self.store.get_value(key, {})
        stat = path.stat()
        if not state:
            # Retain successful imports; recheck negative matches from older path rules.
            old = self.store.get_value("native_scope_cursor_v1:" + digest(str(path)), {})
            if old.get("matched"):
                state = old
                self.store.set_value(key, state)
        identity = [stat.st_dev, stat.st_ino]
        # Previously missed projects under /tmp and /var can already have a v2
        # negative cursor. Recheck once, without rewinding positive usage totals.
        system_root = (sys.platform == "darwin" and
                       self.store.project.parts[:3] in (("/", "private", "tmp"), ("/", "private", "var")))
        stale_negative = system_root and not state.get("matched") and not state.get("system_prefix_checked")
        if stale_negative or state.get("identity") != identity or stat.st_size < state.get("offset", 0):
            state = dict(offset=0, identity=identity, matched=False, totals={})
        if system_root:
            state["system_prefix_checked"] = True
        imported = 0
        if state.get("offset") == stat.st_size:
            self.codex_sessions += int(state.get("matched", False))
            return 0
        profile = state.setdefault("profile", {})
        with path.open("rb") as stream, self.store.ledger.exchange.connect() as db:
            stream.seek(state.get("offset", 0))
            while True:
                position = stream.tell()
                raw = stream.readline()
                if not raw or not raw.endswith(b"\n"):
                    # A writer may still be appending this event; retry it next time.
                    state["offset"] = position
                    break
                state["offset"] = stream.tell()
                kind = _envelope_type(raw)
                if kind == b"response_item" and state.get("matched") and b"function_call" in raw[:2048]:
                    if re.search(rb'"name"\s*:\s*"[^"]*(?:workbench_|workbench-)', raw[:4096], re.I):
                        profile["exclude"] = True
                if kind == b"compacted" and state.get("guardian_history"):
                    state["guardian_history"] = "compacted"
                    continue
                if kind not in (b"session_meta", b"turn_context", b"event_msg"):
                    continue
                if kind == b"event_msg" and (not state.get("matched") or not re.search(
                        rb'"type"\s*:\s*"(?:token_count|user_message|task_complete|task_started)"', raw[:2048])):
                    continue
                # User input is reduced locally to a scope fingerprint or explicit verdict.
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                payload = event.get("payload") or {}
                if kind == b"session_meta":
                    cwd = payload.get("cwd")
                    state["matched"] = bool(cwd and _project_key(cwd) == _project_key(self.store.project))
                    state["session_id"] = str(payload.get("id") or digest(str(path)))[:128]
                    state["model"] = payload.get("model") or "unknown"
                    state["guardian_history"] = (payload.get("source") == {"subagent": {"other": "guardian"}}
                                                 and "subagent_history_start_ordinal" in payload)
                    profile.update(sid=state["session_id"], agent="codex",
                                   exclude=payload.get("source") not in ("cli", "vscode"))
                elif kind == b"turn_context" and state.get("matched"):
                    if payload.get("model"):
                        state["model"] = str(payload["model"])[:200]
                        if profile.get("model", state["model"]) != state["model"]:
                            profile["exclude"] = True
                        profile["model"] = state["model"]
                    effort = payload.get("effort")
                    if effort and profile.get("effort", effort) != effort:
                        profile["exclude"] = True
                    if effort:
                        profile["effort"] = effort
                elif state.get("matched") and payload.get("type") == "user_message":
                    user_input(profile, payload.get("message"))
                    profile.pop("end", None)
                elif state.get("matched") and payload.get("type") == "task_started":
                    state.pop("guardian_history", None)
                    profile.pop("end", None)
                elif state.get("matched") and payload.get("type") == "task_complete":
                    profile["end"] = event.get("timestamp")
                elif state.get("matched") and payload.get("type") == "token_count":
                    info = payload.get("info") or {}
                    raw_total = info.get("total_token_usage") or {}
                    total = {k: _counter(raw_total.get(k)) for k in _COUNTERS} if raw_total else {}
                    last = info.get("last_token_usage") or {}
                    if not total and not last:
                        continue
                    if state.get("guardian_history") == "compacted" and total and last:
                        # Persist across partial writes; the first live delta still needs this base.
                        state["totals"] = total
                        continue
                    previous = state.get("totals", {})
                    values = {}
                    for native, metric in _COUNTERS.items():
                        current = _counter(total.get(native))
                        prior = _counter(previous.get(native))
                        if current is not None:
                            values[metric] = current - (prior or 0) if current >= (prior or 0) else current
                        else:
                            values[metric] = _counter(last.get(native))
                    if total and total == previous:
                        continue
                    timestamp = event.get("timestamp")
                    if not isinstance(timestamp, str):
                        continue
                    try:
                        stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                        if stamp.tzinfo is None:
                            continue
                    except ValueError:
                        continue
                    eid = "cx-native-" + digest([state.get("session_id"), timestamp, total or last,
                                                 event.get("id")])[:48]
                    # Executions launched by V6 already own a single ledger record.
                    owned = self.store.get_value("native_owner:" + state.get("session_id", ""))
                    if not owned:
                        imported += self._record(eid, state.get("model"), timestamp, values,
                                                 state.get("session_id", "unknown"), db=db)
                    state["totals"] = total if total else previous
        self.codex_sessions += int(state.get("matched", False))
        if state.get("matched") and profile.get("sid"):
            profile.setdefault("model", state.get("model", "unknown"))
            self.store.set_value(PREFIX + "codex:" + profile["sid"], profile)
        self.store.set_value(key, state)
        return imported

    def collect_opencode(self):
        """A project aggregate is a snapshot, never fabricated per-call history."""
        if not self.stats_runner:
            from opencode_observer import observe
            observation = observe(self.store.project)
            previous = self.store.get_value("opencode_native", {})
            if observation["usage_status"] != "available" and previous:
                observation["last_success"] = {k: previous.get(k) for k in ("observed_at", "stats", "sessions")}
            self.store.set_value("opencode_native", observation)
            return "OpenCode 原生用量已同步；额度未返回时显示未知" if not observation["errors"] else "；".join(observation["errors"])
        try:
            if self.stats_runner:
                output = self.stats_runner(self.store.project)
            else:
                proc = subprocess.run([resolve_opencode_cli(), "stats", "--project", ".", "--json", "--cost"],
                                      cwd=self.store.project, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=15,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if proc.returncode:
                    return "OpenCode stats 当前不可用"
                output = proc.stdout
            if isinstance(output, dict):
                data = output
            else:
                try:
                    data = json.loads(output)
                except ValueError:
                    # Only unambiguous integer lines are retained. Abbreviated k/M
                    # displays cannot be exact counters.
                    data = {}
                    for label, key in (("Input Tokens", "input_tokens"), ("Output Tokens", "output_tokens"),
                                       ("Sessions", "sessions"), ("Messages", "messages")):
                        m = re.search(re.escape(label) + r"\s*[:│]?\s+([0-9,]+)\s*(?:│|$)", output, re.M | re.I)
                        if m:
                            data[key] = int(m.group(1).replace(",", ""))
            native = data.get("tokens") or {}
            data = dict(data)
            for source, target in (("input", "input_tokens"), ("output", "output_tokens"), ("reasoning", "reasoning_tokens")):
                if target not in data:
                    data[target] = native.get(source)
            clean = {key: _counter(data.get(key)) for key in
                     ("input_tokens", "output_tokens", "reasoning_tokens", "sessions", "messages")}
            self.store.set_value("opencode_stats", dict(project=str(self.store.project), observed_at=now(),
                                                       quality="actual" if any(v is not None for v in clean.values()) else "unknown",
                                                       counters=clean, source="opencode_stats"))
            return "OpenCode stats 已保存项目观测摘要（不拆造调用或发生时间）"
        except (OSError, subprocess.SubprocessError, ValueError):
            return "OpenCode stats 当前不可用"


    def sync_agy_turn(self, sid):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid):
            return
        try:
            for folder in ("antigravity-cli", "antigravity"):
                path = self.google_root / folder / "brain" / sid / ".system_generated/logs/transcript.jsonl"
                if path.is_file():
                    with self.store.lock:
                        self._google_file(path, "antigravity", sid, owned_only=True)
                    break
        except (OSError, ValueError, TypeError, sqlite3.Error):
            # A missing or incomplete native file is retried by normal project collection.
            return

    def _google_file(self, path, agent, session_id=None, *, owned_only=False, warnings=None):
        """Rescan changed files; stable message IDs also handle native rewrites."""
        _unlinked(path)
        stat = path.stat()
        stamp = [stat.st_ino, stat.st_size, stat.st_mtime_ns]
        key = ("agy_turn_file_v1:" if agent == "antigravity" else "google_scope_file_v1:") + digest(str(path))
        if owned_only:
            key += ":linked"
        previous = self.store.get_value(key)
        if isinstance(previous, dict) and previous.get("stamp") == stamp:
            if warnings is not None:
                warnings.append(previous["warning"])
            return 0
        if stat.st_nlink != 1 or previous == stamp:
            return 0
        added = 0
        profile = dict(agent=agent)
        owner_session = None
        workbench_owned = False
        issues = {}
        source = path.open(encoding="utf-8-sig") if path.suffix == ".json" else path.open("rb")
        with source as stream, self.store.ledger.exchange.connect() as db:
            turns = set()
            turn = None
            seen_turns = set()
            if agent == "antigravity":
                turns = {r[0] for r in db.execute("SELECT id FROM agy_turns WHERE session=?", (session_id,))}
                db.execute("DELETE FROM agy_turn_calls WHERE turn_id IN (SELECT id FROM agy_turns WHERE session=?)", (session_id,))
            if path.suffix == ".json":
                history = json.load(stream)
                session_id = history.get("sessionId")
                rows = ((None, msg) for msg in history.get("messages", []))
            else:
                rows = _google_jsonl_rows(stream, issues)
            for line_number, row in rows:
                if row is _DAMAGED_ROW:
                    # The unreadable row could have introduced another turn.
                    turn = None
                    profile["exclude"] = True
                    continue
                if not isinstance(row, dict):
                    continue
                if agent == "gemini":
                    if row.get("sessionId"):
                        session_id = row["sessionId"]
                    if session_id and session_id != owner_session:
                        owner_session = session_id
                        workbench_owned = bool(self.store.get_value("native_owner:" + session_id))
                    records = (row.get("$set") or {}).get("messages", [row])
                else:
                    records = [row]
                for msg in records:
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("type") in ("user", "USER_INPUT"):
                        content = msg.get("content")
                        if isinstance(content, list):
                            content = " ".join(part.get("text", "") for part in content if isinstance(part, dict))
                        if agent == "antigravity":
                            turn = None
                            marker = re.match(r"\s*(?:<USER_REQUEST>\s*)?\[workbench-turn=([a-f0-9]{32})\](?:\r?\n|$)",
                                              content or "", re.I) if isinstance(content, str) else None
                            if msg.get("source") == "USER_EXPLICIT" and marker and marker[1] in turns and marker[1] not in seen_turns:
                                turn = marker[1]
                                seen_turns.add(turn)
                                profile["exclude"] = True
                        if not owned_only:
                            user_input(profile, content)
                        profile.pop("end", None)
                    if owned_only and not turn:
                        continue
                    tool_calls = msg.get("toolCalls") or msg.get("tool_calls") or []
                    if any("workbench" in str(tool.get("name", "")).lower() for tool in tool_calls if isinstance(tool, dict)):
                        profile["exclude"] = True
                    if agent == "gemini":
                        if msg.get("type") == "gemini" and not isinstance(msg.get("tokens"), dict):
                            profile["metered"] = False
                        if msg.get("type") != "gemini" or not isinstance(msg.get("tokens"), dict):
                            continue
                        counts = msg["tokens"]
                        ident, ts = msg.get("id"), msg.get("timestamp")
                        values = {key: _counter(counts.get(native)) for key, native in (
                            ("input_tokens", "input"), ("output_tokens", "output"),
                            ("cache_read_tokens", "cached"), ("reasoning_tokens", "thoughts"))}
                    else:
                        if msg.get("source") != "MODEL" or msg.get("status") != "DONE":
                            continue
                        ident, ts = msg.get("step_index"), msg.get("created_at")
                        values = {k: _counter(msg.get(k)) for k in _COUNTERS.values()}
                    if agent == "gemini" or msg.get("type") == "PLANNER_RESPONSE":
                        model = msg.get("model")
                        if profile.get("model", model) != model:
                            profile["exclude"] = True
                        profile["model"] = model
                        profile["end"] = ts
                        if values.get("input_tokens") is None or values.get("output_tokens") is None:
                            profile["metered"] = False
                    missing = all(v is None for v in values.values())
                    if not session_id or ident is None or not isinstance(ts, str) or (missing and not (turn and msg.get("type") == "PLANNER_RESPONSE")):
                        continue
                    try:
                        stamp_time = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    except ValueError:
                        if line_number is None:
                            raise
                        _bad_google_line(issues, line_number)
                        profile["exclude"] = True
                        continue
                    if stamp_time.tzinfo is None:
                        continue
                    event_id = agent + "-native-" + digest([session_id, ident])[:48]
                    if workbench_owned:
                        profile["exclude"] = True
                        continue
                    inserted = self._record(event_id, msg.get("model"), ts, values, session_id, agent, db)
                    added += inserted
                    if turn and not inserted and not missing:
                        row = db.execute("SELECT result FROM call_records WHERE id=?", (event_id,)).fetchone()
                        if row is None:  # expired native observation
                            continue
                        previous = json.loads(row[0])
                        changed = False
                        for observation in previous["observations"]:
                            value = values.get(observation["metric"])
                            if observation["quality"] == "unknown" and value is not None:
                                observation.update(value=value, quality="actual")
                                changed = True
                        if changed:
                            db.execute("UPDATE call_records SET result=? WHERE id=?", (dumps(previous), event_id))
                    if turn and db.execute("SELECT 1 FROM call_records WHERE id=?",(event_id,)).fetchone():
                        db.execute("INSERT OR IGNORE INTO agy_turn_calls VALUES(?,?)", (event_id, turn))
        if session_id and not owned_only:
            self.store.set_value(PREFIX + agent + ":" + session_id, dict(profile, sid=session_id))
        if issues:
            parts = []
            if "bad" in issues:
                parts.append(f"已跳过 {issues['bad']} 个坏行（首个在第 {issues['first']} 行）")
            if "tail" in issues:
                parts.append(f"第 {issues['tail']} 行未结束，等待追加")
            name = path.relative_to(self.google_root) if path.is_relative_to(self.google_root) else path.name
            warning = f"{name}：" + "，".join(parts)
            self.store.set_value(key, dict(stamp=stamp, warning=warning))
            if warnings is not None:
                warnings.append(warning)
        else:
            self.store.set_value(key, stamp)
        return added

    def collect_gemini(self):
        root = self.google_root / "tmp"
        if not root.is_dir():
            return 0, "未找到本机会话目录"
        _unlinked(root)
        warnings = []
        count = sessions = failures = 0
        for marker in root.glob("*/.project_root"):
            _unlinked(marker)
            if normalize_system_prefix(Path(marker.read_text(encoding="utf-8-sig").strip())) != self.store.project:
                continue
            for path in marker.parent.glob("chats/session-*.json*"):
                if path.suffix not in {".json", ".jsonl"}:
                    continue
                sessions += 1
                try:
                    count += self._google_file(path, "gemini", warnings=warnings)
                except (OSError, ValueError, TypeError):
                    failures += 1
        return count, f"匹配 {sessions} 份会话记录" + (f"，{failures} 份待重读" if failures else "") + _scan_notes(warnings)

    def _agy_sources(self):
        expected = _workspace_uri_key(self.store.project.as_uri())
        if expected is None:
            return {}, set(), 0
        sessions = {}
        ambiguous = set()

        @lru_cache(maxsize=128)
        def membership(raw):
            values = json.loads(raw or "[]") or []
            if not isinstance(values, list):
                return False, True
            uris = [_workspace_uri_key(uri) if isinstance(uri, str) else None for uri in values]
            return expected in uris, any(uri != expected for uri in uris)

        def entries(db, root):
            for sid, raw in db.execute("""SELECT conversation_id, workspace_uris FROM conversation_summaries
                    WHERE typeof(conversation_id)='text' ORDER BY conversation_id COLLATE BINARY"""):
                yield sid, root, raw

        with ExitStack() as stack:
            streams = []
            for folder in ("antigravity-cli", "antigravity"):
                root = self.google_root / folder
                index = root / "conversation_summaries.db"
                if index.is_file():
                    _unlinked(index)
                    db = stack.enter_context(closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)))
                    streams.append(entries(db, root))

            ordered = merge(*streams, key=itemgetter(0))
            for sid, rows in groupby(ordered, key=itemgetter(0)):
                if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid):
                    continue
                path = None
                has_other = False
                for _, root, raw in rows:
                    belongs, other = membership(raw)
                    has_other |= other
                    if belongs and (path is None or not path.is_file()):
                        path = root / "brain" / sid / ".system_generated/logs/transcript.jsonl"
                if path is not None:
                    sessions[sid] = path
                    if has_other:
                        ambiguous.add(sid)
        return sessions, ambiguous, len(streams)

    def collect_antigravity(self):
        sessions, ambiguous, indexes = self._agy_sources()
        if not indexes:
            return 0, "未找到本机会话索引"
        warnings = []
        count = missing = skipped = 0
        unowned = set()
        if ambiguous:
            with self.store.ledger.exchange.connect() as db:
                unowned = {sid for sid in ambiguous if not db.execute(
                    "SELECT 1 FROM agy_turns WHERE session=? LIMIT 1", (sid,)).fetchone()}
        for sid, path in sessions.items():
            if sid in unowned:
                skipped += 1
                continue
            try:
                count += self._google_file(path, "antigravity", sid, owned_only=sid in ambiguous, warnings=warnings)
            except (OSError, ValueError, TypeError):
                missing += 1
        note = f"匹配 {len(sessions) - skipped} 个会话"
        if skipped:
            note += f"，跳过 {skipped} 个未关联任务的多目录会话"
        if missing:
            note += f"，{missing} 份日志待重读"
        return count, note + _scan_notes(warnings)

    def collect(self):
        rows = []
        def codex():
            n = self.collect_codex()
            return n, f"匹配 {self.codex_sessions} 份会话记录" if self.root.is_dir() else "未找到本机会话目录"

        with self.store.lock:
            for name, read in (("Codex", codex), ("Antigravity", self.collect_antigravity),
                               ("Gemini CLI", self.collect_gemini), ("OpenCode", lambda: (None, self.collect_opencode()))):
                try:
                    added, note = read()
                except (OSError, ValueError, TypeError, sqlite3.Error, RuntimeError, subprocess.SubprocessError) as exc:
                    added, note = None, f"读取失败（{type(exc).__name__}）"
                rows.append(dict(name=name, imported=added, note=note))
            names = {"codex": "Codex", "antigravity": "Antigravity", "gemini": "Gemini CLI"}
            by_name = {r["name"]: r for r in rows}
            with self.store.ledger.exchange.connect() as db:
                for agent, metric, total in db.execute("""
                    SELECT json_extract(metadata,'$.agent'), json_extract(o.value,'$.metric'),
                           SUM(json_extract(o.value,'$.value'))
                    FROM call_records, json_each(result,'$.observations') o
                    WHERE json_extract(metadata,'$.record_origin') IN
                        ('codex-native-jsonl','antigravity-native-jsonl','gemini-native-jsonl')
                    GROUP BY 1,2"""):
                    if agent in names and metric in ("input_tokens", "output_tokens"):
                        by_name[names[agent]][metric] = total
            report = dict(imported_calls=sum(r["imported"] or 0 for r in rows), observed_at=now(),
                          sources=rows, sources_scanned=["codex_jsonl","antigravity_transcript","gemini_chats","opencode_stats"],
                          note="；".join(r["name"] + "：" + r["note"] for r in rows))
            self.store.set_value("native_refresh_report", report)
            return report


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="刷新指定项目的本机用量 SQLite 台账")
    parser.add_argument("--project", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(NativeCollector(args.project).collect(), ensure_ascii=False, indent=2))
