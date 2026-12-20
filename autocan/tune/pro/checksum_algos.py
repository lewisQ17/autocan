"""Checksum building blocks and a read-only checksum calculator (docs/V4.md; pro round, area "checksums").

Integrity checksums only (CRC and sums). No encryption, no signatures, no seed-key: those are forbidden by T1.
Every algorithm is re-implemented from its description; sources and licences in docs/research/tune-pro-bronnen.md:
- crc32_msb: polynomial 0x04C11DB7, MSB first, no reflection, no final xor. Init 0 = what bri3d/VW_Flash (BSD-2-Clause)
  `lib/checksum.py` + `lib/fastcrc.py` describe for Simos; init 0xFFFFFFFF = CRC-32/MPEG-2 in the reveng CRC catalogue.
- crc32_ieee / jamcrc: CRC-32 (zlib, IEEE 802.3) and its bitwise NOT (CRC-32/JAMCRC, VW_Flash `dsg_checksum.py`).
- bosch_crc32_dwords / add32_le / add16_bosch: ConnorHowell/medc17-checksum-tool (MIT) `calculate_*` descriptions.
- add8_u16: byte sum into 16 bits, matiss/motronic-checksum (MIT) `Checksum16bit`.
- inverted_add16_le: 0xFFFF minus the 16-bit sum of little-endian words, VW_Flash `haldex_checksum.py`.
Nothing here has been tested on a real ECU.
"""
from __future__ import annotations

from ...i18n import t as _t
import struct
import zlib

from ..checksum import ChecksumError

M32 = 0xFFFFFFFF
MAX_CALC = 16 * 1024 * 1024


def _msb_table() -> tuple[int, ...]:
    out = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) & M32 if c & 0x80000000 else (c << 1) & M32
        out.append(c)
    return tuple(out)


_MSB = _msb_table()


def crc32_msb(data: bytes, init: int = 0) -> int:
    """Non-reflected CRC-32 (poly 0x04C11DB7) without final xor; table-driven."""
    crc = init & M32
    t = _MSB
    for b in data:
        crc = ((crc << 8) & M32) ^ t[(crc >> 24) ^ b]
    return crc


def crc32_ieee(data: bytes) -> int:
    return zlib.crc32(data) & M32


def jamcrc(data: bytes) -> int:
    return M32 ^ (zlib.crc32(data) & M32)


def bosch_crc32_dwords(data: bytes, init: int) -> int:
    """Reflected CRC-32 (0xEDB88320) register update over whole little-endian dwords, no pre/post inversion. Bit-for-bit the
    same as feeding the bytes in order, so it equals ~zlib.crc32(data, ~init). A trailing partial dword is ignored."""
    n = len(data) - len(data) % 4
    return (~zlib.crc32(data[:n], (~init) & M32)) & M32


def add32_le(data: bytes, init: int = 0) -> int:
    if len(data) % 4:
        raise ChecksumError(_t("ADD32 werkt op hele 32-bitwoorden: de lengte moet een veelvoud van 4 zijn."))
    s = init
    for (w,) in struct.iter_unpack("<I", data):
        s += w
    return s & M32


def add32_be(data: bytes, init: int = 0) -> int:
    if len(data) % 4:
        raise ChecksumError(_t("ADD32 werkt op hele 32-bitwoorden: de lengte moet een veelvoud van 4 zijn."))
    s = init
    for (w,) in struct.iter_unpack(">I", data):
        s += w
    return s & M32


def add16_le(data: bytes, init: int = 0) -> int:
    if len(data) % 2:
        raise ChecksumError(_t("ADD16 werkt op hele 16-bitwoorden: de lengte moet even zijn."))
    s = init
    for (w,) in struct.iter_unpack("<H", data):
        s += w
    return s & 0xFFFF


def add16_be(data: bytes, init: int = 0) -> int:
    if len(data) % 2:
        raise ChecksumError(_t("ADD16 werkt op hele 16-bitwoorden: de lengte moet even zijn."))
    s = init
    for (w,) in struct.iter_unpack(">H", data):
        s += w
    return s & 0xFFFF


