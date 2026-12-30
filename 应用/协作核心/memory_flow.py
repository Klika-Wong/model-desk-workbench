"""流动式记忆库（工单 2）。

事件只追加写入 ``<project>/.workbench-memory/events/<safe_actor>.jsonl``。
SQLite 索引与 FTS5 只是可丢弃的投影，随时可以由 JSONL 100% 重建。
所有 Git 操作都只发生在 ``.workbench-memory/`` 内部，绝不触碰上层项目的
``.git``；版本控制失败时降级为“不备份”，不会让记忆写入崩溃。
"""
from __future__ import annotations

from contextlib import ExitStack, closing
from functools import wraps
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import shutil
import sqlite3
import subprocess
import uuid

from system_paths import normalize_system_prefix

MEMORY_DIR_NAME = ".workbench-memory"
DEFAULT_SETTINGS = {
    "retention_days": 30,
    "version_control": "git",
    "pool_isolation": True,
}
EVENT_TYPES = frozenset({
    "capture", "propose", "confirm", "reject", "cite", "verify",
    "supersede", "discard", "restore", "pin", "unpin", "import", "source",
})
KINDS = frozenset({"fact", "decision", "agreement", "lesson", "risk", "preference"})
_INTERNAL_TYPES = frozenset({"settings"})
_STAGE_BY_TYPE = {
    "capture": "captured",
    "propose": "candidate",
    "confirm": "active",
    "reject": "rejected",
    "discard": "discarded",
    "import": "active",
    "supersede": "superseded",
}
_ACTIVE_TYPES = frozenset({"confirm", "cite", "verify", "restore"})
_TOUCH_TYPES = frozenset({"propose"}) | _ACTIVE_TYPES
_STAGES = ("captured", "candidate", "active", "needs_review",
           "rejected", "discarded", "superseded")


