"""#19. Synthetic, source-side contract only. No paths are opened or persisted."""
from dataclasses import dataclass
from pathlib import PurePosixPath
from threading import RLock
from uuid import uuid4


@dataclass(frozen=True)
class Registration:
    project: str
    generation: int
    # Attested physical path in the fixture registry, never a sidebar label.
    physical: PurePosixPath

    def valid(self):
        return (bool(self.project) and type(self.generation) is int and self.generation > 0
                and self.physical.is_absolute() and ".." not in self.physical.parts)


@dataclass(frozen=True)
class Request:
    target: Registration
    subject: str  # authenticated principal supplied by the host, never a client name
    action: str = "view"
    purpose: str = "controlled-reader"


@dataclass(frozen=True)
class Relation:
    source: Registration
    entry: str
    target: Registration
    version: int | None  # None means follow, only after explicit choice


@dataclass(frozen=True)
class Release:
    body: str
    start: int
    end: int
    approver: str


class Source:
    """One original logical item. All authoritative state lives on the source side."""

    def __init__(self, owner, entry, clock):
        if not owner.valid() or not entry or not isinstance(entry, str):
            raise ValueError("需要已登记的原始条目")
        self.owner, self.entry, self.clock = owner, entry, clock
        self._lock = RLock()
        self._registry = {owner.project: owner}
        self._outages = set()
        self._readers = set()
        self._shares = set()
        self._releases = {}
        self._operations = {}
        self._links = {}
        self._controllers = {}
        self._head = self._epoch = 0
        self._deleted = False
        self._enabled = self._following = False

    def configure(self, *, enabled, following=False):
        with self._lock:
            self._enabled, self._following = enabled, following
            self._epoch += 1

    def register(self, identity):
        if not identity.valid():
            raise ValueError("需要可靠身份")
        with self._lock:
            # Re-use of the same path evicts the previous registration.
            for key, old in list(self._registry.items()):
                if old.physical == identity.physical or key == identity.project:
                    if old != identity:
                        del self._registry[key]
                        self._readers = {r for r in self._readers if r.target != old}
                        self._shares = {(r, v) for r, v in self._shares
                                        if old != self.owner and r.target != old}
            self._registry[identity.project] = identity
            self._epoch += 1

    def online(self, project, available):
        with self._lock:
            (self._outages.discard if available else self._outages.add)(project)
            self._epoch += 1

    def _present(self, project):
        return self._registry.get(project.project) == project and project not in self._outages

    def publish(self, operation, expected, release):
        """Fixture of an already approved original, never a reference or a draft."""
        with self._lock:
            if (not operation or not isinstance(release, Release) or not release.approver
                    or not isinstance(release.body, str) or not release.body
                    or release.start >= release.end or type(expected) is not int
                    or not self._present(self.owner) or self._deleted):
                raise ValueError("无法发布")
            prior = self._operations.get(operation)
            if prior:
                if prior[:2] != (expected, release):
                    raise ValueError("操作编号冲突")
                return prior[2]
            if self._head != expected:
                raise ValueError("请核对发布基版")
            self._head += 1
            self._releases[self._head] = release
            self._operations[operation] = expected, release, self._head
            self._epoch += 1
            return self._head

    def delete(self, deleted=True):
        with self._lock:
            self._deleted = deleted
            self._shares.clear()  # restoring bytes never restores approval
            self._epoch += 1

    def _direct(self, request):
        return (request.subject and request.action == "view" and request.purpose == "controlled-reader"
                and self._present(self.owner) and self._present(request.target)
                and request.target.physical.parent == self.owner.physical
                and request.target.project != self.owner.project and not self._deleted)

    def permit_reader(self, request, allow=True):
        with self._lock:
            if allow and not self._direct(request):
                return False
            (self._readers.add if allow else self._readers.discard)(request)
            self._epoch += 1
            return True

    def share(self, request, version, allow=True):
        with self._lock:
            if allow:
                if not self._direct(request) or type(version) is not int or version not in self._releases:
                    return False
                self._shares.add((request, version))
            elif version is None:
                self._shares = {(r, v) for r, v in self._shares if r != request}
            else:
                self._shares.discard((request, version))
            self._epoch += 1
            return True

    def _resolve(self, link, request):
        if (not self._enabled or not link or link.source != self.owner or link.entry != self.entry
                or request.target != link.target or not self._direct(request)
                or request not in self._readers):
            return None
        version = link.version
        if version is None:
            if not self._following:
                return None
            version = self._head  # no search backwards, even when the latest is unavailable
        if type(version) is not int or (request, version) not in self._shares:
            return None
        release = self._releases.get(version)
        if release and release.start <= self.clock() < release.end:
            return release
        return None

    def attach(self, request, *, version):
        with self._lock:
            link = Relation(self.owner, self.entry, request.target, version)
            if not self._resolve(link, request):
                return None
            key = uuid4().hex
            self._links[key] = link
            self._controllers[key] = request.subject
            return key

    def detach(self, key, request):
        with self._lock:
            link = self._links.get(key)
            # Local removal belongs to the attaching principal, independent of
            # controlled-view grants, source availability and later reauthorization.
            if (link and link.target == request.target and self._present(request.target)
                    and self._controllers[key] == request.subject):
                del self._controllers[key]
                del self._links[key]
                self._epoch += 1

    def view(self, key, request, *, during=None):
        """One controlled delivery. All failures return the same opaque result."""
        with self._lock:
            epoch = self._epoch
            release = self._resolve(self._links.get(key), request)
            if release is None:
                return None
        if during:  # simulate work between authorization and delivery
            during()
        with self._lock:
            if epoch == self._epoch and self._resolve(self._links.get(key), request) is release:
                return release.body
        return None


def example():
    a = Registration("A", 1, PurePosixPath("/fixture"))
    b = Registration("B", 1, a.physical / "episode")
    request = Request(b, "principal-b")
    source = Source(a, "rule", lambda: 1)
    source.register(b)
    source.configure(enabled=True, following=True)
    source.publish("publish-1", 0, Release("v1", 1, 5, "reviewer"))
    source.permit_reader(request)
    source.share(request, 1)
    return source, request


if __name__ == "__main__":
    import json

    source, request = example()
    fixed, follow = (source.attach(request, version=v) for v in (1, None))

    def status():
        return [source.view(key, request) or "不可用" for key in (fixed, follow)]

    report = {"fixture": True, "columns": ["fixed", "follow"], "v1": status()}
    source.publish("publish-2", 1, Release("v2", 1, 5, "reviewer"))
    source.share(request, 2)
    report["v2"] = status()
    source.share(request, 2, False)
    report["revoke_v2"] = status()
    source.share(request, None, False)
    report["revoke_all"] = status()
    print(json.dumps(report, ensure_ascii=False, indent=2))
