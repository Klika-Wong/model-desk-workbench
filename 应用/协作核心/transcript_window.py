"""Window over an append-only ACP transcript. Existing full and tool views stay intact."""
import hashlib
import json
import re

MAX_ROWS = 24
SOFT_CHARS = 96 * 1024


def _index(value, total):
    if not isinstance(value, str) or not 1 <= len(value) <= 12 or not value.isascii() or not value.isdecimal():
        raise ValueError("无效的对话位置")
    result = int(value)
    if result > total:
        raise ValueError("无效的对话位置")
    return result


def transcript_window(state, history_id, query):
    """Caller owns the chat lock. Cut at message boundaries so saves always receive full text."""
    rows = state["messages"]
    total = len(rows)
    if "before" in query and "after" in query:
        raise ValueError("无效的对话位置")
    # A replaced connection must never reuse an old cursor or a stale browser cache.
    same = query.get("history_id") == history_id
    forward = same and "after" in query
    pivot = _index(query["after"], total) if forward else (
        _index(query["before"], total) if same and "before" in query else total)
    start = end = pivot
    # A forward page can be shorter than a backward page ending at the same row.
    # Preserve its lower bound on a poll, but let a new live tail advance normally.
    floor = 0
    version = query.get("version")
    if same and not forward and isinstance(version, str):
        span = re.fullmatch(r"([0-9]{1,12})-([0-9]{1,12})-[0-9a-f]{32}", version)
        if span and int(span[2]) == pivot and int(span[1]) < pivot:
            floor = int(span[1])
    size = 0
    while end - start < MAX_ROWS and (end < total if forward else start > floor):
        row = rows[end if forward else start - 1]
        chars = len(row.get("text") or "") + len(row.get("detail") or "")
        if end > start and size + chars > SOFT_CHARS:
            break
        size += chars
        if forward:
            end += 1
        else:
            start -= 1
    window = rows[start:end]
    # Tool status and contents can change in place, including edits of equal length.
    fingerprint = hashlib.blake2s(digest_size=16)
    for row in window:
        fingerprint.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
    version = f"{start}-{end}-{fingerprint.hexdigest()}"
    unchanged = same and query.get("version") == version
    return dict(state, messages=[] if unchanged else window, history=dict(
        id=history_id, start=start, end=end, total=total, version=version, unchanged=unchanged))
