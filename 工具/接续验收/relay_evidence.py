"""Validate synthetic, sanitized hop evidence without opening a client."""
from dataclasses import dataclass
import re

from relay_fixtures import ALPHA


@dataclass(frozen=True)
class Hop:
    source: str
    target: str
    chat: str
    previous: str
    marker: str
    anchor: str = "继续"
    title: str = ALPHA["title"]
    workspace: str = ALPHA["workspace"]
    status: str = "complete"
    captured: bool = True
    approved_once: bool = True
    attempts: int = 1
    confirmations: int = 1
    elapsed_ms: int = 10
    client_version: str = "fixture"
    channel: str = "offline"
    restarted: bool = False
    empty_chat: bool = True
    manual_patch: bool = False


def valid_id(value):
    """The synthetic chats and markers use unpadded ASCII tokens."""
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value) is not None


def check_hop(row, pair, previous, anchor, chats, markers):
    if row.channel != "offline":
        return "wrong_evidence_channel"
    if row.status != "complete" or row.captured is not True:
        return "unconfirmed_outcome"
    if row.approved_once is not True or type(row.attempts) is not int or row.attempts != 1:
        return "authorization_or_replay"
    if row.empty_chat is not True or row.manual_patch is not False or row.anchor != anchor:
        return "not_a_blank_handoff"
    if (row.source, row.target) != pair or (row.title, row.workspace) != (ALPHA["title"], ALPHA["workspace"]):
        return "binding_mismatch"
    if (not all(map(valid_id, (row.chat, row.previous, row.marker)))
            or not isinstance(row.client_version, str) or not row.client_version.strip()):
        return "missing_identity_or_version"
    if row.chat in chats or row.previous != previous or row.marker in markers:
        return "stale_or_repeated"
    if (type(row.elapsed_ms) is not int or row.elapsed_ms < 0
            or type(row.confirmations) is not int or row.confirmations != 1):
        return "missing_measurement"
    return None


def check_chain(rows, pairs, initial, *, anchor="继续", restart=False):
    """Stop on the first break. No completion evidence can be inferred for the tail."""
    if not valid_id(initial):
        return dict(evidence="offline", consecutive=0, remaining=len(pairs),
                    failure="invalid_initial_marker", passed=False, native_verified=0)
    markers, chats = {initial}, set()
    previous = initial
    failure = None
    for i, pair in enumerate(pairs):
        if i >= len(rows):
            failure = "missing_receipt"
            break
        current = rows[i]
        if i == 0 and restart and current.restarted is not True:
            failure = "missing_restart"
            break
        failure = check_hop(current, pair, previous, anchor, chats, markers)
        if failure:
            break
        previous = current.marker
        markers.add(previous)
        chats.add(current.chat)
    if not failure and len(rows) > len(pairs):
        failure = "unexpected_extra_attempt"
    return dict(evidence="offline", consecutive=len(chats), remaining=len(pairs) - len(chats),
                failure=failure, passed=bool(pairs) and failure is None, native_verified=0)