class MemoryFlowError(ValueError):
    """记忆流校验、授权或存储错误。"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _utcnow():
    return datetime.now(timezone.utc)


def _iso(value):
    if not isinstance(value, datetime):
        value = _parse_dt(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _parse_dt(value):
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise MemoryFlowError(f"invalid timestamp: {value!r}") from exc
    else:
        raise MemoryFlowError(f"invalid timestamp: {value!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _unlinked(path):
    """拒绝路径自身或任意父级上的 symlink / junction。"""
    try:
        path = normalize_system_prefix(path)
        parts = (path, *path.parents)
    except (OSError, RuntimeError) as exc:
        raise MemoryFlowError(f"cannot inspect path: {path}") from exc
    for part in parts:
        try:
            if part.is_symlink() or part.is_junction():
                raise MemoryFlowError(f"symlinks/junctions are not allowed: {part}")
        except OSError as exc:
            raise MemoryFlowError(f"cannot inspect path: {part}") from exc


def _safe_actor(actor):
    text = str(actor).strip()
    if not text:
        raise MemoryFlowError("actor must not be empty")
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", text)
    if safe in ("", ".", ".."):
        safe = "unknown"
    if safe != text:
        # 中文/空格等 actor 经过替换后可能碰撞，用短哈希保持文件名唯一。
        safe = f"{safe[:60]}-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}"
    return safe[:80]


def _sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        buffer = memoryview(bytearray(64 * 1024))
        while size := handle.readinto(buffer):
            digest.update(buffer[:size])
    return digest.hexdigest()


def _validated_project(project):
    try:
        path = Path(project)
    except TypeError as exc:
        raise MemoryFlowError("invalid project path") from exc
    if not path.is_absolute():
        path = path.absolute()
    _unlinked(path)
    try:
        path = path.resolve(strict=True)
    except OSError as exc:
        raise MemoryFlowError("project directory does not exist") from exc
    if not path.is_dir():
        raise MemoryFlowError("project must be a real directory")
    _unlinked(path)
    return path


def _project_relative_path(project, rel):
    text = str(rel).strip()
    if not text:
        raise MemoryFlowError("evidence path must not be empty")
    path = Path(text)
    windows = PureWindowsPath(text)
    if (path.is_absolute() or windows.is_absolute() or windows.drive
            or windows.root or ".." in path.parts or ".." in windows.parts):
        raise MemoryFlowError("evidence path must stay within the project")
    candidate = project / path
    _unlinked(candidate)
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise MemoryFlowError("cannot resolve evidence path") from exc
    if not resolved.is_relative_to(project):
        raise MemoryFlowError("evidence path escapes the project")
    return candidate


def _evidence_files(evidence):
    if isinstance(evidence, dict):
        files = evidence.get("files")
        if isinstance(files, list):
            return [item for item in files if isinstance(item, dict)]
        return []
    if isinstance(evidence, list):
        found = []
        for item in evidence:
            found.extend(_evidence_files(item))
        return found
    return []


def _content_from_payload(payload):
    title = payload.get("title")
    title = title.strip() if isinstance(title, str) else ""
    body = None
    for key in ("body", "content", "text"):
        if key in payload and payload[key] is not None:
            body = payload[key]
            break
    if body is None:
        body = ""
    if not isinstance(body, str):
        body = json.dumps(body, ensure_ascii=False)
    text = payload.get("text")
    if not isinstance(text, str):
        text = body
    text = text.strip()
    if not title:
        source = body.strip() or text
        if source:
            title = source.splitlines()[0][:80]
    if title and title not in text:
        # 让前端搜索/展示同时覆盖标题与正文。
        text = f"{title}\n{text}".strip()
    return title, body.strip(), text


def _counts(entries):
    counts = {stage: 0 for stage in _STAGES}
    for entry in entries.values():
        counts[entry["stage"]] = counts.get(entry["stage"], 0) + 1
    counts["total"] = len(entries)
    return counts


def _like_pattern(value):
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _fts_query(value):
    tokens = re.findall(r"[A-Za-z0-9_]+", value)
    if not tokens:
        return None
    return " AND ".join(f'"{token}"' for token in tokens)


def _is_ascii(value):
    return all(ord(char) < 128 for char in value)


def _proc_error(proc):
    text = (proc.stderr or proc.stdout or "").strip()
    return text[-500:] if text else f"git exited with {proc.returncode}"


# ---------------------------------------------------------------------------
# 主类
# ---------------------------------------------------------------------------

def _serialized(operation=None, *, with_db=False):
    """Give each project one cross-process writer for its event stream and cursors."""
    if operation is None:
        return lambda op: _serialized(op, with_db=with_db)
    @wraps(operation)
    def run(store, *args, **kwargs):
        lock = store.root / "writer.sqlite3"
        for suffix in ("", "-journal", "-wal", "-shm"):
            path = Path(str(lock) + suffix)
            _unlinked(path)
            if path.exists() and path.stat().st_nlink > 1:
                raise MemoryFlowError("linked memory lock")
        with closing(sqlite3.connect(lock, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if with_db:
                return operation(store, db, *args, **kwargs)
            return operation(store, *args, **kwargs)
    return run


class MemoryFlow:
    def __init__(self, project, *, clock=None, resume=False):
        self.project = _validated_project(project)
        self.root = self.project / MEMORY_DIR_NAME
        self.events_dir = self.root / "events"
        self.settings_path = self.root / "settings.json"
        self.grants_path = self.root / "grants.json"
        self.cursors_path = self.root / "cursors.json"
        self.index_path = self.root / "index.sqlite3"
        self.snapshots_dir = self.root / "snapshots"
        self._clock = clock
        self._vc_error = None
        self._fts5_available = False
        self._grants_wrapped = False
        self._cursors_wrapped = False
        _unlinked(self.root)
        self.root.mkdir(exist_ok=True)
        self._initialize(resume=resume)

    @_serialized
    def _initialize(self, *, resume=False):
        self._ensure_storage()
        self.settings = self._load_settings()
        self._init_version_control(resume=resume)

    # -- 存储与设置 --------------------------------------------------------

    def _now(self):
        return _parse_dt(self._clock() if self._clock else _utcnow())

    def _ensure_storage(self):
        for path in (self.root, self.events_dir):
            _unlinked(path)
            if path.exists() and not path.is_dir():
                raise MemoryFlowError(f"memory storage path is not a directory: {path}")
            path.mkdir(parents=True, exist_ok=True)
            _unlinked(path)
        for path in (self.settings_path, self.grants_path, self.cursors_path):
            _unlinked(path)
            if path.exists() and not path.is_file():
                raise MemoryFlowError(f"memory storage file is invalid: {path}")
        if not self.grants_path.exists():
            self._write_json(self.grants_path, {})
        if not self.cursors_path.exists():
            self._write_json(self.cursors_path, {})

    def _write_json(self, path, data):
        _unlinked(path)
        if path.exists() and path.is_symlink():
            raise MemoryFlowError(f"refusing to write through symlink: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def _validate_settings(self, data):
        if not isinstance(data, dict):
            raise MemoryFlowError("settings must be a JSON object")
        unknown = set(data) - set(DEFAULT_SETTINGS)
        if unknown:
            raise MemoryFlowError(f"unknown settings keys: {', '.join(sorted(unknown))}")
        if "retention_days" in data:
            value = data["retention_days"]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise MemoryFlowError("retention_days must be a non-negative integer")
        if "version_control" in data:
            if data["version_control"] not in ("git", "snapshot", "none"):
                raise MemoryFlowError("version_control must be git, snapshot or none")
        if "pool_isolation" in data:
            if not isinstance(data["pool_isolation"], bool):
                raise MemoryFlowError("pool_isolation must be a boolean")

    def _load_settings(self):
        if not self.settings_path.exists():
            self._write_json(self.settings_path, dict(DEFAULT_SETTINGS))
            return dict(DEFAULT_SETTINGS)
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MemoryFlowError("settings.json is not valid JSON") from exc
        if not isinstance(raw, dict):
            raise MemoryFlowError("settings.json must contain a JSON object")
        merged = dict(DEFAULT_SETTINGS)
        merged.update(raw)
        self._validate_settings(merged)
        if merged != raw:
            self._write_json(self.settings_path, merged)
        return merged

    def get_settings(self):
        return dict(self.settings)

    def update_settings(self, new_settings, grant_token=None, *, actor="user"):
        if not isinstance(new_settings, dict):
            raise MemoryFlowError("new_settings must be a JSON object")
        self._validate_settings(new_settings)
        grant = self._consume_grant(
            grant_token,
            {"settings", "update_settings"},
            purpose="update_settings",
        )
        previous = dict(self.settings)
        merged = dict(previous)
        merged.update(new_settings)
        self._validate_settings(merged)
        self._write_json(self.settings_path, merged)
        self.settings = merged
        if merged["version_control"] == "git":
            try:
                self._ensure_git_repo()
            except Exception as exc:  # 版本控制失败降级，不影响设置生效
                self._vc_error = str(exc)
        self._append_raw(
            actor=actor,
            event_type="settings",
            kind="preference",
            payload={"settings": merged, "previous": previous},
            entry_id=None,
            evidence=None,
            fact_time="unknown",
            scope="project",
            grant=grant,
            commit=True,
        )
        return dict(merged)

    # -- 授权 --------------------------------------------------------------

    def _load_grants(self):
        if not self.grants_path.exists():
            self._grants_wrapped = False
            return {}
        try:
            data = json.loads(self.grants_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MemoryFlowError("grants.json is not valid JSON") from exc
        if not isinstance(data, dict):
            raise MemoryFlowError("grants.json must contain a JSON object")
        # 兼容早期迁移脚本的 {"grants": {...}} 包装格式。
        if set(data) == {"grants"} and isinstance(data["grants"], dict):
            self._grants_wrapped = True
            return dict(data["grants"])
        self._grants_wrapped = False
        return data

    def _write_grants(self, grants):
        payload = {"grants": grants} if self._grants_wrapped else grants
        self._write_json(self.grants_path, payload)

    def issue_grant(self, target, ttl_seconds=600):
        if not isinstance(target, str) or not target.strip():
            raise MemoryFlowError("grant target must not be empty")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 0:
            raise MemoryFlowError("ttl_seconds must be a non-negative integer")
        now = self._now()
        grants = self._load_grants()
        token = secrets.token_urlsafe(32)
        while token in grants:
            token = secrets.token_urlsafe(32)
        record = {
            "token": token,
            "target": target.strip(),
            "issued_at": _iso(now),
            "expires_at": _iso(now + timedelta(seconds=ttl_seconds)),
            "ttl_seconds": ttl_seconds,
            "used": False,
            "used_at": None,
        }
        grants[token] = record
        self._write_grants(grants)
        return dict(record)

    def _consume_grant(self, token, allowed_targets, *, purpose):
        if not isinstance(token, str) or not token.strip():
            raise MemoryFlowError("grant_token is required for this operation")
        token = token.strip()
        grants = self._load_grants()
        record = grants.get(token)
        if not isinstance(record, dict):
            raise MemoryFlowError("unknown grant token")
        if record.get("used"):
            raise MemoryFlowError("grant token has already been used")
        now = self._now()
        try:
            expires = _parse_dt(record.get("expires_at"))
        except MemoryFlowError as exc:
            raise MemoryFlowError("grant token has an invalid expiry") from exc
        if now >= expires:
            raise MemoryFlowError("grant token has expired")
        if record.get("target") not in allowed_targets:
            raise MemoryFlowError("grant token target mismatch")
        record["used"] = True
        record["used_at"] = _iso(now)
        record["purpose"] = purpose
        grants[token] = record
        self._write_grants(grants)
        return {
            "target": record.get("target"),
            "token_sha256": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "used_at": record["used_at"],
            "expires_at": record.get("expires_at"),
        }

    def consume_grant(self, token, target):
        return self._consume_grant(token, {str(target)}, purpose="consume")

    def consume(self, token, target):
        return self.consume_grant(token, target)

    def _consume_grant_for_entry(self, entry_id, token, kind, event_type):
        targets = {
            entry_id,
            f"entry:{entry_id}",
            kind,
            event_type,
            f"{kind}:{entry_id}",
            f"{event_type}:{entry_id}",
        }
        return self._consume_grant(token, targets, purpose=event_type)

    # -- 事件读写 ----------------------------------------------------------

    def _load_events(self):
        events = []
        if not self.events_dir.exists():
            return events
        _unlinked(self.events_dir)
        for path in sorted(self.events_dir.glob("*.jsonl")):
            _unlinked(path)
            if not path.is_file():
                continue
            try:
                with path.open(encoding="utf-8") as stream:
                    for line_number, line in enumerate(stream, 1):
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise MemoryFlowError(
                                f"invalid JSON event at {path.name}:{line_number}"
                            ) from exc
                        if not isinstance(event, dict):
                            raise MemoryFlowError(f"event must be an object at {path.name}:{line_number}")
                        seq = event.get("seq")
                        if isinstance(seq, bool) or not isinstance(seq, int):
                            raise MemoryFlowError(f"event seq missing at {path.name}:{line_number}")
                        events.append(event)
            except (OSError, UnicodeDecodeError) as exc:
                raise MemoryFlowError(f"cannot read event log: {path.name}") from exc
        events.sort(key=lambda item: (item["seq"], item.get("ts", ""), item.get("event_id", "")))
        return events

    @staticmethod
    def _log_stamp(path):
        stat = path.stat()
        return f"key1:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"

    def _event_offsets(self, db):
        """Disposable byte offsets under the existing writer lock. Never copy payloads."""
        db.execute("CREATE TABLE IF NOT EXISTS feed_logs(name TEXT PRIMARY KEY, stamp TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS feed_positions(seq INTEGER, name TEXT, pos INTEGER, "
                   "PRIMARY KEY(seq,name,pos)) WITHOUT ROWID")
        # A short lookup key only selects candidate offsets. Verify the full ID from the log.
        db.execute("CREATE TABLE IF NOT EXISTS feed_keys(k BLOB,seq INTEGER,name TEXT,"
                   "PRIMARY KEY(k,seq,name)) WITHOUT ROWID")
        db.execute("CREATE TABLE IF NOT EXISTS feed_epoch(id TEXT)")
        known = dict(db.execute("SELECT name,stamp FROM feed_logs"))
        reset = not db.execute("SELECT 1 FROM feed_epoch").fetchone()
        _unlinked(self.events_dir)
        logs = {}
        for path in self.events_dir.glob("*.jsonl"):
            _unlinked(path)
            if not path.is_file():
                continue
            logs[path.name] = path
            stamp = self._log_stamp(path)
            old = known.pop(path.name, None)
            if old == stamp:
                continue
            reset = True
            if old is not None:
                db.execute("DELETE FROM feed_keys WHERE name=?", (path.name,))
                db.execute("DELETE FROM feed_positions WHERE name=?", (path.name,))
            # Cold start, restoration or external change: rebuild only this log.
            with path.open("rb") as f:
                pos = 0
                for number, line in enumerate(f, 1):
                    if line.strip():
                        try:
                            value = json.loads(line.decode("utf8"))
                        except (ValueError, UnicodeError) as exc:
                            raise MemoryFlowError(f"invalid JSON event at {path.name}:{number}") from exc
                        if not isinstance(value, dict) or type(value.get("seq")) is not int:
                            raise MemoryFlowError(f"event seq missing at {path.name}:{number}")
                        self._remember_offset(db, value, path.name, pos)
                    pos += len(line)
            if stamp != self._log_stamp(path):
                raise MemoryFlowError("event log changed during indexing")
            db.execute("INSERT OR REPLACE INTO feed_logs VALUES(?,?)", (path.name,stamp))
        if reset or known:
            db.execute("DELETE FROM feed_epoch")
            db.execute("INSERT INTO feed_epoch VALUES(?)", (uuid.uuid4().hex,))
        for name in known:
            db.execute("DELETE FROM feed_keys WHERE name=?", (name,))
            db.execute("DELETE FROM feed_positions WHERE name=?", (name,))
            db.execute("DELETE FROM feed_logs WHERE name=?", (name,))
        latest = db.execute("SELECT coalesce(max(seq),0) FROM feed_positions").fetchone()[0]
        return logs, latest

    @staticmethod
    def _remember_offset(db, event, name, pos):
        db.execute("INSERT INTO feed_positions VALUES(?,?,?)", (event["seq"],name,pos))
        ident = event.get("entry_id")
        if isinstance(ident, str) and ident:
            key = hashlib.sha256(ident.encode()).digest()[:12]
            db.execute("INSERT OR IGNORE INTO feed_keys VALUES(?,?,?)", (key,event["seq"],name))

    @staticmethod
    def _events_at(logs, rows):
        with ExitStack() as stack:
            opened = {}
            for seq, name, pos in rows:
                if name not in logs:
                    raise MemoryFlowError("unknown event log")
                if name not in opened:
                    if len(opened) == 16:
                        opened.pop(next(iter(opened))).close()
                    opened[name] = stack.enter_context(logs[name].open("rb"))
                stream = opened[name]
                stream.seek(pos)
                event = json.loads(stream.readline())
                if event.get("seq") != seq:
                    raise MemoryFlowError("event index out of sync")
                yield event

    def _entry_history(self, db, logs, ident):
        key = hashlib.sha256(ident.encode()).digest()[:12]
        rows = db.execute("SELECT p.seq,p.name,p.pos FROM feed_keys k JOIN feed_positions p "
                          "ON p.seq=k.seq AND p.name=k.name WHERE k.k=? ORDER BY k.seq,p.name,p.pos", (key,))
        events = [e for e in self._events_at(logs,rows) if e.get("entry_id") == ident]
        events.sort(key=lambda e: (e["seq"],e.get("ts",""),e.get("event_id","")))
        return self._project_events(events).get(ident)

    def _append_event_line(self, event):
        path = self.events_dir / f"{_safe_actor(event['actor'])}.jsonl"
        _unlinked(path)
        if path.exists() and not path.is_file():
            raise MemoryFlowError(f"event log path is invalid: {path}")
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with path.open("ab+") as handle:
            if handle.tell():
                handle.seek(-1, 2)
                if handle.read(1) != b"\n":
                    handle.write(b"\n")
            pos = handle.tell()
            handle.write((line + "\n").encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())

        return path, pos

    def _check_replacement(self, writer, old_id, new_id, versions):
        # The caller already owns the event writer lock. Recheck the live projection,
        # including evidence and retention, before appending a single supersede event.
        if not new_id or old_id == new_id or any(type(v) is not int for v in versions):
            raise MemoryFlowError("请选择两个不同的有效版本")
        self._index(writer)
        with closing(sqlite3.connect(self.index_path)) as read:
            entries = [read.execute("SELECT seq, title, kind, body FROM entries "
                                    "WHERE entry_id=? AND stage='active' AND scope='project'",
                                    (eid,)).fetchone() for eid in (old_id, new_id)]
        old, new = entries
        if not old or not new or (old[0],new[0]) != versions:
            raise MemoryFlowError("记忆版本已变化，请刷新详情后再核对")
        if not old[1].strip() or old[1:3] != new[1:3] or old[3] == new[3]:
            raise MemoryFlowError("仅可替代同标题、同类型且内容不同的有效记忆")

    @_serialized(with_db=True)
    def _append_raw(self, db, *, actor, event_type, kind, payload, entry_id=None,
                    evidence=None, fact_time="unknown", scope="project",
                    grant=None, commit=True, replacement_versions=None):
        if replacement_versions is not None:
            if event_type != "supersede":
                raise MemoryFlowError("invalid replacement action")
            self._check_replacement(db, entry_id, payload.get("superseded_by"), replacement_versions)
        actor_text = str(actor).strip()
        if not actor_text:
            raise MemoryFlowError("actor must not be empty")
        if not isinstance(payload, dict):
            raise MemoryFlowError("payload must be a JSON object")
        if kind not in KINDS:
            raise MemoryFlowError(f"unsupported memory kind: {kind!r}")
        payload = dict(payload)
        if grant is not None:
            payload["_grant"] = grant
        if isinstance(fact_time, datetime):
            fact_time = _iso(fact_time)
        elif fact_time not in (None, ""):
            fact_time = str(fact_time)
        else:
            fact_time = "unknown"
        try:
            json.dumps(payload, ensure_ascii=False)
            json.dumps(evidence, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise MemoryFlowError("payload and evidence must be JSON serializable") from exc
        event = {
            "event_id": uuid.uuid4().hex,
            "seq": self._event_offsets(db)[1] + 1,
            "ts": _iso(self._now()),
            "scope": scope or "project",
            "entry_id": entry_id,
            "type": event_type,
            "kind": kind,
            "actor": actor_text,
            "evidence": evidence,
            "fact_time": fact_time if fact_time not in (None, "") else "unknown",
            "payload": payload,
        }
        path, pos = self._append_event_line(event)
        self._remember_offset(db,event,path.name,pos)
        db.execute("INSERT OR REPLACE INTO feed_logs VALUES(?,?)", (path.name,self._log_stamp(path)))
        if commit:
            self._version_control_commit(f"event {event_type} {entry_id or ''}".strip())
        return event

    def append_event(self, actor, event_type, kind, payload, *, entry_id=None,
                     evidence=None, fact_time="unknown", grant_token=None, replacement_versions=None):
        if not isinstance(event_type, str) or event_type not in EVENT_TYPES:
            raise MemoryFlowError(f"unsupported event type: {event_type!r}")
        if not isinstance(kind, str) or kind not in KINDS:
            raise MemoryFlowError(f"unsupported memory kind: {kind!r}")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise MemoryFlowError("payload must be a JSON object")

        # New UUIDs have no previous stage to validate. Explicit IDs still require the projection.
        entries = {}
        if entry_id is not None:
            ident = str(entry_id).strip()
            current = self.get_entry(ident)
            if current is not None:
                entries[ident] = current

        if event_type in ("capture", "import"):
            if entry_id is None:
                entry_id = uuid.uuid4().hex
            else:
                entry_id = str(entry_id).strip()
                if not entry_id:
                    raise MemoryFlowError("entry_id must not be empty")
                if entry_id in entries:
                    raise MemoryFlowError(f"entry already exists: {entry_id}")
        elif event_type == "propose":
            if entry_id is None:
                entry_id = uuid.uuid4().hex
            else:
                entry_id = str(entry_id).strip()
                if not entry_id:
                    raise MemoryFlowError("entry_id must not be empty")
                existing = entries.get(entry_id)
                if existing is not None:
                    # capture -> propose 是同一 ID 上的阶段推进，不允许改 kind。
                    kind = existing["kind"]
        else:
            if entry_id is None:
                raise MemoryFlowError(f"{event_type} requires entry_id")
            entry_id = str(entry_id).strip()
            existing = entries.get(entry_id)
            if existing is None:
                raise MemoryFlowError(f"unknown entry_id: {entry_id}")
            # 授权与事件记录一律使用条目真实 kind，防止调用方伪造成 fact 绕过。
            kind = existing["kind"]

        if entry_id in entries and entries[entry_id]["stage"] == "superseded" and event_type != "source":
            raise MemoryFlowError("该版本已被替代，请查看当前有效记忆")
        grant = None
        if event_type == "confirm" and kind in ("decision", "agreement"):
            grant = self._consume_grant_for_entry(entry_id, grant_token, kind, event_type)
        elif event_type in ("supersede", "discard") and kind in ("decision", "agreement"):
            grant = self._consume_grant_for_entry(entry_id, grant_token, kind, event_type)

        scope = payload.get("scope")
        if not isinstance(scope, str) or not scope.strip():
            scope = "project"
        return self._append_raw(
            actor=actor,
            event_type=event_type,
            kind=kind,
            payload=payload,
            entry_id=entry_id,
            evidence=evidence,
            fact_time=fact_time,
            scope=scope.strip(),
            grant=grant,
            replacement_versions=replacement_versions,
            commit=True,
        )

    # -- 投影 --------------------------------------------------------------

    def _project_events(self, events):
        entries = {}
        before_discard = {}
        for event in events:
            event_type = event.get("type")
            if event_type in _INTERNAL_TYPES:
                continue
            if event_type not in EVENT_TYPES:
                continue
            entry_id = event.get("entry_id")
            if not isinstance(entry_id, str) or not entry_id:
                continue
            kind = event.get("kind") if event.get("kind") in KINDS else "fact"
            ts = _iso(event.get("ts"))
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            entry = entries.get(entry_id)
            if entry is None:
                entry = {
                    "entry_id": entry_id,
                    "kind": kind,
                    "scope": event.get("scope") or "project",
                    "stage": "captured",
                    "title": "",
                    "body": "",
                    "text": "",
                    "payload": {},
                    "evidence": None,
                    "fact_time": "unknown",
                    "actor": event.get("actor") or "",
                    "created_at": ts,
                    "updated_at": ts,
                    "last_active_at": ts,
                    "pinned": False,
                    "cite_count": 0,
                    "verify_count": 0,
                    "pool_source": None,
                    "needs_review_reason": None,
                    "superseded_by": None,
                    "discard_reason": None,
                    "seq": event["seq"],
                }
                entries[entry_id] = entry

            # Never revive a superseded decision through a late confirm, pin or restore.
            if entry["stage"] == "superseded" and event_type != "source":
                continue
            for key, value in payload.items():
                if isinstance(key, str) and key.startswith("_"):
                    continue
                entry["payload"][key] = value
            title, body, text = _content_from_payload(entry["payload"])
            entry["title"], entry["body"], entry["text"] = title, body, text
            if isinstance(payload.get("pool_source"), dict):
                entry["pool_source"] = payload["pool_source"]
            if event.get("evidence") is not None:
                entry["evidence"] = event["evidence"]
            fact_time = event.get("fact_time")
            if fact_time not in (None, "", "unknown"):
                entry["fact_time"] = str(fact_time)
            if event_type == "discard" and entry["stage"] != "discarded":
                before_discard[entry_id] = entry["stage"]
            if event_type == "restore" and entry["stage"] == "discarded":
                entry["stage"] = before_discard.pop(entry_id, "discarded")
            elif event_type in _STAGE_BY_TYPE:
                entry["stage"] = _STAGE_BY_TYPE[event_type]
            if event_type == "pin":
                entry["pinned"] = True
            elif event_type == "unpin":
                entry["pinned"] = False
            elif event_type == "cite":
                entry["cite_count"] += 1
            elif event_type == "verify":
                entry["verify_count"] += 1
            elif event_type == "supersede":
                entry["pinned"] = False
                replacement = (payload.get("superseded_by")
                               or payload.get("replacement_id")
                               or payload.get("new_entry_id"))
                if isinstance(replacement, str) and replacement.strip():
                    entry["superseded_by"] = replacement.strip()
            if event_type in _TOUCH_TYPES:
                entry["last_active_at"] = ts
            entry["updated_at"] = ts
            entry["seq"] = event["seq"]
        return entries

    def _evidence_review_reason(self, entry, checked=None):
        if entry["stage"] != "active":
            return None
        # Manual intake verifies an OR-set of explicitly selected sources at submission.
        # Never reopen those paths during ordinary queries (folder access may have ended).
        evidence = entry.get("evidence")
        if isinstance(evidence, dict) and evidence.get("intake_sources_v1") == 0:
            return "intake_sources_unavailable"
        for item in _evidence_files(evidence):
            rel = item.get("path")
            expected = item.get("sha256")
            if not isinstance(rel, str) or not rel.strip():
                return "invalid_evidence_path"
            if not isinstance(expected, str) or not expected.strip():
                return f"invalid_sha256:{rel}"
            try:
                path = _project_relative_path(self.project, rel)
            except MemoryFlowError:
                return f"invalid_path:{rel}"
            if path is None or not path.is_file():
                return f"missing:{rel}"
            try:
                if checked is not None and path in checked:
                    actual = checked[path]
                else:
                    actual = _sha256_file(path)
                    if checked is not None and len(checked) < 64:
                        checked[path] = actual
            except OSError:
                return f"unreadable:{rel}"
            if actual.lower() != expected.strip().lower():
                return f"sha256_changed:{rel}"
        return None

    def _should_retention_discard(self, entry, reference_now):
        # 只回收仍然“活着”的条目；rejected/superseded/discarded 是终态，
        # needs_review 需要人工核对，不能被静默回收。
        if entry["stage"] not in ("captured", "candidate", "active"):
            return False
        days = self.settings.get("retention_days", 30)
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            days = 30
        if entry["pinned"] or entry["cite_count"] or entry["verify_count"]:
            return False
        last_active = _parse_dt(entry["last_active_at"])
        return last_active < reference_now - timedelta(days=days)

    def _reset_index_file(self):
        _unlinked(self.index_path)
        if self.index_path.exists():
            if not self.index_path.is_file():
                raise MemoryFlowError("index.sqlite3 is not a regular file")
            try:
                self.index_path.unlink()
            except OSError as exc:
                raise MemoryFlowError("cannot replace memory index") from exc
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(self.index_path) + suffix)
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass

    @staticmethod
    def _insert_entry(connection, entry, fts5, previous=None):
        insert_sql = (
            "INSERT OR REPLACE INTO entries (rowid, entry_id, stage, kind, scope, actor, title, body, "
            "text, payload_json, evidence_json, fact_time, created_at, updated_at, "
            "last_active_at, pinned, cite_count, verify_count, pool_source_json, "
            "needs_review_reason, superseded_by, discard_reason, seq) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        )
        if (entry["pinned"] and entry["scope"] == "project"
                and entry["stage"] in ("active", "needs_review")):
            digest = hashlib.sha256(entry["title"].encode()).digest()
            digest = hashlib.sha256(digest + entry["body"].encode()).digest()
            connection.execute("INSERT INTO harness_pins VALUES(?,?,?)",
                               (entry["entry_id"], entry["seq"], digest))
        values = (
            previous[0] if previous else None, entry["entry_id"], entry["stage"], entry["kind"],
            entry["scope"], entry["actor"], entry["title"],
            entry["body"], entry["text"],
            json.dumps(entry["payload"], ensure_ascii=False, sort_keys=True),
            None if entry["evidence"] is None else json.dumps(
                entry["evidence"], ensure_ascii=False, sort_keys=True),
            entry["fact_time"], entry["created_at"],
            entry["updated_at"], entry["last_active_at"],
            1 if entry["pinned"] else 0,
            entry["cite_count"], entry["verify_count"],
            None if entry["pool_source"] is None else json.dumps(
                entry["pool_source"], ensure_ascii=False, sort_keys=True),
            entry["needs_review_reason"], entry["superseded_by"],
            entry["discard_reason"], entry["seq"],
        )
        rowid = connection.execute(insert_sql, values).lastrowid
        if previous is not None:
            # Keep the FTS row for metadata-only changes (pin, confirm, cite, ...).
            if not fts5 or previous[2]:
                return
            connection.execute("DELETE FROM entries_fts WHERE rowid=?", (rowid,))
        if fts5:
            connection.execute(
                "INSERT INTO entries_fts (rowid,entry_id,title,body,text) VALUES(?,?,?,?,?)",
                (rowid,entry["entry_id"], entry["title"], entry["body"], entry["text"]),
            )

    def _write_index(self, entries, reference_now, signature):
        self._reset_index_file()
        try:
            connection = sqlite3.connect(str(self.index_path))
        except sqlite3.Error as exc:
            raise MemoryFlowError("cannot open memory index") from exc
        fts5 = True
        try:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE entries (
                        entry_id TEXT PRIMARY KEY,
                        stage TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        scope TEXT,
                        actor TEXT,
                        title TEXT,
                        body TEXT,
                        text TEXT,
                        payload_json TEXT,
                        evidence_json TEXT,
                        fact_time TEXT,
                        created_at TEXT,
                        updated_at TEXT,
                        last_active_at TEXT,
                        pinned INTEGER NOT NULL DEFAULT 0,
                        cite_count INTEGER NOT NULL DEFAULT 0,
                        verify_count INTEGER NOT NULL DEFAULT 0,
                        pool_source_json TEXT,
                        needs_review_reason TEXT,
                        superseded_by TEXT,
                        discard_reason TEXT,
                        seq INTEGER NOT NULL
                    )
                    """
                )
                try:
                    connection.execute(
                        "CREATE VIRTUAL TABLE entries_fts USING fts5("
                        "entry_id UNINDEXED, title, body, text)"
                    )
                except sqlite3.OperationalError:
                    fts5 = False
                ordered = sorted(
                    entries.values(),
                    key=lambda item: (item["last_active_at"], item["seq"]),
                    reverse=True,
                )
                # Reuse the existing projection across processes. Keep only IDs, order and
                # full-content digests here. Evidence is always checked at delivery time.
                connection.execute("CREATE TABLE harness_version(signature TEXT)")
                connection.execute("INSERT INTO harness_version VALUES(?)", (signature,))
                connection.execute("CREATE TABLE harness_pins(id TEXT PRIMARY KEY, seq INTEGER, digest BLOB)")
                connection.execute("CREATE INDEX harness_recent ON harness_pins(seq DESC)")
                for entry in ordered:
                    self._insert_entry(connection, entry, fts5)
                connection.execute("CREATE INDEX entries_recent ON entries(last_active_at DESC, seq DESC)")
                connection.execute("CREATE INDEX entries_proof ON entries(entry_id) WHERE evidence_json IS NOT NULL")
        except sqlite3.Error as exc:
            raise MemoryFlowError("failed to rebuild memory index") from exc
        finally:
            connection.close()
        self._fts5_available = fts5
        return fts5

    @_serialized(with_db=True)
    def rebuild_index(self, writer, reference_now=None):
        return self._index(writer, reference_now, force=True)

    def _index_signature(self):
        _unlinked(self.events_dir)
        # Rebuild old projections once without changing the event stream.
        stamp = ["incremental-restore-stage-v5", self.settings["retention_days"]]
        for path in sorted(self.events_dir.glob("*.jsonl")):
            _unlinked(path)
            stat = path.stat()
            stamp.append([path.name, stat.st_size, stat.st_mtime_ns, stat.st_ino])
        return json.dumps(stamp)

    def _resolve_stage(self, entry, reference, checked):
        reason = self._evidence_review_reason(entry, checked)
        if reason and entry["stage"] == "active":
            entry.update(stage="needs_review", needs_review_reason=reason)
        if entry["stage"] == "active" and self._should_retention_discard(entry, reference):
            entry.update(stage="discarded", discard_reason="retention")
        if entry["stage"] == "active" and not (entry["pinned"] or entry["cite_count"] or entry["verify_count"]):
            return _parse_dt(entry["last_active_at"]) + timedelta(days=self.settings["retention_days"])

    def _refresh_index(self, writer, db, reference, signature):
        """Reuse an intact projection only across locally recorded appends."""
        cached = db.execute("SELECT signature,start,expiry,report,epoch,latest FROM shared_cache_v1").fetchone()
        if not cached:
            return None
        old, start, expiry, raw, epoch, head = cached
        expiry = _parse_dt(expiry) if expiry else None
        if (reference < _parse_dt(start) or (expiry and reference > expiry)
                or json.loads(old)[:2] != json.loads(signature)[:2]
                or db.execute("SELECT signature FROM harness_version").fetchone()[0] != old):
            return None
        report = dict(json.loads(raw), rebuilt_at=_iso(reference))
        checked, touched = {}, set()
        # Files can change without a log event. Check only evidence-bearing rows.
        for row in db.execute("SELECT entry_id,stage,evidence_json,needs_review_reason FROM entries "
                              "WHERE evidence_json IS NOT NULL AND stage IN ('active','needs_review')"):
            reason = self._evidence_review_reason({"stage":"active","evidence":json.loads(row[2])}, checked)
            if reason != row[3]:
                touched.add(row[0])
        if old == signature and not touched:
            return report
        logs, latest = self._event_offsets(writer)
        if (writer.execute("SELECT id FROM feed_epoch").fetchone()[0] != epoch
                or latest < head or latest-head > 128 or (old != signature and latest == head)):
            return None
        rows = writer.execute("SELECT seq,name,pos FROM feed_positions WHERE seq>? ORDER BY seq", (head,))
        for event in self._events_at(logs, rows):
            if event["seq"] != head+1:
                return None
            head += 1
            ident = event.get("entry_id")
            if isinstance(ident,str) and ident:
                touched.add(ident)
            report["events"] += 1
        if head != latest or len(touched)>128:
            return None
        # One SQLite transaction keeps text search, counts, and the pin set at the same version.
        counts = report["counts"]
        for ident in sorted(touched):
            entry = self._entry_history(writer, logs, ident)
            if not entry:
                continue
            due = self._resolve_stage(entry,reference,checked)
            if due and (not expiry or due < expiry):
                expiry = due
            prior = db.execute("SELECT rowid,stage,title=? AND body=? AND text=? FROM entries WHERE entry_id=?",
                               (entry["title"],entry["body"],entry["text"],ident)).fetchone()
            if prior:
                counts[prior[1]] -= 1
                db.execute("DELETE FROM harness_pins WHERE id=?", (ident,))
            else:
                report["entries"] += 1
                counts["total"] += 1
            self._insert_entry(db, entry, report["fts5"],prior)
            counts[entry["stage"]] += 1
        if signature != self._index_signature():
            raise MemoryFlowError("memory changed during incremental projection")
        db.execute("UPDATE harness_version SET signature=?", (signature,))
        db.execute("UPDATE shared_cache_v1 SET signature=?,start=?,expiry=?,report=?,latest=?",
                   (signature,_iso(reference),_iso(expiry) if expiry else None,json.dumps(report),latest))
        return report

    def _index(self, writer, reference_now=None, force=False):
        reference = self._now() if reference_now is None else _parse_dt(reference_now)
        self.settings = self._load_settings()
        signature = self._index_signature()
        _unlinked(self.index_path)
        if self.index_path.is_file() and not force:
            try:
                with closing(sqlite3.connect(self.index_path.as_uri()+"?mode=rw", uri=True)) as db, db:
                    result = self._refresh_index(writer,db,reference,signature)
                    if result is not None:
                        return result
            except (sqlite3.Error, ValueError):
                pass
        _, latest = self._event_offsets(writer)
        epoch = writer.execute("SELECT id FROM feed_epoch").fetchone()[0]
        events = self._load_events()
        entries = self._project_events(events)
        event_count = len(events)
        del events
        checked, expiry = {}, None
        for entry in entries.values():
            due = self._resolve_stage(entry, reference, checked)
            if due and (not expiry or due < expiry):
                expiry = due
        if signature != self._index_signature():
            raise MemoryFlowError("memory changed during projection")
        fts5 = self._write_index(entries, reference, signature)
        report = dict(events=event_count, entries=len(entries), counts=_counts(entries),
                      fts5=fts5, rebuilt_at=_iso(reference))
        with closing(sqlite3.connect(self.index_path)) as db, db:
            db.execute("CREATE TABLE shared_cache_v1(signature,start,expiry,report,epoch,latest)")
            db.execute("INSERT INTO shared_cache_v1 VALUES(?,?,?,?,?,?)",
                       (signature,_iso(reference),_iso(expiry) if expiry else None,json.dumps(report),epoch,latest))
        return report

    @_serialized(with_db=True)
    def indexed_counts(self, writer):
        return self._index(writer)["counts"]

    def _pin_previews(self, writer):
        """Called under the project writer lock. Pins are exempt from age eviction."""
        self.settings = self._load_settings()
        signature = self._index_signature()
        _unlinked(self.index_path)

        def snapshot():
            with closing(sqlite3.connect(self.index_path.as_uri()+"?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                version = db.execute("SELECT signature FROM harness_version").fetchone()
                if not version or version[0] != signature:
                    return None
                rows = db.execute("""SELECT p.id, p.digest, substr(e.title,1,101),
                    substr(e.body,1,401), e.evidence_json, e.stage, e.needs_review_reason
                    FROM harness_pins p JOIN entries e ON e.entry_id=p.id
                    WHERE e.pinned=1 AND e.scope='project' AND e.stage IN ('active','needs_review')
                    ORDER BY p.seq DESC""")
                result = []
                checked = {}  # Only this read. Never reuse file hashes across turns.
                for ident, digest, title, body, raw, stage, reason in rows:
                    # A changed evidence file can invalidate or restore a pin without a log event.
                    if stage == "needs_review" and not (reason and raw):
                        continue
                    if raw and self._evidence_review_reason({"stage":"active", "evidence":json.loads(raw)}, checked):
                        continue
                    result.append(dict(id=ident, title=title, body=body, digest=digest))
                    if len(result) == 5:
                        break
                return result

        repair = False
        if self.index_path.is_file():
            try:
                result = snapshot()
                if result is not None:
                    return result
            except (sqlite3.Error, ValueError):
                repair = True
        self._index(writer, force=repair)
        result = snapshot()
        if result is None:
            raise MemoryFlowError("memory changed during pin projection")
        return result

    @_serialized(with_db=True)
    def indexed_entries(self, writer, pinned=False, *, stage=None, match=None, preview=False):
        if preview and pinned:
            return None, self._pin_previews(writer)
        report = self._index(writer)
        with closing(sqlite3.connect(self.index_path)) as db:
            db.row_factory = sqlite3.Row
            if pinned:
                sql = "SELECT * FROM entries WHERE pinned=1 AND stage='active' AND scope='project' ORDER BY seq DESC LIMIT 5"
                return report, [self._row_to_entry(row) for row in db.execute(sql)]
            # Keep desktop Unicode matching distinct from the MCP full-text search.
            sql = "SELECT * FROM entries WHERE 1"
            params = []
            if stage not in (None, "", "all"):
                sql += " AND stage=?"
                params.append(stage)
            if match is not None:
                db.create_function("desktop_match", 2, match)
                sql += " AND desktop_match(title,text)"
            sql += " ORDER BY last_active_at DESC,seq DESC"
            return report, [self._row_to_entry(row) for row in db.execute(sql, params)]

    @_serialized(with_db=True)
    def desktop_view(self, writer, view, *, stage="active", q="", offset=0, entry_id=""):
        """Read a bounded list or a complete graph of previews in one index snapshot."""
        if view not in ("auto", "list", "canvas", "matches", "detail"):
            raise ValueError("未知的记忆视图")
        report = self._index(writer)
        page_size = 50
        with closing(sqlite3.connect(self.index_path.as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if view == "detail":
                row = db.execute("SELECT * FROM entries WHERE entry_id=?", (entry_id,)).fetchone()
                if row is None:
                    raise ValueError("记忆条目不存在")
                entry = self._row_to_entry(row)
                payload = entry.get("payload") or {}
                related = []
                if payload.get("agent_sources"):
                    ids = {i for i in [payload.get("previous_import"), *(payload.get("related_imports") or [])]
                           if isinstance(i, str) and i}
                    for key in ids:
                        item = db.execute("SELECT entry_id AS id,title,text,updated_at,seq,last_active_at "
                                          "FROM entries WHERE entry_id=?", (key,)).fetchone()
                        if item:
                            related.append(dict(item))
                    related.sort(key=lambda r: (r["last_active_at"] or "", r["seq"]), reverse=True)
                versions = []
                if entry["stage"] == "active" and entry["scope"] == "project" and entry["title"].strip():
                    versions = [dict(r) for r in db.execute(
                        "SELECT entry_id AS id,seq,substr(body,1,400) AS preview,updated_at,pinned "
                        "FROM entries WHERE entry_id!=? AND title=? AND kind=? AND body!=? "
                        "AND scope='project' AND stage='active' ORDER BY seq DESC LIMIT 5",
                        (entry_id, entry["title"], entry["kind"], entry["body"]))]
                return dict(entry=entry, related=related, versions=versions)
            count = db.execute("SELECT count(*) FROM entries").fetchone()[0]
            if view == "auto":
                view = "list" if count > 100 else "canvas"
            where, args = [], []
            if view == "list" and stage not in ("all", "", None):
                if stage == "candidate":
                    where.append("stage IN ('candidate','needs_review')")
                else:
                    where.append("stage=?")
                    args.append(stage)
            term = q.strip().lower()
            if term and view in ("matches", "list"):
                db.create_function("has_phrase", 2, lambda title, text:
                                   term in ((title or "") + " " + (text or "")).lower())
                where.append("has_phrase(title,text)")
            source = " FROM entries" + (" WHERE " + " AND ".join(where) if where else "")
            if view == "matches":
                return dict(ids=[r[0] for r in db.execute("SELECT entry_id" + source, args)])
            fields = "entry_id AS id,title,stage,kind,updated_at,pinned,actor"
            order = " ORDER BY last_active_at DESC,seq DESC"
            if view == "list":
                total = db.execute("SELECT count(*)" + source, args).fetchone()[0] if where else count
                offset = min(max(0, offset), max(0, (total - 1) // page_size * page_size))
                order += " LIMIT ? OFFSET ?"
                args.extend((page_size, offset))
            else:
                total, offset = count, 0
                fields += ",substr(text,1,240) AS text,pool_source_json"
            entries = []
            for r in db.execute("SELECT " + fields + source + order, args):
                item = dict(r)
                item["pinned"] = bool(item["pinned"])
                if view == "canvas":
                    raw = item.pop("pool_source_json")
                    try:
                        item["pool_source"] = json.loads(raw) if raw else None
                    except ValueError:
                        item["pool_source"] = None
                entries.append(item)
            return dict(view=view, entries=entries, total=total, count=count, offset=offset,
                        limit=page_size, counts=report["counts"])

    @_serialized(with_db=True)
    def lesson_previews(self, writer, words):
        """Reuse the live projection and bound text read into Python. Never include private scopes."""
        if not words:
            return []
        self._index(writer)
        with closing(sqlite3.connect(self.index_path.as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            match = " OR ".join("instr(lower(title),?) OR instr(lower(substr(body,1,480)),?)" for _ in words)
            params = [word for word in words for _ in range(2)]
            return [dict(row) for row in db.execute(
                "SELECT entry_id,seq,substr(title,1,100) AS title,substr(body,1,480) AS body,"
                "length(body)>480 AS truncated FROM entries WHERE kind='lesson' "
                "AND stage='active' AND scope='project' AND (" + match + ") ORDER BY seq DESC LIMIT 64",
                params)]

    @_serialized(with_db=True)
    def indexed_kind(self, writer, entry_id):
        self._index(writer)
        with closing(sqlite3.connect(self.index_path)) as db:
            row = db.execute("SELECT kind FROM entries WHERE entry_id=?", (entry_id,)).fetchone()
            return row[0] if row else None

    @_serialized(with_db=True)
    def get_entry(self, writer, entry_id):
        if not isinstance(entry_id,str) or not entry_id:
            return None
        logs, _ = self._event_offsets(writer)
        return self._entry_history(writer, logs, entry_id)

    def _row_to_entry(self, row):
        def decode(value, fallback):
            if value is None:
                return fallback
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return fallback

        return {
            "id": row["entry_id"],
            "entry_id": row["entry_id"],
            "stage": row["stage"],
            "kind": row["kind"],
            "scope": row["scope"],
            "actor": row["actor"],
            "title": row["title"],
            "body": row["body"],
            "text": row["text"],
            "payload": decode(row["payload_json"], {}),
            "evidence": decode(row["evidence_json"], None),
            "fact_time": row["fact_time"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_active_at": row["last_active_at"],
            "pinned": bool(row["pinned"]),
            "cite_count": row["cite_count"],
            "verify_count": row["verify_count"],
            "pool_source": decode(row["pool_source_json"], None),
            "needs_review_reason": row["needs_review_reason"],
            "superseded_by": row["superseded_by"],
            "discard_reason": row["discard_reason"],
            "seq": row["seq"],
        }

    @_serialized(with_db=True)
    def query(self, writer, stage=None, q="", limit=50, reference_now=None):
        rebuilt = self._index(writer, reference_now)
        stage_value = str(stage).strip() if stage else None
        search = str(q).strip() if q is not None else ""
        try:
            limit_value = int(limit)
        except (TypeError, ValueError) as exc:
            raise MemoryFlowError("limit must be an integer") from exc
        limit_value = max(1, min(limit_value, 1000))
        try:
            connection = sqlite3.connect(str(self.index_path))
            connection.row_factory = sqlite3.Row
        except sqlite3.Error as exc:
            raise MemoryFlowError("cannot open memory index") from exc
        def page(condition="", params=()):
            where = []
            if condition:
                where.append(condition)
            if stage_value:
                where.append("stage = ?")
                params = (*params, stage_value)
            source = " FROM entries" + (" WHERE " + " AND ".join(where) if where else "")
            # Only materialize the requested page. The count never sorts or decodes bodies.
            total = connection.execute("SELECT count(*)" + source, params).fetchone()[0]
            if not total:
                return [], 0
            sql = "SELECT *" + source + " ORDER BY last_active_at DESC, seq DESC LIMIT ?"
            return [self._row_to_entry(row) for row in connection.execute(sql, (*params, limit_value))], total

        try:
            connection.execute("BEGIN")
            if not search:
                entries, total = page()
            else:
                match = _fts_query(search) if rebuilt["fts5"] and _is_ascii(search) else None
                total = 0
                if match:
                    try:
                        entries, total = page(
                            "entry_id IN (SELECT entry_id FROM entries_fts WHERE entries_fts MATCH ?)", (match,))
                    except sqlite3.Error:
                        total = 0
                if not total:
                    columns = ("title", "body", "text", "payload_json", "kind", "actor")
                    clause = " OR ".join(f"{name} LIKE ? ESCAPE '\\'" for name in columns)
                    entries, total = page("(" + clause + ")", (_like_pattern(search),) * len(columns))
        except sqlite3.Error as exc:
            raise MemoryFlowError("memory query failed") from exc
        finally:
            connection.close()
        return {
            "entries": entries,
            "items": entries,
            "total": total,
            "counts": rebuilt["counts"],
            "stage": stage_value,
            "q": search,
            "limit": limit_value,
            "fts5": rebuilt["fts5"],
            "reference_now": rebuilt["rebuilt_at"],
        }

    # -- 增量游标 ----------------------------------------------------------

    def _load_cursors(self):
        if not self.cursors_path.exists():
            self._cursors_wrapped = False
            return {}
        try:
            data = json.loads(self.cursors_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MemoryFlowError("cursors.json is not valid JSON") from exc
        if not isinstance(data, dict):
            raise MemoryFlowError("cursors.json must contain a JSON object")
        # 兼容早期迁移脚本的 {"readers": {...}} 包装格式。
        if set(data) == {"readers"} and isinstance(data["readers"], dict):
            self._cursors_wrapped = True
            return dict(data["readers"])
        self._cursors_wrapped = False
        return data

    def _write_cursors(self, cursors):
        payload = {"readers": cursors} if self._cursors_wrapped else cursors
        self._write_json(self.cursors_path, payload)

    @_serialized(with_db=True)
    def feed(self, db, reader_id, advance=True, *, limit=None, through_seq=None):
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
            raise MemoryFlowError("limit must be between 1 and 100")
        if through_seq is not None and (type(through_seq) is not int or through_seq < 0):
            raise MemoryFlowError("invalid sequence")
        reader = str(reader_id).strip()
        if not reader:
            raise MemoryFlowError("reader_id must not be empty")
        logs, latest = self._event_offsets(db)
        cursors = self._load_cursors()
        current = cursors.get(reader)
        previous = 0
        if isinstance(current, dict):
            for key in ("seq", "last_seq", "cursor", "last_event_seq"):
                value = current.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    previous = max(0, value)
                    break
        high = latest if through_seq is None else min(through_seq, latest)
        rows = db.execute("SELECT seq,name,pos FROM feed_positions WHERE seq>? AND seq<=? "
                          "ORDER BY seq LIMIT ?", (previous, high, limit + 1 if limit else -1))
        new_events = []
        # Only use validated log paths, never paths from the offset cache.
        with ExitStack() as stack:
            handles = {}
            for seq, name, pos in rows:
                if limit and len(new_events) == limit:
                    if new_events[-1]["seq"] == seq:
                        raise MemoryFlowError("duplicate sequence at page boundary")
                    break
                if name not in logs:
                    raise MemoryFlowError("unknown event log")
                if name not in handles:
                    if len(handles) >= 16:
                        handles.pop(next(iter(handles))).close()
                    handles[name] = stack.enter_context(logs[name].open("rb"))
                f = handles[name]
                f.seek(pos)
                event = json.loads(f.readline())
                if event.get("seq") != seq:
                    raise MemoryFlowError("event index out of sync")
                new_events.append(event)
        new_events.sort(key=lambda e: (e["seq"],e.get("ts",""),e.get("event_id","")))
        next_cursor = new_events[-1]["seq"] if new_events else previous
        advanced = bool(advance and new_events)
        if advanced:
            cursors[reader] = {
                "seq": next_cursor,
                "updated_at": _iso(self._now()),
                "last_event_id": new_events[-1]["event_id"],
            }
            self._write_cursors(cursors)
        return {
            "reader_id": reader,
            "events": new_events,
            **({"items": new_events} if limit is None else {}),
            "has_more": latest > next_cursor,
            "count": len(new_events),
            "cursor": next_cursor if advanced else previous,
            "next_cursor": next_cursor,
            "previous_cursor": previous,
            "latest_seq": latest,
            "advanced": advanced,
        }

    # -- 独立版本管理 ------------------------------------------------------

    def _init_version_control(self, *, resume=False):
        try:
            if self.settings.get("version_control") == "git":
                repo = self._ensure_git_repo()
                # Recreating a recently evicted desktop context is not a new session.
                # Keep normal versioning for first open, missing repositories and all writes.
                if resume and not repo["initialized"] and (self.root / ".git" / "index").is_file():
                    return
                self._git_commit("initialize memory flow")
        except Exception as exc:  # 降级：版本控制不可用不影响记忆写入
            self._vc_error = str(exc)

    def _run_git(self, args, *, cwd):
        git = shutil.which("git")
        if not git:
            raise MemoryFlowError("git executable is not available")
        environment = os.environ.copy()
        environment.setdefault("GIT_TERMINAL_PROMPT", "0")
        environment.setdefault("GIT_ASKPASS", "echo")
        try:
            return subprocess.run(
                [git, *args],
                stdin=subprocess.DEVNULL,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=environment,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise MemoryFlowError(f"git command failed: {exc}") from exc

    def _ensure_git_repo(self):
        git_dir = self.root / ".git"
        _unlinked(git_dir)
        if git_dir.exists():
            if not git_dir.is_dir():
                raise MemoryFlowError(".git exists but is not a local directory")
            return {"ok": True, "initialized": False}
        proc = self._run_git(["init", "-q"], cwd=self.root)
        if proc.returncode != 0:
            raise MemoryFlowError(f"git init failed: {_proc_error(proc)}")
        _unlinked(git_dir)
        if not git_dir.is_dir():
            raise MemoryFlowError("git init did not create a local repository")
        return {"ok": True, "initialized": True}

    def _git_commit(self, message):
        git_dir = self.root / ".git"
        try:
            _unlinked(git_dir)
            if not git_dir.is_dir():
                self._ensure_git_repo()
            # 关键安全边界：没有本地 .git 时绝不运行 add/commit，
            # 否则 Git 可能向上发现外层项目仓库。
            if not git_dir.is_dir():
                return {"mode": "git", "committed": False,
                        "error": "local git repository unavailable"}
            paths = []
            if self.settings_path.is_file():
                paths.append("settings.json")
            if any(self.events_dir.glob("*.jsonl")):
                paths.append("events")
            if not paths:
                return {"mode": "git", "committed": False, "reason": "no_tracked_files"}
            proc = self._run_git(["add", "-A", "--", *paths], cwd=self.root)
            if proc.returncode != 0:
                return {"mode": "git", "committed": False, "error": _proc_error(proc)}
            proc = self._run_git([
                "-c", "user.name=Workbench Memory",
                "-c", "user.email=memory@localhost",
                "-c", "commit.gpgsign=false",
                "commit", "-m", message, "--no-verify",
            ], cwd=self.root)
            if proc.returncode != 0:
                text = (proc.stdout + proc.stderr).lower()
                if "nothing to commit" in text or "no changes added" in text:
                    return {"mode": "git", "committed": False,
                            "reason": "nothing_to_commit"}
                return {"mode": "git", "committed": False, "error": _proc_error(proc)}
            head = self._run_git(["rev-parse", "HEAD"], cwd=self.root)
            commit = head.stdout.strip() if head.returncode == 0 else None
            return {"mode": "git", "committed": True, "commit": commit}
        except Exception as exc:
            return {"mode": "git", "committed": False, "error": str(exc)}

    def _snapshot(self, message):
        try:
            _unlinked(self.snapshots_dir)
            self.snapshots_dir.mkdir(parents=True, exist_ok=True)
            _unlinked(self.snapshots_dir)
            stamp = _iso(self._now()).replace("-", "").replace(":", "").replace("+", "Z")
            target = self.snapshots_dir / stamp
            if target.exists():
                target = self.snapshots_dir / f"{stamp}-{uuid.uuid4().hex[:8]}"
            target.mkdir(parents=True, exist_ok=False)
            if self.events_dir.is_dir():
                shutil.copytree(self.events_dir, target / "events")
            if self.settings_path.is_file():
                shutil.copy2(self.settings_path, target / "settings.json")
            manifest = {"created_at": _iso(self._now()), "message": message}
            (target / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            return {
                "mode": "snapshot",
                "committed": True,
                "snapshot": target.relative_to(self.root).as_posix(),
            }
        except Exception as exc:
            return {"mode": "snapshot", "committed": False, "error": str(exc)}

    def _version_control_commit(self, message):
        mode = self.settings.get("version_control", "git")
        if mode == "git":
            return self._git_commit(message)
        if mode == "snapshot":
            return self._snapshot(message)
        return {"mode": "none", "committed": False}
