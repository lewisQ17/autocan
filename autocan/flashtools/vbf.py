"""VBF files (Versatile Binary Format, Volvo and Ford): a readable header and then blocks of address + length + data + CRC.

Layout as publicly described: `vbf_version = 2.x;` and `header { name = value; ... }`; right after the closing brace come the blocks:
4 bytes start address, 4 bytes length (both big-endian), the data, and 2 bytes CRC16 (CCITT, start 0xFFFF) over the data. The header
field file_checksum is a CRC32 over everything after the header. data_format_identifier: high half = packing, low half = encryption.

AutoCAN reads unpacked, unencrypted, unsigned files only and never works around the rest. Not tried with a file for a real computer.
"""
from __future__ import annotations

import binascii
import re
import zlib

from ..i18n import t as _t
from ..tune.pro.formats import MAX_IMAGE, FormatError, Segments

MAX_HEADER = 256 * 1024
MAX_BLOCKS = 4096
# a comment is spelled out (no .*?): with a lazy dot 160 bytes of comments kept the whole app busy for ever
START = re.compile(rb"\s*(?://[^\n]*\n\s*|/\*(?:[^*]|\*(?!/))*\*/\s*)*vbf_version\s*=")
SIGNED_KEYS = ("sw_signature", "sw_signature_dev", "sw_signature_prod")


def is_vbf(data: bytes) -> bool:
    return START.match(bytes(data[:4096]).lstrip(b"\xef\xbb\xbf")) is not None


def _header(data: bytes) -> tuple[dict[str, str], int]:
    """({field: raw value}, offset of the first block). Walks quotes, comments and nested braces."""
    text = bytes(data[:MAX_HEADER]).decode("latin-1")
    m = re.search(r"\bheader\s*\{", text)
    if m is None:
        raise FormatError(_t("Dit VBF-bestand heeft geen leesbare kop."))
    fields: dict[str, str] = {}
    depth, buf, i, n = 0, [], m.end(), len(text)
    while i < n:
        c = text[i]
        if c == '"':
            end = text.find('"', i + 1)
            if end < 0:
                break
            buf.append(text[i:end + 1])
            i = end + 1
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end + 1
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i)
            i = n if end < 0 else end + 2
            continue
        if c == "}" and depth == 0:
            return fields, i + 1
        if c == ";" and depth == 0:
            key, eq, value = "".join(buf).partition("=")
            if eq and re.fullmatch(r"\s*\w{1,64}\s*", key):
                fields[key.strip().lower()] = value.strip()
            buf = []
        else:
            depth += (c == "{") - (c == "}")
            buf.append(c)
        i += 1
    raise FormatError(_t("De kop van dit VBF-bestand is niet volledig."))


def _number(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw.strip(), 0)
    except ValueError:
        return None


def parse_vbf(data: bytes) -> Segments:
    fields, pos = _header(data)
    if any(k in fields for k in SIGNED_KEYS):
        raise FormatError(_t("Dit VBF-bestand is ondertekend door de maker van de auto. De computer controleert die handtekening zelf, en AutoCAN zet zulke bestanden niet om en omzeilt niets."))
    if "data_format_identifier" in fields:
        dfi = _number(fields["data_format_identifier"])
        if dfi is None or dfi & 0x0F:
            raise FormatError(_t("De gegevens in dit VBF-bestand zijn versleuteld. AutoCAN leest geen versleutelde bestanden."))
        if dfi:
            raise FormatError(_t("De gegevens in dit VBF-bestand zijn ingepakt op een manier die alleen de maker kent. AutoCAN kan ze niet lezen."))
    kind = fields.get("sw_part_type", "").strip('" ').upper()
    if kind == "SBL":
        raise FormatError(_t("Dit VBF-bestand is een hulpprogramma dat een computer tijdelijk inlaadt, geen inhoud voor zijn geheugen."))
    body = memoryview(data)[pos:]
    want = _number(fields.get("file_checksum"))
    if want is None:
        raise FormatError(_t("Dit VBF-bestand noemt geen controlesom, dus AutoCAN weet niet of het heel is."))
    if zlib.crc32(body) & 0xFFFFFFFF != want:
        raise FormatError(_t("De controlesom van dit VBF-bestand klopt niet: het is beschadigd of niet volledig."))
    seg = Segments("vbf")
    seg.header = " ".join(x for x in (fields.get("sw_part_number", "").strip('" '), kind) if x)[:60]
    at, total = 0, 0
    while at < len(body):
        if at + 8 > len(body):
            raise FormatError(_t("Een blok in dit VBF-bestand is afgekapt."))
        addr = int.from_bytes(body[at:at + 4], "big")
        size = int.from_bytes(body[at + 4:at + 8], "big")
        end = at + 8 + size
        if not size or end + 2 > len(body) or addr + size > 1 << 32:
            raise FormatError(_t("Een blok in dit VBF-bestand is afgekapt of heeft een onmogelijke lengte."))
        chunk = bytes(body[at + 8:end])
        if binascii.crc_hqx(chunk, 0xFFFF) != int.from_bytes(body[end:end + 2], "big"):
            raise FormatError(_t("De controlesom van het blok op adres 0x{addr} klopt niet.", addr=format(addr, "X")))
        total += size
        seg.runs.append((addr, chunk))
        if total > MAX_IMAGE or len(seg.runs) > MAX_BLOCKS:
            raise FormatError(_t("Het bestand bevat te veel gegevens."))
        at = end + 2
    if not seg.runs:
        raise FormatError(_t("Dit VBF-bestand bevat geen gegevens."))
    return seg
