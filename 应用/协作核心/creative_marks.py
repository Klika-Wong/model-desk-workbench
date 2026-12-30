"""Owner-local adoption metadata. No recipient visibility or outbound authority."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import unicodedata
from uuid import uuid4

from creative_image import Image, inspect_file
from memory_flow import _unlinked
from v6_store import dumps
import workspace_catalog as catalog
from worktree_runner import load_workspace_roots


class Conflict(ValueError):
    """The caller must keep its candidate and ask for a fresh review."""


@dataclass(frozen=True)
class Review:
    project: str
    role: str
    image: Image
    revision: int
    state: str
    replaces: bool
    operation: str


def _canonical(value):
    # Case and composition aliases on the default macOS filesystem must not
    # circumvent library, mount or nested-project exclusions.
    return unicodedata.normalize("NFD", str(value)).casefold()


def _group(db, key):
    row = db.execute("SELECT data FROM v6_kv WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else dict(revision=0, marks={})


class OwnerMarks:
    """Bind to a trusted, pinned local store. Do not take these objects from a request."""

    def __init__(self, home, store, library):
        self.home, self.store, self.library = Path(home), store, library
        self.project = store.project
        self.binding = self._binding()

    def _binding(self):
        _unlinked(self.project)
        stat = self.project.stat()
        return hashlib.sha256(dumps([str(self.project), stat.st_dev, stat.st_ino,
                                     stat.st_birthtime]).encode()).hexdigest()

    def _key(self, role):
        if role not in ("服装", "场景"):
            raise ValueError("请选择服装或场景用途")
        return "creative.marks.v1:" + self.binding + ":" + role

    def _check(self, relative):
        if (not isinstance(relative, str) or "\\" in relative or ":" in relative or "\x00" in relative
                or any(part in ("", ".", "..") for part in relative.split("/"))):
            raise ValueError("请从当前项目选择图片")
        path = self.project / relative
        if (path.suffix.lower() not in (".png", ".jpg", ".jpeg") or not catalog.category(path)
                or not all(catalog.visible_dir(part) for part in Path(relative).parts[:-1])):
            raise ValueError("只支持项目目录中可见的 PNG 或 JPEG")
        _unlinked(path)
        if self.store.project != self.project or self._binding() != self.binding:
            raise Conflict("项目已切换，请重新选择")
        registered = [Path(item["path"]) for item in load_workspace_roots(
            self.home, include_unavailable=True, for_update=True)]
        if self.project not in registered:
            raise Conflict("当前项目未登记")
        roots, _ = catalog.locations(self.home, self.store, self.library)
        excluded = [root for key, (_, root) in roots.items() if key != "project"]
        excluded.extend(root for root in registered if root != self.project and
                        Path(_canonical(root)).is_relative_to(_canonical(self.project)))
        for root in excluded:
            if not root.is_absolute() or ".." in root.parts:
                raise ValueError("来源登记异常，请重新核对")
            if Path(_canonical(path)).is_relative_to(_canonical(root)):
                raise ValueError("不能选择知识库、挂载或其他项目的图片")

    def review(self, source, relative, role):
        if source != "project":
            raise ValueError("请从当前项目选择图片")
        key = self._key(role)
        self._check(relative)
        image = inspect_file(self.project, relative)
        with self.store.connect() as db:
            group = _group(db, key)
        prior = group["marks"].get(_canonical(relative), {})
        state = prior["state"] if prior.get("image") == asdict(image) else "未标记"
        replaces = any(mark["state"] == "已采用" and mark["image"] != asdict(image)
                       for mark in group["marks"].values())
        return Review(self.binding, role, image, group["revision"], state, replaces, uuid4().hex)

    def save(self, review, state, *, replace=False):
        if state not in ("已采用", "备选", "废弃", "未标记") or type(replace) is not bool:
            raise ValueError("标记无效")
        if review.project != self.binding:
            raise Conflict("项目已变化")
        key = self._key(review.role)
        relative = review.image.relative
        self._check(relative)
        with self.store.connect(write=True) as db:
            group = _group(db, key)
            action = dict(id=review.operation, file=relative, state=state, replace=replace)
            if group.get("last") == action:
                return group["revision"]
            if group["revision"] != review.revision:
                raise Conflict("标记修订冲突，请保留候选并重新核对")
            image = inspect_file(self.project, relative)
            if image != review.image:
                raise Conflict("同名图片已变化，请重新选择")
            self._check(relative)
            marks = group["marks"]
            if state == "已采用":
                for mark in marks.values():
                    if mark["state"] == "已采用" and mark["image"] != asdict(image):
                        if not replace or not review.replaces:
                            raise Conflict("此用途已有定稿，请明确确认替换")
                        mark["state"] = "备选"
            if state == "未标记":
                marks.pop(_canonical(relative), None)
            else:
                marks[_canonical(relative)] = dict(state=state, image=asdict(image))
            group.update(revision=group["revision"] + 1, last=action)
            db.execute("INSERT OR REPLACE INTO v6_kv(key,data) VALUES(?,?)", (key, dumps(group)))
            return group["revision"]
