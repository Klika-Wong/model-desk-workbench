"""Git worktree parallel isolation manager and multi-root workspace registry.

Provides:
1. Persistent multi-root registry (`<workbench_root>/.workbench/roots.json`) so users
   can mount multiple top-level directories (e.g. `E:\\58`, research folders, C-drive repos)
   and switch active projects inside the native desktop app.
2. Git worktree isolation for parallel agent tasks (`create_task_worktree`,
   `diff_worktree`, `merge_worktree`, `discard_worktree`) so multiple agents can edit
   overlapping modules safely on isolated branches before Brain review & merge.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

__all__ = [
    "WorktreeError",
    "load_workspace_roots",
    "add_workspace_root",
    "remove_workspace_root",
    "create_task_worktree",
    "diff_worktree",
    "merge_worktree",
    "discard_worktree",
    "list_task_worktrees",
]

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class WorktreeError(ValueError):
    """Raised when a workspace root or git worktree operation is invalid."""


def _is_link(path: Path | str) -> bool:
    raw = str(path)
    if os.path.islink(raw):
        return True
    is_junc = getattr(os.path, "isjunction", None)
    if is_junc is not None:
        try:
            if is_junc(raw):
                return True
        except OSError:
            return True
    return False


def _validate_dir(path) -> Path:
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        raise WorktreeError("directory path required")
    cand = Path(path).absolute()
    for part in [cand, *cand.parents]:
        if _is_link(part):
            raise WorktreeError("linked directory refused")
    try:
        resolved = cand.resolve(strict=True)
    except OSError:
        raise WorktreeError("directory does not exist") from None
    if not resolved.is_dir():
        raise WorktreeError("path must be a directory")
    return resolved


def _roots_file(workbench_root) -> Path:
    wb = _validate_dir(workbench_root)
    d = wb / ".workbench"
    if d.exists() and _is_link(d):
        raise WorktreeError("linked .workbench directory refused")
    d.mkdir(exist_ok=True)
    return d / "roots.json"


def load_workspace_roots(workbench_root) -> list[dict]:
    """Return registered top-level workspace directories (always includes workbench_root)."""
    wb = _validate_dir(workbench_root)
    rf = _roots_file(wb)
    roots: list[dict] = []
    seen = set()
    if rf.is_file() and not _is_link(rf):
        try:
            raw = json.loads(rf.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        p = Path(item["path"])
                        if p.is_dir() and not _is_link(p):
                            resolved = p.resolve()
                            if resolved in seen:
                                continue
                            seen.add(resolved)
                            roots.append({
                                "name": str(item.get("name") or p.name),
                                "path": str(resolved),
                            })
        except (OSError, ValueError):
            pass
    wb_str = str(wb)
    if not any(r["path"].casefold() == wb_str.casefold() for r in roots):
        roots.insert(0, {"name": wb.name, "path": wb_str})
    return roots


def add_workspace_root(workbench_root, folder_path, label: str | None = None) -> list[dict]:
    """Persistently mount a new top-level directory (e.g. E:\\58 or a research folder)."""
    wb = _validate_dir(workbench_root)
    target = _validate_dir(folder_path)
    roots = load_workspace_roots(wb)
    target_str = str(target)
    if not any(r["path"].casefold() == target_str.casefold() for r in roots):
        roots.append({"name": (label or target.name).strip() or target.name, "path": target_str})
    rf = _roots_file(wb)
    rf.write_text(json.dumps(roots, ensure_ascii=False, indent=2), encoding="utf-8")
    return roots


def remove_workspace_root(workbench_root, folder_path) -> list[dict]:
    """Unmount a top-level directory (cannot remove the primary workbench_root)."""
    wb = _validate_dir(workbench_root)
    target_norm = str(Path(folder_path).resolve()).casefold()
    if target_norm == str(wb).casefold():
        raise WorktreeError("cannot unmount primary workbench root")
    roots = [r for r in load_workspace_roots(wb) if r["path"].casefold() != target_norm]
    rf = _roots_file(wb)
    rf.write_text(json.dumps(roots, ensure_ascii=False, indent=2), encoding="utf-8")
    return roots


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if check and proc.returncode != 0:
        raise WorktreeError(f"git {' '.join(args[:2])} failed: {(proc.stderr or proc.stdout).strip()[:240]}")
    return proc


def _worktrees_base(repo: Path) -> Path:
    d = repo / ".workbench" / "worktrees"
    if d.exists() and _is_link(d):
        raise WorktreeError("linked worktrees dir refused")
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_task_worktree(project, task_id: str) -> dict:
    """Create an isolated git worktree and branch `wb-task/<task_id>` for parallel execution."""
    repo = _validate_dir(project)
    if not isinstance(task_id, str) or not _SAFE_ID.fullmatch(task_id):
        raise WorktreeError("invalid task_id for worktree")
    if not (repo / ".git").exists():
        raise WorktreeError("project is not a git repository")

    branch = f"wb-task/{task_id}"
    wt_path = _worktrees_base(repo) / task_id
    if wt_path.exists():
        raise WorktreeError(f"worktree already exists for task {task_id}")

    _git(repo, "worktree", "add", "-b", branch, str(wt_path), "HEAD")
    return {"task_id": task_id, "branch": branch, "path": str(wt_path.resolve())}


def diff_worktree(project, task_id: str) -> str:
    """Return unified diff of all tracked & staged changes inside a task's worktree."""
    repo = _validate_dir(project)
    if not isinstance(task_id, str) or not _SAFE_ID.fullmatch(task_id):
        raise WorktreeError("invalid task_id")
    wt_path = _worktrees_base(repo) / task_id
    if not wt_path.is_dir():
        raise WorktreeError("worktree not found")
    proc = _git(wt_path, "diff", "HEAD")
    return proc.stdout


