"""Generate placeholder app icons (own simple shape, no external branding), standard library only.

    python packaging/make_icons.py [outdir]     -> AutoCAN.png (1024), AutoCAN.ico (Windows), AutoCAN.icns (macOS)

The icon is a dark rounded square with a light "bus line" (a CAN-style two-wire pulse). Replace the three files with your own art
whenever you like; the build only needs the files to exist.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

BG = (24, 32, 44, 255)
LINE = (120, 214, 168, 255)


def _inside_round(x: float, y: float, size: int, r: float) -> bool:
    cx = min(max(x, r), size - r)
    cy = min(max(y, r), size - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def render(size: int) -> bytes:
    """RGBA rows of the icon at `size` px."""
    r = size * 0.22
    thick = max(1.0, size * 0.045)
    # pulse polyline as horizontal/vertical segments in unit coordinates
    pts = [(0.14, 0.62), (0.34, 0.62), (0.34, 0.36), (0.58, 0.36), (0.58, 0.62), (0.86, 0.62)]
    segs = [((a[0] * size, a[1] * size), (b[0] * size, b[1] * size)) for a, b in zip(pts, pts[1:])]
    rows = bytearray()
    for py in range(size):
        rows.append(0)                      # PNG filter: none
        for px in range(size):
            x, y = px + 0.5, py + 0.5
            if not _inside_round(x, y, size, r):
                rows += b"\x00\x00\x00\x00"
                continue
            on = any(min(a[0], b[0]) - thick / 2 <= x <= max(a[0], b[0]) + thick / 2
                     and min(a[1], b[1]) - thick / 2 <= y <= max(a[1], b[1]) + thick / 2 for a, b in segs)
            rows += bytes(LINE if on else BG)
    return bytes(rows)


def png(size: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    head = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(render(size), 9)) + chunk(b"IEND", b"")


def ico(images: dict[int, bytes]) -> bytes:
    """ICO with embedded PNGs (supported since Windows Vista)."""
    sizes = sorted(images)
    out = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    body = b""
    for s in sizes:
        data = images[s]
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return out + body


def icns(images: dict[int, bytes]) -> bytes:
    """ICNS with PNG payloads: ic07=128, ic08=256, ic09=512, ic10=1024."""
    types = {128: b"ic07", 256: b"ic08", 512: b"ic09", 1024: b"ic10"}
    body = b"".join(types[s] + struct.pack(">I", 8 + len(images[s])) + images[s] for s in sorted(types) if s in images)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def build(outdir: Path) -> list[Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    cache = {s: png(s) for s in (16, 32, 48, 64, 128, 256, 512, 1024)}
    files = {
        "AutoCAN.png": cache[1024],
        "AutoCAN.ico": ico({s: cache[s] for s in (16, 32, 48, 64, 128, 256)}),
        "AutoCAN.icns": icns(cache),
    }
    paths = []
    for name, data in files.items():
        p = outdir / name
        p.write_bytes(data)
        paths.append(p)
    return paths


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "icons"
    for written in build(target):
        print(written)
