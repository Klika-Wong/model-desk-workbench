"""Bounded public-turn projection over an authorized App Server, never a client database."""
from __future__ import annotations

from dataclasses import replace

from native_sessions import ThreadNotFound, identifier, lookup, thread_identity, valid_reply

MAX_PAGE = 20
MAX_BYTES = 192 * 1024


def _pair(turn):
    """No fallback to raw model inputs, reasoning, hook prompts or tool output."""
    if (not valid_reply(turn) or turn.get("status") != "completed"
            or turn.get("moderation") is not None
            or turn.get("itemsView") != "full" or turn.get("rootTurnId") not in (None, turn["id"])):
        return None
    question = answer = None
    if not isinstance(turn.get("items"), list):
        return None
    for item in turn["items"]:
        if not isinstance(item, dict):
            return None
        if item.get("type") == "userMessage":
            if (not valid_reply(item) or question is not None or answer is not None
                    or item.get("moderation") is not None):
                return None  # Multiple prompts in one turn cannot be attributed safely.
            blocks = item.get("content")
            if (not isinstance(blocks, list) or not all(
                    valid_reply(b) and b.get("type") == "text" and isinstance(b.get("text"), str)
                    and b.get("moderation") is None
                    for b in blocks)):
                return None
            question = "".join(b["text"] for b in blocks)
        elif item.get("type") == "agentMessage" and item.get("phase") == "final_answer":
            if (not valid_reply(item) or question is None or answer is not None
                    or item.get("moderation") is not None):
                return None
            answer = item.get("text")
    if not question or not question.strip() or not isinstance(answer, str) or not answer.strip():
        return None
    return dict(question=question, answer=answer)


def unavailable(reason):
    return dict(api="unavailable", reason=reason, turns=[])


def read_turns(host, target, *, start=0, limit=MAX_PAGE):
    """Use identical typed userMessage items for ordinary and desktop-created root threads."""
    if (target.source != "codex" or type(start) is not int or not 0 <= start < 4000
            or type(limit) is not int or not 1 <= limit <= MAX_PAGE):
        raise ValueError("无效的会话范围")
    try:
        try:
            owner = thread_identity(lookup(host, target, "read", archived=target.archived))
        except ThreadNotFound:
            if target.archived:
                return unavailable("source_missing")
            # Metadata only. Never fall through to reading archived text on a default request.
            historical = replace(target, archived=True)
            try:
                lookup(host, historical, "check", archived=True)
            except ThreadNotFound:
                return unavailable("source_missing")
            host.require(historical, "check")
            return dict(unavailable("archived"), archive_state="archived")
        seen, cursors, turns = set(), set(), []
        cursor = None
        used = skipped = 0
        for _ in range(200):
            take = min(MAX_PAGE, start + limit - len(seen))
            page = host.call(target, "read", "thread/turns/list", threadId=target.session,
                             sortDirection="asc", itemsView="full", limit=take, cursor=cursor)
            def belongs(row):
                return (row.get("threadId", target.session) == target.session
                        and row.get("sessionId", owner[2]) == owner[2]
                        and row.get("cwd", target.project) == target.project
                        and row.get("projectId", owner[3]) == owner[3]
                        and row.get("archived", target.archived) is target.archived)

            if not belongs(page):
                return unavailable("owner_changed")
            rows = page.get("data")
            if not isinstance(rows, list) or len(rows) > take:
                return unavailable("incomplete_history")
            for turn in rows:
                if not isinstance(turn, dict) or not identifier(turn.get("id")) or turn["id"] in seen:
                    return unavailable("ambiguous_history")
                if not belongs(turn):
                    return unavailable("owner_changed")
                index = len(seen)
                seen.add(turn["id"])
                if index < start:
                    continue
                pair = _pair(turn)
                if pair is None:
                    skipped += 1
                    continue
                used += sum(len(value.encode("utf-8")) for value in pair.values())
                if used > MAX_BYTES:
                    return unavailable("too_large")
                turns.append(dict(index=index, **pair))
            cursor = page.get("nextCursor")
            if cursor is None:
                break
            if not isinstance(cursor, str) or not cursor or cursor in cursors or not rows:
                return unavailable("incomplete_history")
            cursors.add(cursor)
            if len(seen) == start + limit:
                break
        else:
            return unavailable("page_limit")
        after = lookup(host, target, "read", archived=target.archived)
        if owner != thread_identity(after):
            return unavailable("owner_changed")
        host.require(target, "read")
    except ThreadNotFound:
        # An exact match at entry disappeared from the authorized archive scope.
        # Never widen the second lookup or keep content from the old scope.
        return unavailable("source_missing")
    except PermissionError:
        return unavailable("not_authorized")
    except NotImplementedError:
        return unavailable("unsupported")
    except (OSError, ValueError, RuntimeError):
        return unavailable("identity_or_history_unverified")
    result = dict(api="ok", turns=turns, skipped=skipped, next_start=len(seen) if cursor else None,
                  archive_state="archived" if target.archived else "active")
    if not turns:
        result.update(api="unavailable", reason="no_public_turns" if skipped else "end_of_history")
    return result
