"""Synthetic ECU-like images for the checksum finder tests (no real ECU data)."""
from __future__ import annotations

import random
import struct

SIZE = 0x10000


def make_image(seed: int, size: int = SIZE) -> bytearray:
    """Header, 'code' from a small alphabet, smooth calibration maps that depend on seed, 0xFF padding."""
    rng = random.Random(1234)                       # code is the same in every calibration
    buf = bytearray(b"\xff" * size)
    buf[0:16] = b"AUTOCAN-TEST-ECU"
    alphabet = bytes(range(0x10, 0x10 + 40))
    code_end = size * 3 // 8
    buf[0x100:code_end] = bytes(rng.choice(alphabet) for _ in range(code_end - 0x100))
    cal = random.Random(seed)
    cal_start, cal_end = size * 3 // 8, size // 2
    for i in range(cal_start, cal_end):
        k = i - cal_start
        buf[i] = ((k // 64) * (seed % 7 + 1) + (k % 64) // 8 + cal.randint(0, 1)) & 0xFF
    return buf


def random_image(seed: int, size: int = SIZE) -> bytearray:
    return bytearray(random.Random(seed).randbytes(size))


def put(buf: bytearray, at: int, value: int, width: int, order: str) -> None:
    buf[at:at + width] = value.to_bytes(width, "big" if order == "be" else "little")


def sum_words(data: bytes, fmt: str) -> int:
    return sum(w for (w,) in struct.iter_unpack(fmt, data))
