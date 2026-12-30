"""Read-only archive receipts for explicitly registered native sessions."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

from native_server_turns import MAX_BYTES, MAX_PAGE, _pair, unavailable
from native_sessions import Target, identifier, valid_reply

SOURCES = {"workbuddy": "WorkBuddy", "antigravity-cli": "Antigravity CLI",
           "antigravity-desktop": "Antigravity 桌面端"}
MAX_TARGETS = 32


def _validate(target):
    if not identifier(target.session) or not identifier(target.source) or target.source not in SOURCES:
        raise ValueError("无效的原生标识")
    if target.source == "workbuddy":
        if not identifier(target.group) or not identifier(target.task):
            raise ValueError("WorkBuddy 核验需要精确的分组和任务 ID")
    elif target.group != "" or target.task != "":
        raise ValueError("Antigravity 只按来源、项目及会话 ID 核验")
    if type(target.archived) is not bool:
        raise ValueError("无效的归档范围")


def _state(target, rows):
    # Never select the first match from a partial, duplicated or foreign page.
    if not isinstance(rows, list) or len(rows) != 1 or not valid_reply(rows[0]):
        raise ValueError("not_unique")
    row = rows[0]
    expected = dict(source=target.source, cwd=target.project, sessionId=target.session)
    if target.source == "workbuddy":
        expected.update(groupId=target.group, taskId=target.task)
    if (any(row.get(k) != v for k, v in expected.items()) or row.get("root") is not True
            or type(row.get("archived")) is not bool):
        raise ValueError("unverified_receipt")
    return row["archived"]


def _lookup(host, target, action):
    host.require(target, action)
    archived = _state(target, host.invoke(host.archive_lookup, target))
    host.require(replace(target, archived=archived), action)
    return archived


def _read(host, target, start, limit):
    if type(start) is not int or not 0 <= start < 4000 or type(limit) is not int or not 1 <= limit <= MAX_PAGE:
        raise ValueError("无效的会话范围")
    if _lookup(host, target, "read") != target.archived:
        return unavailable("archive_changed")
    host.require(target, "read")
    receipt = host.invoke(host.archive_turns, target, start, limit)
    if _state(target, [receipt]) != target.archived:
        return unavailable("archive_changed")
    rows = receipt.get("turns")
    if (not isinstance(rows, list) or len(rows) > limit or type(receipt.get("start")) is not int
            or receipt["start"] != start or type(receipt.get("more")) is not bool
            or (not rows and receipt["more"])):
        return unavailable("incomplete_history")
    # An adapter can return a correct page envelope containing a stale turn
    # from another group. Explicit ownership fields must agree on every row.
    owner = dict(cwd=target.project, source=target.source, sessionId=target.session,
                 threadId=target.session, groupId=target.group, taskId=target.task)
    seen, pairs, used = set(), [], 0
    for i, row in enumerate(rows, start):
        if not isinstance(row, dict) or not identifier(row.get("id")) or row["id"] in seen:
            return unavailable("ambiguous_history")
        if (any(row.get(k, v) != v for k, v in owner.items())
                or row.get("archived", target.archived) is not target.archived
                or row.get("root", True) is not True):
            return unavailable("owner_changed")
        seen.add(row["id"])
        pair = _pair(row)
        if pair:
            used += sum(len(v.encode("utf-8")) for v in pair.values())
            if used > MAX_BYTES:
                return unavailable("too_large")
            pairs.append(dict(index=i, **pair))
    if _lookup(host, target, "read") != target.archived:
        return unavailable("archive_changed")
    result = dict(api="ok", archive_state="archived" if target.archived else "active",
                  turns=pairs, skipped=len(rows)-len(pairs),
                  next_start=start+len(rows) if receipt["more"] else None)
    if not pairs:
        result.update(api="unavailable", reason="no_public_turns" if rows else "end_of_history")
    return result


def _check(host, target):
    row = dict(source=target.source, session=target.session, group=target.group, task=target.task,
               archive_state="unknown")
    try:
        archived = _lookup(host, target, "check")
        row.update(api="ok", archive_state="archived" if archived else "active")
    except PermissionError:
        return dict(api="denied", reason="not_authorized")
    except NotImplementedError:
        row["api"] = "unsupported"
    except (ValueError, OSError, RuntimeError):
        row.update(api="unknown", reason="unverified_receipt")
    return row


def inventory(host, project):
    """Every row is an exact grant. No fallback to scanning all session lists."""
    if host is None or host.archive_targets is None:
        return dict(api="unsupported", sessions=[], active=[])
    try:
        targets = host.invoke(host.archive_targets, project)
        if not isinstance(targets, list) or len(targets) > MAX_TARGETS:
            raise ValueError("invalid_target_list")
        for t in targets:
            if not isinstance(t, Target) or t.project != project:
                raise ValueError("wrong_project")
            _validate(t)
        counts = Counter((t.source, t.session) for t in targets)
        if any(count != 1 for count in counts.values()):
            raise ValueError("ambiguous_session")
        sessions = []
        for t in targets:
            row = _check(host, t)
            if row["api"] != "denied":
                sessions.append(row)
        return dict(api="ok", sessions=sessions,
                    active=[r for r in sessions if r["archive_state"] == "active"])
    except (OSError, ValueError, RuntimeError):
        return dict(api="unknown", sessions=[], active=[])


def dispatch(store, host, data):
    project = str(store.project)
    if data.get("project") != project:
        raise ValueError("请切回原生会话所属项目")
    action = data.get("action")
    if action == "inventory" and set(data) == {"project", "action"}:
        return dict(project=project, **inventory(host, project))
    fields = {"project", "action", "source", "session", "task", "group", "archived"}
    if action == "read":
        fields.update(("start", "limit"))
    if action not in ("check", "read") or set(data) - fields:
        raise ValueError("无效的归档核验请求")
    target = Target(project, data.get("source"), data.get("session"), group=data.get("group", ""),
                    task=data.get("task", ""), archived=data.get("archived", False))
    _validate(target)
    result = dict(project=project, archive_state="unknown")
    if host is None:
        return dict(result, api="unsupported")
    if action == "check":
        return dict(result, **_check(host, target))
    try:
        result.update(_read(host, target, data.get("start", 0), data.get("limit", MAX_PAGE)))
    except PermissionError:
        result.update(unavailable("not_authorized"))
    except NotImplementedError:
        result.update(unavailable("unsupported"))
    except (OSError, RuntimeError, ValueError):
        result.update(unavailable("identity_or_history_unverified"))
    return result


def display_lines(result, active_only=False):
    """Omit unverified rows from the active view. Never infer desktop state from CLI."""
    labels = {"active": "活跃", "archived": "已归档", "unknown": "未知"}
    lines = []
    rows = result["active" if active_only else "sessions"]
    for source, name in SOURCES.items():
        matches = [row for row in rows if row["source"] == source]
        if not matches and not active_only and source.startswith("antigravity-"):
            lines.append(name + " · 未知")
        for row in matches:
            key = row["group"] + " / " + row["task"] if source == "workbuddy" else row["session"]
            lines.append(name + " · " + key + " · " + labels[row["archive_state"]])
    return lines
