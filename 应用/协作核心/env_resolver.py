"""Read-only environment discovery and optional hardlink planning."""
from pathlib import Path, PureWindowsPath
import shutil
import sys


class EnvResolverError(ValueError):
    pass


def _unlinked(path):
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise EnvResolverError("symlinks and directory junctions are not allowed")


def _directories(workspace_root, target_rel_dir):
    try:
        root = Path(workspace_root).absolute()
        _unlinked(root)
        root = root.resolve(strict=True)
        rel = Path(target_rel_dir)
        windows = PureWindowsPath(target_rel_dir)
        if rel.is_absolute() or windows.drive or windows.root or ".." in rel.parts or ".." in windows.parts:
            raise EnvResolverError("target must remain within workspace_root")
        target = root / rel
        _unlinked(target)
        target = target.resolve()
        if not target.is_relative_to(root):
            raise EnvResolverError("target escapes workspace_root")
        if not root.is_dir() or (target.exists() and not target.is_dir()):
            raise EnvResolverError("expected directory")
        return root, target
    except (OSError, RuntimeError, TypeError) as exc:
        raise EnvResolverError("invalid or unavailable environment path") from exc


def _python(env):
    for suffix in ("Scripts/python.exe", "bin/python"):
        candidate = env / suffix
        _unlinked(candidate)
        if candidate.is_file():
            return str(candidate)
    return None


def _uv():
    return shutil.which("uv") or shutil.which("uv.exe") or (
        str(Path.home() / ".local/bin/uv.exe")
        if (Path.home() / ".local/bin/uv.exe").is_file() else None)


def resolve_environment(workspace_root, target_rel_dir="") -> dict:
    root, target = _directories(workspace_root, target_rel_dir)
    result = dict(directory=str(target), ram_overhead_mb=0, disk_cloned=False,
                  uv_available=bool(_uv()))
    current = target
    while True:
        for name in (".venv", "venv"):
            executable = _python(current / name)
            if executable:
                return dict(result, strategy="reuse_nearest",
                            source_dir=current.relative_to(root).as_posix(),
                            python_executable=executable)
        if current == root:
            break
        current = current.parent
    executable = _python(root / ".runtime/venv")
    if executable:
        return dict(result, strategy="workbench_runtime", source_dir=".runtime",
                    python_executable=executable)
    return dict(result, strategy="system_fallback", source_dir=None,
                python_executable=sys.executable)


def plan_isolated_env(workspace_root, target_rel_dir) -> dict:
    root, target = _directories(workspace_root, target_rel_dir)
    _unlinked(target / ".venv")
    uv = _uv()
    return dict(directory=str(target), strategy="isolated_hardlink",
                command=[uv or "uv", "venv", "--link-mode=hardlink", str(target / ".venv")],
                uv_available=bool(uv), disk_cloned=False, ram_overhead_mb=0,
                executed=False,
                explanation="按需运行此命令创建环境；仅返回计划，不写入磁盘。硬链接受文件系统和 uv 支持限制。")
