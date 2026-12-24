"""Whitelist-only GitHub backup builder for the New Personal Workbench.

Exports ONLY the new workbench source, UI assets, and core design docs into a
clean, history-free Git tree (orphan branch `new-workbench-v2`), strictly
excluding `.runtime`, SQLite databases, execution batch logs, zip packs,
archived personal notes, credentials, and legacy E-drive workbench files.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import subprocess

__all__ = ["BackupError", "WHITELIST_DIRS", "WHITELIST_FILES", "stage_clean_workbench", "push_orphan_branch"]


class BackupError(ValueError):
    """Raised when a backup target fails whitelist or secret checks."""


WHITELIST_DIRS = (
    ("协作核心", {".py", ".md", ".ps1"}),
    ("桌面程序", {".py", ".md"}),
    ("前端v6", {".html", ".json", ".ts"}),
    ("前端v6/src", {".ts", ".tsx", ".css"}),
    ("前端v6/src/api", {".ts"}),
    ("前端v6/src/types", {".ts"}),
    ("前端v6/src/components", {".ts", ".tsx"}),
    ("前端v6/tests", {".mjs", ".js", ".ts"}),
    ("工作台新界面", {".html", ".css", ".js"}),
    ("工作台新界面/modules", {".css", ".js"}),
)

WHITELIST_FILES = (
    ".gitignore",
    "PROJECT_CONTEXT.md",
    "启动新版工作台.bat",
    "工作台项目记录/README.md",
    "工作台项目记录/总方案.md",
)

_FORBIDDEN_NAMES = frozenset({
    "calendar.json",
    ".env",
    "credentials.json",
    "token.json",
    "auth.json",
})

_SECRET_RE = re.compile(
    r"(?i)(?:\bsk-[A-Za-z0-9_-]{16,}|\bghp_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    r"|\bBearer[ \t]+[A-Za-z0-9._~+/=-]{16,})"
)
_SECRET_ASSIGNMENT_RE = re.compile(
    r"""(?im)\b(?:[\w-]*api[_-]?key|[\w-]*password|access[_-]?token|session[_-]?token|client[_-]?secret)"""
    r"""["']?\s*[:=]\s*["']([^"'\r\n]{12,})["']"""
)
_USER_PATH_RE = re.compile(r"C:\\\\?Users\\\\?[A-Za-z0-9_.-]+", re.IGNORECASE)


def _sanitize_doc_text(rel_posix: str, text: str) -> str:
    # Redact local Windows user profile directory in public docs/configs while keeping code intact.
    if rel_posix.endswith(".md"):
        return _USER_PATH_RE.sub(r"<USER_HOME>", text)
    return text


def stage_clean_workbench(project_root, staging_dir) -> dict:
    """Copy strictly allowlisted new-workbench files into *staging_dir* and return manifest."""
    root = Path(project_root).resolve(strict=True)
    target = Path(staging_dir).absolute()
    if any(path.is_symlink() or path.is_junction() for path in (target, *target.parents)):
        raise BackupError("staging directory cannot pass through a symbolic link or junction")
    out = target.resolve()
    if out.is_relative_to(root) or root.is_relative_to(out):
        raise BackupError("staging directory must be separate from the project tree")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise BackupError("staging directory must be empty")

    exports = {}

    def _copy_one(src: Path, rel_posix: str) -> None:
        if src.resolve() != src or src.is_symlink() or not src.is_file():
            return
        if src.name.casefold() in _FORBIDDEN_NAMES:
            return
        raw = src.read_bytes()
        text = raw.decode("utf-8-sig")
        if _SECRET_RE.search(text) or any(
            not match.casefold().startswith(("your_", "<", "${", "%"))
            for match in _SECRET_ASSIGNMENT_RE.findall(text)
        ):
            raise BackupError(f"secret token pattern detected in {rel_posix}; backup aborted")
        cleaned = _sanitize_doc_text(rel_posix, text)
        exports[rel_posix] = cleaned.encode("utf-8")

    for rel_file in WHITELIST_FILES:
        src = root / rel_file
        if src.is_file():
            _copy_one(src, rel_file.replace("\\", "/"))

    for rel_dir, exts in WHITELIST_DIRS:
        folder = root / rel_dir
        if folder.resolve() != folder or not folder.is_dir():
            continue
        for item in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
            if item.is_file() and item.suffix.lower() in exts:
                rel_posix = f"{rel_dir}/{item.name}".replace("\\", "/")
                _copy_one(item, rel_posix)

    out.mkdir(parents=True, exist_ok=True)
    manifest_files = []
    for rel_posix, out_bytes in sorted(exports.items()):
        dest = out / rel_posix
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as stream:
            stream.write(out_bytes)
        manifest_files.append({
            "path": rel_posix,
            "bytes": len(out_bytes),
            "sha256": hashlib.sha256(out_bytes).hexdigest(),
        })
    return {"count": len(manifest_files), "files": manifest_files}


def push_orphan_branch(
    staging_dir,
    remote_url: str,
    branch: str = "new-workbench-v2",
    commit_message: str = "Backup clean C-drive Personal Workbench v2.2 (core + modular UI)",
    dry_run: bool = False,
) -> dict:
    """Initialize a fresh orphan Git commit in *staging_dir* and push to *branch*."""
    if branch in ("main", "master"):
        raise BackupError("refusing to overwrite main/master branch")
    stage = Path(staging_dir).resolve(strict=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["git", "init", str(stage)], check=True, capture_output=True, timeout=10, creationflags=flags)
    subprocess.run(["git", "-C", str(stage), "checkout", "--orphan", branch], check=True, capture_output=True, timeout=10, creationflags=flags)
    subprocess.run(["git", "-C", str(stage), "config", "user.name", "Klika-Wong"], check=True, capture_output=True, timeout=10, creationflags=flags)
    subprocess.run(["git", "-C", str(stage), "config", "user.email", "klika-wong@users.noreply.github.com"], check=True, capture_output=True, timeout=10, creationflags=flags)
    subprocess.run(["git", "-C", str(stage), "add", "-A"], check=True, capture_output=True, timeout=15, creationflags=flags)
    subprocess.run(["git", "-C", str(stage), "commit", "-m", commit_message], check=True, capture_output=True, timeout=15, creationflags=flags)
    sha = subprocess.run(
        ["git", "-C", str(stage), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=flags,
    ).stdout.strip()

    pushed = False
    if not dry_run:
        proc = subprocess.run(
            ["git", "-C", str(stage), "push", "--force", remote_url, f"HEAD:refs/heads/{branch}"],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=flags,
        )
        if proc.returncode != 0:
            raise BackupError(f"git push failed: {proc.stderr.strip()[:300]}")
        pushed = True

    return {"branch": branch, "commit": sha, "remote": remote_url, "pushed": pushed}
