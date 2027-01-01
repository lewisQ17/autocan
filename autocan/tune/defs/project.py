"""Tuning project files: a map pack (`.kp`) and a whole project (`.ols`, maps plus every version of the memory image). Read only.

Both carry the same map records. The layout comes from the open descriptions of nyetlabs/xdfkit (docs/kp-format.md, LGPL-3.0-or-later)
and jinglinsen/ols-parser (0BSD); this is own code. Checked against public files (docs/research/projectbestanden.md): 32,307 tables of
header 113, 116 and 292 against an independent list, and two header 597 projects against their own pack, definition and images. An
"inverse" map is only shown the other way round: in the image it stands row by row like every other (seen in real contents).

A record has no length field, so the walk looks for the next place where a whole record makes sense. That is only trusted when the
outcome proves itself: in a pack the number of records found must equal the number the file states, in a project every image must start
behind its marker and the tables must lie inside it. Otherwise the file is refused; nothing is guessed. Newer headers (8xx) have another
layout and no public example with a usable licence, so they are refused with a way out.
"""
from __future__ import annotations

import io
import json
import math
import struct
import zipfile
from dataclasses import dataclass, field
from typing import Any

from ...i18n import t as _t
from ._common import MAX_CELLS, MAX_TABLES, DefError, Warnings, clip, guess_category, protected
from .json_def import FORMAT, VERSION

MAX_PROJECT_BYTES = 64 * 1024 * 1024
MAX_PACK_BYTES = 64 * 1024 * 1024          # the unpacked map block of a pack
MAX_VERSIONS = 32
MIN_HEADER, MAX_HEADER = 80, 799           # record layouts that were checked lie between 113 and 597
_MAGIC = struct.pack("<I", 11) + b"WinOLS File\0"
_IMAGE_DIR = struct.pack("<I", 0x42007899)    # after: number of versions - 1, start of the images, bytes per image
_IMAGE_MARK = struct.pack("<I", 0x98728833)   # right before the first image
_MAPS_END = struct.pack("<I", 0x98638811)
_MAX_GAP = 65536                               # between two records there is only view state (measured: at most a few hundred bytes)
_SMALL_TEXT = 8192
_MAX_WORK = 6_000_000                          # texts tried in one file (measured: at most a tenth of it); a hostile file cannot keep AutoCAN busy

# DataOrg -> (number type without sign, high byte first)
_ORG = {1: ("8", True), 2: ("16", True), 3: ("16", False), 4: ("32", True), 5: ("32", False), 6: ("f32", True), 7: ("f32", False)}
_ORG_WIDTH = {1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 4}
_SINGLE, _CURVE, _MAP, _MAP_INVERSE = 2, 3, 4, 5
_IN_IMAGE, _FREE = 1, 4                         # where the numbers of an axis come from


class _Bad(Exception):
    """No record here."""


def is_project(data: bytes) -> bool:
    return bytes(data[:16]) == _MAGIC


@dataclass(slots=True)
class Project:
    header: int
    maps: list[dict]
    images: list[bytes] = field(default_factory=list)
    kind: str = "pack"                          # "pack" | "project"


