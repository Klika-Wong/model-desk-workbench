"""Local review contract. No live authority provider, API, client-supplied grants or cache."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from uuid import uuid4


DENIED = "缺少当前接收方或操作授权，或资料已变化。请重新预览。"


@dataclass(frozen=True)
class Scope:
    project: str
    registration: str
    epoch: int
    subject: str
    recipient: str
    purpose: str
    selection_revision: int
    selection: tuple[str, ...]
    task: tuple[str, int] | None
    next_step: str = field(repr=False)


@dataclass(frozen=True)
class Grant:
    project: str
    registration: str
    subject: str
    recipient: str
    purpose: str
    source: str
    version: int
    revision: int
    expires: float
    read: bool = False
    share: bool = False
    unrestricted_copy: bool = False
    original: bool = False


@dataclass(frozen=True)
class Source:
    id: str
    project: str
    version: int
    title: str = field(repr=False)
    role: str
    stage: str
    domain: str
    evidence_revision: int
    evidence_valid: bool
    expires: float
    grant: Grant | None
    identity: str = ""
    digest: str = ""
    adopted_digest: str = ""
    adopted_identity: str = ""
    mark_revision: int = 0


@dataclass(frozen=True)
class Snapshot:
    """Produced only by the trusted host. All revisions must be monotone, including revocations."""
    scope: Scope
    title: str = field(repr=False)
    authorization_revision: int
    expires: float
    sources: tuple[Source, ...] = field(repr=False)


@dataclass(frozen=True)
class Checked:
    session: str
    action: str
    snapshot: Snapshot = field(repr=False)


def _positive(value):
    return type(value) is int and value > 0


def _live(deadline, now):
    return type(deadline) in (int, float) and now < deadline < float("inf")


def _granted(row, scope, action, now):
    grant = row.grant
    if (not grant or grant.read is not True or grant.share is not True
            or not _positive(grant.revision) or not _live(grant.expires, now)
            or (grant.project, grant.registration, grant.subject, grant.recipient, grant.purpose,
                grant.source, grant.version) != (scope.project, scope.registration, scope.subject,
                                                scope.recipient, scope.purpose, row.id, row.version)
            or row.project != scope.project or row.domain != "local" or not _positive(row.version)
            or not _positive(row.evidence_revision) or row.evidence_valid is not True
            or not _live(row.expires, now) or not row.title):
        return False
    if action == "copy" and grant.unrestricted_copy is not True:
        return False
    if action == "original" and grant.original is not True:
        return False
    if row.role == "设定":
        return action != "original" and row.stage == "active"
    return (row.role in ("服装", "场景") and row.stage == "已采用" and _positive(row.mark_revision)
            and bool(row.identity) and row.identity == row.adopted_identity
            and bool(re.fullmatch("[0-9a-f]{64}", row.digest)) and row.digest == row.adopted_digest)


class ReviewGate:
    """Resolvers belong to the local host, never the caller. By default all actions fail closed."""

    def __init__(self, resolve=None, *, clock=time.time):
        self._resolve = resolve
        self._clock = clock
        self._session = uuid4().hex

    def check(self, action):
        if self._resolve is None or action not in ("preview", "copy", "original"):
            raise PermissionError(DENIED)
        try:
            live = self._resolve()
            scope = live.scope
            now = self._clock()
            if (not all(isinstance(v, str) and v.strip() for v in (
                    scope.project, scope.registration, scope.subject, scope.recipient, scope.purpose, live.title))
                    or type(scope.epoch) is not int or scope.epoch < 0
                    or not _positive(scope.selection_revision) or not _positive(live.authorization_revision)
                    or not _live(live.expires, now) or not scope.selection
                    or type(scope.selection) is not tuple
                    or len(set(scope.selection)) != len(scope.selection)
                    or (scope.task is not None and (type(scope.task) is not tuple or len(scope.task) != 2
                        or not scope.task[0] or not _positive(scope.task[1])))):
                raise PermissionError(DENIED)
            index = {row.id: row for row in live.sources}
            rows = tuple(index[key] for key in scope.selection)
            if (len(index) != len(live.sources)
                    or any(not row.id or not _granted(row, scope, action, now) for row in rows)):
                raise PermissionError(DENIED)
            roles = [row.role for row in rows if row.role != "设定"]
            if len(set(roles)) != len(roles):
                raise PermissionError(DENIED)
            # Retain only checked sources, in the order the owner reviewed.
            return Checked(self._session, action, Snapshot(scope, live.title, live.authorization_revision,
                                                           live.expires, rows))
        except Exception:
            # A provider may return a restricted path or body in a diagnostic.
            raise PermissionError(DENIED) from None

    def current(self, checked):
        try:
            return self.check(checked.action) == checked
        except PermissionError:
            return False

    def preview(self):
        try:
            checked = self.check("preview")
        except PermissionError:
            return dict(items=[], reason=DENIED)
        view = checked.snapshot
        return dict(title=view.title, next_step=view.scope.next_step,
                    items=[dict(title=row.title, role=row.role, version=row.version) for row in view.sources])
