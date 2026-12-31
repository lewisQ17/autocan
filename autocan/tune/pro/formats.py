"""File formats that tuners exchange (Intel HEX, Motorola S-record, raw .bin, multi-region images, multi-file RomRaider defs).

Own implementation from the public format descriptions (see docs/research/tune-pro-bronnen.md, section "Formaten"); no
third-party code. Pure functions, no I/O. All errors are `FormatError` with a Dutch message. Nothing has been tested on a real
ECU or with files from a real tool; the formats themselves are checked with their own record checksums and round-trips.

Address mapping: HEX/S-record files carry CPU addresses. A calibration image is a flat byte string, so the caller picks a
`base` (the CPU address of image offset 0; default = lowest address in the file). Gaps between records are filled with `fill`
(default 0xFF, the erased state of flash) and reported; overlapping records with different bytes are refused.

v8: a HEX or S-record file without its end record is shown but not imported (a cut-off file must never reach a computer), and VBF
(flashtools/vbf.py) and unencrypted ODX/PDX flash data (flashtools/odx.py) are read into the same Segments.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Sequence

from ..defs import DefError
from ..defs._common import Node, clip, parse_xml_safe
from ..defs.project import is_project
from ..defs import romraider
from ..defs.json_def import to_json_def
from ..model import CalDef

MAX_IMAGE = 16 * 1024 * 1024
MAX_TEXT = 64 * 1024 * 1024
MAX_REGIONS = 64


class FormatError(ValueError):
    """str(e) is a Dutch sentence."""


@dataclass(slots=True)
class Segments:
    """Parsed record file: (address, bytes) runs in file order, plus the start address when the file has one."""
    fmt: str                                   # "ihex" | "srec" | "vbf" | "odx" | "pdx"
    runs: list[tuple[int, bytes]] = field(default_factory=list)
    start: int | None = None
    header: str = ""
    notes: list[str] = field(default_factory=list)
    incomplete: str = ""                       # Dutch reason why the file looks cut off; "" = complete

    @property
    def low(self) -> int:
        return min(a for a, _ in self.runs)

    @property
    def high(self) -> int:                     # exclusive
        return max(a + len(b) for a, b in self.runs)

    def total_bytes(self) -> int:
        return sum(len(b) for _, b in self.runs)


# ---- Intel HEX ---------------------------------------------------------------------------------------------------------------
def _hexbytes(s: str, line_no: int) -> bytes:
    if len(s) % 2 or not re.fullmatch(r"[0-9A-Fa-f]*", s):
        raise FormatError(_t("Regel {line_no}: ongeldige hexadecimale tekens of oneven lengte.", line_no=line_no))
    return bytes.fromhex(s)


def parse_ihex(text: str) -> Segments:
    """Intel HEX: ':' LL AAAA TT data CC. Types 00 data, 01 end, 02 extended segment, 04 extended linear, 03/05 start address.
    Checksum: two's complement of the low byte of the sum of all other bytes."""
    seg = Segments("ihex")
    upper = 0
    ended = False
    total = 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if ended:
            raise FormatError(_t("Regel {n}: er staat tekst na het eindrecord (type 01).", n=n))
        if line[0] != ":":
            raise FormatError(_t("Regel {n}: een Intel HEX-regel begint met ':'.", n=n))
        b = _hexbytes(line[1:], n)
        if len(b) < 5:
            raise FormatError(_t("Regel {n}: te kort voor een Intel HEX-record.", n=n))
        ll, addr, typ = b[0], (b[1] << 8) | b[2], b[3]
        if len(b) != ll + 5:
            raise FormatError(_t("Regel {n}: de lengte in het record klopt niet met de regel.", n=n))
        if sum(b) & 0xFF:
            raise FormatError(_t("Regel {n}: de controlesom van het record klopt niet.", n=n))
        data = b[4:4 + ll]
        if typ == 0:
            total += ll
            if total > MAX_IMAGE * 4:
                raise FormatError(_t("Het bestand bevat te veel gegevens."))
            a = upper + addr
            if a + ll > 1 << 32:
                raise FormatError(_t("Regel {n}: het adres loopt voorbij 32 bit.", n=n))
            if ll:
                seg.runs.append((a, bytes(data)))
        elif typ == 1:
            if ll:
                raise FormatError(_t("Regel {n}: het eindrecord moet leeg zijn.", n=n))
            ended = True
        elif typ == 2:
            if ll != 2:
                raise FormatError(_t("Regel {n}: ongeldig segmentadres-record.", n=n))
            upper = ((data[0] << 8) | data[1]) << 4
        elif typ == 4:
            if ll != 2:
                raise FormatError(_t("Regel {n}: ongeldig lineair adres-record.", n=n))
            upper = ((data[0] << 8) | data[1]) << 16
        elif typ == 3:
            if ll != 4:
                raise FormatError(_t("Regel {n}: ongeldig startadres-record.", n=n))
            seg.start = int.from_bytes(data, "big")
        elif typ == 5:
            if ll != 4:
                raise FormatError(_t("Regel {n}: ongeldig startadres-record.", n=n))
            seg.start = int.from_bytes(data, "big")
        else:
            raise FormatError(_t("Regel {n}: onbekend recordtype {typ}.", n=n, typ=format(typ, "02X")))
    if not ended:
        seg.incomplete = _t("Het eindrecord (:00000001FF) ontbreekt; het bestand is mogelijk afgekapt.")
        seg.notes.append(seg.incomplete)
    if not seg.runs:
        raise FormatError(_t("Het Intel HEX-bestand bevat geen gegevens."))
    return seg


