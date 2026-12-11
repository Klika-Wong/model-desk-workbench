"""Broker for explicitly approved, bounded text reads from an adjacent project directory."""
import os
from pathlib import Path
from uuid import uuid4

LIMIT = 64 * 1024


def project_file(workdir, raw, allow_new=False):
    """Classify a native file operation. Windows still enforces the sandbox ACL."""
    import stat
    if not isinstance(raw, str) or not raw:
        return False
    path, root = Path(raw), Path(workdir)
    if not path.is_absolute() or len(path.drive) != 2 or path == root or not path.is_relative_to(root):
        return False
    current = root
    parts = path.relative_to(root).parts
    try:
        for index, part in enumerate(parts):
            if part.startswith(".") or part.rstrip(" .") != part or ":" in part or Path(part).is_reserved():
                return False
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                return allow_new and index == len(parts)-1
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
            if index == len(parts)-1:
                return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            if not stat.S_ISDIR(info.st_mode):
                return False
    except (OSError, ValueError):
        return False
    return False


def native_project_files(workdir, tool):
    kind = tool.get("kind")
    if kind not in ("read", "edit"):
        return False
    locations = tool.get("locations") or []
    content = tool.get("content") or []
    if not isinstance(locations, list) or not isinstance(content, list):
        return False
    paths = []
    for loc in locations:
        if not isinstance(loc, dict) or not loc.get("path"):
            return False
        paths.append(loc["path"])
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "diff" or not item.get("path"):
            return False
        paths.append(item["path"])
    args = tool.get("rawInput") or {}
    if not isinstance(args,dict):
        return False
    for key, value in args.items():
        if key in ("path","file_path","AbsolutePath","TargetFile"):
            paths.append(value)
        elif key not in ("content","old_string","new_string","StartLine","EndLine","line","limit",
                         "ReplacementChunks","TargetContent","ReplacementContent","Instruction",
                         "Description","CodeContent","Overwrite","AllowMultiple"):
            return False
    return bool(paths) and all(project_file(workdir,p,allow_new=kind=="edit") for p in paths)


def read_as_project(token, project, workdir, params):
    if token is None or not project_file(workdir,params.get("path")):
        raise ValueError("尚未核对隔离身份或文件范围。")
    return read_request(project,workdir,params,token=token)


def read_request(project, workdir, params, expected=None, *, token=None):
    import win32con
    import win32file
    import win32api
    import pywintypes

    raw = params.get("path")
    if not isinstance(raw, str) or len(raw) > 1000:
        raise ValueError("请选择一个本地文本文件。")
    path = Path(raw)
    area = Path(workdir).parent
    if (not path.is_absolute() or len(path.drive) != 2 or not path.is_relative_to(area)
            or (not path.is_relative_to(workdir) and (area == Path(area.anchor) or not Path(project).is_relative_to(area)))):
        raise ValueError("请求超出此项目可申请的文件范围。")
    parts = path.parts[1:]
    if any(p.startswith(".") or ":" in p or p.rstrip(" .") != p or p in ("", "..") for p in parts):
        raise ValueError("隐藏目录和管理文件不允许通过此通道读取。")
    if path.is_reserved():
        raise ValueError("无效的文件路径。")
    line = params.get("line", 1)
    limit = params.get("limit", LIMIT)
    if type(line) is not int or type(limit) is not int or line < 1 or not 0 < limit <= LIMIT:
        raise ValueError("无效的读取范围。")
    try:
        access = win32con.GENERIC_READ if expected is not None or token is not None else 0x80
        # Open under the actual project token. Check the canonical path on this same
        # handle after reverting, since resolving ancestor names requires additional rights.
        if token is not None:
            import win32security
            win32security.ImpersonateLoggedOnUser(token)
        try:
            handle = win32file.CreateFile(str(path), access, win32con.FILE_SHARE_READ, None,
                win32con.OPEN_EXISTING, 0x00200000, None)
        finally:
            if token is not None:
                win32security.RevertToSelf()
        try:
            final = win32file.GetFinalPathNameByHandle(handle, 0)
            if not final.startswith("\\\\?\\") or Path(final[4:]) != path:
                raise ValueError("文件经过重定向，请求已拒绝。")
            attrs, _, _, modified, volume, high, low, links, indexhi, indexlo = win32file.GetFileInformationByHandle(handle)
            size = (high << 32) | low
            if attrs & (0x400 | win32con.FILE_ATTRIBUTE_DIRECTORY) or links != 1 or size > LIMIT:
                raise ValueError("仅可申请不超过 64 KiB 的普通单链接文件。")
            stamp = (volume, indexhi, indexlo, size, modified)
            if expected is None and token is None:
                return dict(path=str(path), line=line, limit=limit, stamp=stamp, receipt=uuid4().hex)
            if expected is not None and stamp != expected:
                raise ValueError("文件已变化，请重新申请。")
            content = win32file.ReadFile(handle, size)[1] if size else b""
            if b"\0" in content:
                raise ValueError("需要 UTF-8 文本文件。")
            lines = content.decode("utf-8-sig").splitlines(keepends=True)
            return "".join(lines[line-1:line-1+limit])
        finally:
            win32api.CloseHandle(handle)
    except (OSError, pywintypes.error, UnicodeError) as exc:
        raise ValueError("文件不可读取，请重新选择。") from exc

