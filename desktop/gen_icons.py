"""Generate minimal crisp TraceCode desktop icons (PNG + ICO) with pure Python stdlib."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent / "src-tauri" / "icons"


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _render_icon_rgba(size: int) -> bytes:
    bg = (26, 25, 23, 255)      # #1A1917 ink
    fg = (247, 245, 240, 255)   # #F7F5F0 warm paper
    accent = (27, 107, 80, 255) # #1B6B50 editorial green

    buf = bytearray(size * size * 4)
    def set_px(x: int, y: int, c: tuple[int, int, int, int]) -> None:
        if 0 <= x < size and 0 <= y < size:
            i = (y * size + x) * 4
            buf[i : i + 4] = bytes(c)

    margin = max(1, size // 16)
    rad = max(2, size // 5)
    for y in range(size):
        for x in range(size):
            # Rounded square mask
            cx = max(margin + rad - x, 0, x - (size - 1 - margin - rad))
            cy = max(margin + rad - y, 0, y - (size - 1 - margin - rad))
            if cx * cx + cy * cy <= rad * rad:
                set_px(x, y, bg)

    # Bottom accent bar
    bar_h = max(2, size // 10)
    for y in range(size - margin - bar_h - max(1, size // 12), size - margin - max(1, size // 12)):
        for x in range(margin + size // 7, size - margin - size // 7):
            set_px(x, y, accent)

    # Minimal geometric "TC" monogram
    thick = max(2, size // 11)
    top = int(size * 0.24)
    bot = int(size * 0.68)
    # T top bar
    for y in range(top, top + thick):
        for x in range(int(size * 0.16), int(size * 0.48)):
            set_px(x, y, fg)
    # T stem
    tx = int(size * 0.32) - thick // 2
    for y in range(top, bot):
        for x in range(tx, tx + thick):
            set_px(x, y, fg)
    # C block
    cx0, cx1 = int(size * 0.56), int(size * 0.84)
    for y in range(top, top + thick):
        for x in range(cx0, cx1):
            set_px(x, y, fg)
    for y in range(bot - thick, bot):
        for x in range(cx0, cx1):
            set_px(x, y, fg)
    for y in range(top, bot):
        for x in range(cx0, cx0 + thick):
            set_px(x, y, fg)

    return bytes(buf)


def _encode_png(size: int, rgba: bytes) -> bytes:
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw.extend(rgba[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _png_chunk(b"IEND", b"")


def _encode_ico(png_bytes: bytes, size: int = 32) -> bytes:
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", size if size < 256 else 0, size if size < 256 else 0, 0, 0, 1, 32, len(png_bytes), 22)
    return header + entry + png_bytes


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, sz in [("32x32.png", 32), ("128x128.png", 128), ("128x128@2x.png", 256), ("icon.png", 256)]:
        png = _encode_png(sz, _render_icon_rgba(sz))
        (OUT / name).write_bytes(png)
    ico_png = _encode_png(64, _render_icon_rgba(64))
    (OUT / "icon.ico").write_bytes(_encode_ico(ico_png, 64))
    print(f"ICONS_GENERATED at {OUT}")


if __name__ == "__main__":
    main()
