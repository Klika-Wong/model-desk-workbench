"""Read-only POSIX descriptor traversal for bounded offline inspections."""
from contextlib import contextmanager
import os
import stat


class Changed(OSError):
    """A read crossed a detectable file or directory revision."""


def identity(info):
    if not info.st_ino:
        raise OSError("文件身份不明")
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)


def stamp(info):
    return (*identity(info), info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def inspect_at(parent, name):
    if name in ("", ".", "..") or "/" in name or "\\" in name or ":" in name:
        raise ValueError("路径无效")
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_dev != os.fstat(parent).st_dev):
        raise ValueError("链接、联接或跨卷")
    identity(info)
    return info


@contextmanager
def opened(parent, name, *, directory=False, multiple=False):
    before = inspect_at(parent, name)
    if directory:
        if not stat.S_ISDIR(before.st_mode):
            raise ValueError("目录无效")
    elif not stat.S_ISREG(before.st_mode) or (not multiple and before.st_nlink != 1):
        raise ValueError("来源须为普通单链接文件")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
    try:
        if stamp(os.fstat(fd)) != stamp(before):
            raise Changed("打开时发生变化")
        yield fd
        if stamp(os.fstat(fd)) != stamp(before) or stamp(inspect_at(parent, name)) != stamp(before):
            raise Changed("读取时发生变化")
    finally:
        os.close(fd)


@contextmanager
def project_directory(project):
    if os.name != "posix" or not project.is_absolute() or ".." in project.parts or len(project.parts) < 2:
        raise ValueError("需要本地 POSIX 项目绝对路径")
    # macOS may cross a volume boundary above /Users. Descendants stay on this device.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open("/", flags)
    try:
        for part in project.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def bounded_read(fd, limit):
    if os.fstat(fd).st_size > limit:
        raise ValueError("来源超过大小限制")
    with os.fdopen(fd, "rb", closefd=False) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("来源超过大小限制")
    return data
