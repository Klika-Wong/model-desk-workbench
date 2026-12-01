"""Isolated shared-memory pool: scan, copy-on-import, and sanitized export.

Ticket 2 - section 2.2 of ``contracts_v2.md``.

The pool lives in its own directory tree (by default outside the project's
``.workbench-memory``).  Importing always *copies* a snapshot into the
project's event log; later edits to the pool never mutate the imported copy.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re

from memory_flow import KINDS, MemoryFlow, MemoryFlowError, _is_link

__all__ = [
    "PoolImportError",
    "scan_pool_tree",
    "import_to_project",
    "export_to_pool",
]

SUPPORTED_SUFFIXES = (".json", ".md")
MAX_DEPTH = 8
MAX_ENTRIES = 2000

# Strict, conservative sanitization patterns.
_ABS_WIN = re.compile(r"(?i)(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
_UNC = re.compile(r"(?i)\\\\[A-Za-z0-9._$-]+[\\/]")
_ABS_UNIX = re.compile(
    r"(?i)/(?:users|home|root|etc|var|tmp|opt|private|mnt|volumes|workspace|srv)/"
)
_SECRET_PAT = re.compile(
    r"(?i)(?:"
    r"sk-[A-Za-z0-9_-]{4,}"
    r"|api[_-]?key"
    r"|token\s*[:=]"
    r"|password"
    r"|passwd"
    r"|secret\s*[:=]"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r")"
)
_EMAIL_PAT = re.compile(r"(?i)[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class PoolImportError(ValueError):
    """Raised when a pool path is unsafe or exported content is sensitive."""


# ---------------------------------------------------------------------------
# path helpers
# ---------------------------------------------------------------------------


def _validate_pool_root(pool_root, *, create: bool = True) -> Path:
    if not isinstance(pool_root, (str, os.PathLike)):
        raise PoolImportError("pool_root must be a path")
    raw = os.fspath(pool_root)
    if isinstance(raw, bytes) or not str(raw).strip():
        raise PoolImportError("pool_root must be a non-empty path")
    absolute = os.path.abspath(os.path.expanduser(str(raw)))

    # Check the nearest existing ancestor for links before creating anything.
    probe = Path(absolute)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    if _is_link(probe) or os.path.normcase(os.path.realpath(probe)) != os.path.normcase(
        str(probe)
    ):
        raise PoolImportError("pool_root contains a symlink or junction")

    if not os.path.exists(absolute):
        if not create:
            raise PoolImportError(f"pool_root does not exist: {absolute}")
        try:
            os.makedirs(absolute, exist_ok=True)
        except OSError as exc:
            raise PoolImportError(f"cannot create pool_root: {exc}") from exc
    if _is_link(absolute) or not os.path.isdir(absolute):
        raise PoolImportError(f"pool_root must be a real directory: {absolute}")
    real = os.path.realpath(absolute)
    if os.path.normcase(real) != os.path.normcase(absolute):
        raise PoolImportError("pool_root resolves through a symlink or junction")
    return Path(real)


def _assert_isolated(pool_root: Path, memory_flow: MemoryFlow) -> None:
    """The pool and the project memory store must not contain each other."""

    try:
        storage = Path(os.path.realpath(memory_flow.storage_root))
    except AttributeError:
        return
    pool = Path(os.path.realpath(pool_root))
    pool_key = os.path.normcase(str(pool))
    storage_key = os.path.normcase(str(storage))
    try:
        common = os.path.commonpath([pool_key, storage_key])
    except ValueError:
        return
    if common in {pool_key, storage_key}:
        raise PoolImportError(
            "shared pool must be isolated from the project memory store"
        )


def _normalize_rel(rel: object) -> str:
    text = str(rel).strip().replace("\\", "/")
    if text in {"", "."}:
        return ""
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise PoolImportError(f"absolute pool path refused: {rel!r}")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise PoolImportError(f"pool path escapes its root: {rel!r}")
    return "/".join(parts)


def _resolve_child(root: Path, rel: str, *, must_exist: bool = True) -> Path:
    clean = _normalize_rel(rel)
    target = root.joinpath(*clean.split("/")) if clean else root
    real = os.path.normcase(os.path.realpath(target))
    root_real = os.path.normcase(os.path.realpath(root))
    try:
        inside = os.path.commonpath([root_real, real]) == root_real
    except ValueError:
        inside = False
    if not inside:
        raise PoolImportError(f"pool path escapes its root: {rel!r}")
    if _is_link(target):
        raise PoolImportError(f"linked pool path refused: {rel!r}")
    if must_exist and not target.exists():
        raise PoolImportError(f"pool path does not exist: {rel!r}")
    return target


# ---------------------------------------------------------------------------
# entry parsing
# ---------------------------------------------------------------------------


def _coerce_kind(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in KINDS else "fact"


def _parse_markdown(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    meta: dict[str, str] = {}
    body = text
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in {"---", "..."}:
                for line in lines[1:index]:
                    if ":" in line:
                        key, value = line.split(":", 1)
                        meta[key.strip().lower()] = value.strip().strip("\"'")
                body = "\n".join(lines[index + 1 :]).strip()
                break
    title = meta.get("title")
    if not title:
        for line in body.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
    if not title:
        title = path.stem
    return [
        {
            "title": title,
            "body": body,
            "kind": _coerce_kind(meta.get("kind")),
            "extra": {k: v for k, v in meta.items() if k not in {"title", "kind"}},
        }
    ]


def _parse_json(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PoolImportError(f"invalid JSON memory entry {path.name}: {exc}") from exc
    items = data if isinstance(data, list) else [data]
    entries: list[dict] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            item = {"body": str(item)}
        title = item.get("title") or item.get("name")
        if not title:
            title = path.stem if len(items) == 1 else f"{path.stem} #{index + 1}"
        body = item.get("body") or item.get("content") or item.get("text")
        if body is None:
            body = json.dumps(item, ensure_ascii=False)
        entries.append(
            {
                "title": str(title),
                "body": str(body),
                "kind": _coerce_kind(item.get("kind")),
                "extra": {
                    key: value
                    for key, value in item.items()
                    if key not in {"title", "name", "body", "content", "text", "kind"}
                },
            }
        )
    return entries


def _parse_file(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return _parse_json(path)
    if suffix == ".md":
        return _parse_markdown(path)
    raise PoolImportError(f"unsupported memory entry type: {path.name}")


def _iter_pool_files(root: Path, *, max_entries: int = MAX_ENTRIES) -> list[Path]:
    found: list[Path] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        depth = len(Path(current).relative_to(root).parts)
        if depth >= MAX_DEPTH:
            dirs[:] = []
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and not _is_link(Path(current) / d)
        )
        for name in sorted(files):
            if name.startswith("."):
                continue
            path = Path(current) / name
            if _is_link(path):
                continue
            if path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            found.append(path)
            if len(found) >= max_entries:
                return found
    return found


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


def scan_pool_tree(pool_root) -> dict:
    """Recursively scan hierarchical folders and return a UI-friendly tree."""

    root = _validate_pool_root(pool_root, create=False)
    stats = {"total_entries": 0, "skipped_links": 0, "errors": []}

    def _walk(directory: Path, depth: int) -> dict:
        rel = "" if directory == root else directory.relative_to(root).as_posix()
        children: list[dict] = []
        try:
            listing = sorted(
                directory.iterdir(),
                key=lambda p: (not p.is_dir(), p.name.casefold()),
            )
        except OSError as exc:
            stats["errors"].append(f"{rel or '.'}: {exc}")
            listing = []
        for item in listing:
            if item.name.startswith("."):
                continue
            if _is_link(item):
                stats["skipped_links"] += 1
                continue
            if item.is_dir() and depth < MAX_DEPTH:
                children.append(_walk(item, depth + 1))
                continue
            if not item.is_file() or item.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            try:
                parsed = _parse_file(item)
            except (PoolImportError, OSError) as exc:
                stats["errors"].append(f"{rel or '.'}/{item.name}: {exc}")
                continue
            if not parsed:
                continue
            try:
                size = item.stat().st_size
                digest = hashlib.sha256(item.read_bytes()).hexdigest()
            except OSError as exc:
                stats["errors"].append(f"{rel or '.'}/{item.name}: {exc}")
                continue
            stats["total_entries"] += len(parsed)
            children.append(
                {
                    "name": item.name,
                    "path": item.relative_to(root).as_posix(),
                    "type": "entry",
                    "title": parsed[0]["title"],
                    "kind": parsed[0]["kind"],
                    "entry_count": len(parsed),
                    "size": size,
                    "sha256": digest,
                }
            )
        return {
            "name": root.name if directory == root else directory.name,
            "path": rel,
            "type": "directory",
            "children": children,
        }

    tree = _walk(root, 0)
    tree.update(
        {
            "root": str(root),
            "total_entries": stats["total_entries"],
            "skipped_links": stats["skipped_links"],
            "errors": stats["errors"][:50],
        }
    )
    return tree


# ---------------------------------------------------------------------------
# import (always a copy)
# ---------------------------------------------------------------------------


def _collect_files(root: Path, rel: str) -> list[Path]:
    clean = _normalize_rel(rel)
    target = _resolve_child(root, clean)
    if target.is_file():
        if target.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise PoolImportError(f"unsupported memory entry type: {rel!r}")
        return [target]
    return _iter_pool_files(target)


def import_to_project(
    pool_root,
    rel_paths: list[str],
    memory_flow: MemoryFlow,
    actor: str = "user",
) -> dict:
    """Copy selected pool entries/folders into project memory as ``import``."""

    if not isinstance(memory_flow, MemoryFlow):
        raise PoolImportError("a valid MemoryFlow instance is required")
    if not isinstance(rel_paths, list) or not rel_paths:
        raise PoolImportError("at least one pool path is required")
    root = _validate_pool_root(pool_root, create=False)
    _assert_isolated(root, memory_flow)

    files: list[Path] = []
    seen: set[str] = set()
    for rel in rel_paths:
        if not isinstance(rel, (str, os.PathLike)):
            raise PoolImportError(f"invalid pool path: {rel!r}")
        for path in _collect_files(root, str(rel)):
            key = os.path.normcase(str(path.resolve()))
            if key not in seen:
                seen.add(key)
                files.append(path)
    if not files:
        raise PoolImportError("no JSON/MD memory entries found in selection")

    imported: list[dict] = []
    for path in files:
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        rel_path = path.relative_to(root).as_posix()
        try:
            parsed_entries = _parse_file(path)
        except (PoolImportError, OSError) as exc:
            raise PoolImportError(f"cannot read pool entry {rel_path}: {exc}") from exc
        for index, item in enumerate(parsed_entries):
            payload = {
                "title": item["title"],
                "body": item["body"],
                "pool_source": {"path": rel_path, "sha256": digest},
            }
            if item.get("extra"):
                payload["pool_extra"] = item["extra"]
            if len(parsed_entries) > 1:
                payload["pool_item_index"] = index
            event = memory_flow.append_event(
                actor=actor,
                event_type="import",
                kind=item["kind"],
                payload=payload,
                evidence={"pool_source": {"path": rel_path, "sha256": digest}},
            )
            imported.append(
                {
                    "entry_id": event["entry_id"],
                    "id": event["entry_id"],
                    "path": rel_path,
                    "rel_path": rel_path,
                    "title": item["title"],
                    "kind": item["kind"],
                    "sha256": digest,
                }
            )

    return {
        "count": len(imported),
        "entry_ids": [item["entry_id"] for item in imported],
        "imported": imported,
        "pool_root": str(root),
        "actor": actor,
        "isolated": True,
    }


# ---------------------------------------------------------------------------
# sanitized export
# ---------------------------------------------------------------------------


def _check_sanitized(text: str) -> None:
    hits: list[str] = []
    if _ABS_WIN.search(text) or _UNC.search(text) or _ABS_UNIX.search(text):
        hits.append("absolute filesystem path")
    if _SECRET_PAT.search(text):
        hits.append("credential/token pattern")
    if _EMAIL_PAT.search(text):
        hits.append("email address")
    if hits:
        raise PoolImportError(
            "export refused: entry contains " + ", ".join(hits)
        )


def export_to_pool(entry: dict, pool_root, folder: str) -> dict:
    """Sanitize one entry and write it into a hierarchical pool folder."""

    if not isinstance(entry, dict):
        raise PoolImportError("entry must be a JSON object")
    root = _validate_pool_root(pool_root, create=True)
    clean_folder = _normalize_rel(folder)
    if not clean_folder:
        raise PoolImportError("a non-empty relative pool folder is required")
    if len(clean_folder.split("/")) > MAX_DEPTH:
        raise PoolImportError("pool folder is too deep")

    title = str(entry.get("title") or "").strip()
    body = str(entry.get("body") or entry.get("text") or "").strip()
    kind = _coerce_kind(entry.get("kind") or "fact")
    if not title or not body:
        raise PoolImportError("title and body are required for export")
    _check_sanitized(title + "\n" + body)

    dest_dir = _resolve_child(root, clean_folder, must_exist=False)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PoolImportError(f"cannot create pool folder: {exc}") from exc
    if _is_link(dest_dir):
        raise PoolImportError("linked pool folder refused")

    slug = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", title).strip(" .-")[:60]
    if not slug:
        slug = "entry"
    if slug.split(".")[0].upper() in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        slug = "entry-" + slug
    candidate = dest_dir / f"{slug}.json"
    counter = 2
    while candidate.exists():
        if _is_link(candidate):
            raise PoolImportError("linked pool file refused")
        candidate = dest_dir / f"{slug}-{counter}.json"
        counter += 1

    document = {
        "schema": 1,
        "kind": kind,
        "title": title,
        "body": body,
        "exported_at": datetime.now(timezone.utc).isoformat(),
    }
    raw = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        candidate.write_bytes(raw)
    except OSError as exc:
        raise PoolImportError(f"cannot write pool entry: {exc}") from exc
    return {
        "path": candidate.relative_to(root).as_posix(),
        "name": candidate.name,
        "folder": clean_folder,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "kind": kind,
        "title": title,
    }
