"""Bosch MED17/EDC17 checksum REPORT (verify only), re-implemented from ConnorHowell/medc17-checksum-tool (MIT).

Source: https://github.com/ConnorHowell/medc17-checksum-tool (main.py: block search by the FADECAFE/CAFEAFFE pair, block
header parse, CRC32/ADD32/ADD16 per 32-byte checksum structure; read 2026-12-16). Copyright (c) 2025 Connor Howell, MIT
License; notice in docs/research/tune-pro-bronnen.md.

Deliberately NOT taken from that tool (T1/T2): the RSA signature forging, the CVN (OBD calibration verification number)
manipulation and the multi-variant monitoring-checksum correction. This module only READS: it reports whether the block
checksums of an image are consistent. It is not registered as a ChecksumPlugin (it cannot fix, and a verify-only plug-in
would make AutoCAN's apply step try to fix), so a MED17/EDC17 image keeps checksum status "none" for flashing. Many of these
ECUs also check an RSA signature that this report does not look at. Nothing here has been tested on a real ECU.
"""
from __future__ import annotations

import struct

from .checksum_algos import add16_bosch, add32_le, bosch_crc32_dwords

SOURCE = "https://github.com/ConnorHowell/medc17-checksum-tool"
LICENCE = "MIT"

BLOCK_NAMES = {
    0x10: "Startup Block", 0x20: "Tuning protection", 0x30: "Customer Block", 0x40: "Application software #0",
    0x50: "Application software #1", 0x60: "Dataset #0", 0x70: "Dataset #1", 0x80: "Variant dataset",
    0x90: "Customer Tuning protection", 0xA0: "Application software #2", 0xB0: "Application software #3",
    0xC0: "Absolute constants #0", 0xD0: "Emulation extension chip", 0xE0: "Customer specific", 0xF0: "Ramloader",
    0xF1: "Application Attestation",
}
MAGIC_PAIR = struct.pack("<II", 0xFADECAFE, 0xCAFEAFFE)
MAGIC_OFFSET = 64
BLOCK_CLASSES = (0x80, 0xA0)
BLANK = (0xFFFFFFFF, 0xAFAFAFAF)
SEGMENT_MASK = 0x0FFFFFFF
STRUCT_SIZE = 32
ALGO_NAMES = {0x00: "CRC32", 0x01: "ADD32", 0x10: "ADD16"}
MAX_BLOCKS = 64

TEXT_NL = ("Alleen controle: AutoCAN rapporteert of de Bosch-blokchecksums (CRC32, ADD32, ADD16) kloppen, maar corrigeert ze "
           "niet. Een RSA-handtekening en de monitoring-checksum per variant worden niet gecontroleerd; die moet je schrijftool "
           "afhandelen. Niet getest op een echte ECU.")


def _u32(d: bytes, at: int) -> int:
    return struct.unpack_from("<I", d, at)[0] if at + 4 <= len(d) else 0


def _canon(addr: int) -> int:
    return (addr & SEGMENT_MASK) | 0x80000000


def _is_flash(addr: int) -> bool:
    return 0x80000000 <= addr <= 0x8FFFFFFF or 0xA0000000 <= addr <= 0xAFFFFFFF


