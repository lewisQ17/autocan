"""Self-built test images for the checksum plug-ins. Every expected value is computed HERE with an independent, deliberately
naive implementation written from the algorithm description (not with the code under test). No real ECU file is used."""
from __future__ import annotations

import random
import struct
import zlib

M32 = 0xFFFFFFFF


# ---- independent reference implementations -------------------------------------------------------------------------------
def ref_crc32_msb(data: bytes, init: int = 0) -> int:
    """CRC, polynomial 0x04C11DB7, MSB first, no reflection, no final xor (bit by bit)."""
    crc = init
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & M32 if crc & 0x80000000 else (crc << 1) & M32
    return crc


def ref_bosch_crc(data: bytes, init: int) -> int:
    """Reflected CRC-32 (IEEE) register update without pre/post inversion, whole dwords only = ~zlib(~init)."""
    n = len(data) - len(data) % 4
    return (~zlib.crc32(data[:n], (~init) & M32)) & M32


def rnd(n: int, seed: int) -> bytearray:
    r = random.Random(seed)
    return bytearray(r.getrandbits(8) for _ in range(n))


def le32(v: int) -> bytes:
    return struct.pack("<I", v & M32)


def be32(v: int) -> bytes:
    return struct.pack(">I", v & M32)


# ---- Simos CAL (VW_Flash layout, Simos18.1/18.6 numbers) ------------------------------------------------------------------
S18_CAL_BASE = 0xA0800000
S18_CAL_LEN = 0x7FC00
S18_FULL = 4 * 1024 * 1024
S18_FULL_CAL = 0x200000
S18_FULL_ASW1 = 0x40000
S12_CAL_BASE = 0xA0040000
S12_CAL_LEN = 0x6FC00

CRC_REGIONS = ((0x400, 0x1FFF), (0x3000, 0x3FFF))     # inclusive ends (VW_Flash); the first covers the ECM3 slot at 0x400
ECM3_RANGE = (0x5000, 0x6000)                         # end exclusive (VW_Flash range(start, end, 4))


def _simos_finish(cal: bytearray, ecm3_known_range: tuple[int, int] | None) -> None:
    """Write correct ECM3 (if a range is given) then the CRC header checksum, in that order."""
    if ecm3_known_range is not None:
        init = (struct.unpack_from("<I", cal, 0x408)[0] << 32) + struct.unpack_from("<I", cal, 0x40C)[0]
        s = init
        for j in range(ecm3_known_range[0], ecm3_known_range[1], 4):
            s += struct.unpack_from("<I", cal, j)[0]
        s &= (1 << 64) - 1
        cal[0x400:0x404] = le32(s >> 32)
        cal[0x404:0x408] = le32(s)
    blob = b"".join(bytes(cal[a:b + 1]) for a, b in CRC_REGIONS)
    cal[0x304:0x308] = le32(ref_crc32_msb(blob, 0))


def simos_cal(*, base: int = S18_CAL_BASE, length: int = S18_CAL_LEN, ecm3: str = "cal", version: bytes = b"ZZTEST00",
              seed: int = 1) -> bytearray:
    """A CAL block with a CRC header at 0x300 and an ECM3 header at 0x400. ecm3: 'cal' = addresses in the CAL itself,
    'none' = no addresses in CAL (needs ASW1 or the CSV), 'csv' = like none but with a CSV calibration version."""
    cal = rnd(length, seed)
    cal[0x300:0x500] = bytes(0x200)
    cal[0x23:0x2B] = version
    cal[0x300:0x304] = le32(0)
    cal[0x308] = len(CRC_REGIONS)
    for i, (a, b) in enumerate(CRC_REGIONS):
        cal[0x30C + 8 * i:0x310 + 8 * i] = le32(base + a)
        cal[0x310 + 8 * i:0x314 + 8 * i] = le32(base + b)
    cal[0x408:0x40C] = le32(0x00000001)       # initial value high
    cal[0x40C:0x410] = le32(0x12345678)       # initial value low
    cal[0x410:0x414] = le32(1)                # one ECM3 area
    rng = ECM3_RANGE
    if ecm3 == "cal":
        cal[0x418:0x41C] = le32(base + rng[0])
        cal[0x41C:0x420] = le32(base + rng[1])
        known = rng
    else:
        cal[0x418:0x420] = bytes(8)
        known = None
    _simos_finish(cal, known)
    return cal


def simos_full_bin(seed: int = 2) -> bytearray:
    """4 MiB full image (S18.1 offsets): CAL at 0x200000 without ECM3 addresses; ASW1 at 0x40000 holds them at +0x520."""
    full = rnd(S18_FULL, seed)
    cal = simos_cal(ecm3="none", seed=seed + 1)
    asw1 = S18_FULL_ASW1
    full[asw1 + 0x520:asw1 + 0x524] = le32(S18_CAL_BASE + ECM3_RANGE[0])
    full[asw1 + 0x524:asw1 + 0x528] = le32(S18_CAL_BASE + ECM3_RANGE[1])
    _simos_finish(cal, ECM3_RANGE)
    full[S18_FULL_CAL:S18_FULL_CAL + S18_CAL_LEN] = cal
    return full


