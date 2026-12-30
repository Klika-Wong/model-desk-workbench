"""#21B/C. Ephemeral fixtures only. No workbench writer, migration or physical deletion."""
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from threading import RLock
from types import MappingProxyType
from uuid import uuid4


@dataclass(frozen=True)
class Record:
    logical: str
    version: int
    source: str
    readers: frozenset[str]
    approval: str | None
    attached: bool = True
    deleted: bool = False
    fixed: bool = False
    retain_until: int = 0
    recovery: bool = False


class Domain:
    """Construct one isolated instance per trusted protection policy."""

    def __init__(self):
        self._lock = RLock()
        self._objects = {}
        self._buckets = {}
        self._records = {}

    def write(self, record, data, *, interrupt=False):
        key = record.logical, record.version
        if type(data) is not bytes or not record.logical or not record.source or record.version < 1:
            raise ValueError("无效样本")
        with self._lock:
            if key in self._records:
                raise ValueError("版本已存在")
            bucket = self._buckets.setdefault((len(data), sha256(data).digest()), [])
            oid = next((oid for oid in bucket if self._objects[oid] == data), None)
            if oid is None:
                oid = uuid4().hex
                self._objects[oid] = data
                bucket.append(oid)
            if interrupt:
                raise InterruptedError()
            self._records[key] = record, oid

    def read(self, key, subject):
        with self._lock:
            if key in self._records:
                record, oid = self._records[key]
                if record.approval and record.attached and not record.deleted and subject in record.readers:
                    return self._objects[oid]
        return None

    def release(self, key, *, revoke=None, detach=False, delete=False):
        with self._lock:
            record, oid = self._records[key]
            self._records[key] = replace(record, readers=record.readers - {revoke},
                                         attached=record.attached and not detach,
                                         deleted=record.deleted or delete), oid

    def reclaimable(self, now, *, policy_allows=False):
        if not policy_allows:
            return 0
        with self._lock:
            required = {oid for record, oid in self._records.values()
                        if (record.attached and not record.deleted) or record.fixed or not record.approval
                        or record.recovery or now < record.retain_until}
            return sum(len(data) for oid, data in self._objects.items() if oid not in required)

    def verify_mapping(self, expected):
        """Read-only comparison of all business identities, bytes, policies and dependencies."""
        with self._lock:
            return (len(expected) == len(self._records)
                    and all(self._records.get((r.logical, r.version), (None,))[0] == r
                            and self._objects[self._records[r.logical, r.version][1]] == body
                            for r, body in expected.items())
                    and len({(r.logical, r.version) for r in expected}) == len(expected))


@dataclass(frozen=True)
class Content:
    body: str
    evidence: str
    start: int
    end: int


@dataclass(frozen=True)
class Decision:
    operation: str
    logical: str
    base: int
    version: int
    source: str
    restored_from: int | None
    actor: str
    approver: str
    reason: str
    pinned: bool
    action: str = "decide-v1"


@dataclass(frozen=True)
class Proposal:
    logical: str
    base: int
    restored_from: int
    source: str
    actor: str
    reason: str


class RecoveryRequired(ValueError):
    pass