def _block_at(d: bytes, hdr: int) -> dict | None:
    if hdr < 0 or hdr + 72 > len(d):
        return None
    if not (d[hdr] in BLOCK_NAMES and d[hdr + 1] == 0 and d[hdr + 3] == 0 and d[hdr + 15] in BLOCK_CLASSES):
        return None
    ident, size, block_end = _u32(d, hdr), _u32(d, hdr + 4), _u32(d, hdr + 12)
    if size < 0x40 or hdr + size > len(d) or _u32(d, hdr + size - 4) != 0xDEADBEEF or not _is_flash(block_end):
        return None
    n = _u32(d, hdr + 0x2C)
    if not 1 <= n <= 8:
        return None
    block_start = block_end + 4 - size
    if not _is_flash(block_start):
        return None
    structs = []
    for i in range(n):
        o = hdr + 0x34 + i * STRUCT_SIZE
        if o + STRUCT_SIZE > len(d):
            break
        structs.append({"offset": o, "start": _u32(d, o + 4), "end": _u32(d, o + 8), "init": _u32(d, o + 12),
                        "expected": _u32(d, o + 16), "algo": struct.unpack_from("<H", d, o + 28)[0] & 0xFF})
    cs_at = hdr + 0x34 + n * STRUCT_SIZE
    return {"bin_start": hdr, "size": size, "type": ident & 0xFF, "name": BLOCK_NAMES[ident & 0xFF],
            "mem_start": block_start, "checksum": _u32(d, cs_at), "adjust": _u32(d, hdr + 0x30), "structs": structs}


def _validate(d: bytes, blk: dict, cs: dict) -> tuple[bool | None, int | None]:
    base = blk["bin_start"] - _canon(blk["mem_start"])
    a = _canon(cs["start"]) + base
    b = _canon(cs["end"]) + base
    if a < 0 or b >= len(d) or a >= b:
        return False, None
    region = d[a:b + 1]
    if cs["algo"] == 0x00:
        v = bosch_crc32_dwords(region, cs["init"])
        return v == (~cs["expected"]) & 0xFFFFFFFF, v
    if cs["algo"] == 0x01:
        v = add32_le(region[:len(region) - len(region) % 4], cs["init"])
        return v == cs["expected"], v
    if cs["algo"] == 0x10:
        v = add16_bosch(region, cs["init"])
        return v == cs["expected"], v
    return None, None


def analyse(data: bytes) -> dict:
    """Read-only report: blocks found, every checksum structure with stored/computed value. ok only when at least one
    programmed block was found and every structure of every programmed block verified."""
    d = bytes(data)
    blocks, checks = [], []
    search = 0
    while len(blocks) < MAX_BLOCKS:
        pos = d.find(MAGIC_PAIR, search)
        if pos < 0:
            break
        search = pos + 1
        blk = _block_at(d, pos - MAGIC_OFFSET)
        if blk is None:
            continue
        blank = blk["checksum"] in BLANK and blk["adjust"] in BLANK
        blocks.append({"offset": blk["bin_start"], "size": blk["size"], "type": blk["type"], "name": blk["name"],
                       "reserved": blank})
        for i, cs in enumerate(blk["structs"]):
            if blank:
                ok, val = None, None
            else:
                ok, val = _validate(d, blk, cs)
            stored = (~cs["expected"]) & 0xFFFFFFFF if cs["algo"] == 0x00 else cs["expected"]
            checks.append({"block": blk["name"], "block_offset": blk["bin_start"], "index": i,
                           "algorithm": ALGO_NAMES.get(cs["algo"], f"onbekend (0x{cs['algo']:02X})"),
                           "area": f"0x{cs['start']:08X}-0x{cs['end']:08X}", "stored": f"0x{stored:08X}",
                           "computed": None if val is None else f"0x{val:08X}",
                           "ok": ok, "reserved": blank})
    used = [c for c in checks if not c["reserved"]]
    ok = bool(used) and all(c["ok"] is True for c in used)
    if not blocks:
        summary = "Geen Bosch MED17/EDC17-blok gevonden: niets gecontroleerd."
    elif ok:
        summary = f"{len(used)} checksum(s) in {len(blocks)} blok(ken) kloppen."
    else:
        bad = sum(1 for c in used if c["ok"] is False)
        unk = sum(1 for c in used if c["ok"] is None)
        summary = f"{bad} checksum(s) kloppen niet, {unk} onbekend, van {len(used)}."
    return {"plugin": "medc17_rapport", "ok": ok, "blocks": blocks, "checks": checks,
            "summary": summary, "text": f"{summary} {TEXT_NL}", "source": SOURCE, "licence": LICENCE,
            "can_fix": False}
