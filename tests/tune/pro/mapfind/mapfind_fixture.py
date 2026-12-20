"""Synthetic calibration image for the map finder tests. Everything here is made up by the test: random filler stands in for
code, and the maps are written at known offsets. Nothing comes from a real ECU."""
from __future__ import annotations

import random
import struct

SIZE = 0x10000
RPM = [800, 1200, 1600, 2000, 2800, 3600, 4800, 6400]
LOAD = [10, 25, 40, 60, 80, 100]

MAP_U16 = 0x1000           # x axis (8 x u16 BE), y axis (6 x u16 BE), data 6 x 8 u16 BE
CURVE_S16_LE = 0x3001      # odd address: 10 x s16 LE axis + 10 x s16 LE values
MAP_U8 = 0x5000            # 8 x u8 axis, 6 x u8 axis, 6 x 8 u8 data
MAP_COUNTED = 0x6000       # u16 BE: count 8, axis 8, count 4, axis 4, data 4 x 8
MIRROR = 0x8000            # copy of the MAP_U16 block
CURVE_AXIS = [-400, -300, -200, -100, 0, 100, 200, 300, 400, 500]


def u16_map(r: int, c: int) -> int:
    return 1000 + 37 * r + 11 * c + (r * c) % 3


def build(seed: int = 1, size: int = SIZE) -> bytes:
    rnd = random.Random(seed)
    img = bytearray(rnd.randbytes(size))
    img[0xC000:0xD000] = b"\xff" * 0x1000
    blk = struct.pack(">8H", *RPM) + struct.pack(">6H", *LOAD)
    blk += b"".join(struct.pack(">H", u16_map(r, c)) for r in range(6) for c in range(8))
    img[MAP_U16:MAP_U16 + len(blk)] = blk
    img[MIRROR:MIRROR + len(blk)] = blk
    curve = struct.pack("<10h", *CURVE_AXIS) + struct.pack("<10h", *[50 - 3 * i * i for i in range(10)])
    img[CURVE_S16_LE:CURVE_S16_LE + len(curve)] = curve
    u8 = bytes([20, 40, 60, 80, 100, 120, 140, 160]) + bytes([5, 20, 35, 50, 65, 80])
    u8 += bytes(30 + 4 * r + 3 * c for r in range(6) for c in range(8))
    img[MAP_U8:MAP_U8 + len(u8)] = u8
    cnt = struct.pack(">H", 8) + struct.pack(">8H", *[1000 * (i + 1) for i in range(8)])
    cnt += struct.pack(">H", 4) + struct.pack(">4H", 100, 200, 300, 400)
    cnt += b"".join(struct.pack(">H", 500 + 20 * r + 5 * c) for r in range(4) for c in range(8))
    img[MAP_COUNTED:MAP_COUNTED + len(cnt)] = cnt
    return bytes(img)
