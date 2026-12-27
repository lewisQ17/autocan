"""Build the desktop app icons from the art in packaging/art, standard library only.

    python packaging/make_icons.py [outdir]     -> AutoCAN.png (1024), AutoCAN.ico (Windows), AutoCAN.icns (macOS)

The art is one PNG per size: a flat drawing up to 64 px, a 3D render from 128 px (an OBD-II socket).
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ART = Path(__file__).resolve().parent / "art"


def png(size: int) -> bytes:
    """The committed PNG of the icon at `size` px."""
    return (ART / f"AutoCAN-{size}.png").read_bytes()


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