# ---- Motorola S-record -------------------------------------------------------------------------------------------------------
_SADDR = {"1": 2, "2": 3, "3": 4}              # data records: address bytes
_SSTART = {"7": 4, "8": 3, "9": 2}


def parse_srec(text: str) -> Segments:
    """Motorola S-record: 'S' T CC addr data SS. S0 header, S1/S2/S3 data (16/24/32-bit address), S5/S6 record count,
    S7/S8/S9 end + start address. CC = count of the bytes that follow it; SS = ones' complement of the low byte of the sum of
    CC, address and data bytes."""
    seg = Segments("srec")
    data_records = 0
    total = 0
    counted: int | None = None
    ended = False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if ended:
            raise FormatError(_t("Regel {n}: er staat tekst na het eindrecord.", n=n))
        if len(line) < 4 or line[0] not in "Ss" or not line[1].isdigit():
            raise FormatError(_t("Regel {n}: een S-record begint met 'S' en een cijfer.", n=n))
        typ = line[1]
        b = _hexbytes(line[2:], n)
        if len(b) < 2 or b[0] != len(b) - 1:
            raise FormatError(_t("Regel {n}: de lengte in het S-record klopt niet met de regel.", n=n))
        if ((~sum(b[:-1])) & 0xFF) != b[-1]:
            raise FormatError(_t("Regel {n}: de controlesom van het S-record klopt niet.", n=n))
        body = b[1:-1]
        if typ == "0":
            seg.header = clip(body[2:].decode("latin-1", "replace").strip("\x00 "), 60)
        elif typ in _SADDR:
            if counted is not None:
                raise FormatError(_t("Regel {n}: er staan gegevens na de telling van de records.", n=n))
            k = _SADDR[typ]
            if len(body) < k:
                raise FormatError(_t("Regel {n}: S{typ}-record is te kort.", n=n, typ=typ))
            addr, data = int.from_bytes(body[:k], "big"), body[k:]
            data_records += 1
            total += len(data)
            if total > MAX_IMAGE * 4:
                raise FormatError(_t("Het bestand bevat te veel gegevens."))
            if data:
                seg.runs.append((addr, bytes(data)))
        elif typ in ("5", "6"):
            counted = int.from_bytes(body, "big")
        elif typ in _SSTART:
            if len(body) != _SSTART[typ]:
                raise FormatError(_t("Regel {n}: S{typ}-record heeft een verkeerde lengte.", n=n, typ=typ))
            seg.start = int.from_bytes(body, "big")
            ended = True
        else:
            raise FormatError(_t("Regel {n}: onbekend recordtype S{typ}.", n=n, typ=typ))
    if counted is not None and counted != data_records:
        raise FormatError(_t("Het aantal gegevensrecords ({data_records}) komt niet overeen met de telling in het bestand ({counted}).", data_records=data_records, counted=counted))
    if not ended:
        note = _t("Het eindrecord (S7/S8/S9) ontbreekt; het bestand is mogelijk afgekapt.")
        seg.notes.append(note)
        seg.incomplete = "" if counted is not None else note       # a matching record count proves that nothing is missing
    if not seg.runs:
        raise FormatError(_t("Het S-record-bestand bevat geen gegevens."))
    return seg