class Timeline:
    """One isolated JSONL stream, one current pointer per logical record. No second history."""

    def __init__(self, contents, *, authors, approvers, now):
        self.contents = MappingProxyType(dict(contents))  # immutable publishing versions in this fixture
        self.authors, self.approvers, self.now = authors, approvers, now
        self.invalid_evidence = set()
        self.revoked = set()
        self.must_delete = set()
        self.compatible = True
        self._lock = RLock()
        self._log = b""
        self._prefix = b""
        self._history = {}
        self._operations = {}

    def _usable(self, source):
        content = self.contents.get(source)
        return (content and source not in self.revoked and source not in self.must_delete
                and content.evidence not in self.invalid_evidence
                and content.start <= self.now < content.end)

    @staticmethod
    def _apply(history, operations, decision):
        versions = history.setdefault(decision.logical, [])
        restore = decision.restored_from
        if (decision.action != "decide-v1" or not decision.operation or decision.operation in operations
                or type(decision.base) is not int or type(decision.version) is not int
                or decision.base != len(versions) or decision.version != decision.base + 1
                or not all(isinstance(s, str) and s.strip() for s in
                           (decision.actor, decision.approver, decision.logical, decision.source,
                            decision.reason, decision.operation))
                or type(decision.pinned) is not bool
                or (restore is not None and (type(restore) is not int or not 0 < restore < decision.base
                                             or versions[restore-1].source != decision.source))):
            raise RecoveryRequired("时间线异常，请核对")
        versions.append(decision)
        operations[decision.operation] = decision

    def rebuild(self, *, full=False, interrupt=False):
        with self._lock:
            if not self.compatible or (self._log and not self._log.endswith(b"\n")):
                raise RecoveryRequired("格式不兼容或尾部不完整，请停止写入")
            if not self._log.startswith(self._prefix):
                raise RecoveryRequired("已确认日志被改写")
            delta = self._log[len(self._prefix):].splitlines()
            full = full or len(delta) > 128
            history = {} if full else {key: list(v) for key, v in self._history.items()}
            operations = {} if full else self._operations.copy()
            try:
                for line in self._log.splitlines() if full else delta:
                    self._apply(history, operations, Decision(**json.loads(line)))
            except (TypeError, ValueError, RecursionError) as exc:
                raise RecoveryRequired("无法重放，请停止写入") from exc
            if interrupt:
                raise InterruptedError()
            self._history, self._operations, self._prefix = history, operations, self._log
            return "full" if full else "incremental"

    def propose(self, logical, version, actor, reason):
        with self._lock:
            self.rebuild()
            versions = self._history.get(logical, ())
            if (actor not in self.authors or not reason.strip() or type(version) is not int
                    or not 0 < version < len(versions) or not self._usable(versions[version - 1].source)):
                raise ValueError("不可用")
            return Proposal(logical, len(versions), version, versions[version - 1].source, actor, reason)

    def approve(self, proposal, operation, approver, *, interrupt=None):
        return self.commit(Decision(operation, proposal.logical, proposal.base, proposal.base + 1,
                                    proposal.source, proposal.restored_from, proposal.actor, approver,
                                    proposal.reason, False), interrupt=interrupt)

    def commit(self, decision, *, interrupt=None):
        with self._lock:
            self.rebuild()
            if (decision.actor not in self.authors or decision.approver not in self.approvers
                    or not self._usable(decision.source)):
                raise ValueError("不可用")
            previous = self._operations.get(decision.operation)
            if previous is not None:
                if previous != decision:
                    raise ValueError("操作编号冲突")
                return previous.version
            # Validate against the authoritative head before one complete decision append.
            current = self._history.get(decision.logical, [])
            self._apply({decision.logical: list(current)}, {}, decision)
            if interrupt == "before":
                raise InterruptedError()
            self._log += json.dumps(asdict(decision), separators=(",", ":")).encode() + b"\n"
            if interrupt == "after":
                raise InterruptedError()
            self.rebuild()
            return decision.version

    def projection(self):
        with self._lock:
            self.rebuild()
            active = {key: versions[-1] for key, versions in self._history.items()
                      if self._usable(versions[-1].source)}
            # Recreate only disposable views. A denied head never falls back to history.
            return dict(versions={k: (v.version, v.source) for k, v in active.items()},
                        search={k: self.contents[v.source].body for k, v in active.items()},
                        pinned=sorted(k for k, v in active.items() if v.pinned),
                        count=len(active), cursor=len(self._operations))


def example():
    timeline = Timeline({"first": Content("A", "source-a", 0, 10),
                         "second": Content("B", "source-b", 0, 20)},
                        authors={"editor"}, approvers={"reviewer"}, now=1)
    for base, name in enumerate(("first", "second")):
        timeline.commit(Decision(name, "episode", base, base+1, name, None,
                                 "editor", "reviewer", "publish", True))
    return timeline


if __name__ == "__main__":
    timeline = example()
    before = timeline.projection()
    proposal = timeline.propose("episode", 1, "editor", "revisit choice")
    timeline.approve(proposal, "restore", "reviewer")
    print(json.dumps(dict(fixture=True, before=before, after=timeline.projection()), indent=2))