# ---- DSG / Haldex ---------------------------------------------------------------------------------------------------------
def dq250_block(n: int, seed: int) -> bytearray:
    b = rnd(n, seed)
    b[-4:] = le32(M32 ^ zlib.crc32(bytes(b[:-4])))
    return b


def dq381_block(n: int, base: int, seed: int) -> bytearray:
    b = rnd(n, seed)
    start, end = 0x100, n - 1
    b[0x38:0x3C] = be32(base + start)
    b[0x3C:0x40] = be32(base + end)
    b[0x44:0x48] = be32(zlib.crc32(bytes(b[start:end + 1])))
    return b


def haldex_block(n: int, loc: int, seed: int) -> bytearray:
    b = rnd(n, seed)
    rest = bytes(b[:loc]) + bytes(b[loc + 0xA:])
    s = 0
    for i in range(0, len(rest), 2):
        s = (s + (rest[i] | rest[i + 1] << 8)) & 0xFFFF
    b[loc + 8:loc + 10] = struct.pack("<H", 0xFFFF - s)
    return b


# ---- Bosch Motronic (BMW DME) ---------------------------------------------------------------------------------------------
def motronic_173(seed: int = 5) -> bytearray:
    b = rnd(0x8000, seed)
    b[0x1EFC:0x1F00] = bytes([0x03, 0x9F, 0x23, 0x01])
    b[0x2000:0x2004] = bytes([0x02, 0x25, 0x52, 0xFF])
    s = (0xB51F + sum(b[0:0x1F00]) + sum(b[0x2000:0x8000])) & 0xFFFF
    b[0x1F00:0x1F02] = struct.pack(">H", s)
    return b


def motronic_402_098(seed: int = 6) -> bytearray:
    b = rnd(0x8000, seed)
    b[0x6AFE:0x6B01] = bytes(3)
    b[0x7B12:0x7B16] = bytes([0x40, 0x22, 0x13, 0x4F])
    b[0x7B16:0x7B18] = struct.pack(">H", sum(b[0x6AFE:0x7B16]) & 0xFFFF)
    return b


# ---- Bosch MED17/EDC17 block (verify-only report) -------------------------------------------------------------------------
MED_BLOCK_MEM = 0xA0020000
MED_SIZE = 0x400


def medc17_image() -> bytearray:
    """One 'Dataset #0' block (0x60) at file offset 0 with three checksum structures: ADD32, CRC32, ADD16."""
    img = rnd(MED_SIZE + 0x100, 9)
    img[MED_SIZE:] = b"\xFF" * 0x100
    h = bytearray(img[:0x34 + 3 * 32 + 4])
    block_end = MED_BLOCK_MEM + MED_SIZE - 4
    h[0:4] = le32(0x60)
    h[4:8] = le32(MED_SIZE)
    h[0x0C:0x10] = le32(block_end)
    h[0x2C:0x30] = le32(3)
    h[0x30:0x34] = le32(0)
    img[:len(h)] = h
    img[MED_SIZE - 4:MED_SIZE] = le32(0xDEADBEEF)

    def struct_at(i, start, end, init, expected, algo):
        o = 0x34 + 32 * i
        img[o:o + 32] = bytes(32)
        img[o + 4:o + 8] = le32(MED_BLOCK_MEM + start)
        img[o + 8:o + 12] = le32(MED_BLOCK_MEM + end)
        img[o + 12:o + 16] = le32(init)
        img[o + 16:o + 20] = le32(expected)
        img[o + 28:o + 30] = struct.pack("<H", algo)

    # ADD32 over 0x100..0x1FF, last dword = compensation so the sum hits 0xCAFEAFFE
    s = 0xFADECAFE + sum(struct.unpack_from("<I", img, j)[0] for j in range(0x100, 0x1FC, 4))
    img[0x1FC:0x200] = le32(0xCAFEAFFE - s)
    struct_at(0, 0x100, 0x1FF, 0xFADECAFE, 0xCAFEAFFE, 0x01)
    # CRC32 over 0x200..0x2FF: the stored expected value is the complement of the register
    struct_at(1, 0x200, 0x2FF, 0xFADECAFE, (~ref_bosch_crc(bytes(img[0x200:0x300]), 0xFADECAFE)) & M32, 0x00)
    # ADD16 over 0x300..0x3BF: words, the last word lands in the high half
    s16 = 0x11111111
    pos = 0x300
    while pos <= 0x3BF - 2:
        s16 = (s16 + (img[pos] | img[pos + 1] << 8)) & M32
        pos += 2
    s16 = (s16 + ((img[pos] | img[pos + 1] << 8) << 16)) & M32
    struct_at(2, 0x300, 0x3BF, 0x11111111, s16, 0x10)
    return img