# ---- detection ---------------------------------------------------------------------------------------------------------------
PROPRIETARY_EXT = (".slave", ".kess", ".kess3", ".ktag", ".mmc")
PROPRIETARY_NL = ("Dit lijkt een bestand van een tuning-tool (bijvoorbeeld een slave-bestand van KESS of Autotuner). Zulke bestanden "
                  "zijn versleuteld of in een eigen indeling en AutoCAN leest ze niet. Exporteer in die tool een onversleuteld "
                  "origineel (.bin of .ori) en importeer dat.")
_IHEX_LINE = re.compile(rb"^:[0-9A-Fa-f]{10,}\s*$")
_SREC_LINE = re.compile(rb"^[Ss][0-9][0-9A-Fa-f]{4,}\s*$")


def sniff_image_format(data: bytes, filename: str = "") -> str:
    """"ihex" | "srec" | "vbf" | "odx" | "pdx" | "bin". Content decides; raises FormatError for a proprietary tool file (by
    extension)."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in PROPRIETARY_EXT:
        raise FormatError(PROPRIETARY_NL)
    if is_project(data):
        raise FormatError(_t("Dit is een projectbestand met tabellen en beelden. Laad het bij Tunen > Overzicht > Mijn bestanden."))
    if data[:4] == b"PK\x03\x04":
        return "pdx"
    if b"<ODX" in data[:65536] and data[:64].lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"<":
        return "odx"
    if b"vbf_version" in data[:4096]:
        from ...flashtools.vbf import is_vbf
        if is_vbf(data):
            return "vbf"
    if ext in (".vbf", ".odx", ".odx-f", ".pdx"):        # never treat a damaged container as a raw image
        raise FormatError(_t("Dit bestand is geen geldig {ext}-bestand.", ext=ext[1:].upper()))
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    first = head.split(b"\n", 1)[0].strip(b"\r ")
    if first[:1] == b":" and _IHEX_LINE.match(first):
        return "ihex"
    if first[:1] in (b"S", b"s") and _SREC_LINE.match(first):
        return "srec"
    if first[:1] == b":" and all(32 <= c < 127 or c in (9, 10, 13) for c in head):
        raise FormatError(_t("Het bestand begint met ':' maar is geen geldig Intel HEX-bestand."))
    return "bin"


def parse_records(data: bytes, filename: str = "") -> Segments:
    fmt = sniff_image_format(data, filename)
    if fmt == "bin":
        raise FormatError(_t("Dit is geen Intel HEX- of S-record-bestand."))
    if len(data) > MAX_TEXT:
        raise FormatError(_t("Het bestand is te groot."))
    if fmt == "vbf":
        from ...flashtools.vbf import parse_vbf
        return parse_vbf(data)
    if fmt in ("odx", "pdx"):
        from ...flashtools import odx
        return odx.parse_odx(data) if fmt == "odx" else odx.parse_pdx(data)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return parse_ihex(text) if fmt == "ihex" else parse_srec(text)


def incomplete(seg: Segments) -> str:
    """"" when the file is whole, else a Dutch reason not to use it as an image."""
    return seg.incomplete


def to_image(seg: Segments, *, base: int | None = None, fill: int = 0xFF, size: int | None = None) -> tuple[bytes, dict]:
    """Flat image from the runs. -> (bytes, info{base, size, gaps[(offset, length)], filled_bytes, overlaps_equal})."""
    if not isinstance(fill, int) or isinstance(fill, bool) or not 0 <= fill <= 255:
        raise FormatError(_t("De opvulwaarde moet tussen 0 en 255 liggen."))
    lo = seg.low if base is None else base
    if not isinstance(lo, int) or isinstance(lo, bool) or lo < 0 or lo > seg.low:
        raise FormatError(_t("Het basisadres ligt boven het laagste adres in het bestand."))
    end = seg.high - lo
    if size is not None:
        if not isinstance(size, int) or isinstance(size, bool) or size < end:
            raise FormatError(_t("De opgegeven grootte is te klein voor de gegevens (nodig: {end} bytes).", end=end))
        end = size
    if end > MAX_IMAGE:
        raise FormatError(_t("Het beeld wordt te groot ({end} bytes, maximaal {v} MB). Geef een basisadres op dat dichter bij de kalibratie ligt.", end=end, v=MAX_IMAGE // (1024 * 1024)))
    buf = bytearray([fill]) * end
    have = bytearray(end)
    equal_overlap = 0
    for a, b in seg.runs:
        o = a - lo
        for i, v in enumerate(b) if have.find(1, o, o + len(b)) >= 0 else ():
            if have[o + i]:
                if buf[o + i] != v:
                    raise FormatError(_t("Records overlappen met verschillende bytes op adres 0x{v}.", v=format(a + i, "X")))
                equal_overlap += 1
        buf[o:o + len(b)] = b
        have[o:o + len(b)] = b"\x01" * len(b)
    gaps, i = [], have.find(0)
    while i >= 0:
        j = have.find(1, i)
        j = end if j < 0 else j
        gaps.append((i, j - i))
        i = have.find(0, j)
    info = {"base": lo, "size": end, "gaps": gaps[:200], "all_gaps": gaps, "gap_count": len(gaps), "filled_bytes": sum(g[1] for g in gaps),
            "overlaps_equal": equal_overlap}
    return bytes(buf), info


def import_image_file(data: bytes, filename: str = "", *, base: int | None = None, fill: int = 0xFF,
                      size: int | None = None) -> tuple[bytes, dict]:
    """Any supported file -> (raw image bytes, info). .bin/.ori are used as is (base and fill do not apply)."""
    fmt = sniff_image_format(data, filename)
    if fmt == "bin":
        if not data:
            raise FormatError(_t("Het bestand is leeg."))
        if len(data) > MAX_IMAGE:
            raise FormatError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_IMAGE // (1024 * 1024)))
        return bytes(data), {"format": "bin", "base": 0, "size": len(data), "gaps": [], "gap_count": 0, "filled_bytes": 0}
    seg = parse_records(data, filename)
    if seg.incomplete:
        raise FormatError(seg.incomplete)
    img, info = to_image(seg, base=base, fill=fill, size=size)
    info.pop("all_gaps")
    info.update(format=fmt, start=seg.start, header=seg.header, notes=seg.notes, runs=len(seg.runs))
    return img, info


# ---- export ------------------------------------------------------------------------------------------------------------------
def _ih(ll: int, addr: int, typ: int, data: bytes) -> str:
    body = bytes([ll, (addr >> 8) & 0xFF, addr & 0xFF, typ]) + data
    return ":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()


def export_ihex(image: bytes, base: int = 0, reclen: int = 16) -> bytes:
    if not 1 <= reclen <= 255:
        raise FormatError(_t("De recordlengte moet tussen 1 en 255 liggen."))
    if base < 0 or base + len(image) > 1 << 32:
        raise FormatError(_t("Het basisadres past niet in 32 bit."))
    out, upper = [], 0
    for off in range(0, len(image), reclen):
        chunk = image[off:off + reclen]
        a = base + off
        if (a >> 16) != ((a + len(chunk) - 1) >> 16):          # a record may not cross a 64 KiB boundary
            first = 0x10000 - (a & 0xFFFF)
            parts = [(a, chunk[:first]), (a + first, chunk[first:])]
        else:
            parts = [(a, chunk)]
        for pa, pc in parts:
            if (pa >> 16) != upper:
                upper = pa >> 16
                out.append(_ih(2, 0, 4, upper.to_bytes(2, "big")))
            out.append(_ih(len(pc), pa & 0xFFFF, 0, pc))
    out.append(":00000001FF")
    return ("\r\n".join(out) + "\r\n").encode("ascii")


def export_srec(image: bytes, base: int = 0, reclen: int = 32, kind: str = "s19", header: str = "AUTOCAN") -> bytes:
    k = {"s19": 2, "s28": 3, "s37": 4}.get(kind)
    if k is None:
        raise FormatError(_t("Kies s19, s28 of s37."))
    if not 1 <= reclen <= 250 - k:
        raise FormatError(_t("Ongeldige recordlengte."))
    if base < 0 or base + len(image) > 1 << (8 * k):
        raise FormatError(_t("De adressen passen niet in {v} ({v2} bit); kies een groter adresformaat.", v=kind.upper(), v2=8 * k))

    def rec(t: int, body: bytes) -> str:
        b = bytes([len(body) + 1]) + body
        return f"S{t}" + (b + bytes([(~sum(b)) & 0xFF])).hex().upper()
    out = [rec(0, b"\x00\x00" + header.encode("ascii", "replace")[:40])]
    n = 0
    for off in range(0, len(image), reclen):
        out.append(rec(k - 1, (base + off).to_bytes(k, "big") + image[off:off + reclen]))
        n += 1
    if n <= 0xFFFF:
        out.append(rec(5, n.to_bytes(2, "big")))
    out.append(rec(11 - k, (0).to_bytes(k, "big")))
    return ("\r\n".join(out) + "\r\n").encode("ascii")


def export_image(image: bytes, fmt: str, base: int = 0, reclen: int | None = None) -> tuple[bytes, str]:
    """-> (bytes, file extension)."""
    if fmt in ("bin", "ori"):
        return bytes(image), "." + fmt
    if fmt == "ihex":
        return export_ihex(image, base, reclen or 16), ".hex"
    if fmt in ("s19", "s28", "s37"):
        return export_srec(image, base, reclen or 32, fmt), "." + fmt
    raise FormatError(_t("Onbekend exportformaat (kies bin, ori, ihex, s19, s28 of s37)."))


# ---- regions (CAL + ASW, ...) ------------------------------------------------------------------------------------------------
def check_regions(regions: Sequence[dict], total: int | None = None) -> list[dict]:
    """Validate a region map [{name, start, size}] (offsets into the image). Sorted by start; no overlaps."""
    if not isinstance(regions, (list, tuple)) or not 1 <= len(regions) <= MAX_REGIONS:
        raise FormatError(_t("Geef 1 tot {MAX_REGIONS} gebieden op.", MAX_REGIONS=MAX_REGIONS))
    out, names = [], set()
    for r in regions:
        if not isinstance(r, dict):
            raise FormatError(_t("Elk gebied is een object met naam, start en grootte."))
        name = str(r.get("name") or "").strip()[:60]
        start, size = r.get("start"), r.get("size")
        if not name or name in names:
            raise FormatError(_t("Elk gebied heeft een eigen, niet-lege naam."))
        for v in (start, size):
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise FormatError(_t("Gebied '{name}': start en grootte moeten gehele getallen vanaf 0 zijn.", name=name))
        if size < 1:
            raise FormatError(_t("Gebied '{name}' is leeg.", name=name))
        if total is not None and start + size > total:
            raise FormatError(_t("Gebied '{name}' loopt voorbij het einde van het beeld ({total} bytes).", name=name, total=total))
        names.add(name)
        out.append({"name": name, "start": start, "size": size})
    out.sort(key=lambda r: r["start"])
    for a, b in zip(out, out[1:]):
        if a["start"] + a["size"] > b["start"]:
            raise FormatError(_t("Gebieden '{v}' en '{v2}' overlappen.", v=a['name'], v2=b['name']))
    return out


def split_regions(image: bytes, regions: Sequence[dict]) -> list[dict]:
    """-> [{name, start, size, sha256, data}]."""
    out = []
    for r in check_regions(regions, len(image)):
        d = bytes(image[r["start"]:r["start"] + r["size"]])
        out.append({**r, "sha256": hashlib.sha256(d).hexdigest(), "data": d})
    return out


def merge_regions(parts: Sequence[dict], size: int | None = None, fill: int = 0xFF) -> tuple[bytes, list[dict]]:
    """parts [{name, start, data}] -> (image, region map). Gaps are filled; overlaps are refused."""
    if not isinstance(fill, int) or isinstance(fill, bool) or not 0 <= fill <= 255:
        raise FormatError(_t("De opvulwaarde moet tussen 0 en 255 liggen."))
    regs = check_regions([{"name": p.get("name"), "start": p.get("start"), "size": len(p.get("data") or b"") or 0} for p in parts])
    end = max(r["start"] + r["size"] for r in regs)
    if size is not None:
        if not isinstance(size, int) or isinstance(size, bool) or size < end:
            raise FormatError(_t("De opgegeven grootte is te klein (nodig: {end} bytes).", end=end))
        end = size
    if end > MAX_IMAGE:
        raise FormatError(_t("Het samengevoegde beeld is te groot (maximaal {v} MB).", v=MAX_IMAGE // (1024 * 1024)))
    buf = bytearray([fill]) * end
    byname = {str(p.get("name") or "").strip()[:60]: p["data"] for p in parts}
    for r in regs:
        buf[r["start"]:r["start"] + r["size"]] = byname[r["name"]]
    return bytes(buf), regs


# ---- multi-file RomRaider / ECUFlash definitions -----------------------------------------------------------------------------
def merge_romraider_defs(files: Sequence[tuple[str, bytes]], rom_id: str | None = None) -> tuple[CalDef, list[str]]:
    """Several definition files (e.g. a base file with the scalings and the ROM a car's file `include`s, plus the car's own file).
    All <rom> and <scalingbase>/<scaling> elements are pooled so <include> / base= are resolved by xmlid across files.
    -> (CalDef with fmt "romraider", notes). A rom that is still missing stays a warning (the loader's own message)."""
    if not 1 <= len(files) <= 20:
        raise FormatError(_t("Geef 1 tot 20 definitiebestanden op."))
    pooled = Node("roms")
    notes: list[str] = []
    digest = hashlib.sha256()
    ids: dict[str, str] = {}
    for name, data in sorted(files, key=lambda f: f[0]):
        digest.update(hashlib.sha256(data).digest())
        try:
            root = parse_xml_safe(data)
        except DefError as e:
            raise FormatError(f"{clip(name, 60)}: {e}") from None
        if root.tag == "rom":
            roots = [root]
        elif root.tag == "roms":
            roots = list(root.children)
        else:
            raise FormatError(_t("{v} is geen RomRaider/ECUFlash-bestand.", v=clip(name, 60)))
        for c in roots:
            if c.tag == "rom":
                rid = c.find("romid")
                xid = rid.child_text("xmlid") if rid is not None else ""
                if xid and xid in ids:
                    notes.append(f"ROM '{clip(xid, 40)}' staat in {clip(ids[xid], 40)} en {clip(name, 40)}; de eerste wint.")
                    continue
                if xid:
                    ids[xid] = name
            pooled.children.append(c)
    if not any(c.tag == "rom" for c in pooled.children):
        raise FormatError(_t("Geen van de bestanden bevat een <rom>."))
    d = romraider.from_tree(pooled, digest.digest(), "samengevoegd", rom_id)
    return d, notes


def merged_def_json(files: Sequence[tuple[str, bytes]], rom_id: str | None = None) -> tuple[bytes, CalDef, list[str]]:
    """As merge_romraider_defs, but also the AutoCAN JSON definition (round-trips through load_def) that is stored."""
    d, notes = merge_romraider_defs(files, rom_id)
    return to_json_def(d), d, notes


__all__ = ["FormatError", "Segments", "parse_ihex", "parse_srec", "parse_records", "to_image", "incomplete", "sniff_image_format",
           "import_image_file", "export_image", "export_ihex", "export_srec", "check_regions", "split_regions",
           "merge_regions", "merge_romraider_defs", "merged_def_json", "PROPRIETARY_NL"]
