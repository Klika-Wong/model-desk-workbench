"""Multi-level workspace tree, hierarchical rule inheritance, and read-only file/diff viewer.

Implements Phase P1 of 总方案 v2:
- Level 1..4+ directory tree with symlink/junction & sensitive-directory protection.
- Nearest-ancestor rule inheritance via `.workbench/rules.md` with per-field provenance.
- Read-only file inspection (including `.py`) and modification status / unified diff
  (Git status/diff when inside a Git worktree; SHA-256 baseline snapshot fallback otherwise).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import evidence
from system_paths import normalize_system_prefix

__all__ = [
    "WorkspaceTreeError",
    "DEFAULT_RULES",
    "resolve_effective_rules",
    "scan_workspace_tree",
    "read_workspace_file",
    "save_hash_baseline",
]

MAX_VIEW_BYTES = 65536
MAX_DIFF_BYTES = 65536
MAX_TREE_DEPTH = 6
MAX_TREE_ENTRIES = 1500

DEFAULT_RULES = {
    "is_project": False,
    "retention_days": 30,
    "version_control": "git",
    "pool_isolation": True,
    "allowed_agents": ["antigravity", "codex", "opencode", "workbuddy", "local-7b"],
}

_SKIP_DIRS = frozenset(
    set(evidence._FORBIDDEN_DIRS)
    | {
        ".workbench",
        ".workbench-connector",
        ".workbench-memory",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".pytest_cache",
        ".mypy_cache",
    }
)


class WorkspaceTreeError(ValueError):
    """Raised when a workspace root or relative path violates safety rules."""


def _is_link(path: Path | str) -> bool:
    raw = str(path)
    if os.path.islink(raw):
        return True
    is_junction = getattr(os.path, "isjunction", None)
    if is_junction is not None:
        try:
            if is_junction(raw):
                return True
        except OSError:
            return True
    return False


def _validate_root(root) -> Path:
    if not isinstance(root, (str, os.PathLike)):
        raise WorkspaceTreeError("workspace root must be a path")
    raw = os.fspath(root)
    if isinstance(raw, bytes) or not raw or not str(raw).strip():
        raise WorkspaceTreeError("workspace root must be a non-empty text path")
    candidate = normalize_system_prefix(Path(raw).absolute())
    for part in [candidate, *candidate.parents]:
        if _is_link(part):
            raise WorkspaceTreeError("linked workspace root refused")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        raise WorkspaceTreeError("workspace root does not exist") from None
    if not resolved.is_dir():
        raise WorkspaceTreeError("workspace root must be a directory")
    return resolved


def _is_safe_viewable_file(name: str) -> bool:
    folded = name.casefold()
    if not name or name != name.strip() or name.endswith((".", " ")):
        return False
    if any(ch in evidence._BIDI_CONTROLS for ch in name):
        return False
    stem = folded.split(".", 1)[0]
    if stem in evidence._RESERVED_NAMES or folded in evidence._RESERVED_NAMES:
        return False
    if folded in evidence._FORBIDDEN_FILES:
        return False
    if any(folded.endswith(suf) for suf in evidence._SENSITIVE_SUFFIXES):
        return False
    if any(sub in folded for sub in evidence._SENSITIVE_SUBSTRINGS):
        return False
    ext = os.path.splitext(folded)[1]
    if ext in evidence._FORBIDDEN_EXTS or ext not in evidence._TEXT_EXTS:
        return False
    return True


def _parse_rules_file(rules_path: Path) -> tuple[dict, str]:
    """Parse `.workbench/rules.md` frontmatter and body safely."""
    if _is_link(rules_path) or _is_link(rules_path.parent):
        raise WorkspaceTreeError("linked rules file refused")
    raw = rules_path.read_bytes()
    if len(raw) > MAX_VIEW_BYTES:
        raise WorkspaceTreeError("rules.md exceeds size limit")
    text = raw.decode("utf-8-sig")
    lines = text.splitlines()
    overrides: dict = {}
    body_start = 0
    if lines and lines[0].strip() == "---":
        end_idx = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                end_idx = idx
                break
        if end_idx is not None:
            body_start = end_idx + 1
            for line in lines[1:end_idx]:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or ":" not in stripped:
                    continue
                key, val = stripped.split(":", 1)
                key = key.strip()
                val = val.strip()
                if key in ("is_project", "pool_isolation"):
                    if val.lower() in ("true", "yes", "1"):
                        overrides[key] = True
                    elif val.lower() in ("false", "no", "0"):
                        overrides[key] = False
                elif key == "retention_days":
                    try:
                        days = int(val)
                        if 1 <= days <= 3650:
                            overrides[key] = days
                    except ValueError:
                        pass
                elif key == "version_control":
                    if val.lower() in ("git", "snapshot", "none"):
                        overrides[key] = val.lower()
                elif key == "allowed_agents":
                    items = [item.strip() for item in val.split(",") if item.strip()]
                    if items:
                        overrides[key] = items
    body = "\n".join(lines[body_start:]).strip()
    return overrides, body


def _normalize_rel_dir(root: Path, target_dir: Path) -> list[Path]:
    """Return chain of directories from *root* down to *target_dir* inclusive."""
    rel = target_dir.relative_to(root)
    chain = [root]
    cur = root
    for part in rel.parts:
        if part in ("", "."):
            continue
        if part.casefold() in _SKIP_DIRS:
            raise WorkspaceTreeError("protected directory refused")
        cur = cur / part
        if _is_link(cur):
            raise WorkspaceTreeError("linked directory refused")
        chain.append(cur)
    return chain


def resolve_effective_rules(root, rel_dir: str = "", *, inherited_roots=()) -> dict:
    """Compute effective rules and per-field inheritance provenance for *rel_dir*."""
    root_path = _validate_root(root)
    clean_rel = (rel_dir or "").strip().replace("\\", "/").strip("/")
    if clean_rel in ("", "."):
        target = root_path
    else:
        parts = [p for p in clean_rel.split("/") if p]
        if any(p in ("..", ".") or ":" in p for p in parts):
            raise WorkspaceTreeError("invalid relative directory")
        target = root_path.joinpath(*parts)
        if not target.exists() or not target.is_dir():
            raise WorkspaceTreeError("directory does not exist")
    chain = _normalize_rel_dir(root_path, target)

    values = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULT_RULES.items()}
    sources = {k: "default" for k in DEFAULT_RULES}
    notes = []

    ancestors = [_validate_root(p) for p in inherited_roots if Path(p) != root_path]
    for folder in [*ancestors, *chain]:
        rel_label = str(folder) if ancestors else ("." if folder == root_path else folder.relative_to(root_path).as_posix())
        if (folder / "PROJECT_CONTEXT.md").is_file() and not _is_link(folder / "PROJECT_CONTEXT.md"):
            if sources["is_project"] == "default":
                values["is_project"] = True
                sources["is_project"] = f"{rel_label} (PROJECT_CONTEXT.md)"
        rules_file = folder / ".workbench" / "rules.md"
        if rules_file.is_file():
            overrides, body = _parse_rules_file(rules_file)
            for k, v in overrides.items():
                values[k] = v
                sources[k] = f"{rel_label}/.workbench/rules.md"
            if body:
                notes.append({"source": f"{rel_label}/.workbench/rules.md", "body": body})

    return {
        "directory": "." if target == root_path else target.relative_to(root_path).as_posix(),
        "values": values,
        "sources": sources,
        "notes": notes,
    }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _detect_git_changes(root_path: Path) -> tuple[bool, dict[str, str]]:
    """Return (is_git, {rel_posix_path: status_code}) if root_path is in a Git worktree."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root_path), "status", "--porcelain=v1", "-z", "-uall"],
            capture_output=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return False, {}
    if proc.returncode != 0:
        return False, {}

    raw_entries = proc.stdout.split(b"\x00")
    changes: dict[str, str] = {}
    idx = 0
    while idx < len(raw_entries):
        entry = raw_entries[idx]
        idx += 1
        if len(entry) < 4:
            continue
        xy = entry[:2].decode("ascii", errors="replace")
        rel_text = entry[3:].decode("utf-8", errors="replace").replace("\\", "/")
        if "R" in xy or "C" in xy:
            # In -z porcelain v1, rename/copy is followed by the source path NUL token
            idx += 1
        code = "U" if xy == "??" else ("D" if "D" in xy else ("A" if "A" in xy else "M"))
        changes[rel_text] = code
    return True, changes


