"""Flow-style project memory with append-only events, grants, and projections.

Ticket 2 - section 2.2 of ``contracts_v2.md``.

Storage layout (strictly below ``<project>/.workbench-memory``)::

    events/<safe_actor>.jsonl   append-only event log (source of truth)
    index.sqlite3               rebuildable projection (+ FTS5 when available)
    settings.json               retention / version control / pool isolation
    grants.json                 single-use authorization tokens
    cursors.json                per-reader feed cursors
    snapshots/<timestamp>/      optional snapshot copies
    .git/                       independent local repository (never the outer one)

The JSONL event log is the only source of truth: deleting ``index.sqlite3``
loses nothing.  Only the Python 3.12 standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "MemoryFlowError",
    "MemoryFlow",
    "EVENT_TYPES",
    "KINDS",
    "DEFAULT_SETTINGS",
]

EVENT_TYPES = (
    "capture",
    "propose",
    "confirm",
    "reject",
    "cite",
    "verify",
    "supersede",
    "discard",
    "restore",
    "pin",
    "unpin",
    "import",
)

KINDS = ("fact", "decision", "agreement", "lesson", "risk", "preference")

DEFAULT_SETTINGS = {
    "retention_days": 30,
    "version_control": "git",
    "pool_isolation": True,
}

CREATION_TYPES = frozenset({"capture", "propose", "import"})
ACTIVITY_TYPES = frozenset({"confirm", "cite", "verify", "restore"})
RESTRICTED_KINDS = frozenset({"decision", "agreement"})
RESTRICTED_TYPES = frozenset({"confirm", "supersede", "discard"})

STAGE_ORDER = (
    "captured",
    "candidate",
    "active",
    "needs_review",
    "rejected",
    "discarded",
    "superseded",
)

# Internal audit events are written by the store itself (not caller input).
INTERNAL_EVENT_TYPES = frozenset({"settings_update"})

_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


class MemoryFlowError(ValueError):
    """Raised for invalid memory operations, grants, or storage layouts."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _is_link(path: str | os.PathLike[str]) -> bool:
    raw = os.fspath(path)
    try:
        if os.path.islink(raw):
            return True
    except OSError:
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(raw):
                return True
        except OSError:
            return True
    return False


def _abs_no_link(raw: str, label: str) -> str:
    """Return an absolute real path, rejecting symlink/junction components."""

    absolute = os.path.abspath(os.path.expanduser(raw))
    if _is_link(absolute):
        raise MemoryFlowError(f"{label} must not be a symlink or junction: {absolute}")
    real = os.path.realpath(absolute)
    if os.path.normcase(real) != os.path.normcase(absolute):
        raise MemoryFlowError(
            f"{label} contains a symlink or junction component: {absolute}"
        )
    return real


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, bool):
        return None
    elif isinstance(value, (int, float)):
        try:
            dt = datetime.fromtimestamp(float(value), timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str):
        text = value.strip()
        if not text or text.lower() in {"unknown", "none", "null"}:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_now(value: Any = None) -> datetime:
    if value is None:
        return _utcnow()
    parsed = _parse_dt(value)
    if parsed is None:
        raise MemoryFlowError(f"invalid reference time: {value!r}")
    return parsed


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_actor(actor: Any) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise MemoryFlowError("actor must be a non-empty string")
    cleaned = re.sub(r"[^\w.-]+", "_", actor.strip(), flags=re.UNICODE)
    cleaned = cleaned.strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = "actor"
    if cleaned.split(".")[0].lower() in _WINDOWS_RESERVED:
        cleaned = "actor_" + cleaned
    return cleaned[:80] or "actor"


