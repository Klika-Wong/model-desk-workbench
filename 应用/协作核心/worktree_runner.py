"""Git worktree parallel isolation manager and multi-root workspace registry.

Provides:
1. Persistent multi-root registry (`<workbench_root>/.workbench/roots.json`) so users
   can mount multiple top-level directories (e.g. `D:\\Projects`, research folders, C-drive repos)
   and switch active projects inside the native desktop app.
2. Git worktree isolation for parallel agent tasks (`create_task_worktree`,
   `diff_worktree`, `merge_worktree`, `discard_worktree`) so multiple agents can edit
   overlapping modules safely on isolated branches before Brain review & merge.
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from uuid import uuid4

from system_paths import normalize_system_prefix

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
    cand = normalize_system_prefix(Path(path).absolute())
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


def _roots_file(workbench_root, *, create_parent=False) -> Path:
    wb = _validate_dir(workbench_root)
    d = wb / ".workbench"
    if _is_link(d):
        raise WorktreeError("linked .workbench directory refused")
    if d.exists() and not d.is_dir():
        raise WorktreeError(".workbench must be a directory")
    if create_parent:
        d.mkdir(exist_ok=True)
    return d / "roots.json"


def load_workspace_roots(workbench_root, *, include_unavailable=False, for_update=False) -> list[dict]:
    """Return registered top-level workspace directories (always includes workbench_root)."""
    wb = _validate_dir(workbench_root)
    rf = _roots_file(wb)
    roots: list[dict] = []
    seen = set()
    if for_update and (_is_link(rf) or (rf.exists() and not rf.is_file())):
        raise WorktreeError("工作目录登记文件不可写，请先核对 roots.json")
    if rf.is_file() and not _is_link(rf):
        try:
            raw = json.loads(rf.read_text(encoding="utf-8-sig"))
            if for_update and (not isinstance(raw, list) or any(
                    not isinstance(row, dict) or not isinstance(row.get("path"), str)
                    or not Path(row["path"]).is_absolute() for row in raw)):
                raise WorktreeError("工作目录登记格式异常，请先恢复 roots.json")
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        p = normalize_system_prefix(Path(item["path"]))
                        if p.is_absolute() and (include_unavailable or (p.is_dir() and not any(_is_link(x) for x in (p, *p.parents)))):
                            resolved = Path(os.path.normpath(p))
                            if resolved in seen:
                                continue
                            seen.add(resolved)
                            roots.append({
                                "name": str(item.get("name") or p.name),
                                "path": str(resolved),
                            })
        except (OSError, ValueError) as exc:
            if for_update:
                raise WorktreeError("工作目录登记读取失败，请先恢复 roots.json") from exc
    wb_str = str(wb)
    if not any(r["path"].casefold() == wb_str.casefold() for r in roots):
        roots.insert(0, {"name": wb.name, "path": wb_str})
    return roots


def workspace_directory_index(workbench_root):
    """Derive the sidebar hierarchy without writing parent links into the registry."""
    home = normalize_system_prefix(Path(workbench_root))
    rows = load_workspace_roots(home, include_unavailable=True)
    paths = {Path(row["path"]) for row in rows}
    index = {}
    for row in sorted(rows, key=lambda item: Path(item["path"]) != home):
        path = Path(row["path"])
        parent = next((p for p in path.parents if p in paths), None) if path != home else None
        index[path] = dict(row, primary=path == home, parent_path=str(parent) if parent else None,
                           relative_label=str(path.relative_to(parent)) if parent else str(path),
                           available=path.is_dir() and not any(_is_link(x) for x in (path, *path.parents)))
    return index


def workspace_roots_lock(wb):
    return _workbench_file_lock(_roots_file(wb, create_parent=True).with_suffix(".lock"), "工作目录登记")


def acceptance_lock(wb):
    return _workbench_file_lock(_roots_file(wb, create_parent=True).with_name("v6_acceptance.lock"), "任务验收")


@contextmanager
def _workbench_file_lock(path, label, *, wait=True):
    if _is_link(path) or (path.exists() and path.stat().st_nlink != 1):
        raise WorktreeError(f"{label}锁文件异常")
    # The stable file stays in place, so all processes lock the same object.
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                flags = fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
                fcntl.flock(lock.fileno(), flags)
        except OSError as exc:
            if not wait and exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                yield False
                return
            raise WorktreeError(f"无法锁定{label}文件，请稍后重试") from exc
        yield True
        # Closing the handle releases its byte lock or flock.


def _save_roots(wb, roots):
    target = _roots_file(wb, create_parent=True)
    temp = target.with_suffix("." + uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(roots, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def add_workspace_root(workbench_root, folder_path, label: str | None = None) -> list[dict]:
    """Persistently mount a new top-level directory (e.g. D:\\Projects or a research folder)."""
    wb = _validate_dir(workbench_root)
    target = _validate_dir(folder_path)
    with workspace_roots_lock(wb):
        roots = load_workspace_roots(wb, include_unavailable=True, for_update=True)
        target_str = str(target)
        if not any(r["path"].casefold() == target_str.casefold() for r in roots):
            roots.append({"name": (label or target.name).strip() or target.name, "path": target_str})
        _save_roots(wb, roots)
        return roots


def remove_workspace_root(workbench_root, folder_path) -> list[dict]:
    """Unmount a top-level directory (cannot remove the primary workbench_root)."""
    wb = _validate_dir(workbench_root)
    target = normalize_system_prefix(Path(folder_path))
    if target == wb:
        raise WorktreeError("主工作台目录必须保留")
    with workspace_roots_lock(wb):
        registered = load_workspace_roots(wb, include_unavailable=True, for_update=True)
        roots = [r for r in registered if Path(r["path"]) != target]
        if len(roots) == len(registered):
            raise WorktreeError("此目录未登记")
        _save_roots(wb, roots)
        return roots


def project_workdirs(project):
    """Only exact worktree roots reported by Git and sharing the owner's common directory."""
    root = _validate_dir(project)
    choices = [root]
    if not (root / ".git").exists():
        return choices
    try:
        common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        listing = _git(root, "worktree", "list", "--porcelain", "-z").stdout
        for field in listing.split("\0"):
            if not field.startswith("worktree "):
                continue
            try:
                candidate = _validate_dir(field[9:])
                if candidate in choices:
                    continue
                other = _git(candidate, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
                if not other.returncode and Path(other.stdout.strip()) == Path(common):
                    choices.append(candidate)
                elif other.returncode:
                    # Worktrees created by another Windows identity can fail Git's ownership
                    # check. Verify reciprocal metadata inside the trusted repository, without
                    # changing safe.directory or running commands with elevated trust.
                    dotgit = candidate / ".git"
                    if _is_link(dotgit) or not dotgit.is_file() or dotgit.stat().st_size > 4096:
                        continue
                    marker = dotgit.read_text(encoding="utf-8").strip()
                    if not marker.startswith("gitdir: "):
                        continue
                    gitdir = _validate_dir(candidate / marker[8:])
                    if gitdir.parent != Path(common) / "worktrees":
                        continue
                    def metadata(name):
                        file = gitdir / name
                        if not file.is_file() or _is_link(file) or file.stat().st_size > 4096:
                            raise WorktreeError("invalid worktree metadata")
                        return (gitdir / file.read_text(encoding="utf-8").strip()).resolve()
                    if metadata("commondir") == Path(common) and metadata("gitdir") == dotgit:
                        choices.append(candidate)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
    except (OSError, WorktreeError, subprocess.TimeoutExpired):
        pass
    return choices


def connector_scope(bound, cwd, registered):
    """Correct an inherited parent config only from verified registered directories."""
    bound, cwd = _validate_dir(bound), _validate_dir(cwd)
    if cwd == bound:
        return bound, bound
    if not cwd.is_relative_to(bound):
        checkout = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), None)
        if checkout and (checkout / ".git").is_file() and checkout in project_workdirs(bound):
            return bound, checkout
        return bound, bound
    candidates = [p for p in registered if p != bound and p.is_relative_to(bound)]
    # An explicitly registered checkout owns its descendants.
    local = [p for p in candidates if cwd.is_relative_to(p)]
    if local:
        owner = max(local, key=lambda p: len(p.parts))
        return owner, owner
    checkout = next((p for p in (cwd, *cwd.parents) if p.is_relative_to(bound) and (p / ".git").exists()), None)
    if checkout and (checkout / ".git").is_file():
        matches = [p for p in candidates if p.is_dir() and checkout in project_workdirs(p)]
        if len(matches) == 1:
            return matches[0], checkout
        raise WorktreeError("当前工作树没有唯一的已登记项目。请从所属项目打开连接器。")
    return bound, bound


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