def add16_bosch(data: bytes, init: int) -> int:
    """MED17/EDC17 'ADD16' (algorithm 0x10): 32-bit sum of 16-bit LE words, except that the LAST word is added shifted into
    the high half. `data` is the inclusive region; it needs at least one word."""
    n = len(data)
    if n < 2:
        raise ChecksumError(_t("ADD16 (Bosch) heeft minstens twee bytes nodig."))
    s = init
    pos = 0
    end = n - 1
    while pos <= end - 2:
        s = (s + (data[pos] | data[pos + 1] << 8)) & M32
        pos += 2
    return (s + ((data[pos] | data[pos + 1] << 8) << 16)) & M32


def add8_u16(data: bytes, init: int = 0) -> int:
    return (init + sum(data)) & 0xFFFF


def inverted_add16_le(data: bytes) -> int:
    if len(data) % 2:
        raise ChecksumError(_t("De som werkt op hele 16-bitwoorden: de lengte moet even zijn."))
    return 0xFFFF - add16_le(data, 0)


# ---- calculator (read-only) ---------------------------------------------------------------------------------------------
_ALGOS: dict[str, tuple[str, int, bool, object]] = {
    # id: (Dutch label, width in bits, takes init, function(data, init))
    "crc32_ieee": ("CRC-32 (IEEE/zlib)", 32, False, lambda d, i: crc32_ieee(d)),
    "jamcrc": ("CRC-32/JAMCRC (NOT van CRC-32)", 32, False, lambda d, i: jamcrc(d)),
    "crc32_msb": ("CRC-32 poly 0x04C11DB7, niet gespiegeld, zonder eind-xor (Simos: begin 0)", 32, True,
                  lambda d, i: crc32_msb(d, i)),
    "bosch_crc32": ("CRC-32 per 32-bitwoord zonder inversie (Bosch MED17/EDC17)", 32, True,
                    lambda d, i: bosch_crc32_dwords(d, i)),
    "add8_u16": ("Som van bytes in 16 bit", 16, True, lambda d, i: add8_u16(d, i)),
    "add16_le": ("Som van 16-bitwoorden, little-endian", 16, True, lambda d, i: add16_le(d, i)),
    "add16_be": ("Som van 16-bitwoorden, big-endian", 16, True, lambda d, i: add16_be(d, i)),
    "add32_le": ("Som van 32-bitwoorden, little-endian", 32, True, lambda d, i: add32_le(d, i)),
    "add32_be": ("Som van 32-bitwoorden, big-endian", 32, True, lambda d, i: add32_be(d, i)),
}


def algorithms() -> list[dict]:
    return [{"id": k, "label": v[0], "bits": v[1], "init": v[2]} for k, v in _ALGOS.items()]


def calculate(data: bytes, algo: str, start: int, end: int, init: int = 0) -> dict:
    """Value of `algo` over data[start:end] (end exclusive). Read-only: changes nothing, proves nothing about an ECU."""
    spec = _ALGOS.get(algo) if isinstance(algo, str) else None
    if spec is None:
        raise ChecksumError(_t("Onbekend algoritme. Kies een van: {v}.", v=', '.join(_ALGOS)))
    for v in (start, end, init):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ChecksumError(_t("Begin, einde en beginwaarde moeten gehele getallen zijn."))
    if not (0 <= start < end <= len(data)):
        raise ChecksumError(_t("Het gebied {start}-{end} ligt niet binnen het beeld ({v} bytes).", start=start, end=end, v=len(data)))
    if end - start > MAX_CALC:
        raise ChecksumError(_t("Het gebied is te groot (maximaal 16 MB)."))
    if not 0 <= init <= M32:
        raise ChecksumError(_t("De beginwaarde moet tussen 0 en 0xFFFFFFFF liggen."))
    label, bits, takes_init, fn = spec
    value = fn(bytes(data[start:end]), init if takes_init else 0)  # type: ignore[operator]
    digits = bits // 4
    return {"algorithm": algo, "label": label, "start": start, "end": end, "bytes": end - start,
            "init": init if takes_init else None, "value": value, "hex": f"0x{value:0{digits}X}",
            "note": "Alleen een berekening: AutoCAN past niets aan en zegt hiermee niet dat de ECU dit aanvaardt."}
