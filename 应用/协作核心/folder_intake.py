"""Manual, explicit folder intake. No project selection, setup, discovery or listener."""
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import unicodedata
from uuid import uuid4

from memory_flow import KINDS
from offline_files import bounded_read, identity, inspect_at, opened, project_directory, stamp
from shared_memory import LIMIT, merge_origin, parse_sections

ACTOR = "workbench-intake"
TYPES = {"决策": "decision", "偏好": "preference", "事实": "fact", "教训": "lesson",
         "约定": "agreement", "风险": "risk"}
BLOCKED = {"node_modules", "credentials", "secrets", "keys", "private", "__pycache__",
           "历史记录", "个人知识库", "memory-sources"}


def _name(text):
    return unicodedata.normalize("NFC", text).casefold()


def _safe(part):
    return (part and not part.startswith(".") and part.rstrip(" .") == part
            and _name(part) not in BLOCKED and not any(c in part for c in "/\\:")
            and all(c.isprintable() for c in part))


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Scope:
    """Trusted host snapshot. Changes require a fresh, explicit grant, including removals."""
    project: Path
    registered: tuple[Path, ...]  # includes unavailable projects
    revision: str  # monotone authorization + registry + session generation
    domain: str  # stable project registration / protection domain
    policy: str
    folder: str
    extensions: frozenset[str]
    allow_candidates: bool = False

    def __post_init__(self):
        if (not isinstance(self.registered, tuple) or not isinstance(self.extensions, frozenset)
                or self.project not in self.registered or not self.revision or not self.domain or not self.policy
                or any(not p.is_absolute() or ".." in p.parts for p in self.registered)
                or not self.extensions or not self.extensions <= {".md", ".mdc"}
                or not all(_safe(p) for p in self.folder.split("/"))
                or not self.owned(Path(self.folder))):
            raise ValueError("请核对登记、子目录和类型授权")

    def owned(self, relative):
        # Compare lexically, including offline roots. Do not resolve or stat those roots.
        target = tuple(map(_name, (self.project / relative).parts))
        for root in self.registered:
            parts = tuple(map(_name, root.parts))
            if (root != self.project and len(parts) >= len(self.project.parts)
                    and target[:len(parts)] == parts):
                return False
        return True


@dataclass(frozen=True)
class Choice:
    kind: str = ""
    subject: str = ""
    condition: str = ""
    period: str = ""
    confirm_missing: bool = False


@dataclass(frozen=True)
class Section:
    path: str
    heading: str
    anchor: str
    line: int
    digest: str
    version: tuple

    @property
    def key(self):
        return self.path, self.anchor

    def origin(self):
        return dict(path=self.path, heading=self.heading, anchor=self.anchor, line=self.line,
                    digest=self.digest, file_id=list(self.version[:3]), client=ACTOR)


def _read(parent, relative):
    with opened(parent, relative.name) as fd:
        version = stamp(os.fstat(fd))
        raw = bounded_read(fd, LIMIT)
    if b"\x00" in raw:
        raise ValueError("非文本文件")
    counts = Counter()
    for heading, line, body in parse_sections(raw.decode("utf-8-sig")):
        counts[heading] += 1
        anchor = f"{heading}#{counts[heading]}"
        yield Section(relative.as_posix(), heading, anchor, line, _digest([heading, body]), version), body


def _key(origin):
    return origin["path"], origin["anchor"]


class Receipts:
    """Derive progress from successful events only, including source-only changes."""

    def __init__(self, scope, events):
        self.scope = scope
        self.latest = {}
        self.origins = {}
        self.matches = {}
        self.semantic = {}
        self.kinds = {}
        self.completed = {}
        self.rejected = set()
        for event in events:
            self.apply(event)

    def apply(self, event):
        eid = event["entry_id"]
        if event["type"] == "reject":
            self.rejected.add(eid)
        data = event["payload"]
        if event["actor"] != ACTOR or "intake" not in data:
            return
        info = data["intake"]
        if (info["domain"], info["policy"]) != (self.scope.domain, self.scope.policy):
            return
        self.origins[eid] = data["agent_sources"]
        self.kinds[eid] = event["kind"]
        self.semantic[eid] = info["semantic"]
        if info["action"] == "propose":
            self.matches[info["semantic"]] = eid
        if info["action"] == "retire":
            key = tuple(info["previous"])
            # Keep the old receipt as the expected base, even if A reappears
            # after a failed A -> B submission. The old approval stays retired.
            base, origin, receipt = self.latest[key]
            self.latest[key] = base, dict(origin, retired=True), receipt
            return  # interrupted revision still needs its proposal
        self.completed[info["operation"]] = info["choice"]
        if info["previous"]:
            self.latest.pop(tuple(info["previous"]), None)
        if info["action"] != "missing":
            self.latest[_key(info["origin"])] = (eid, info["origin"], event["event_id"])


@dataclass(frozen=True)
class Change:
    status: str
    section: Section | None
    prior: tuple | None

    def metadata(self, token):
        if self.section:
            path, line = self.section.path, self.section.line
            kind = TYPES.get(self.section.heading.strip())
        else:
            path, line, kind = self.prior[1]["path"], self.prior[1]["line"], None
        return dict(id=token, path=path, line=line, change=self.status, suggestion=kind)