def merge_worktree(project, task_id: str, commit_message: str | None = None) -> dict:
    """Commit worktree changes on its isolated branch, merge into current branch, and clean up."""
    merge_task_branch(project, task_id, commit_message)
    discard_worktree(project, task_id, merged=True)
    return {"merged": True, "task_id": task_id, "branch": f"wb-task/{task_id}"}


def merge_task_branch(project, task_id, commit_message=None, *, verify_snapshot=None):
    repo = _validate_dir(project)
    if not isinstance(task_id, str) or not _SAFE_ID.fullmatch(task_id):
        raise WorktreeError("invalid task_id")
    wt_path = _worktrees_base(repo) / task_id
    branch = f"wb-task/{task_id}"
    if not wt_path.is_dir():
        raise WorktreeError("worktree not found")

    status = _git(wt_path, "status", "--porcelain").stdout.strip()
    if status:
        _git(wt_path, "add", "-A")
        _git(wt_path, "commit", "-m", commit_message or f"Merge isolated task {task_id}")
    commit = _git(wt_path, "rev-parse", "HEAD").stdout.strip()
    if verify_snapshot:
        verify_snapshot()
        if _git(wt_path, "diff", "--quiet", commit, "--", check=False).returncode:
            raise WorktreeError("已提交的内容与当前工作树有差异，请重新核对")
    _git(repo, "merge", "--no-ff", commit, "-m", commit_message or f"Merge {branch}")
    return commit


def discard_worktree(project, task_id: str, *, merged=False) -> dict:
    """Remove an isolated task worktree and delete its temporary branch."""
    repo = _validate_dir(project)
    if not isinstance(task_id, str) or not _SAFE_ID.fullmatch(task_id):
        raise WorktreeError("invalid task_id")
    wt_path = _worktrees_base(repo) / task_id
    branch = f"wb-task/{task_id}"
    if wt_path.exists():
        _git(repo, "worktree", "remove", *([] if merged else ["--force"]), str(wt_path))
    if _git(repo, "branch", "--list", branch).stdout.strip():
        _git(repo, "branch", "-d" if merged else "-D", branch)
    return {"discarded": True, "task_id": task_id, "branch": branch}


def list_task_worktrees(project) -> list[dict]:
    """List active task worktrees under `.workbench/worktrees/`."""
    repo = _validate_dir(project)
    base = repo / ".workbench" / "worktrees"
    if not base.is_dir():
        return []
    items = []
    for p in sorted(base.iterdir(), key=lambda x: x.name.casefold()):
        if p.is_dir() and not _is_link(p):
            items.append({
                "task_id": p.name,
                "branch": f"wb-task/{p.name}",
                "path": str(p.resolve()),
            })
    return items
