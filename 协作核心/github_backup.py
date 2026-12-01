"""Whitelist-only GitHub backup builder for the New Personal Workbench.

Exports ONLY the new workbench source, UI assets, and core design docs into a
clean, history-free Git tree (orphan branch `new-workbench-v2`), strictly
excluding `.runtime`, SQLite databases, execution batch logs, zip packs,
archived personal notes, credentials, and legacy E-drive workbench files.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

__all__ = ["BackupError", "WHITELIST_SPECS", "stage_clean_workbench", "push_orphan_branch"]


class BackupError(ValueError):
    """Raised when a backup target fails whitelist or secret checks."""


WHITELIST_DIRS = (
    ("协作核心", {".py", ".md", ".ps1"}),
    ("桌面程序", {".py", ".md"}),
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
    r"(?i)(?:\bsk-[A-Za-z0-9_-]{16,}|\bghp_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,})"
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
    out = Path(staging_dir).resolve()
    if out.exists():
        def _force_rm(func, p, _exc):
            os.chmod(p, stat.S_IWRITE)
            func(p)
        shutil.rmtree(out, onexc=_force_rm)
    out.mkdir(parents=True, exist_ok=True)

    manifest_files = []

    def _copy_one(src: Path, rel_posix: str) -> None:
        if src.is_symlink() or not src.is_file():
            return
        if src.name.casefold() in _FORBIDDEN_NAMES:
            return
        raw = src.read_bytes()
        text = raw.decode("utf-8-sig")
        if _SECRET_RE.search(text):
            raise BackupError(f"secret token pattern detected in {rel_posix}; backup aborted")
        cleaned = _sanitize_doc_text(rel_posix, text)
        out_bytes = cleaned.encode("utf-8")
        dest = out / rel_posix
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(out_bytes)
        manifest_files.append({
            "path": rel_posix,
            "bytes": len(out_bytes),
            "sha256": hashlib.sha256(out_bytes).hexdigest(),
        })

    for rel_file in WHITELIST_FILES:
        src = root / rel_file
        if src.is_file():
            _copy_one(src, rel_file.replace("\\", "/"))

    for rel_dir, exts in WHITELIST_DIRS:
        folder = root / rel_dir
        if not folder.is_dir():
            continue
        for item in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
            if item.is_file() and item.suffix.lower() in exts:
                rel_posix = f"{rel_dir}/{item.name}".replace("\\", "/")
                _copy_one(item, rel_posix)

    # Write a clean, portable MCP config example without machine-specific paths
    mcp_example = {
        "mcpServers": {
            "personal-workbench": {
                "command": "<PROJECT_ROOT>/.runtime/venv/Scripts/python.exe",
                "args": [
                    "<PROJECT_ROOT>/协作核心/project_connector.py",
                    "--project",
                    "<PROJECT_ROOT>",
                    "serve",
                ],
            }
        }
    }
    ex_bytes = (json.dumps(mcp_example, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    ex_dest = out / ".agents" / "mcp_config.example.json"
    ex_dest.parent.mkdir(parents=True, exist_ok=True)
    ex_dest.write_bytes(ex_bytes)
    manifest_files.append({
        "path": ".agents/mcp_config.example.json",
        "bytes": len(ex_bytes),
        "sha256": hashlib.sha256(ex_bytes).hexdigest(),
    })

    manifest_files.sort(key=lambda x: x["path"])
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
    subprocess.run(["git", "init", str(stage)], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(stage), "checkout", "--orphan", branch], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(stage), "config", "user.name", "Klika-Wong"], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(stage), "config", "user.email", "klika-wong@users.noreply.github.com"], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(stage), "add", "-A"], check=True, capture_output=True, timeout=15)
    subprocess.run(["git", "-C", str(stage), "commit", "-m", commit_message], check=True, capture_output=True, timeout=15)
    sha = subprocess.run(
        ["git", "-C", str(stage), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()

    pushed = False
    if not dry_run:
        proc = subprocess.run(
            ["git", "-C", str(stage), "push", "--force", remote_url, f"HEAD:refs/heads/{branch}"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            raise BackupError(f"git push failed: {proc.stderr.strip()[:300]}")
        pushed = True

    return {"branch": branch, "commit": sha, "remote": remote_url, "pushed": pushed}
