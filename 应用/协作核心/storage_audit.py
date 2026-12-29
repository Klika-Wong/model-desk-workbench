"""#21A. Read-only inventory of explicitly approved managed memory files on macOS."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from offline_files import Changed, bounded_read, identity, inspect_at, opened, project_directory, stamp

TREES = {"events": "events", "bodies": "bodies", ".git": "git", "snapshots": "snapshots"}
FILES = {name: "metadata" for name in ("settings.json", "grants.json", "cursors.json")}
for db in ("writer.sqlite3", "index.sqlite3"):
    FILES[db] = "index" if db.startswith("index") else "auxiliary"
    for suffix in ("-wal", "-shm", "-journal"):
        FILES[db + suffix] = "auxiliary"
GROUPS = frozenset(TREES.values()) | frozenset(FILES.values())


@dataclass(frozen=True)
class Authorization:
    project: Path
    revision: str
    groups: frozenset[str]
    # Only enable content analysis for a known single protection domain.
    body_domain: str | None = None


@dataclass(frozen=True)
class Basis:
    scope: str
    retention: str
    cutoff: str
    groups: frozenset[str] = GROUPS


def compare(before, after, *, before_basis, after_basis, peak=None):
    """Inputs are measured stable allocated bytes or None. No extrapolation."""
    for amount in (before, after, peak):
        if amount is not None and (type(amount) is not int or amount < 0):
            raise ValueError("需要非负字节数")
    if (not isinstance(before_basis, Basis) or before_basis != after_basis
            or not all(vars(before_basis).values())):
        raise ValueError("请统一项目范围、保留期和统计时点")
    if peak is not None and peak < max(before or 0, after or 0):
        raise ValueError("最高总量不能小于稳定期占用")
    net = None if before is None or after is None else before - after
    return dict(before=before, after=after, net_saved=net,
                fraction=net / before if before and net is not None else None,
                peak=peak, extra_peak=peak - before if peak is not None and before is not None else None)


class Bodies:
    """Bounded, byte-exact logical analysis, never an estimate of disk savings."""

    def __init__(self, domain):
        self.domain = domain
        self.policy = None
        self.unique = {}
        self.embedded = self.duplicate = self.retained = 0
        self.complete = True

    def add(self, data, *, embedded):
        if embedded:
            self.embedded += len(data)
        key = len(data), sha256(data).digest()
        matches = self.unique.setdefault(key, [])
        if data in matches:
            self.duplicate += len(data)
        else:
            self.retained += len(data)
            if self.retained > 8 * 1024 * 1024 or len(self.unique) > 20000:
                raise ValueError("分析样本过大")
            matches.append(data)

    def analyze(self, parent, name, group):
        if not self.complete:
            return
        try:
            with opened(parent, name) as fd:
                if group == "bodies":
                    self.add(bounded_read(fd, 1024 * 1024), embedded=False)
                    return
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    while line := stream.readline(2 * 1024 * 1024 + 1):
                        if not line.endswith(b"\n") or len(line) > 2 * 1024 * 1024:
                            raise ValueError("日志不完整或超限")
                        payload = json.loads(line)["payload"]
                        if "intake" in payload:
                            info = payload["intake"]
                            if info["domain"] != self.domain or (
                                    self.policy is not None and info["policy"] != self.policy):
                                raise ValueError("保护域不一致")
                            self.policy = info["policy"]
                        for key in ("body", "content", "text"):
                            if payload.get(key) is not None:
                                self.add(payload[key].encode("utf-8"), embedded=True)
                                break
        except Changed:
            raise
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
            self.complete = False


class _Sample:
    def __init__(self, current, grant, bodies=None):
        self.current, self.grant, self.bodies = current, grant, bodies
        self.manifest = {}
        self.unknown = set()
        self.seen = set()
        self.totals = {group: dict(files=0, logical=0, allocated=0) for group in grant.groups}

    def check(self):
        if self.current() != self.grant:
            raise PermissionError("授权已失效")

    def file(self, fd, name, group, info):
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("非常规受管文件")
        node = identity(info)
        if node in self.seen:
            return
        self.seen.add(node)
        item = self.totals[group]
        item["files"] += 1
        item["logical"] += info.st_size
        if not hasattr(info, "st_blocks"):
            item["allocated"] = None
        elif item["allocated"] is not None:
            item["allocated"] += info.st_blocks * 512
        if self.bodies and group in ("events", "bodies"):
            self.check()
            self.bodies.analyze(fd, name, group)

    def visit(self, parent, name, prefix, group, *, tree=False, optional=False):
        self.check()
        path = prefix + (name,)
        if len(path) > 48 or len(self.manifest) >= 30000:
            raise OverflowError("请缩小盘点范围")
        try:
            info = inspect_at(parent, name)
        except FileNotFoundError:
            if not optional:
                raise
            return
        self.manifest[path] = (stamp(info), getattr(info, "st_blocks", None))
        if tree or (prefix and stat.S_ISDIR(info.st_mode) and group in ("git", "snapshots", "bodies")):
            with opened(parent, name, directory=True) as fd:
                self.check()
                with os.scandir(fd) as children:
                    for child in children:
                        if group != "events" or child.name.endswith(".jsonl"):
                            self.visit(fd, child.name, path, group)
        else:
            self.file(parent, name, group, info)

    def collect(self, directory):
        self.check()
        with project_directory(self.grant.project) as project:
            self.manifest[()] = identity(os.fstat(project))
            try:
                inspect_at(project, directory)
            except FileNotFoundError:
                return "未初始化"
            with opened(project, directory, directory=True) as fd:
                self.manifest[(directory,)] = stamp(os.fstat(fd))
                for name, group in {**TREES, **FILES}.items():
                    if group not in self.grant.groups:
                        continue
                    try:
                        self.visit(fd, name, (), group, tree=name in TREES, optional=True)
                    except (Changed, FileNotFoundError):
                        raise Changed("测量时发生变化") from None
                    except (OSError, ValueError):
                        self.check()
                        self.unknown.add(group)
        self.check()
        return "未知" if self.unknown else "已测量"


def audit(current, *, between=None, _directory=".workbench-memory"):
    """current returns a live, trusted authorization or None. No storage constructors."""
    grant = current()
    unavailable = dict(status="未知", groups={}, logical=None, allocated=None,
                       embedded_utf8=None, logical_duplicates=None, estimated_reclaimable=None,
                       external_sources=None, referenced_images=None, migration_peak=None)
    if (not isinstance(grant, Authorization) or not grant.revision
            or not isinstance(grant.groups, frozenset) or not grant.groups
            or not grant.groups <= GROUPS):
        return unavailable
    bodies = Bodies(grant.body_domain) if grant.body_domain and grant.groups & {"events", "bodies"} else None
    first, second = _Sample(current, grant, bodies), _Sample(current, grant)
    try:
        status = first.collect(_directory)
        if between:
            between()
        repeat = second.collect(_directory)
        second.check()
    except Changed:
        return dict(unavailable, status="请重测")
    except (OSError, ValueError, OverflowError):
        return unavailable
    if (status != repeat or first.manifest != second.manifest or first.unknown != second.unknown):
        return dict(unavailable, status="请重测")
    if status == "未初始化":
        return dict(unavailable, status=status)
    groups = {k: None if k in first.unknown else v for k, v in sorted(first.totals.items())}
    report = dict(unavailable, status=status, groups=groups)
    for field in ("allocated", "logical"):
        if all(item and item[field] is not None for item in groups.values()):
            report[field] = sum(item[field] for item in groups.values())
    if bodies and bodies.complete and not first.unknown.intersection({"events", "bodies"}):
        if "events" in grant.groups:
            report["embedded_utf8"] = bodies.embedded
        report["logical_duplicates"] = bodies.duplicate
    return report


if __name__ == "__main__":
    project = Path(__file__).absolute().parents[2] / "docs" / "storage-fixture"
    permit = Authorization(project, "fixture", GROUPS, "sample")
    report = audit(lambda: permit, _directory="memory")
    basis = Basis("sample", "30d", "cutoff")
    report["synthetic_comparison"] = compare(60 << 20, 62 << 20, before_basis=basis, after_basis=basis)
    print(json.dumps(report, ensure_ascii=False, indent=2))