class _Reader:
    __slots__ = ("b", "o", "v", "end", "work")

    def __init__(self, b: bytes, o: int, v: int, end: int, work: list[int]):
        self.b, self.o, self.v, self.end, self.work = b, o, v, end, work

    def take(self, n: int) -> bytes:
        if n < 0 or self.o + n > self.end:
            raise _Bad
        x = self.b[self.o:self.o + n]
        self.o += n
        return x

    def u8(self) -> int:
        return self.take(1)[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def f64(self) -> float:
        v = struct.unpack("<d", self.take(8))[0]
        if not math.isfinite(v) or abs(v) > 1e12:
            raise _Bad
        return v

    def text(self) -> str:
        self.work[0] -= 1
        if self.work[0] < 0:
            raise DefError(_t("Dit projectbestand is beschadigd of anders opgebouwd dan AutoCAN kent."))
        n = self.i32()
        if self.v >= 439:
            if -3 <= n < 0:
                return "-?%"[-n - 1]
            raw = self.take(n) if 0 < n <= _SMALL_TEXT else b"" if n == 0 else None
        elif 0 <= n <= _SMALL_TEXT:
            raw = self.take(n + 1) if n else b"\0"
            raw = raw[:-1] if raw[-1] == 0 else None
        else:
            raw = None
        if raw is None or any(c < 32 and c not in (9, 10, 13) for c in raw):
            raise _Bad
        return raw.decode("iso-8859-15")

    def titled(self) -> str:
        """A text that newer headers follow with translations."""
        s = self.text()
        if self.v < 330:
            return s
        if self.v >= 345:
            self.take(8)
        n = self.u32()
        if n > 64:                                           # one per language
            raise _Bad
        if self.v >= 345:
            for _ in range(n):
                self.text()
                self.take(4)
        return s


def _axis(r: _Reader) -> dict:
    v = r.v
    a: dict[str, Any] = {"name": r.titled(), "unit": r.text(), "factor": r.f64(), "offset": r.f64(), "source": r.u32(), "address": r.u32(),
                         "org": r.u32(), "width": r.u32(), "radix": r.u32()}
    a["reciprocal"] = r.take(2)[1] != 0
    for since, n in ((264, 8), (241, 4), (8, 4)):
        if v >= since:
            r.take(n)
    a["signed"] = r.u8() != 0 if v >= 12 else False
    if v >= 73:
        n = r.u32()
        if n > 0x10000:
            raise _Bad
        a["values"] = r.take(n)
    for since, n in ((77, 4), (91, 4)):
        if v >= since:
            r.take(n)
    if v >= 354:
        r.text()
    if v >= 372:
        n = r.u32()
        if n > 4096:
            raise _Bad
        for _ in range(n):
            r.titled()
    if v >= 440:
        r.take(4)
    return a


def _record(b: bytes, at: int, v: int, end: int, work: list[int]) -> tuple[dict, int]:
    r = _Reader(b, at, v, end, work)
    m: dict[str, Any] = {"name": r.titled()}
    m["type"], _view, m["org"], m["width"], radix = r.u32(), r.u32(), r.u32(), r.u32(), r.u32()
    if m["type"] not in (_SINGLE, _CURVE, _MAP, _MAP_INVERSE) or _ORG_WIDTH.get(m["org"]) != m["width"] or radix not in (2, 10, 16):
        raise _Bad
    r.take(4)
    m["id"] = r.text()
    for since, n in ((298, 4), (299, 4), (94, 4), (74, 1), (123, 4)):
        if v >= since:
            r.take(n)
    r.take(96 if v >= 300 else 48)
    flags = r.take(4)
    if any(f > 1 for f in flags):
        raise _Bad
    m["reciprocal"], m["signed"], m["difference"], m["percent"] = (f == 1 for f in flags)
    m["cols"], m["rows"] = r.u32(), r.u32()
    r.take(12)
    if m["cols"] > 65536 or m["rows"] > 65536:
        raise _Bad
    m["note"], m["unit"], m["factor"], m["offset"] = r.text(), r.text(), r.f64(), r.f64()
    m["start"], _stop, m["image"] = r.u32(), r.u32(), r.u32()
    for since, n in ((264, 8), (61, 4), (105, 16)):
        if v >= since:
            r.take(n)
    m["x"], m["y"] = _axis(r), _axis(r)
    return m, r.o


def _walk(b: bytes, at: int, end: int, v: int, want: int | None = None) -> list[dict]:
    out: list[dict] = []
    quiet, work = 0, [_MAX_WORK]
    while at + 64 < end and len(out) <= MAX_TABLES and (want is None or len(out) < want):
        try:
            m, at = _record(b, at, v, end, work)
            out.append(m)
            quiet = 0
        except _Bad:
            at += 1
            quiet += 1
            if quiet > _MAX_GAP:
                break
    if len(out) > MAX_TABLES:
        raise DefError(_t("Te veel kaarten in de definitie."))
    return out


def _unzipped(data: bytes, at: int) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(data[at:data.rfind(b"PK\x05\x06") + 22])) as z:
            info = z.infolist()
            if len(info) != 1 or info[0].file_size > MAX_PACK_BYTES:
                raise DefError(_t("Dit projectbestand is beschadigd of anders opgebouwd dan AutoCAN kent."))
            with z.open(info[0]) as f:
                raw = f.read(MAX_PACK_BYTES + 1)
    except (zipfile.BadZipFile, ValueError, RuntimeError, NotImplementedError, OSError, EOFError, struct.error, _zlib_error()):
        raise DefError(_t("Dit projectbestand is beschadigd of anders opgebouwd dan AutoCAN kent.")) from None
    if len(raw) > MAX_PACK_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_PACK_BYTES // (1024 * 1024)))
    return raw


