"""Bounded, read-only PNG/JPEG inspection for owner-selected files on macOS."""
from __future__ import annotations

from contextlib import ExitStack
import ctypes as c
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import stat
import sys
import zlib

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 4096 * 2048
MAX_EDGE = 8192
INVALID = "图片格式不符、损坏或超过限制"
CHANGED = "文件已变化或不可用，请重新选择"


@dataclass(frozen=True)
class Image:
    relative: str
    device: int
    inode: int
    created_ns: int
    changed_ns: int
    size: int
    sha256: str
    width: int
    height: int


def _check_png(raw):
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(INVALID)
    offset = 8
    while offset + 12 <= len(raw):
        size = int.from_bytes(raw[offset:offset+4], "big")
        kind = raw[offset+4:offset+8]
        end = offset + size + 12
        if (end > len(raw) or kind == b"acTL" or (offset == 8 and kind != b"IHDR")
                or zlib.crc32(memoryview(raw)[offset+4:end-4]) != int.from_bytes(raw[end-4:end], "big")):
            raise ValueError(INVALID)
        if kind == b"IEND":
            if end == len(raw) and size == 0:
                return
            break
        offset = end
    raise ValueError(INVALID)


@lru_cache(maxsize=1)
def _frameworks():
    if sys.platform != "darwin":
        raise ValueError("目前仅在 macOS 上启用图片检查")

    def framework(name):
        return c.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")

    def bind(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result

    cf, io, cg = map(framework, ("CoreFoundation", "ImageIO", "CoreGraphics"))
    ptr, size = c.c_void_p, c.c_size_t
    bind(cf, "CFDataCreate", ptr, ptr, c.c_char_p, c.c_long)
    bind(cf, "CFDataGetLength", c.c_long, ptr)
    bind(cf, "CFRelease", None, ptr)
    bind(cf, "CFDictionaryGetValue", ptr, ptr, ptr)
    bind(cf, "CFNumberGetValue", c.c_bool, ptr, c.c_int, ptr)
    bind(cf, "CFStringGetCString", c.c_bool, ptr, ptr, c.c_long, c.c_uint32)
    bind(io, "CGImageSourceCreateWithData", ptr, ptr, ptr)
    bind(io, "CGImageSourceGetCount", size, ptr)
    bind(io, "CGImageSourceGetType", ptr, ptr)
    bind(io, "CGImageSourceCopyPropertiesAtIndex", ptr, ptr, size, ptr)
    bind(io, "CGImageSourceCreateImageAtIndex", ptr, ptr, size, ptr)
    bind(io, "CGImageSourceGetStatusAtIndex", c.c_int, ptr, size)
    bind(cg, "CGImageGetWidth", size, ptr)
    bind(cg, "CGImageGetHeight", size, ptr)
    bind(cg, "CGImageGetDataProvider", ptr, ptr)
    bind(cg, "CGDataProviderCopyData", ptr, ptr)
    return cf, io, cg


def decode(raw, suffix):
    """Inspect dimensions before requesting pixels. Force lazy ImageIO decoding."""
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError(INVALID)
    if suffix == ".png":
        _check_png(raw)
        expected = b"public.png"
    elif suffix in {".jpg", ".jpeg"} and raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"):
        expected = b"public.jpeg"
    else:
        raise ValueError(INVALID)
    cf, io, cg = _frameworks()
    with ExitStack() as owned:
        def keep(ref):
            if not ref:
                raise ValueError(INVALID)
            owned.callback(cf.CFRelease, ref)
            return ref

        data = keep(cf.CFDataCreate(None, raw, len(raw)))
        src = keep(io.CGImageSourceCreateWithData(data, None))
        kind = io.CGImageSourceGetType(src)
        label = c.create_string_buffer(64)
        if (not kind or not cf.CFStringGetCString(kind, label, len(label), 0x08000100)
                or label.value != expected or io.CGImageSourceGetCount(src) != 1):
            raise ValueError(INVALID)
        props = keep(io.CGImageSourceCopyPropertiesAtIndex(src, 0, None))

        def dimension(name):
            key = c.c_void_p.in_dll(io, "kCGImagePropertyPixel" + name)
            number = cf.CFDictionaryGetValue(props, key)
            result = c.c_int64()
            # kCFNumberSInt64Type = 4
            if not number or not cf.CFNumberGetValue(number, 4, c.byref(result)):
                raise ValueError(INVALID)
            return result.value

        w, h = dimension("Width"), dimension("Height")
        if min(w, h) < 1 or max(w, h) > MAX_EDGE or w * h > MAX_PIXELS:
            raise ValueError(INVALID)
        image = keep(io.CGImageSourceCreateImageAtIndex(src, 0, None))
        provider = cg.CGImageGetDataProvider(image)
        if not provider or (cg.CGImageGetWidth(image), cg.CGImageGetHeight(image)) != (w, h):
            raise ValueError(INVALID)
        pixels = keep(cg.CGDataProviderCopyData(provider))
        if cf.CFDataGetLength(pixels) <= 0 or io.CGImageSourceGetStatusAtIndex(src, 0) != 0:
            raise ValueError(INVALID)
        return w, h


def _fingerprint(info):
    return (info.st_dev, info.st_ino, int(info.st_birthtime * 1_000_000_000), info.st_ctime_ns,
            info.st_mtime_ns, info.st_size, info.st_nlink)


def inspect_file(project: Path, relative: str):
    """Use only after catalog ownership checks. No fallback to following links."""
    if sys.platform != "darwin" or not hasattr(os, "O_NOFOLLOW_ANY"):
        raise ValueError("需要支持 O_NOFOLLOW_ANY 的 macOS Python")
    if not relative or any(p in {"", ".", ".."} for p in relative.split("/")) or "\\" in relative:
        raise ValueError(CHANGED)
    path = project / relative
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_dev != project.stat().st_dev:
            raise ValueError(CHANGED)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW_ANY | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if _fingerprint(info) != _fingerprint(before):
                raise ValueError(CHANGED)
            if not 0 < info.st_size <= MAX_BYTES:
                raise ValueError(INVALID)
            raw = stream.read(MAX_BYTES + 1)
            width, height = decode(raw, path.suffix.lower())
            digest = hashlib.sha256(raw).hexdigest()
            if (len(raw) != info.st_size or _fingerprint(info) != _fingerprint(os.fstat(stream.fileno()))
                    or _fingerprint(info) != _fingerprint(path.lstat())):
                raise ValueError(CHANGED)
            return Image(relative, info.st_dev, info.st_ino, int(info.st_birthtime * 1_000_000_000), info.st_ctime_ns,
                         info.st_size, digest, width, height)
    except OSError:
        raise ValueError(CHANGED) from None