def _atomic_write_text(path: Path, text: str) -> None:
    if _is_link(path):
        raise MemoryFlowError(f"refusing to write through a link: {path}")
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _read_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    if _is_link(path):
        raise MemoryFlowError(f"refusing to read a linked file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MemoryFlowError(f"corrupt JSON file {path}: {exc}") from exc


def _dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _payload_text(payload: dict[str, Any]) -> tuple[str, str]:
    title = payload.get("title") or payload.get("name") or ""
    body = (
        payload.get("body")
        or payload.get("content")
        or payload.get("text")
        or payload.get("summary")
        or ""
    )
    title = str(title) if title is not None else ""
    body = str(body) if body is not None else ""
    if not title and body:
        title = body.strip().splitlines()[0][:120]
    return title, body


def _json_safe(value: Any, label: str) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise MemoryFlowError(f"{label} must be JSON serializable: {exc}") from exc


def _stage_for(event_type: str, kind: str) -> str:
    if event_type == "capture":
        return "captured"
    if event_type == "propose":
        return "candidate"
    if event_type == "import":
        # A copied fact/lesson/risk is immediately usable; decisions and
        # agreements still need an explicit grant-protected confirmation.
        return "candidate" if kind in RESTRICTED_KINDS else "active"
    if event_type == "confirm":
        return "active"
    if event_type == "reject":
        return "rejected"
    if event_type == "discard":
        return "discarded"
    if event_type == "restore":
        return "active"
    if event_type == "supersede":
        return "superseded"
    return "captured"


# ---------------------------------------------------------------------------
# main class
# ---------------------------------------------------------------------------


class MemoryFlow:
    """Append-only, grant-protected, self-rebuilding project memory."""

    def __init__(self, project, *, reference_now: Any = None, scope: str | None = None):
        raw = os.fspath(project) if isinstance(project, (str, os.PathLike)) else ""
        if isinstance(raw, bytes) or not str(raw).strip():
            raise MemoryFlowError("project must be a non-empty path")
        if not os.path.exists(raw):
            raise MemoryFlowError(f"project directory does not exist: {raw}")
        self._project_real = _abs_no_link(raw, "project")
        self.project = Path(self._project_real)
        if not self.project.is_dir():
            raise MemoryFlowError(f"project is not a directory: {self.project}")

        self.scope = str(scope or self.project)
        self._reference_now = (
            _normalize_now(reference_now) if reference_now is not None else None
        )

        self.storage = self.project / ".workbench-memory"
        self._prepare_storage()
        self.events_dir = self.storage / "events"
        self.index_path = self.storage / "index.sqlite3"
        self.settings_path = self.storage / "settings.json"
        self.grants_path = self.storage / "grants.json"
        self.cursors_path = self.storage / "cursors.json"

        # Compatibility aliases used by the HTTP router / other tickets.
        self.root = self.storage
        self.storage_root = self.storage
        self.index_db = self.index_path
        self.settings_file = self.settings_path
        self.grants_file = self.grants_path
        self.cursors_file = self.cursors_path
        self.snapshots_dir = self.storage / "snapshots"

        if not self.grants_path.exists():
            _atomic_write_text(self.grants_path, _dump_json({"grants": {}}))
        if not self.cursors_path.exists():
            _atomic_write_text(self.cursors_path, _dump_json({"readers": {}}))

        self._settings = self._load_settings()
        self._grants: dict[str, dict[str, Any]] | None = None
        self._fts5_available = False
        self._git_ready = False
        if self._settings["version_control"] == "git":
            self._git_ready = self._ensure_git()

    # -- properties -----------------------------------------------------

    @property
    def settings(self) -> dict[str, Any]:
        return dict(self._settings)

    def get_settings(self) -> dict[str, Any]:
        # Re-read from disk so independent MemoryFlow instances see settings
        # changes made by another agent/process immediately.
        return self._load_settings()

    # -- storage bootstrap ---------------------------------------------

    def _prepare_storage(self) -> None:
        if self.storage.exists():
            if _is_link(self.storage) or not self.storage.is_dir():
                raise MemoryFlowError(
                    f"memory storage must be a real directory: {self.storage}"
                )
            real = os.path.realpath(self.storage)
            if os.path.normcase(real) != os.path.normcase(str(self.storage)):
                raise MemoryFlowError("memory storage resolves through a link")
        else:
            try:
                self.storage.mkdir()
            except OSError as exc:
                raise MemoryFlowError(f"cannot create memory storage: {exc}") from exc
        events = self.storage / "events"
        if events.exists():
            if _is_link(events) or not events.is_dir():
                raise MemoryFlowError(f"events path must be a real directory: {events}")
        else:
            events.mkdir()
        index = self.storage / "index.sqlite3"
        if index.exists() and _is_link(index):
            raise MemoryFlowError("index.sqlite3 must not be a link")

    def _load_settings(self) -> dict[str, Any]:
        values = dict(DEFAULT_SETTINGS)
        if self.settings_path.exists():
            raw = _read_json_file(self.settings_path, {})
            if not isinstance(raw, dict):
                raise MemoryFlowError("settings.json must contain a JSON object")
            self._validate_settings(raw)
            values.update(raw)
            return values
        _atomic_write_text(self.settings_path, _dump_json(values))
        return values

    def _validate_settings(self, values: dict[str, Any]) -> None:
        if not isinstance(values, dict):
            raise MemoryFlowError("settings must be a JSON object")
        unknown = set(values) - set(DEFAULT_SETTINGS)
        if unknown:
            raise MemoryFlowError(f"unknown settings keys: {sorted(unknown)}")
        if "retention_days" in values:
            days = values["retention_days"]
            if isinstance(days, bool) or not isinstance(days, int) or days < 1:
                raise MemoryFlowError("retention_days must be a positive integer")
        if "version_control" in values:
            if values["version_control"] not in {"git", "snapshot", "none"}:
                raise MemoryFlowError(
                    "version_control must be one of: git, snapshot, none"
                )
        if "pool_isolation" in values and not isinstance(values["pool_isolation"], bool):
            raise MemoryFlowError("pool_isolation must be a boolean")

    # -- events ---------------------------------------------------------

    def _events_files(self) -> list[Path]:
        if not self.events_dir.exists():
            return []
        files = []
        for path in sorted(self.events_dir.iterdir(), key=lambda p: p.name):
            if path.name.startswith(".") or path.suffix != ".jsonl":
                continue
            if _is_link(path) or not path.is_file():
                raise MemoryFlowError(f"invalid event file: {path}")
            files.append(path)
        return files

    def _read_events(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for path in self._events_files():
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    for lineno, line in enumerate(handle, start=1):
                        text = line.strip()
                        if not text:
                            continue
                        try:
                            event = json.loads(text)
                        except json.JSONDecodeError as exc:
                            raise MemoryFlowError(
                                f"invalid event JSON at {path.name}:{lineno}: {exc}"
                            ) from exc
                        if not isinstance(event, dict):
                            raise MemoryFlowError(
                                f"event at {path.name}:{lineno} must be a JSON object"
                            )
                        event.setdefault("seq", 0)
                        events.append(event)
            except OSError as exc:
                raise MemoryFlowError(f"cannot read event file {path}: {exc}") from exc
        events.sort(key=lambda ev: int(ev.get("seq") or 0))
        return events

    # Compatibility alias (older callers).
    def _all_events(self) -> list[dict[str, Any]]:
        return self._read_events()

    def _next_seq(self) -> int:
        highest = 0
        for event in self._read_events():
            try:
                highest = max(highest, int(event.get("seq") or 0))
            except (TypeError, ValueError):
                continue
        return highest + 1

    def _write_event(
        self,
        *,
        actor: str,
        event_type: str,
        kind: str,
        payload: dict[str, Any],
        entry_id: str | None,
        evidence: dict[str, Any] | None,
        fact_time: str,
        ts: datetime,
        scope: str,
    ) -> dict[str, Any]:
        event = {
            "event_id": "evt_" + uuid.uuid4().hex,
            "seq": self._next_seq(),
            "ts": _iso(ts),
            "scope": scope,
            "entry_id": entry_id,
            "type": event_type,
            "kind": kind,
            "actor": actor,
            "evidence": evidence,
            "fact_time": fact_time,
            "payload": payload,
        }
        line = json.dumps(event, ensure_ascii=False) + "\n"
        path = self.events_dir / f"{_safe_actor(actor)}.jsonl"
        if _is_link(path):
            raise MemoryFlowError(f"refusing to append through a link: {path}")
        try:
            with open(path, "ab") as handle:
                handle.write(line.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise MemoryFlowError(f"cannot append event: {exc}") from exc
        return event

    def append_event(
        self,
        actor: str,
        event_type: str,
        kind: str = "fact",
        payload: dict[str, Any] | None = None,
        *,
        entry_id: str | None = None,
        evidence: dict[str, Any] | None = None,
        fact_time: str = "unknown",
        grant_token: str | None = None,
        ts: Any = None,
        now: Any = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Append one event, enforcing kind-based single-use authorization."""

        if event_type not in EVENT_TYPES:
            raise MemoryFlowError(
                f"unsupported event type {event_type!r}; expected one of {EVENT_TYPES}"
            )
        if kind not in KINDS:
            raise MemoryFlowError(f"unsupported kind {kind!r}; expected one of {KINDS}")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise MemoryFlowError("payload must be a JSON object")
        if evidence is not None and not isinstance(evidence, dict):
            raise MemoryFlowError("evidence must be a JSON object or None")
        payload = _json_safe(payload, "payload")
        if evidence is not None:
            evidence = _json_safe(evidence, "evidence")
        moment = _normalize_now(ts if ts is not None else now)
        actor_name = _safe_actor(actor)
        if isinstance(entry_id, str):
            entry_id = entry_id.strip() or None
        if not entry_id:
            entry_id = "entry_" + uuid.uuid4().hex[:16]

        snapshot = self._replay_entries(self._read_events())
        existing = snapshot.get(entry_id)
        effective_kind = kind
        if existing is not None:
            effective_kind = existing.get("kind") or kind
        # A confirm may introduce a brand-new entry directly (useful for
        # quick capture of an already verified fact); other update events are
        # replayed on top of an implicit captured record if it is missing.

        grant_record: dict[str, Any] | None = None
        grant_meta: dict[str, Any] | None = None
        if event_type in RESTRICTED_TYPES and effective_kind in RESTRICTED_KINDS:
            allowed = {entry_id, effective_kind, "any", "*"}
            if not grant_token:
                raise MemoryFlowError(
                    f"{event_type} on {effective_kind} entry {entry_id} requires a "
                    "single-use grant_token from issue_grant()"
                )
            grant_record = self._consume_grant(
                grant_token, allowed, moment, expected=entry_id
            )
            grant_meta = {
                "token_sha256": _sha256_bytes(grant_token.encode("utf-8")),
                "target": grant_record["target"],
            }

        if grant_meta is not None:
            payload = dict(payload)
            payload["grant"] = grant_meta

        scope_value = str(scope or self.scope)
        event = self._write_event(
            actor=actor_name,
            event_type=event_type,
            kind=effective_kind,
            payload=payload,
            entry_id=entry_id,
            evidence=evidence,
            fact_time=str(fact_time if fact_time is not None else "unknown"),
            ts=moment,
            scope=scope_value,
        )
        if grant_record is not None:
            self._finish_grant(grant_record["token"], event["event_id"])
        self._backup_after_change(f"event {event_type}")
        return event

    # -- grants ---------------------------------------------------------

    def _load_grants(self) -> dict[str, dict[str, Any]]:
        # Always read fresh: single-use semantics must hold across independent
        # MemoryFlow instances in different agent processes.
        raw = _read_json_file(self.grants_path, {"grants": {}})
        if not isinstance(raw, dict):
            raise MemoryFlowError("grants.json must contain a JSON object")
        grants = raw.get("grants")
        if not isinstance(grants, dict):
            grants = {}
        return grants

    def _save_grants(self, grants: dict[str, dict[str, Any]] | None = None) -> None:
        if grants is None:
            grants = self._load_grants()
        _atomic_write_text(self.grants_path, _dump_json({"grants": grants}))

    def issue_grant(
        self, target: str, ttl_seconds: int = 600, *, now: Any = None
    ) -> dict[str, Any]:
        """Issue a single-use token; ttl_seconds=0 is immediately expired."""

        if not isinstance(target, str) or not target.strip():
            raise MemoryFlowError("grant target must be a non-empty string")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
            raise MemoryFlowError("ttl_seconds must be an integer")
        if ttl_seconds < 0:
            raise MemoryFlowError("ttl_seconds must be >= 0")
        moment = _normalize_now(now)
        token = "grant_" + secrets.token_hex(16)
        record = {
            "token": token,
            "target": target.strip(),
            "issued_at": _iso(moment),
            "expires_at": _iso(moment + timedelta(seconds=ttl_seconds)),
            "ttl_seconds": ttl_seconds,
            "used": False,
            "used_at": None,
            "consumed_event_id": None,
        }
        grants = self._load_grants()
        grants[token] = record
        self._save_grants(grants)
        return dict(record)

    def _consume_grant(
        self,
        token: str,
        allowed_targets: set[str] | str,
        moment: datetime,
        *,
        expected: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(token, str) or not token.strip():
            raise MemoryFlowError("grant_token must be a non-empty string")
        allowed = (
            {allowed_targets}
            if isinstance(allowed_targets, str)
            else set(allowed_targets)
        )
        if expected:
            allowed.add(expected)
        grants = self._load_grants()
        record = grants.get(token)
        if record is None:
            raise MemoryFlowError("grant_token is unknown")
        if record.get("used"):
            raise MemoryFlowError("grant_token has already been used")
        expires = _parse_dt(record.get("expires_at"))
        if expires is None:
            raise MemoryFlowError("grant_token has an invalid expiry")
        if moment >= expires:
            raise MemoryFlowError("grant_token has expired")
        target = str(record.get("target"))
        if target not in allowed:
            raise MemoryFlowError(
                f"grant_token target mismatch: token is for {target!r}, "
                f"operation targets {expected or sorted(allowed)!r}"
            )
        record["used"] = True
        record["used_at"] = _iso(moment)
        record["used_by"] = expected or target
        self._save_grants(grants)
        return dict(record)

    def consume(self, grant_token: str, target: str) -> dict[str, Any]:
        """Public single-use consumption helper (also used internally)."""

        return self._consume_grant(grant_token, {target}, _normalize_now(None))

    def consume_grant(self, grant_token: str, target: str) -> dict[str, Any]:
        return self.consume(grant_token, target)

    def _finish_grant(self, token: str, event_id: str) -> None:
        grants = self._load_grants()
        record = grants.get(token)
        if record is None:
            return
        record["consumed_event_id"] = event_id
        self._save_grants(grants)

    # -- settings -------------------------------------------------------

    def update_settings(
        self,
        new_settings: dict[str, Any],
        grant_token: str | None = None,
        *,
        now: Any = None,
    ) -> dict[str, Any]:
        """Merge settings, requiring a single-use grant targeted at ``settings``."""

        if not isinstance(new_settings, dict):
            raise MemoryFlowError("new_settings must be a JSON object")
        self._validate_settings(new_settings)
        if not grant_token:
            raise MemoryFlowError(
                "update_settings requires a single-use grant_token from "
                "issue_grant('settings')"
            )
        moment = _normalize_now(now)
        record = self._consume_grant(
            grant_token,
            {"settings", "any", "*"},
            moment,
            expected="settings",
        )
        previous = self.get_settings()
        merged = dict(previous)
        merged.update(new_settings)
        self._validate_settings(merged)
        _atomic_write_text(self.settings_path, _dump_json(merged))
        self._settings = merged
        if merged["version_control"] == "git":
            self._git_ready = self._ensure_git()
        else:
            self._git_ready = False

        audit_payload = {
            "previous": previous,
            "settings": dict(merged),
            "grant": {
                "token_sha256": _sha256_bytes(grant_token.encode("utf-8")),
                "target": record["target"],
            },
        }
        event = self._write_event(
            actor="system",
            event_type="settings_update",
            kind="preference",
            payload=audit_payload,
            entry_id=None,
            evidence=None,
            fact_time="unknown",
            ts=moment,
            scope=self.scope,
        )
        self._finish_grant(grant_token, event["event_id"])
        self._backup_after_change("settings update")
        return dict(merged)

    # -- projection / replay -------------------------------------------

    def _replay_entries(self, events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        entries: dict[str, dict[str, Any]] = {}
        for event in events:
            event_type = event.get("type")
            entry_id = event.get("entry_id")
            if not isinstance(entry_id, str) or not entry_id:
                continue
            moment = event.get("ts")
            kind = event.get("kind") if event.get("kind") in KINDS else "fact"
            evidence = event.get("evidence")
            payload = event.get("payload")
            if not isinstance(payload, dict):
                payload = {}
            title, body = _payload_text(payload)

            entry = entries.get(entry_id)
            if entry is None:
                entry = {
                    "entry_id": entry_id,
                    "id": entry_id,
                    "kind": kind,
                    "stage": "captured",
                    "title": "",
                    "body": "",
                    "text": "",
                    "pinned": False,
                    "cite_count": 0,
                    "verify_count": 0,
                    "created_at": moment,
                    "updated_at": moment,
                    "last_active_at": moment,
                    "evidence": None,
                    "fact_time": event.get("fact_time", "unknown"),
                    "actor": event.get("actor"),
                    "payload": {},
                    "pool_source": None,
                    "review_reason": None,
                    "superseded_by": None,
                }
                entries[entry_id] = entry
            if event_type in CREATION_TYPES:
                entry["kind"] = kind
                entry["stage"] = _stage_for(event_type, kind)
                entry["created_at"] = entry.get("created_at") or moment
                entry["payload"] = payload
            else:
                entry["payload"] = dict(entry.get("payload") or {})
                entry["payload"].update(payload)
            entry["updated_at"] = moment
            entry["title"] = title or entry.get("title") or ""
            entry["body"] = body or entry.get("body") or ""
            if payload.get("title"):
                entry["title"] = str(payload.get("title"))
            if payload.get("body") or payload.get("text"):
                entry["body"] = str(payload.get("body") or payload.get("text"))
            entry["text"] = entry["body"] or entry["title"]
            if entry.get("fact_time") in (None, "", "unknown"):
                entry["fact_time"] = event.get("fact_time", "unknown")
            if isinstance(evidence, dict) and (
                event_type in CREATION_TYPES or event_type in {"confirm", "verify"}
            ):
                entry["evidence"] = evidence
            if isinstance(payload.get("pool_source"), dict):
                entry["pool_source"] = payload["pool_source"]

            if event_type in {
                "capture",
                "propose",
                "import",
                "confirm",
                "reject",
                "discard",
                "restore",
                "supersede",
            }:
                entry["stage"] = _stage_for(event_type, kind)
            if event_type in ACTIVITY_TYPES:
                entry["last_active_at"] = moment
            if event_type == "cite":
                entry["cite_count"] = int(entry.get("cite_count") or 0) + 1
            elif event_type == "verify":
                entry["verify_count"] = int(entry.get("verify_count") or 0) + 1
            elif event_type == "pin":
                entry["pinned"] = True
            elif event_type == "unpin":
                entry["pinned"] = False
            elif event_type == "supersede":
                replacement = payload.get("replacement_entry_id")
                entry["superseded_by"] = replacement
                if isinstance(replacement, str) and replacement in entries:
                    entries[replacement]["stage"] = "active"
                    entries[replacement]["last_active_at"] = moment
            elif event_type == "confirm":
                entry["stage"] = "active"
            elif event_type == "reject":
                entry["stage"] = "rejected"
            elif event_type == "discard":
                entry["stage"] = "discarded"
            elif event_type == "restore":
                entry["stage"] = "active"
        return entries

    def _evidence_review_reason(self, evidence: Any) -> str | None:
        if not isinstance(evidence, dict):
            return None
        files = evidence.get("files")
        if files is None:
            return None
        if not isinstance(files, list) or not files:
            return "evidence.files must be a non-empty list"
        project_real = os.path.normcase(os.path.realpath(self.project))
        for item in files:
            if not isinstance(item, dict):
                return "evidence file descriptor must be an object"
            rel = item.get("path")
            expected = item.get("sha256")
            if not isinstance(rel, str) or not rel.strip():
                return "evidence file path is missing"
            if not isinstance(expected, str) or not expected.strip():
                return f"evidence sha256 missing for {rel}"
            if Path(rel).is_absolute() or re.match(r"^[A-Za-z]:", rel):
                return f"evidence path must be project-relative: {rel}"
            parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
            if not parts or any(part == ".." for part in parts):
                return f"evidence path escapes the project: {rel}"
            target = self.project.joinpath(*parts)
            real = os.path.normcase(os.path.realpath(target))
            try:
                inside = os.path.commonpath([project_real, real]) == project_real
            except ValueError:
                inside = False
            if not inside:
                return f"evidence path escapes the project: {rel}"
            if not os.path.isfile(real):
                return f"evidence file is missing: {rel}"
            try:
                actual = _sha256_file(Path(real))
            except OSError as exc:
                return f"evidence file cannot be read: {rel} ({exc})"
            if actual.lower() != expected.strip().lower():
                return f"evidence file changed: {rel}"
        return None

    def rebuild_index(self, reference_now: Any = None) -> dict[str, Any]:
        """Rebuild the projection entirely from the append-only event log."""

        now = _normalize_now(
            reference_now if reference_now is not None else self._reference_now
        )
        events = self._read_events()
        entries = self._replay_entries(events)
        retention_days = int(self.get_settings().get("retention_days", 30))
        cutoff = now - timedelta(days=retention_days)

        needs_review: list[str] = []
        discarded: list[str] = []
        for entry in entries.values():
            if entry.get("stage") == "active":
                reason = self._evidence_review_reason(entry.get("evidence"))
                if reason:
                    entry["stage"] = "needs_review"
                    entry["review_reason"] = reason
                    needs_review.append(entry["entry_id"])
                    continue
            if entry.get("stage") not in {"captured", "candidate", "active"}:
                continue
            if entry.get("pinned"):
                continue
            if int(entry.get("cite_count") or 0) > 0:
                continue
            if int(entry.get("verify_count") or 0) > 0:
                continue
            last_active = _parse_dt(entry.get("last_active_at")) or _parse_dt(
                entry.get("created_at")
            )
            if last_active is not None and last_active < cutoff:
                entry["stage"] = "discarded"
                discarded.append(entry["entry_id"])

        counts = {stage: 0 for stage in STAGE_ORDER}
        for entry in entries.values():
            stage = entry.get("stage") or "captured"
            counts[stage] = counts.get(stage, 0) + 1

        self._write_projection(entries, events, now)
        return {
            "entries": len(entries),
            "total": len(entries),
            "counts": counts,
            "needs_review": needs_review,
            "discarded": discarded,
            "rebuilt_at": _iso(now),
            "reference_now": _iso(now),
            "event_count": len(events),
            "fts5": self._fts5_available,
            "storage": str(self.storage),
        }

    def _write_projection(
        self,
        entries: dict[str, dict[str, Any]],
        events: list[dict[str, Any]],
        now: datetime,
    ) -> None:
        if self.index_path.exists() and _is_link(self.index_path):
            raise MemoryFlowError("index.sqlite3 must not be a link")
        connection = sqlite3.connect(str(self.index_path), timeout=15)
        connection.isolation_level = None
        fts_ok = False
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    entry_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    cite_count INTEGER NOT NULL DEFAULT 0,
                    verify_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT,
                    updated_at TEXT,
                    last_active_at TEXT,
                    evidence TEXT,
                    fact_time TEXT,
                    actor TEXT,
                    payload TEXT,
                    pool_source TEXT,
                    review_reason TEXT,
                    superseded_by TEXT
                )
                """
            )
            connection.execute("DELETE FROM entries")
            rows = []
            for entry in entries.values():
                rows.append(
                    (
                        entry["entry_id"],
                        entry["kind"],
                        entry["stage"],
                        entry.get("title") or "",
                        entry.get("body") or "",
                        1 if entry.get("pinned") else 0,
                        int(entry.get("cite_count") or 0),
                        int(entry.get("verify_count") or 0),
                        entry.get("created_at"),
                        entry.get("updated_at"),
                        entry.get("last_active_at"),
                        json.dumps(entry.get("evidence"), ensure_ascii=False)
                        if entry.get("evidence") is not None
                        else None,
                        entry.get("fact_time"),
                        entry.get("actor"),
                        json.dumps(entry.get("payload") or {}, ensure_ascii=False),
                        json.dumps(entry.get("pool_source"), ensure_ascii=False)
                        if entry.get("pool_source") is not None
                        else None,
                        entry.get("review_reason"),
                        entry.get("superseded_by"),
                    )
                )
            connection.executemany(
                """
                INSERT INTO entries (
                    entry_id, kind, stage, title, body, pinned, cite_count,
                    verify_count, created_at, updated_at, last_active_at,
                    evidence, fact_time, actor, payload, pool_source,
                    review_reason, superseded_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            try:
                connection.execute("DROP TABLE IF EXISTS entries_fts")
                connection.execute(
                    """
                    CREATE VIRTUAL TABLE entries_fts USING fts5(
                        entry_id UNINDEXED,
                        title,
                        body
                    )
                    """
                )
                connection.executemany(
                    "INSERT INTO entries_fts (entry_id, title, body) VALUES (?, ?, ?)",
                    [
                        (entry["entry_id"], entry.get("title") or "", entry.get("body") or "")
                        for entry in entries.values()
                    ],
                )
                fts_ok = True
            except sqlite3.Error:
                fts_ok = False
                try:
                    connection.execute("DROP TABLE IF EXISTS entries_fts")
                except sqlite3.Error:
                    pass
            connection.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
            )
            connection.executemany(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                [
                    ("fts5", "1" if fts_ok else "0"),
                    ("rebuilt_at", _iso(now)),
                    ("reference_now", _iso(now)),
                    ("event_count", str(len(events))),
                    ("entry_count", str(len(entries))),
                ],
            )
        finally:
            connection.close()
        self._fts5_available = fts_ok

    # -- query ----------------------------------------------------------

    def query(
        self,
        stage: str | None = None,
        q: str = "",
        limit: int = 50,
        *,
        reference_now: Any = None,
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise MemoryFlowError("limit must be a positive integer")
        limit = min(limit, 1000)
        if stage is not None and not isinstance(stage, str):
            raise MemoryFlowError("stage must be a string or None")
        if q is None:
            q = ""
        if not isinstance(q, str):
            raise MemoryFlowError("q must be a string")

        rebuilt = self.rebuild_index(reference_now=reference_now)
        connection = sqlite3.connect(str(self.index_path), timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            counts = {name: 0 for name in STAGE_ORDER}
            for row in connection.execute(
                "SELECT stage, COUNT(*) AS n FROM entries GROUP BY stage"
            ):
                counts[row["stage"]] = int(row["n"])
            where: list[str] = []
            params: list[Any] = []
            if stage:
                where.append("e.stage = ?")
                params.append(stage)
            if q.strip():
                match = ""
                if rebuilt.get("fts5"):
                    tokens = re.findall(r"[\w]+", q, flags=re.UNICODE)
                    if tokens:
                        match = " AND ".join(
                            '"' + token.replace('"', '""') + '"*' for token in tokens
                        )
                like = f"%{q.strip()}%"
                if match:
                    # FTS5 tokenises CJK as long tokens; the LIKE arm keeps
                    # mid-token substring searches working as well.
                    where.append(
                        "(e.entry_id IN (SELECT entry_id FROM entries_fts "
                        "WHERE entries_fts MATCH ?) "
                        "OR e.title LIKE ? OR e.body LIKE ? OR e.payload LIKE ?)"
                    )
                    params.extend([match, like, like, like])
                else:
                    where.append(
                        "(e.title LIKE ? OR e.body LIKE ? OR e.payload LIKE ?)"
                    )
                    params.extend([like, like, like])
            where_sql = (" WHERE " + " AND ".join(where)) if where else ""
            total = connection.execute(
                f"SELECT COUNT(*) AS n FROM entries e{where_sql}", params
            ).fetchone()["n"]
            try:
                rows = connection.execute(
                    f"SELECT e.* FROM entries e{where_sql} "
                    "ORDER BY e.last_active_at DESC, e.updated_at DESC LIMIT ?",
                    [*params, limit],
                ).fetchall()
            except sqlite3.OperationalError:
                fallback_where = ["(e.title LIKE ? OR e.body LIKE ? OR e.payload LIKE ?)"]
                like = f"%{q.strip()}%"
                fallback_params: list[Any] = [like, like, like]
                if stage:
                    fallback_where.insert(0, "e.stage = ?")
                    fallback_params.insert(0, stage)
                rows = connection.execute(
                    "SELECT e.* FROM entries e WHERE "
                    + " AND ".join(fallback_where)
                    + " ORDER BY e.last_active_at DESC, e.updated_at DESC LIMIT ?",
                    [*fallback_params, limit],
                ).fetchall()
                total = connection.execute(
                    "SELECT COUNT(*) AS n FROM entries e WHERE "
                    + " AND ".join(fallback_where),
                    fallback_params,
                ).fetchone()["n"]
            items = [self._row_to_entry(row) for row in rows]
        finally:
            connection.close()

        return {
            "stage": stage,
            "q": q,
            "limit": limit,
            "items": items,
            "entries": items,
            "count": len(items),
            "total": int(total),
            "counts": counts,
            "rebuilt": rebuilt,
            "settings": self.get_settings(),
        }

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
        def _decode(value: Any) -> Any:
            if value in (None, ""):
                return None
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return value

        item = dict(row)
        item["id"] = item.get("entry_id")
        item["text"] = item.get("body") or item.get("title") or ""
        item["pinned"] = bool(item.get("pinned"))
        item["evidence"] = _decode(item.get("evidence"))
        item["payload"] = _decode(item.get("payload")) or {}
        item["pool_source"] = _decode(item.get("pool_source"))
        return item

    # -- feed -----------------------------------------------------------

    def _load_cursors(self) -> dict[str, dict[str, Any]]:
        raw = _read_json_file(self.cursors_path, {"readers": {}})
        if not isinstance(raw, dict):
            raise MemoryFlowError("cursors.json must contain a JSON object")
        readers = raw.get("readers")
        if not isinstance(readers, dict):
            # Tolerate the legacy flat {reader_id: cursor} shape.
            readers = raw
        normalized: dict[str, dict[str, Any]] = {}
        for key, value in readers.items():
            if isinstance(value, dict):
                normalized[str(key)] = value
            elif isinstance(value, (int, str)) and not isinstance(value, bool):
                try:
                    normalized[str(key)] = {"cursor": int(value)}
                except (TypeError, ValueError):
                    continue
        return normalized

    def _save_cursors(self, readers: dict[str, dict[str, Any]]) -> None:
        _atomic_write_text(self.cursors_path, _dump_json({"readers": readers}))

    def feed(self, reader_id: str, advance: bool = True) -> dict[str, Any]:
        if not isinstance(reader_id, str) or not reader_id.strip():
            raise MemoryFlowError("reader_id must be a non-empty string")
        key = reader_id.strip()[:200]
        readers = self._load_cursors()
        cursor = int((readers.get(key) or {}).get("cursor") or 0)
        events = [ev for ev in self._read_events() if int(ev.get("seq") or 0) > cursor]
        new_cursor = cursor
        if events:
            new_cursor = max(int(ev.get("seq") or 0) for ev in events)
        if advance:
            readers[key] = {
                "cursor": new_cursor,
                "updated_at": _iso(_utcnow()),
            }
            self._save_cursors(readers)
        return {
            "reader_id": key,
            "previous_cursor": cursor,
            "previous_seq": cursor,
            "cursor": new_cursor if advance else cursor,
            "next_cursor": new_cursor,
            "events": events,
            "count": len(events),
            "advanced": bool(advance),
        }

    # -- independent version control -----------------------------------

    def _git_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for name in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
            "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        ):
            env.pop(name, None)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_CEILING_DIRECTORIES"] = str(self.storage.parent)
        return env

    def _run_git(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=str(self.storage),
            env=self._git_env(),
            capture_output=True,
            text=True,
            timeout=20,
        )

    def _ensure_git(self) -> bool:
        """Initialise/verify an independent repository inside the memory store."""

        try:
            if shutil.which("git") is None:
                return False
            dotgit = self.storage / ".git"
            if dotgit.exists() and _is_link(dotgit):
                return False
            if not dotgit.exists():
                result = self._run_git(["init", "--quiet"])
                if result.returncode != 0:
                    return False
            if not dotgit.exists():
                return False
            result = self._run_git(["rev-parse", "--show-toplevel"])
            if result.returncode != 0:
                return False
            toplevel = os.path.normcase(os.path.realpath(result.stdout.strip() or ""))
            if toplevel != os.path.normcase(os.path.realpath(self.storage)):
                return False
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    def _git_commit(self, message: str) -> None:
        if not self._git_ready:
            self._git_ready = self._ensure_git()
        if not self._git_ready:
            return
        try:
            added = self._run_git(["add", "--", "events", "settings.json"])
            if added.returncode != 0:
                return
            staged = self._run_git(
                ["diff", "--cached", "--quiet", "--", "events", "settings.json"]
            )
            if staged.returncode == 0:
                return
            if staged.returncode != 1:
                return
            self._run_git(
                [
                    "-c",
                    "user.name=Workbench Memory",
                    "-c",
                    "user.email=memory@localhost",
                    "commit",
                    "--quiet",
                    "-m",
                    message[:200] or "memory event",
                ]
            )
        except (OSError, subprocess.SubprocessError):
            return

    def _snapshot(self) -> None:
        snapshots = self.snapshots_dir
        if snapshots.exists():
            if _is_link(snapshots) or not snapshots.is_dir():
                return
        else:
            snapshots.mkdir()
        stamp = _utcnow().strftime("%Y%m%dT%H%M%S%fZ")
        dest = snapshots / stamp
        suffix = 1
        while dest.exists():
            dest = snapshots / f"{stamp}-{suffix}"
            suffix += 1
        dest.mkdir()
        try:
            shutil.copytree(self.events_dir, dest / "events")
            for name in ("settings.json", "grants.json", "cursors.json"):
                source = self.storage / name
                if source.is_file() and not _is_link(source):
                    shutil.copy2(source, dest / name)
        except OSError:
            return

    def _backup_after_change(self, reason: str) -> None:
        version_control = self.get_settings().get("version_control")
        try:
            if version_control == "git":
                self._git_commit(f"memory: {reason}")
            elif version_control == "snapshot":
                self._snapshot()
        except Exception:
            # Backups are strictly best-effort and must never break the flow.
            return
