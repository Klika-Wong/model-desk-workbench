"""Small synthetic image fixtures for the offline mark exercise and tests."""
import struct
import zlib


def chunk(tag, body):
    return (struct.pack(">I", len(body)) + tag + body +
            struct.pack(">I", zlib.crc32(tag + body)))


def png(color=b"\xc7\x35\x2f", width=1, height=1):
    compressor = zlib.compressobj()
    scanline = b"\x00" + color * width
    pixels = b"".join(compressor.compress(scanline) for _ in range(height)) + compressor.flush()
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) +
            chunk(b"IEND", b""))


def jpeg():
    # One gray pixel, one zero DC coefficient and an immediate end of block.
    def segment(kind, payload):
        return b"\xff" + bytes([kind]) + struct.pack(">H", len(payload) + 2) + payload
    table = b"\x01" + bytes(16)
    return (b"\xff\xd8" + segment(0xdb, b"\x00" + b"\x01" * 64) +
            segment(0xc0, bytes([8, 0, 1, 0, 1, 1, 1, 17, 0])) +
            segment(0xc4, b"\x00" + table + b"\x10" + table) +
            segment(0xda, bytes([1, 1, 0, 0, 63, 0])) + b"\x3f\xff\xd9")


def populate(project):
    """Newest first in the existing catalog. The second page has one older final."""
    import os
    # Keep the exercise independent of Git and any configured user identity.
    memory = project / ".workbench-memory"
    memory.mkdir()
    (memory / "settings.json").write_text('{"version_control":"none"}', encoding="utf-8")
    names = ["黄雨衣-v3.png", "灯塔-v1.jpg", *[f"练习-{n}.png" for n in range(48)], "红外套-v2.png"]
    for i, name in enumerate(names):
        path = project / name
        data = jpeg() if i == 1 else png(b"\xff\xe7\x48" if i == 0 else b"\xc7\x35\x2f")
        with path.open("xb") as image:
            image.write(data)
        os.utime(path, (1700000000-i, 1700000000-i))
