"""Read-only native usage ingestion. No conversation payload enters the ledger."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sqlite3
from contextlib import closing
from urllib.parse import unquote

from memory_flow import _unlinked
from stage_executors import resolve_opencode_cli
from v6_store import V6Store, digest, dumps, now

_HEADER = re.compile(rb'"type"\s*:\s*"([^"]+)"')
_COUNTERS = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
             "reasoning_output_tokens": "reasoning_tokens",
             "cached_input_tokens": "cache_read_tokens"}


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
        key = "native_cursor:" + digest(str(path))
        state = self.store.get_value(key, {})
        stat = path.stat()
        identity = [stat.st_dev, stat.st_ino]
        if state.get("identity") != identity or stat.st_size < state.get("offset", 0):
            state = dict(offset=0, identity=identity, matched=False, totals={})
        imported = 0
        if state.get("offset") == stat.st_size:
            self.codex_sessions += int(state.get("matched", False))
            return 0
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
                if kind not in (b"session_meta", b"turn_context", b"event_msg"):
                    continue
                if kind == b"event_msg" and not re.search(rb'"type"\s*:\s*"token_count"', raw[:2048]):
                    continue
                # Conversation events are skipped before JSON decoding. Only metadata
                # and native counter events are parsed, then immediately discarded.
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                payload = event.get("payload") or {}
                if kind == b"session_meta":
                    cwd = payload.get("cwd")
                    state["matched"] = bool(cwd and os.path.normcase(os.path.abspath(cwd)) ==
                                            os.path.normcase(str(self.store.project)))
                    state["session_id"] = str(payload.get("id") or digest(str(path)))[:128]
                    state["model"] = payload.get("model") or "unknown"
                elif kind == b"turn_context":
                    if payload.get("model"):
                        state["model"] = str(payload["model"])[:200]
                elif state.get("matched") and payload.get("type") == "token_count":
                    info = payload.get("info") or {}
                    raw_total = info.get("total_token_usage") or {}
                    total = {k: _counter(raw_total.get(k)) for k in _COUNTERS} if raw_total else {}
                    last = info.get("last_token_usage") or {}
                    if not total and not last:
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


    def _google_file(self, path, agent, session_id=None):
        """Rescan changed files; stable message IDs also handle native rewrites."""
        _unlinked(path)
        stat = path.stat()
        stamp = [stat.st_ino, stat.st_size, stat.st_mtime_ns]
        key = "google_usage_file:" + digest(str(path))
        if stat.st_nlink != 1 or self.store.get_value(key) == stamp:
            return 0
        added = 0
        with path.open(encoding="utf-8-sig") as stream, self.store.ledger.exchange.connect() as db:
            if path.suffix == ".json":
                history = json.load(stream)
                session_id = history.get("sessionId")
                rows = history.get("messages", [])
            else:
                rows = (json.loads(line) for line in stream if line.strip())
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if agent == "gemini":
                    if row.get("sessionId"):
                        session_id = row["sessionId"]
                    records = (row.get("$set") or {}).get("messages", [row])
                else:
                    records = [row]
                for msg in records:
                    if agent == "gemini":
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
                    if not session_id or ident is None or not isinstance(ts, str) or all(v is None for v in values.values()):
                        continue
                    if datetime.fromisoformat(ts.replace("Z", "+00:00")).tzinfo is None:
                        continue
                    event_id = agent + "-native-" + digest([session_id, ident])[:48]
                    added += self._record(event_id, msg.get("model"), ts, values, session_id, agent, db)
        self.store.set_value(key, stamp)
        return added

    def collect_gemini(self):
        root = self.google_root / "tmp"
        if not root.is_dir():
            return 0, "未找到本机会话目录"
        _unlinked(root)
        count = sessions = failures = 0
        for marker in root.glob("*/.project_root"):
            _unlinked(marker)
            if Path(marker.read_text(encoding="utf-8-sig").strip()) != self.store.project:
                continue
            for path in marker.parent.glob("chats/session-*.json*"):
                if path.suffix not in {".json", ".jsonl"}:
                    continue
                sessions += 1
                try:
                    count += self._google_file(path, "gemini")
                except (OSError, ValueError, TypeError):
                    failures += 1
        return count, f"匹配 {sessions} 份会话记录" + (f"，{failures} 份待重读" if failures else "")

    def collect_antigravity(self):
        root = self.google_root / "antigravity"
        index = root / "conversation_summaries.db"
        if not index.is_file():
            return 0, "未找到本机会话索引"
        _unlinked(index)
        expected = unquote(self.store.project.as_uri()).casefold()
        count = matched = ambiguous = missing = 0
        with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as db:
            for sid, raw in db.execute("SELECT conversation_id, workspace_uris FROM conversation_summaries"):
                uris = {unquote(uri).casefold() for uri in json.loads(raw or "[]") or [] if isinstance(uri, str)}
                if expected not in uris:
                    continue
                if len(uris) != 1:
                    ambiguous += 1
                    continue
                if not re.fullmatch(r"[a-zA-Z0-9_-]+", sid or ""):
                    continue
                matched += 1
                path = root / "brain" / sid / ".system_generated/logs/transcript.jsonl"
                try:
                    count += self._google_file(path, "antigravity", sid)
                except (OSError, ValueError, TypeError):
                    missing += 1
        note = f"匹配 {matched} 个会话"
        if ambiguous:
            note += f"，跳过 {ambiguous} 个多目录会话"
        if missing:
            note += f"，{missing} 份日志待重读"
        return count, note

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
