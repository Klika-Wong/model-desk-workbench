"""Isolated ZIP rehearsal. Only built-in synthetic bytes, no paths or destination writer."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from io import BytesIO
import re
from threading import Lock
import unicodedata
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

from creative_review import DENIED
from creative_sample_files import png


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Plan:
    operation: str
    entries: tuple[Entry, ...]
    total_bytes: int
    warning: str = "原件可能含定位、拍摄设备等元数据，外部副本无法收回。"


def _fixture(key):
    if key == "coat":
        return "Frame.png", png()
    if key == "scene":
        return "frame.png", png(b"\x18\x38\x59")
    raise PermissionError(DENIED)


def _entries(checked):
    if checked.action != "original":
        raise PermissionError(DENIED)
    used = set()
    entries = []
    for row in checked.snapshot.sources:
        name, raw = _fixture(row.id)
        name = unicodedata.normalize("NFC", name)
        if not re.fullmatch(r"[\w -][\w .-]{0,95}\.(?:png|jpe?g)", name, re.IGNORECASE):
            raise ValueError("归档名无效")
        stem, suffix = name.rsplit(".", 1)
        candidate, n = name, 1
        while unicodedata.normalize("NFD", candidate).casefold() in used:
            n += 1
            candidate = f"{stem} ({n}).{suffix}"
        used.add(unicodedata.normalize("NFD", candidate).casefold())
        digest = hashlib.sha256(raw).hexdigest()
        if digest != row.digest:
            raise PermissionError(DENIED)
        entries.append((Entry(candidate, len(raw), digest), raw))
    return entries


def _verify(buffer, entries):
    with ZipFile(buffer) as archive:
        if tuple(archive.namelist()) != tuple(item.name for item in entries):
            raise ValueError("归档清单已变化")
        for item in entries:
            raw = archive.read(item.name)
            if len(raw) != item.size or hashlib.sha256(raw).hexdigest() != item.sha256:
                raise ValueError("归档内容已变化")


class ArchiveRehearsal:
    """Authorize originals independently. Confirmation applies to final, disambiguated names."""

    def __init__(self, gate):
        self.gate = gate
        self._pending = None
        self._lock = Lock()
        self._generation = 0

    def prepare(self, preview):
        with self._lock:
            self._generation += 1
            self._pending = None
            checked = self.gate.check("original")
            if (preview.action != "preview" or preview.session != checked.session
                    or preview.snapshot != checked.snapshot):
                raise PermissionError(DENIED)
            entries = tuple(item for item, _ in _entries(checked))
            plan = Plan(uuid4().hex, entries, sum(item.size for item in entries))
            self._pending = plan, checked
            return plan

    def cancel(self):
        with self._lock:
            self._generation += 1
            self._pending = None

    def confirm(self, operation):
        with self._lock:
            if not self._pending or self._pending[0].operation != operation:
                raise PermissionError(DENIED)
            generation = self._generation
            plan, checked = self._pending
            self._pending = None
        if not self.gate.current(checked):
            raise PermissionError(DENIED)
        items = _entries(checked)
        if tuple(item for item, _ in items) != plan.entries:
            raise PermissionError(DENIED)
        with BytesIO() as buffer:
            with ZipFile(buffer, "w") as archive:
                for item, raw in items:
                    archive.writestr(ZipInfo(item.name), raw)
            _verify(buffer, plan.entries)
            if not self.gate.current(checked):
                raise PermissionError(DENIED)
            with self._lock:
                if generation != self._generation:
                    raise PermissionError(DENIED)
                return buffer.getvalue()
