"""Project-bound native session checks. The host, never the request, supplies grants and adapters."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class Target:
    project: str
    source: str
    session: str
    group: str = ""
    task: str = ""
    archived: bool = False


@dataclass(frozen=True)
class Host:
    """Trusted, already connected clients only. The callbacks must impose their own deadlines."""
    authorize: Callable[[Target, str], bool]
    codex_rpc: Callable[[str, dict], dict] | None = None
    desktop_sections: Callable[[], list[str]] | None = None
    archive_targets: Callable[[str], list[Target]] | None = None
    archive_lookup: Callable[[Target], list[dict]] | None = None
    archive_turns: Callable[[Target, int, int], dict] | None = None

    @staticmethod
    def invoke(adapter, *args):
        """Translate callback errors before the generic HTTP error formatter sees them."""
        if adapter is None:
            raise NotImplementedError
        try:
            return adapter(*args)
        except PermissionError:
            raise PermissionError("not_authorized") from None
        except NotImplementedError:
            raise NotImplementedError from None
        except Exception:
            raise RuntimeError("native_adapter_unavailable") from None

    def require(self, target, action):
        try:
            allowed = self.invoke(self.authorize, target, action)
        except RuntimeError:
            allowed = False
        if allowed is not True:
            raise PermissionError("not_authorized")

    def call(self, target, action, method, **params):
        self.require(target, action)
        result = self.invoke(self.codex_rpc, method, params)
        if not valid_reply(result):
            raise ValueError("invalid_reply")
        return result


def valid_reply(value):
    """A successful outer envelope cannot override a failed nested record."""
    return (isinstance(value, dict) and value.get("error") is None
            and value.get("ok", True) is True and value.get("success", True) is True)


def identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable() and value == value.strip()


def check_thread(target, row, *, allow_unknown_source=False):
    """Check ownership on every read, including lookup by section after a move."""
    if (not valid_reply(row) or row.get("id") != target.session
            or (row.get("section") is not None and not valid_reply(row["section"]))
            or row.get("cwd") != target.project or not identifier(row.get("sessionId"))
            or "projectId" not in row or (row["projectId"] is not None and not identifier(row["projectId"]))
            or (row.get("threadSource") not in ("user", "agent_created_thread")
                and not (allow_unknown_source and row.get("threadSource", False) is None))
            or row.get("source") not in ("appServer", "cli", "vscode", "exec")
            or any(row.get(k) is not None for k in ("parentThreadId", "attachedToThreadId",
                                                     "agentRole", "forkedFromId"))):
        raise ValueError("wrong_owner")
    return row


def thread_identity(row):
    """Freeze the verified ownership fields before another adapter call can mutate its cache."""
    return tuple(row[key] for key in ("id", "cwd", "sessionId", "projectId", "threadSource", "source"))


class ThreadNotFound(ValueError):
    """An exact, complete metadata query returned no candidate."""


def lookup(host, target, action, *, archived=False, section_id=None):
    if target.archived is not archived:
        raise PermissionError("archive_scope_mismatch")
    params = dict(cwd=target.project, includedThreadIds=[target.session], archived=archived,
                  currentAccountOnly=True, useStateDbOnly=True, limit=2)
    if section_id is not None:
        params["sectionId"] = section_id
    page = host.call(target, action, "thread/list", **params)
    rows = page.get("data")
    if rows == [] and page.get("nextCursor") is None:
        raise ThreadNotFound("source_missing")
    if not isinstance(rows, list) or len(rows) != 1 or page.get("nextCursor") is not None:
        raise ValueError("not_unique")
    row = rows[0]
    # The indexed App Server view can omit threadSource even for a delegated
    # root. Verify all other ownership fields before asking for exact metadata.
    if valid_reply(row) and row.get("threadSource", False) is None:
        if row.get("archived", archived) is not archived:
            raise ValueError("wrong_archive_scope")
        check_thread(target, row, allow_unknown_source=True)
        detail = host.call(target, action, "thread/read", threadId=target.session,
                           includeTurns=False).get("thread")
        check_thread(target, detail)
        if (thread_identity(detail)[:4] != thread_identity(row)[:4]
                or detail["source"] != row["source"]
                or detail.get("archived", archived) is not archived):
            raise ValueError("owner_changed")
        row = dict(row, threadSource=detail["threadSource"])
    row = check_thread(target, row)
    if row.get("archived", archived) is not archived:
        raise ValueError("wrong_archive_scope")
    return row


def _sections(host, target, action):
    rows = []
    cursor = None
    for _ in range(16):
        page = host.call(target, action, "threadSection/list", cursor=cursor, limit=100)
        items = page.get("data")
        if not isinstance(items, list) or len(items) > 100 or any(
                not valid_reply(r) or not identifier(r.get("id")) for r in items):
            raise ValueError("invalid_sections")
        rows.extend(items)
        cursor = page.get("nextCursor")
        if cursor is None:
            return rows
        if not isinstance(cursor, str) or not cursor:
            break
    raise ValueError("incomplete_sections")


def _mapping(store, host, target, action):
    # A same-name section is not evidence of ownership. Only bind an ID we got back from create.
    scope = [target.project, target.source]
    key = _key(target)
    name = "Workbench " + key.split(":")[-1][:12]
    record = store.get_value(key)
    rows = _sections(host, target, action)
    if record is None:
        if action != "sync" or any(r.get("name") == name for r in rows):
            raise ValueError("unbound")
        # Commit the reservation before making a remote change. A lost reply must never
        # create a second section on retry, even across concurrent workbench processes.
        host.require(target, action)
        pending = json.dumps(dict(scope=scope, state="pending"))
        with store.connect(write=True) as db:
            if not db.execute("INSERT OR IGNORE INTO v6_kv(key,data) VALUES(?,?)", (key, pending)).rowcount:
                raise ValueError("pending")
        result = host.call(target, action, "threadSection/create", name=name).get("section")
        if (not valid_reply(result) or result.get("name") != name or not identifier(result.get("id"))
                or any(r["id"] == result["id"] for r in rows)):
            raise ValueError("creation_unconfirmed")
        record = dict(scope=scope, id=result["id"])
        with store.connect(write=True) as db:
            if db.execute("UPDATE v6_kv SET data=? WHERE key=? AND data=?",
                          (json.dumps(record), key, pending)).rowcount != 1:
                raise ValueError("mapping_changed")
        rows = _sections(host, target, action)
    if (not isinstance(record, dict) or record.get("scope") != scope or not identifier(record.get("id"))
            or [r.get("name") for r in rows if r["id"] == record["id"]] != [name]):
        raise ValueError("unverified_mapping")
    return record["id"]


def _desktop(host, target, action, section_id):
    if host.desktop_sections is None:
        return "unsupported"
    host.require(target, action)
    try:
        ids = host.invoke(host.desktop_sections)
        if not isinstance(ids, list) or not all(identifier(i) for i in ids):
            return "unknown"
        return "visible" if section_id in ids else "pending_refresh"
    except NotImplementedError:
        return "unsupported"
    except (OSError, ValueError, RuntimeError):
        return "unknown"


def _section(host, store, target, action, archived):
    row = lookup(host, target, action, archived=archived)
    identity = thread_identity(row)
    current = row.get("section")
    if action == "sync" and current is not None and not store.get_value(_key(target)):
        raise ValueError("already_grouped")
    section_id = _mapping(store, host, target, action)
    if current is not None and (not isinstance(current, dict) or current.get("id") != section_id):
        raise ValueError("wrong_section")
    moved = False
    if action == "sync" and current is None:
        # Re-read after the potentially slow create/list cycle. Do not move a thread
        # another client has reassigned in the meantime.
        fresh = lookup(host, target, action)
        if thread_identity(fresh) != identity or fresh.get("section") is not None:
            raise ValueError("changed_before_move")
        # The v2 method acknowledges with an empty result. Reject envelopes or unexpected payloads.
        if host.call(target, action, "thread/section/move", threadId=target.session, sectionId=section_id):
            raise ValueError("unconfirmed_move")
        moved = True
    result = dict(api="ok", moved=moved, section_id=section_id, member="unknown",
                  desktop=_desktop(host, target, action, section_id))
    try:
        after = lookup(host, target, action, archived=archived, section_id=section_id)
        if thread_identity(after) == identity and (after.get("section") or {}).get("id") == section_id:
            result.update(member="verified", archive_state="archived" if archived else "active")
    except (ValueError, RuntimeError, OSError, AttributeError):
        pass  # A successful move does not prove membership or desktop visibility.
    return result


def _key(target):
    digest = hashlib.sha256(json.dumps([target.project, target.source]).encode()).hexdigest()
    return "native_section_v1:" + digest


def handle(store, host, data):
    """No path, grant, arbitrary RPC or client DB can be supplied over V6."""
    if data.get("action") == "inventory" or data.get("source") != "codex":
        from native_archive import dispatch
        return dispatch(store, host, data)
    allowed = {"project", "source", "session", "action", "archived"}
    if data.get("action") == "read":
        allowed.update({"start", "limit"})
    if (set(data) - allowed
            or data.get("project") != str(store.project) or not identifier(data.get("session"))
            or data.get("source") != "codex" or data.get("action") not in ("sync", "check", "read")
            or type(data.get("archived", False)) is not bool
            or data.get("archived") and data["action"] == "sync"):
        raise ValueError("无效的原生会话请求")
    target = Target(str(Path(store.project).resolve()), data["source"], data["session"], archived=data.get("archived", False))
    action = data["action"]
    result = dict(project=str(store.project), source=target.source, session=target.session,
                  api="unknown", member="unknown", desktop="unknown", archive_state="unknown")
    try:
        if host is None:
            raise NotImplementedError
        host.require(target, action)
        if action == "read":
            from native_server_turns import read_turns
            checked = read_turns(host, target, start=data.get("start", 0), limit=data.get("limit", 20))
        else:
            checked = _section(host, store, target, action, target.archived)
        host.require(target, action)
        result.update(checked)
    except PermissionError:
        return dict(project=str(store.project), api="denied", reason="not_authorized")
    except NotImplementedError:
        result.update(api="unsupported", desktop="unsupported")
    except (OSError, RuntimeError, ValueError):
        result["reason"] = "not_verified"
    return result