def _load_hash_baseline(root_path: Path) -> dict[str, str] | None:
    baseline_path = root_path / ".workbench" / "tree-baseline.json"
    if not baseline_path.is_file() or _is_link(baseline_path):
        return None
    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("files"), dict):
        return {str(k): str(v) for k, v in data["files"].items()}
    return None


def save_hash_baseline(root, max_depth: int = 4) -> dict:
    """Save a SHA-256 baseline snapshot for non-Git directories."""
    root_path = _validate_root(root)
    wb_dir = root_path / ".workbench"
    if wb_dir.exists() and _is_link(wb_dir):
        raise WorkspaceTreeError("linked .workbench directory refused")
    wb_dir.mkdir(exist_ok=True)
    files_map: dict[str, str] = {}

    def _walk(cur: Path, depth: int) -> None:
        if depth > max_depth or len(files_map) >= MAX_TREE_ENTRIES:
            return
        for entry in sorted(cur.iterdir(), key=lambda p: p.name.casefold()):
            if _is_link(entry):
                continue
            if entry.is_dir():
                if entry.name.casefold() in _SKIP_DIRS:
                    continue
                _walk(entry, depth + 1)
            elif entry.is_file() and _is_safe_viewable_file(entry.name):
                rel = entry.relative_to(root_path).as_posix()
                files_map[rel] = _sha256_file(entry)

    _walk(root_path, 1)
    payload = {"schema": 1, "root": str(root_path), "files": files_map}
    target = wb_dir / "tree-baseline.json"
    if target.exists() and _is_link(target):
        raise WorkspaceTreeError("linked baseline file refused")
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def scan_workspace_tree(root, max_depth: int = 4) -> dict:
    """Scan workspace tree up to *max_depth* with inherited rules and change badges."""
    if not isinstance(max_depth, int) or not 1 <= max_depth <= MAX_TREE_DEPTH:
        raise WorkspaceTreeError(f"max_depth must be 1..{MAX_TREE_DEPTH}")
    root_path = _validate_root(root)
    is_git, git_changes = _detect_git_changes(root_path)
    baseline = None if is_git else _load_hash_baseline(root_path)
    seen_files: set[str] = set()
    counter = [0]

    def _build_dir(cur: Path, depth: int) -> dict:
        rel_dir = "." if cur == root_path else cur.relative_to(root_path).as_posix()
        rules_info = resolve_effective_rules(root_path, "" if rel_dir == "." else rel_dir)
        has_own_rules = (cur / ".workbench" / "rules.md").is_file()
        children = []
        changed_count = 0

        if depth <= max_depth and counter[0] < MAX_TREE_ENTRIES:
            try:
                entries = sorted(
                    cur.iterdir(),
                    key=lambda p: (not p.is_dir(), p.name.casefold()),
                )
            except OSError:
                entries = []
            for entry in entries:
                if counter[0] >= MAX_TREE_ENTRIES:
                    break
                if _is_link(entry):
                    continue
                if entry.is_dir():
                    if entry.name.casefold() in _SKIP_DIRS:
                        continue
                    counter[0] += 1
                    sub = _build_dir(entry, depth + 1)
                    changed_count += sub["changed_count"]
                    children.append(sub)
                elif entry.is_file() and _is_safe_viewable_file(entry.name):
                    counter[0] += 1
                    rel_file = entry.relative_to(root_path).as_posix()
                    seen_files.add(rel_file)
                    status = ""
                    if is_git:
                        status = git_changes.get(rel_file, "")
                    elif baseline is not None:
                        digest = _sha256_file(entry)
                        if rel_file not in baseline:
                            status = "A"
                        elif baseline[rel_file] != digest:
                            status = "M"
                    if status:
                        changed_count += 1
                    children.append({
                        "kind": "file",
                        "name": entry.name,
                        "path": rel_file,
                        "size": entry.stat().st_size,
                        "status": status,
                    })

        return {
            "kind": "directory",
            "name": root_path.name if rel_dir == "." else cur.name,
            "path": rel_dir,
            "level": depth - 1,
            "is_project": bool(rules_info["values"]["is_project"]),
            "has_own_rules": has_own_rules,
            "rules": rules_info,
            "changed_count": changed_count,
            "children": children,
        }

    tree = _build_dir(root_path, 1)
    deleted = []
    if is_git:
        deleted = sorted(p for p, code in git_changes.items() if code == "D" and _is_safe_viewable_file(Path(p).name))
    elif baseline is not None:
        deleted = sorted(p for p in baseline if p not in seen_files)

    return {
        "schema": 1,
        "root": str(root_path),
        "max_depth": max_depth,
        "tracking_mode": "git" if is_git else ("baseline" if baseline is not None else "untracked"),
        "truncated": counter[0] >= MAX_TREE_ENTRIES,
        "deleted_files": deleted,
        "guide_path": "协作核心/设置说明书.md",
        "tree": tree,
    }