class Intake:
    """Keep the plan private to one host session. Only opaque row IDs leave it."""

    def __init__(self, current, events):
        self.current = current  # live, trusted provider, returns None on revocation or disconnect
        self.events = events  # explicitly authorized read-only event iterator
        self.scope = current()
        if not isinstance(self.scope, Scope):
            raise PermissionError("项目不可用")
        self.plan = {}
        self.root_id = None

    def _check(self, *, writing=False):
        if self.current() != self.scope or (writing and not self.scope.allow_candidates):
            self.plan.clear()
            raise PermissionError("授权已失效，请重新核对范围")

    def _directory(self, stack, relative):
        self._check()
        fd = stack.enter_context(project_directory(self.scope.project))
        if self.root_id is None:
            self.root_id = identity(os.fstat(fd))
        elif identity(os.fstat(fd)) != self.root_id:
            raise PermissionError("项目已变化")
        for part in relative.parts:
            self._check()
            fd = stack.enter_context(opened(fd, part, directory=True))
        return fd

    def _eligible(self, path):
        return (path.is_relative_to(Path(self.scope.folder)) and self.scope.owned(path)
                and all(_safe(part) for part in path.parts)
                and path.suffix.lower() in self.scope.extensions)

    def _walk(self, fd, base, sections, skipped, budget):
        self._check()
        with os.scandir(fd) as children:
            for item in children:
                self._check()
                path = base / item.name
                budget[0] -= 1
                if budget[0] < 0 or len(path.parts) > 40:
                    raise OverflowError("请缩小扫描范围")
                if not _safe(item.name) or not self.scope.owned(path):
                    skipped[path] = "受保护目录或独立项目"
                    continue
                try:
                    info = inspect_at(fd, item.name)
                    if stat.S_ISDIR(info.st_mode):
                        with opened(fd, item.name, directory=True) as child:
                            self._walk(child, path, sections, skipped, budget)
                    elif path.suffix.lower() not in self.scope.extensions:
                        skipped[path] = "未选择此类型"
                    else:
                        self._check()
                        for section, _ in _read(fd, path):
                            if len(sections) >= 5000:
                                raise OverflowError("请缩小扫描范围")
                            sections[section.key] = section
                except UnicodeError:
                    skipped[path] = "编码不支持"
                except ValueError as exc:
                    skipped[path] = str(exc)
                except OSError:
                    self._check()
                    skipped[path] = "不可用或读取时发生变化"

    def cancel(self):
        self.plan.clear()

    def preview(self):
        self.cancel()
        if os.name != "posix":
            return dict(available=False, reason="unsupported_platform", baseline=None, items=[], skipped=[])
        base = Path(self.scope.folder)
        sections, skipped = {}, {}
        try:
            with ExitStack() as stack:
                fd = self._directory(stack, base)
                self._walk(fd, base, sections, skipped, [10000])
            self._check()
            history = Receipts(self.scope, self.events())
            self._check()
        except (OSError, ValueError, OverflowError):
            return dict(available=False, baseline=None, items=[], skipped=[])
        # Incomplete subtrees cannot imply deletion, including a rejected single file.
        def visible(path):
            return self._eligible(path) and not any(p in skipped for p in (path, *path.parents))

        old = {key: row for key, row in history.latest.items() if visible(Path(key[0]))}
        sections = {k: s for k, s in sections.items() if visible(Path(k[0]))}
        changes = self._changes(old, sections)
        self.plan = {uuid4().hex: change for change in changes}
        return dict(available=True, baseline="已接收" if old else "未建立基线",
                    items=[c.metadata(k) for k, c in self.plan.items()],
                    skipped=[dict(path=str(path), reason=reason) for path, reason in sorted(skipped.items())])

    @staticmethod
    def _changes(old, sections):
        missing = old.keys() - sections.keys()
        added = sections.keys() - old.keys()
        rename = {p for p, _ in missing} & {p for p, _ in added}
        previous = defaultdict(list)
        for key in missing:
            origin = old[key][1]
            if not origin.get("retired"):
                previous[tuple(origin["file_id"]), origin["anchor"], origin["digest"]].append(key)
        counts = Counter((s.path, s.heading) for s in sections.values())
        before = Counter((p, row[1]["heading"]) for (p, _), row in old.items())
        for section in sorted(sections.values(), key=lambda s: (s.path, s.line)):
            key = section.key
            prior = old.get(key)
            if prior and not prior[1].get("retired") and prior[1]["digest"] == section.digest:
                continue
            status = "changed" if prior else "added"
            moves = previous[section.version[:3], section.anchor, section.digest]
            group = section.path, section.heading
            if not prior and len(moves) == 1 and section.version[2] is not None:
                prior = old[moves[0]]
                missing.remove(moves[0])
                status = "moved"
            elif ((before[group] and max(counts[group], before[group]) > 1)
                  or (not prior and section.path in rename)):
                status = "review"
            yield Change(status, section, prior)
        for key in sorted(missing):
            origin = old[key][1]
            uncertain = key[0] in rename or before[key[0], origin["heading"]] > 1
            yield Change("review" if uncertain else "missing", None, old[key])

    def _verify(self, change):
        """Reopen selected files only. A missing parent is not proof of deletion."""
        section, prior = change.section, change.prior
        if change.status in ("missing", "moved"):
            path, anchor = _key(prior[1])
            path = Path(path)
            with ExitStack() as stack:
                fd = self._directory(stack, path.parent)
                try:
                    inspect_at(fd, path.name)
                except FileNotFoundError:
                    pass
                else:
                    if section or any(s.anchor == anchor for s, _ in _read(fd, path)):
                        raise ValueError("来源已变化，请重新检查")
        if section:
            path = Path(section.path)
            with ExitStack() as stack:
                fd = self._directory(stack, path.parent)
                for current, body in _read(fd, path):
                    if current == section:
                        return body
            raise ValueError("版本已变化，请重新检查")
        return None

    def submit(self, store, selected):
        """Explicit selected rows only. The caller supplies an already open authorized V6Store."""
        self._check(writing=True)
        if store.project != self.scope.project or not selected:
            raise ValueError("请核对项目与选择")
        for token, choice in selected.items():
            row = self.plan.get(token)
            if not row or row.status == "review" or not isinstance(choice, Choice):
                raise ValueError("请重新核对章节")
            if row.status == "missing" and not choice.confirm_missing:
                raise ValueError("须确认来源缺失")
            if row.status in ("added", "changed") and (
                    choice.kind or TYPES.get(row.section.heading.strip())) not in KINDS:
                raise ValueError("请明确选择合法类型")
        result = dict(proposed=0, sources=0, duplicate=0)
        with store.connect(write=True):
            self._check(writing=True)
            memory = store.memory
            history = Receipts(self.scope, memory._load_events())
            for token, choice in selected.items():
                self._check(writing=True)
                change = self.plan[token]
                spec = _digest(vars(choice))
                if token in history.completed:
                    if history.completed[token] != spec:
                        raise ValueError("重复操作的选择不一致")
                    result["duplicate"] += 1
                    continue
                section, prior = change.section, change.prior
                latest = history.latest.get(_key(prior[1])) if prior else None
                if ((prior and (not latest or latest[2] != prior[2]))
                        or (section and change.status in ("added", "moved") and section.key in history.latest)):
                    raise ValueError("接收基版已变化，请重新检查")
                body = self._verify(change)
                result[self._record(memory, history, token, spec, change, choice, body)] += 1
        return result

    def _record(self, memory, history, token, spec, change, choice, body):
        section, prior = change.section, change.prior
        previous = list(_key(prior[1])) if prior else None

        def append(eid, kind, action, sources, semantic, *, proposal=None):
            info = dict(domain=self.scope.domain, policy=self.scope.policy, action=action,
                        operation=token, choice=spec, previous=previous, semantic=semantic,
                        previous_entry=prior[0] if prior else None,
                        origin=section.origin() if section else None)
            payload = dict(proposal or {}, agent_sources=sources, intake=info)
            if prior and proposal:
                payload["previous_import"] = prior[0]
            self._check(writing=True)
            event = memory.append_event(ACTOR, "propose" if proposal else "source", kind,
                                        payload, entry_id=eid,
                                        evidence={"intake_sources_v1": len(sources)})
            history.apply(event)

        if prior:
            old = prior[0]
            sources = history.origins[old]
            remaining = [s for s in sources if list(_key(s)) != previous]
            old_semantic = history.semantic[old]
            if change.status in ("missing", "moved"):
                if section:
                    remaining = merge_origin(remaining, section.origin())
                append(old, history.kinds[old], change.status, remaining, old_semantic)
                return "sources"
            if len(remaining) < len(sources):
                # Withdraw only this basis. If interrupted, the receipt still points at the
                # old baseline and replay skips this event before retrying the proposal.
                append(old, history.kinds[old], "retire", remaining, old_semantic)
                body = self._verify(change)

        title = section.heading or Path(section.path).stem
        kind = choice.kind or TYPES[section.heading.strip()]
        context = [choice.subject, choice.condition, choice.period]
        semantic = _digest([title, section.digest, kind, context])
        match = history.matches.get(semantic)
        # A changed section can converge on another source's current entry.
        # Empty origins represent retired history: A -> B -> A needs fresh review.
        if match and (match in history.rejected or history.origins[match]):
            append(match, kind, "merge", merge_origin(history.origins[match], section.origin()), semantic)
            return "sources"
        append("intake-" + uuid4().hex, kind, "propose", [section.origin()], semantic,
               proposal=dict(title=title, body=body, intake_context=context))
        return "proposed"


if __name__ == "__main__":
    # Only the bundled fixture is exposed on the command line.
    project = Path(__file__).absolute().parents[2] / "docs" / "intake-fixture"
    scope = Scope(project, (project,), "1", "fixture", "local", "notes", frozenset({".md", ".mdc"}))
    print(json.dumps(Intake(lambda: scope, lambda: ()).preview(), ensure_ascii=False, indent=2))