def _zlib_error() -> type[Exception]:
    import zlib
    return zlib.error


def _pack(data: bytes, v: int) -> list[dict]:
    """The maps of a pack; the number of records found has to be the number the file states."""
    at = data.find(b"PK\x03\x04", 0x40)
    if at >= 0:
        raw = _unzipped(data, at)
        stated = struct.unpack_from("<I", raw, 1)[0] if len(raw) >= 5 else -1
        maps = _walk(raw, 5, len(raw), v, stated) if 0 < stated <= MAX_TABLES else []
        ok = 0 < stated == len(maps)
    else:                                       # the oldest headers keep the records in the file itself, right after their number
        maps, ok, work = [], False, [_MAX_WORK]
        for start in range(0x40, min(len(data) - 64, 0x4000)):
            try:
                _record(data, start, v, len(data), work)
            except _Bad:
                continue
            maps = _walk(data, start, len(data), v)
            ok = len(maps) == struct.unpack_from("<I", data, start - 5)[0]
            break
    if not ok:
        raise DefError(_t("AutoCAN vond niet precies het aantal tabellen dat dit projectbestand opgeeft, en neemt daarom niets over. "
                          "Bewaar de tabellen in je andere programma als CSV, JSON of XDF en laad dat bestand."))
    return maps


def _images(data: bytes) -> list[bytes]:
    """Every version of the memory image. The directory names the place; the marker in front of the first image confirms it."""
    at = data.find(_IMAGE_DIR, 0x40, 0x100000)
    if at < 12:
        return []
    more, start, size = struct.unpack_from("<3I", data, at - 12)
    n = more + 1
    if not 1 <= n <= MAX_VERSIONS or size < 256 or data[start:start + 4] != _IMAGE_MARK or start + 4 + n * size > len(data):
        return []
    return [data[start + 4 + i * size:start + 4 + (i + 1) * size] for i in range(n)]


def open_project(data: bytes) -> Project:
    """The content of a `.kp` or `.ols` file, or DefError with a Dutch sentence."""
    if not is_project(data) or len(data) < 64:
        raise DefError(_t("Dit projectbestand is beschadigd of anders opgebouwd dan AutoCAN kent."))
    if len(data) > MAX_PROJECT_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_PROJECT_BYTES // (1024 * 1024)))
    header = struct.unpack_from("<I", data, 16)[0]
    images = _images(data)
    if not MIN_HEADER <= header <= MAX_HEADER:
        raise DefError(_t("Dit projectbestand is van een versie ({v}) die AutoCAN niet kent. Bewaar de tabellen als CSV, JSON of XDF en het "
                          "beeld als BIN, en laad die twee bestanden.", v=header))
    if not images:
        if data.find(struct.pack("<II", 0xFADECAFE, 0xCAFEAFFE)) >= 0:
            raise DefError(_t("In dit projectbestand staat het geheugenbeeld in stukken. Dat kan AutoCAN nog niet zeker samenvoegen. Bewaar de "
                              "tabellen als CSV, JSON of XDF en het beeld als BIN, en laad die twee bestanden."))
        return Project(header, _pack(data, header))
    end = data.find(_MAPS_END, 0x40, struct.unpack_from("<I", data, data.find(_IMAGE_DIR, 0x40, 0x100000) - 8)[0])
    maps = _walk(data, 0x40, end, header) if end > 0 else []
    size = len(images[0])
    if any(m["image"] not in (0, size) for m in maps):        # the records name the size of their image: another one is a wrong reading
        raise DefError(_t("De tabellen in dit projectbestand passen niet bij het geheugenbeeld dat erin staat. AutoCAN neemt niets over."))
    return Project(header, maps, images, "project")


# ---- to AutoCAN's own definition ----------------------------------------------------------------------------------------------------
def _kind(org: int, signed: bool) -> tuple[str, bool]:
    bits, big = _ORG[org]
    return (bits if bits == "f32" else ("s" if signed else "u") + bits), big


def _scale(factor: float, offset: float) -> str:
    return f"X*{factor!r}" + (f"+({offset!r})" if offset else "")