def _validate_rel_file(root_path: Path, rel_path: str) -> tuple[Path, str]:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise WorkspaceTreeError("file path required")
    clean = rel_path.strip().replace("\\", "/").lstrip("/")
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") or ":" in p for p in parts):
        raise WorkspaceTreeError("invalid relative file path")
    for folder_part in parts[:-1]:
        if folder_part.casefold() in _SKIP_DIRS:
            raise WorkspaceTreeError("protected directory refused")
    if not _is_safe_viewable_file(parts[-1]):
        raise WorkspaceTreeError("file type is not allowlisted for viewing")
    cur = root_path
    for part in parts[:-1]:
        cur = cur / part
        if not cur.exists() or _is_link(cur) or not cur.is_dir():
            raise WorkspaceTreeError("parent directory unavailable")
    target = cur / parts[-1]
    if not target.exists() or _is_link(target) or not target.is_file():
        raise WorkspaceTreeError("file does not exist")
    if target.stat().st_nlink > 1:
        raise WorkspaceTreeError("hardlinked file refused")
    return target, "/".join(parts)


def _compute_git_diff(root_path: Path, norm_rel: str, current_text: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root_path), "show", f"HEAD:{norm_rel}"],
            capture_output=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        # Untracked / newly added file: show unified diff from empty
        diff_lines = list(
            difflib.unified_diff(
                [],
                current_text.splitlines(keepends=True),
                fromfile="/dev/null",
                tofile=f"b/{norm_rel}",
            )
        )
    else:
        old_text = proc.stdout.decode("utf-8-sig", errors="replace")
        diff_lines = list(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                current_text.splitlines(keepends=True),
                fromfile=f"a/{norm_rel}",
                tofile=f"b/{norm_rel}",
            )
        )
    joined = "".join(diff_lines)
    if len(joined.encode("utf-8")) > MAX_DIFF_BYTES:
        return joined[: MAX_DIFF_BYTES // 2] + "\n... [diff truncated] ...\n"
    return joined


def read_workspace_file(root, rel_path: str) -> dict:
    """Read an allowlisted workspace file, its modification status, diff, and inherited rules."""
    root_path = _validate_root(root)
    target, norm_rel = _validate_rel_file(root_path, rel_path)
    raw = target.read_bytes()
    if len(raw) > MAX_VIEW_BYTES:
        raise WorkspaceTreeError(f"file exceeds {MAX_VIEW_BYTES} bytes preview limit")
    if b"\x00" in raw:
        raise WorkspaceTreeError("binary file refused")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise WorkspaceTreeError("file is not UTF-8 text") from None

    digest = _sha256_bytes(raw)
    is_git, git_changes = _detect_git_changes(root_path)
    status = ""
    diff_text = ""
    if is_git:
        status = git_changes.get(norm_rel, "")
        if status:
            diff_text = _compute_git_diff(root_path, norm_rel, content)
    else:
        baseline = _load_hash_baseline(root_path)
        if baseline is not None:
            if norm_rel not in baseline:
                status = "A"
            elif baseline[norm_rel] != digest:
                status = "M"

    parent_rel = os.path.dirname(norm_rel)
    rules_info = resolve_effective_rules(root_path, parent_rel)

    return {
        "schema": 1,
        "path": norm_rel,
        "size": len(raw),
        "sha256": digest,
        "tracking_mode": "git" if is_git else "baseline",
        "status": status or "clean",
        "content": content,
        "diff": diff_text,
        "rules": rules_info,
    }