def merge_task_branch(project, task_id, commit_message=None, *, verify_snapshot=None, before_publish=None):
    repo = _validate_dir(project)
    if not isinstance(task_id, str) or not _SAFE_ID.fullmatch(task_id):
        raise WorktreeError("invalid task_id")
    wt_path = _worktrees_base(repo) / task_id
    branch = f"wb-task/{task_id}"
    if not wt_path.is_dir():
        raise WorktreeError("worktree not found")

    gitdir = Path(_git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    if any((gitdir / name).exists() for name in (
            "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer")):
        raise WorktreeError("主工作区已有未完成的 Git 操作，请先完成该操作")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    target = _git(repo, "branch", "--show-current").stdout.strip()
    status = _git(wt_path, "status", "--porcelain").stdout.strip()
    if status:
        _git(wt_path, "add", "-A")
        _git(wt_path, "commit", "-m", commit_message or f"Merge isolated task {task_id}")
    commit = _git(wt_path, "rev-parse", "HEAD").stdout.strip()
    if verify_snapshot:
        verify_snapshot()
        if _git(wt_path, "diff", "--quiet", commit, "--", check=False).returncode:
            raise WorktreeError("已提交的内容与当前工作树有差异，请重新核对")
    # A legacy retry (or a no-change task) may already be included.
    if before_publish and _git(repo, "merge-base", "--is-ancestor", commit, base, check=False).returncode == 0:
        before_publish(target, base, commit, base)
        return commit
    # Prepare the real merge on a detached worktree. Conflicts and hook failures
    # can only affect this checkout; the user's index never enters a merge.
    with tempfile.TemporaryDirectory(prefix="wb-merge-") as folder:
        preview = Path(folder) / "checkout"
        _git(repo, "worktree", "add", "--quiet", "--detach", str(preview), base)
        try:
            _git(preview, "merge", "--no-ff", "--no-edit", commit,
                 "-m", commit_message or f"Merge {branch}")
            merged = _git(preview, "rev-parse", "HEAD").stdout.strip()
            if before_publish:
                before_publish(target, base, commit, merged)
            if (_git(repo, "rev-parse", "HEAD").stdout.strip() != base
                    or _git(repo, "branch", "--show-current").stdout.strip() != target):
                raise WorktreeError("合并期间主工作区已切换或更新，请刷新后重试")
            _git(repo, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", merged)
        finally:
            _git(repo, "worktree", "remove", "--force", str(preview))
    return commit


def _registered_task_worktree(repo, path, branch, *, allow_locked=False):
    listing = _git(repo, "worktree", "list", "--porcelain", "-z").stdout
    match = None
    for record in listing.split("\0\0"):
        fields = {}
        for field in record.split("\0"):
            key, _, value = field.partition(" ")
            fields[key] = value
        if "worktree" not in fields or Path(fields["worktree"]) != path:
            continue
        if match is not None or fields.get("branch") != "refs/heads/" + branch:
            raise WorktreeError("工作树登记与任务分支不符，请核对后再清理")
        if "locked" in fields and not allow_locked:
            raise WorktreeError("工作树已锁定，请核对后再清理")
        match = fields
    return match


def discard_worktree(project, task_id: str, *, merged=False, merged_into=None, expected_commit=None) -> dict:
    """Remove an isolated task worktree and delete its temporary branch."""
    repo = _validate_dir(project)
    if not isinstance(task_id, str) or not _SAFE_ID.fullmatch(task_id):
        raise WorktreeError("invalid task_id")
    wt_path = _worktrees_base(repo) / task_id
    branch = f"wb-task/{task_id}"
    registered = _registered_task_worktree(repo, wt_path, branch)
    present = os.path.lexists(wt_path)
    if present and (registered is None or "prunable" in registered or _is_link(wt_path)):
        raise WorktreeError("工作树原路径已被占用，请核对后再清理")
    if registered is not None and not present and "prunable" not in registered:
        raise WorktreeError("Git 尚未确认工作树登记失效，请核对后重试")
    if expected_commit:
        tip = _git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + branch, check=False)
        if (registered is not None and registered.get("HEAD") != expected_commit) or (
                not tip.returncode and tip.stdout.strip() != expected_commit) or (present and
                (_git(wt_path, "branch", "--show-current").stdout.strip() != branch
                 or _git(wt_path, "rev-parse", "HEAD").stdout.strip() != expected_commit)):
            raise WorktreeError("验收后任务分支或工作树已变更，请核对后再清理")
    if registered is not None:
        # Git accepts the full original path for a prunable checkout.
        # A missing directory needs no force, including on explicit discard.
        force = ["--force"] if present and not merged else []
        _git(repo, "worktree", "remove", *force, str(wt_path))
    if _git(repo, "branch", "--list", branch).stdout.strip():
        # Git's safe deletion uses the configured upstream, or the current HEAD.
        # Recovery can run while a different branch is checked out.
        config = (["-c", f"branch.{branch}.remote=.", "-c", f"branch.{branch}.merge=refs/heads/{merged_into}"]
                  if merged and merged_into else [])
        _git(repo, *config, "branch", "-d" if merged else "-D", branch)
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