def _words(*texts: str) -> str:
    return " · ".join(dict.fromkeys(x for x in (clip(t, 600) for t in texts) if x and x not in "-?%"))


def _axis_json(a: dict, count: int, letter: str, name: str, size: int, w: Warnings) -> dict | None:
    if count < 2 or a["source"] == 0:
        return None
    width = _ORG_WIDTH.get(a["org"])
    if a["source"] != _IN_IMAGE or width is None or a["reciprocal"] or a["factor"] == 0 or count > 4096 \
            or (size and a["address"] + count * width > size):
        w.add(f"De as {letter} van '{name}' is niet overgenomen: AutoCAN kan de getallen van die as niet zeker lezen.")
        return None
    dtype, big = _kind(a["org"], a["signed"])
    return {"name": _words(a["name"]) or letter, "unit": "" if a["unit"] in ("-", "?") else a["unit"], "address": a["address"], "count": count,
            "dtype": dtype, "big_endian": big, "scale": _scale(a["factor"], a["offset"])}


def _table_json(m: dict, size: int, w: Warnings) -> dict | str:
    """The table, or the reason why it is left out."""
    cols, rows = (1, 1) if m["type"] == _SINGLE else (m["cols"], 1) if m["type"] == _CURVE else (m["cols"], m["rows"])
    if cols < 1 or rows < 1 or cols * rows > MAX_CELLS:
        return "een onmogelijke grootte"
    if m["reciprocal"] or m["factor"] == 0:
        return "een omgekeerde formule"
    if m["difference"] or m["percent"]:
        return "een weergave als verschil"
    if m["type"] == _SINGLE and m["cols"] * m["rows"] > 1:
        return "een losse waarde met meer dan één getal"
    if size and m["start"] + cols * rows * m["width"] > size:
        return "een plaats buiten het beeld"
    name = _words(m["name"]) or _words(m["id"])
    dtype, big = _kind(m["org"], m["signed"])
    out = {"name": name, "id": m["id"], "address": m["start"], "rows": rows, "cols": cols, "dtype": dtype, "big_endian": big,
           "scale": _scale(m["factor"], m["offset"]), "unit": "" if m["unit"] in ("-", "?") else m["unit"],
           "category": guess_category(f"{m['id']} {name}"), "description": _words(m["id"], m["note"])}
    for key, letter, n in (("x", "X", cols), ("y", "Y", rows)):
        ax = _axis_json(m[key], n, letter, name, size, w)
        if ax:
            out[f"{key}_axis"] = ax
    return out


def to_definition(p: Project, name: str) -> tuple[bytes, list[str]]:
    """AutoCAN's own JSON definition of the maps, and what was left out (Dutch)."""
    w, tables = Warnings(), []
    size = len(p.images[0]) if p.images else next((m["image"] for m in p.maps if m["image"]), 0)
    for i, m in enumerate(p.maps):
        made = _table_json(m, size, w) if _words(m["name"]) or _words(m["id"]) else "geen naam"
        # T2 looks at every word the file gives, before anything is cut off; of a refused table also the parts AutoCAN cannot read stay closed
        cells = max(1, m["cols"]) * max(1, m["rows"])
        spans = [(m["start"], cells * m["width"])] if isinstance(made, str) else []
        spans += [(m[k]["address"], n * _ORG_WIDTH.get(m[k]["org"], 4)) for k, n in (("x", m["cols"]), ("y", m["rows"]))
                  if m[k]["source"] == _IN_IMAGE and n > 1 and (isinstance(made, str) or f"{k}_axis" not in made)]
        closed = protected(_words(m["name"]) or _words(m["id"]) or f"Kaart {i + 1}", " · ".join((m["id"], m["note"], m["name"])), spans, size)
        if closed is not None:
            tables += closed[1]
            if len(tables) > MAX_TABLES:
                raise DefError(_t("Te veel kaarten in de definitie."))
            if isinstance(made, dict):
                made["category"] = closed[0]
        if isinstance(made, str):
            w.add(f"Kaart '{_words(m['name']) or i + 1}' is weggelaten: {made}.")
        else:
            tables.append(made)
    if not tables:
        raise DefError(_t("In dit bestand staat geen enkele tabel die volledig beschreven is."))
    doc = {"format": FORMAT, "version": VERSION, "name": name, "tables": tables, **({"image_size": size} if size else {})}
    return json.dumps(doc, ensure_ascii=False).encode(), w.result()
