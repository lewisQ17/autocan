"""Diagnostic descriptions from the person's own files: ODX-D / PDX (ISO 22901-1) and CDD. They give names, scaling and units of
values (DIDs), texts of fault codes and names of routines for any brand. AutoCAN ships no such file.

Read on purpose: services that only read (0x22, and 0x21/0x1A of older computers), fault code lists, names of routines. Left out on
purpose: security access, writing, coding, control and flash services. Nothing in a file can make AutoCAN send something.

Sources: ISO 22901-1 as written out in the public MIT project odxtools (github.com/mercedes-benz/odxtools, its example "somersault"
is used in the tests); the CDD structure as read by the MIT project cantools (its sample files are used in the tests and its reader as
a yardstick). Own code, on the limits of flashtools/odx.py (no entities, limits on size, depth, count and zip).
"""
from __future__ import annotations

import io
import math
import re
import struct
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any

from ...extras.common import JsonStore, new_id
from ...flashtools.odx import MAX_XML, MAX_ZIP_ENTRIES, MAX_ZIP_TOTAL, El, FormatError, parse_xml
from ...i18n import t as _t
from ...session.errors import BadRequest, NotFound

MAX_FILE = 64 * 1024 * 1024
MAX_ECUS = 300
MAX_ITEMS = 20_000
MAX_FIELDS = 400
MAX_VISITED = 1_000_000            # parameters looked at in one file, also inside structures that are used again
MAX_TEXTS = 2000
MAX_DEPTH = 6
MAX_FILES_KEPT = 50


class DescError(BadRequest):
    """A description that cannot be read (Dutch text for the user)."""


def _xml(raw: bytes) -> El:
    try:
        return parse_xml(raw)
    except FormatError as e:
        raise DescError(str(e)) from None


def _clip(s: str, n: int = 200) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in s).split())[:n]


def _int(s: Any) -> int | None:
    s = str(s or "").strip().strip("()")
    try:
        return int(s, 16) if s[:2].lower() == "0x" else int(float(s)) if re.fullmatch(r"[+-]?\d{1,18}(\.0*)?", s) else None
    except ValueError:
        return None


def _float(s: Any) -> float | None:
    try:
        v = float(str(s).strip())
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ---- ODX ------------------------------------------------------------------------------------------------------------------
def _name(e: El) -> tuple[str, str]:
    """(short name, readable name)"""
    short = _clip(e.value("SHORT-NAME"), 120)
    return short, _clip(e.value("LONG-NAME"), 160) or short


def _scales(method: El) -> list[El]:
    side = method.one("COMPU-INTERNAL-TO-PHYS")
    return side.all("COMPU-SCALE") if side is not None else []


def _ratio(scale: El) -> dict | None:
    co = scale.one("COMPU-RATIONAL-COEFFS")
    if co is None:
        return None
    num = [_float(v.text) for n in co.all("COMPU-NUMERATOR") for v in n.all("V")]
    den = [_float(v.text) for n in co.all("COMPU-DENOMINATOR") for v in n.all("V")] or [1.0]
    if not num or None in num or None in den or len(num) > 8 or len(den) > 8:
        return None
    return {"num": num, "den": den, "lo": _float(scale.value("LOWER-LIMIT")), "hi": _float(scale.value("UPPER-LIMIT"))}


def _compu(method: El | None) -> dict:
    """{"kind": "same"|"ratio"|"text"|"table"|"unknown", ...}"""
    kind = method.value("CATEGORY").upper() if method is not None else "IDENTICAL"
    if kind == "IDENTICAL":
        return {"kind": "same"}
    if kind in ("LINEAR", "SCALE-LINEAR", "RAT-FUNC", "SCALE-RAT-FUNC"):
        parts = [_ratio(s) for s in _scales(method)[:64]]
        if parts and None not in parts:
            return {"kind": "ratio", "parts": parts}
    elif kind == "TEXTTABLE":
        rows = []
        for s in _scales(method)[:MAX_TEXTS]:
            lo = _int(s.value("LOWER-LIMIT"))
            hi = _int(s.value("UPPER-LIMIT"))
            text = next((_clip(v.text) for v in s.all("VT")), "")
            if lo is not None and text:
                rows.append([lo, lo if hi is None else hi, text])
        return {"kind": "text", "rows": rows}
    elif kind == "TAB-INTP":
        pts = [[_float(s.value("LOWER-LIMIT")), next((_float(v.text) for v in s.all("V")), None)] for s in _scales(method)[:256]]
        if len(pts) > 1 and all(None not in p for p in pts):
            return {"kind": "table", "points": sorted(pts)}
    return {"kind": "unknown"}


class _Odx:
    """All layers of all documents of one package, with their references."""

    def __init__(self, roots: list[El]):
        self.by_id: dict[str, El] = {}
        self.layers: list[El] = []
        self.skipped = self.visited = 0
        for root in roots:
            stack = [root]
            while stack:
                e = stack.pop()
                if e.attr.get("ID"):
                    self.by_id.setdefault(e.attr["ID"], e)
                if e.tag in ("BASE-VARIANT", "ECU-VARIANT"):
                    self.layers.append(e)
                stack.extend(reversed(e.kids))
        self.units = {i: _clip(e.value("DISPLAY-NAME") or e.value("SHORT-NAME"), 20) for i, e in self.by_id.items() if e.tag == "UNIT"}

    def ref(self, e: El | None) -> El | None:
        return self.by_id.get(e.attr.get("ID-REF", "")) if e is not None else None

    def chain(self, layer: El) -> list[El]:
        """The layer and everything it inherits from, nearest first."""
        out, todo = [], [layer]
        while todo and len(out) < 50:
            e = todo.pop(0)
            if e in out:
                continue
            out.append(e)
            refs = e.one("PARENT-REFS")
            todo += [x for r in (refs.kids if refs is not None else []) for x in [self.ref(r)] if x is not None]
        return out

    def named(self, chain: list[El], tags: tuple[str, ...], name: str) -> El | None:
        for layer in chain:
            spec = layer.one("DIAG-DATA-DICTIONARY-SPEC")
            for e in _all_of(spec, tags):
                if e.value("SHORT-NAME") == name:
                    return e
        return None

    def params(self, holder: El | None) -> list[El]:
        box = holder.one("PARAMS") if holder is not None else None
        return [p for p in box.kids if p.tag == "PARAM"] if box is not None else []

    def const(self, p: El) -> tuple[int, int] | None:
        """(value, bits) of a fixed parameter."""
        if p.attr.get("TYPE", "").upper() != "CODED-CONST":
            return None
        typ = p.one("DIAG-CODED-TYPE")
        v, bits = _int(p.value("CODED-VALUE")), _int(typ.value("BIT-LENGTH")) if typ is not None else None
        return (v, bits) if v is not None and bits else None

    def request(self, service: El) -> bytes | None:
        """The fixed first bytes of a request."""
        out: dict[int, int] = {}
        at = 0
        for p in self.params(self.ref(service.one("REQUEST-REF"))):
            pos = _int(p.value("BYTE-POSITION"))
            at = at if pos is None else pos
            c = self.const(p)
            if c is None or c[1] % 8 or c[1] > 32 or not 0 <= c[0] < 1 << c[1] or not 0 <= at < 16:
                break
            for i, b in enumerate(c[0].to_bytes(c[1] // 8, "big")):
                out[at + i] = b
            at += c[1] // 8
        raw = bytearray()
        for i in range(len(out)):
            if i not in out:
                break
            raw.append(out[i])
        return bytes(raw) or None

    def field(self, dop: El, name: str, byte: int, bit: int) -> dict:
        typ = dop.one("DIAG-CODED-TYPE")
        base = (typ.attr.get("BASE-DATA-TYPE", "") if typ is not None else "").upper()
        enc = (typ.attr.get("BASE-TYPE-ENCODING", "") if typ is not None else "").upper()
        bits = _int(typ.value("BIT-LENGTH")) if typ is not None else None
        kind = {"A_UINT32": "uint", "A_INT32": "int", "A_FLOAT32": "float", "A_FLOAT64": "float", "A_ASCIISTRING": "text",
                "A_UTF8STRING": "utf8", "A_UNICODE2STRING": "utf16", "A_BYTEFIELD": "bytes"}.get(base, "bytes")
        known = enc in ("", "NONE", "2C", "IEEE754", "ISO-8859-1", "UTF-8", "UCS-2") or enc.startswith("BCD-P")
        if enc.startswith("BCD-P"):
            kind = "bcd"
        if not known:
            kind = "bytes"
        unit = dop.one("UNIT-REF")
        return {"name": name, "byte": byte, "bit": bit, "bits": bits, "type": kind,
                "little": (typ.attr.get("IS-HIGHLOW-BYTE-ORDER", "true") if typ is not None else "true").lower() == "false",
                "unit": self.units.get(unit.attr.get("ID-REF", ""), "") if unit is not None else "", "conv": _compu(dop.one("COMPU-METHOD"))}

    def fields(self, chain: list[El], holder: El | None, start: int, prefix: str, depth: int) -> tuple[list[dict], int | None]:
        """(fields, first byte after them or None when that depends on the answer)."""
        out: list[dict] = []
        at: int | None = start
        for p in self.params(holder):
            self.visited += 1                                   # a structure may be used inside others: a small file can unfold without end
            if self.visited > MAX_VISITED:
                raise DescError(_t("Deze beschrijving verwijst te vaak naar zichzelf. AutoCAN leest ze niet."))
            pos = _int(p.value("BYTE-POSITION"))
            here = start + pos if pos is not None else at
            if here is None or not 0 <= here < 4096 or len(out) >= MAX_FIELDS:
                break
            kind = p.attr.get("TYPE", "").upper()
            short, name = _name(p)
            name = f"{prefix}{name}"[:160]
            if kind in ("CODED-CONST", "NRC-CONST", "MATCHING-REQUEST-PARAM", "RESERVED"):
                typ = p.one("DIAG-CODED-TYPE")
                bits = _int(p.value("BIT-LENGTH")) or (_int(typ.value("BIT-LENGTH")) if typ is not None else None) \
                    or 8 * (_int(p.value("BYTE-LENGTH")) or 0)
                at = here + (bits + 7) // 8 if bits else None
                continue
            if kind not in ("VALUE", "PHYS-CONST"):
                at = None
                continue
            dop = self.ref(p.one("DOP-REF"))
            if dop is None and p.one("DOP-SNREF") is not None:
                dop = self.named(chain, ("DATA-OBJECT-PROP", "STRUCTURE"), p.one("DOP-SNREF").attr.get("SHORT-NAME", ""))
            if dop is None:
                at = None
                continue
            if dop.tag == "STRUCTURE" and depth < MAX_DEPTH:
                inner, end = self.fields(chain, dop, here, f"{name}, ", depth + 1)
                out += inner
                size = _int(dop.value("BYTE-SIZE"))
                at = here + size if size else end
                continue
            if dop.tag != "DATA-OBJECT-PROP":
                at = None
                continue
            f = self.field(dop, name, here, _int(p.value("BIT-POSITION")) or 0)
            out.append(f)
            at = here + (f["bit"] + f["bits"] + 7) // 8 if f["bits"] else None
        return out[:MAX_FIELDS], at

    def address(self, chain: list[El]) -> tuple[int | None, int | None]:
        """(request id, response id) when the description says them in plain numbers."""
        for layer in chain:
            box = layer.one("COMPARAM-REFS")
            for r in box.kids if box is not None else []:
                if not r.attr.get("ID-REF", "").endswith("CP_UniqueRespIdTable"):
                    continue
                vals = [v.text for c in r.all("COMPLEX-VALUE") for v in c.kids if v.tag == "SIMPLE-VALUE"]
                # order of the standard table: request format, request id, extension, response format, response id, extension ...
                if len(vals) >= 5 and "transmit" in vals[0] and "receive" in vals[3]:
                    a, b = _int(vals[1]), _int(vals[4])
                    if a is not None and b is not None and 0 < a <= 0x1FFFFFFF and 0 < b <= 0x1FFFFFFF:
                        return a, b
        return None, None

    def ecu(self, layer: El) -> dict:
        chain = self.chain(layer)
        seen: set[str] = set()
        dids: dict[str, dict] = {}
        routines: dict[str, str] = {}
        for lay in chain:
            box = lay.one("DIAG-COMMS")
            for s in box.kids if box is not None else []:
                if s.tag == "DIAG-COMM-REF":
                    s = self.ref(s) or s
                if s.tag != "DIAG-SERVICE":
                    continue
                short, name = _name(s)
                if short in seen:                                  # the nearer layer replaces a service of the same name
                    continue
                seen.add(short)
                raw = self.request(s)
                if not raw:
                    continue
                if raw[0] == 0x31 and len(raw) >= 4:
                    routines.setdefault(f"{raw[2]:02X}{raw[3]:02X}", name)
                    continue
                head = {0x22: 3, 0x21: 2, 0x1A: 2}.get(raw[0])
                if head is None:
                    self.skipped += 1
                    continue
                if len(raw) < head or len(dids) >= MAX_ITEMS:
                    continue
                key = raw[1:head].hex().upper()
                refs = s.one("POS-RESPONSE-REFS")
                answer = next((x for r in (refs.kids if refs is not None else []) for x in [self.ref(r)] if x is not None), None)
                fields, _end = self.fields(chain, answer, 0, "", 0)
                for f in fields:
                    f["byte"] -= head                              # the answer repeats the service and the number first
                dids.setdefault(key, {"name": name, "fields": [f for f in fields if f["byte"] >= 0], "service": raw[0]})
        dtcs: dict[str, dict] = {}
        for lay in chain:
            spec = lay.one("DIAG-DATA-DICTIONARY-SPEC")
            for box in spec.all("DTC-DOP") if spec is not None else []:
                items = box.all("DTC") + [x for r in box.all("DTC-REF") for x in [self.ref(r)] if x is not None]
                for d in items[:MAX_ITEMS]:
                    n = _int(d.value("TROUBLE-CODE"))
                    if n is not None and 0 < n <= 0xFFFFFF and len(dtcs) < MAX_ITEMS:
                        code = _clip(d.value("DISPLAY-TROUBLE-CODE"), 20)
                        # without more to go on a number that fits in two bytes is read as the full three byte number
                        dtcs.setdefault(f"{n:06X}", {"code": code, "text": _clip(d.value("TEXT")) or _name(d)[1]})
        tx, rx = self.address(chain)
        short, name = _name(layer)
        return {"name": name, "short": short, "tx": tx, "rx": rx, "dids": dids, "dtcs": dtcs, "routines": routines}


def _all_of(spec: El | None, tags: tuple[str, ...]) -> list[El]:
    return [e for tag in tags for e in spec.all(tag)] if spec is not None else []


def parse_odx(docs: list[bytes]) -> dict:
    roots = []
    for raw in docs:
        root = _xml(raw)
        if root.tag == "ODX":
            roots.append(root)
    if not roots:
        raise DescError(_t("Dit is geen ODX-bestand."))
    o = _Odx(roots)
    return _result([o.ecu(x) for x in o.layers[:MAX_ECUS]], o.skipped)


def _zip_docs(data: bytes) -> list[bytes]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError, OSError, RuntimeError, NotImplementedError):
        raise DescError(_t("Dit PDX-pakket is beschadigd.")) from None
    if len(infos) > MAX_ZIP_ENTRIES:
        raise DescError(_t("Dit pakket bevat te veel bestanden."))
    left, out = MAX_ZIP_TOTAL, []
    for i in infos:
        if not re.search(r"\.(odx(-[a-z]{1,4})?|xml)$", i.filename, re.I) or i.filename.lower().endswith(("index.xml", ".odx-f")):
            continue
        if i.flag_bits & 1:
            raise DescError(_t("Dit pakket is versleuteld. AutoCAN leest het niet."))
        cap = min(left, MAX_XML)
        try:
            with z.open(i) as fh:
                raw = fh.read(cap + 1)
        except (zipfile.BadZipFile, zlib.error, ValueError, OSError, EOFError, RuntimeError, NotImplementedError):
            raise DescError(_t("Dit PDX-pakket is beschadigd.")) from None
        if len(raw) > cap:
            raise DescError(_t("Dit pakket is uitgepakt te groot."))
        left -= len(raw)
        out.append(raw)
    return out


# ---- CDD -------------------------------------------------------------------------------------------------------------------
_CDD_DOCTYPE = re.compile(rb"<!DOCTYPE\s+CANDELA\s+SYSTEM\s+(?:\"[^\"<>]{0,200}\"|'[^'<>]{0,200}')\s*>")


def _tuv(e: El | None, tag: str = "NAME") -> str:
    """The text in English when there is one, else the first language."""
    box = e.one(tag) if e is not None else None
    if box is None:
        return ""
    rows = [k for k in box.kids if k.tag == "TUV"]
    best = next((k for k in rows if k.attr.get("LANG", "").lower().startswith("en")), rows[0] if rows else None)
    return _clip("".join([best.text, *[x.text for x in best.all("FC")]])) if best is not None else ""


def parse_cdd(data: bytes) -> dict:
    root = _xml(_CDD_DOCTYPE.sub(b"", data, count=1))           # the line that only names a file that we never open
    doc = root.one("ECUDOC") if root.tag == "CANDELA" else None
    if doc is None:
        raise DescError(_t("Dit is geen CDD-bestand."))
    sids: dict[str, int] = {}                                         # service template -> service number
    protocol = {}
    for p in doc.all("PROTOCOLSERVICE"):
        req = p.one("REQ")
        sid = next((_int(c.attr.get("V")) for c in (req.all("CONSTCOMP") if req is not None else []) if c.attr.get("SPEC") == "sid"), None)
        if sid is not None:
            protocol[p.attr.get("ID", "")] = sid
    for s in doc.all("DCLSRVTMPL"):
        if s.attr.get("TMPLREF", "") in protocol:
            sids[s.attr.get("ID", "")] = protocol[s.attr["TMPLREF"]]
    types: dict[str, dict] = {}
    box = doc.one("DATATYPES")
    for d in box.kids if box is not None else []:
        made = _cdd_type(d)
        if made and d.attr.get("ID"):
            types[d.attr["ID"]] = made
    shared = {d.attr.get("ID", ""): d for b in [doc.one("DIDS")] if b is not None for d in b.kids if d.tag == "DID"}
    out, skipped = [], 0
    for ecu in [e for e in doc.kids if e.tag == "ECU"]:
        base = next((v for v in ecu.kids if v.tag == "VAR" and v.attr.get("BASE") == "1"), None)
        for var in [v for v in ecu.kids if v.tag == "VAR"][:MAX_ECUS]:
            dids: dict[str, dict] = {}
            routines: dict[str, str] = {}
            parts = [var] if base is None or var is base else [var, base]
            for inst in [i for v in parts for i in v.all("DIAGINST")][:MAX_ITEMS]:
                static = inst.one("STATICVALUE")
                n = _int(static.attr.get("V")) if static is not None else None
                used = {sids.get(s.attr.get("TMPLREF", "")) for s in inst.kids if s.tag == "SERVICE"}
                name = _tuv(inst) or _clip(inst.value("QUAL"))
                if n is None or not 0 <= n <= 0xFFFF:
                    continue
                if 0x31 in used:
                    routines.setdefault(f"{n:04X}", name)
                    continue
                sid = next((s for s in (0x22, 0x21, 0x1A) if s in used), None)
                if sid is None:
                    skipped += 1
                    continue
                key = f"{n:04X}" if sid == 0x22 else f"{n & 0xFF:02X}"
                dids.setdefault(key, {"name": name, "service": sid, "fields": _cdd_fields(inst, types, shared)})
            dtcs: dict[str, dict] = {}
            for table in doc.all("RECORDDT"):
                c = table.one("CVALUETYPE")
                wide = (_int(c.attr.get("BL")) if c is not None else None) or 24
                for r in [k for k in table.kids if k.tag == "RECORD"][:MAX_ITEMS]:
                    n = _int(r.attr.get("V"))
                    if n is not None and 0 < n <= 0xFFFFFF and _tuv(r, "TEXT"):
                        dtcs.setdefault(f"{n:04X}" if wide == 16 else f"{n:06X}", {"code": "", "text": _tuv(r, "TEXT")})
            title = _tuv(ecu) or _clip(ecu.value("QUAL"))
            if var is not base and len(ecu.all("VAR")) > 1:
                title = f"{title}, {_tuv(var) or _clip(var.value('QUAL'))}"
            out.append({"name": title, "short": _clip(ecu.value("QUAL"), 120), "tx": None, "rx": None, "dids": dids, "dtcs": dtcs,
                        "routines": routines})
    return _result(out[:MAX_ECUS], skipped)


def _cdd_type(d: El) -> dict | None:
    c = d.one("CVALUETYPE")
    bits = _int(c.attr.get("BL")) if c is not None else None
    if not bits or bits > 32768:
        return None
    kind = {"uns": "uint", "sgn": "int", "flt": "float", "dbl": "float", "asc": "text", "utf": "utf8", "utf8": "utf8", "bcd": "bcd"}.get(
        c.attr.get("ENC", "uns"), "bytes")
    count = 1
    if c.attr.get("QTY") == "field":                                  # a row of elements; only a fixed length can be placed
        lo, hi = _int(c.attr.get("MINSZ")), _int(c.attr.get("MAXSZ"))
        if c.attr.get("SZ") == "no" or lo != hi or not hi:
            count = 0
        else:
            count = hi
        kind = kind if kind in ("text", "utf8", "bcd") else "bytes"
    conv: dict = {"kind": "same"}
    comp = d.one("COMP")
    rows = [[_int(m.attr.get("S")), _int(m.attr.get("E")), _tuv(m, "TEXT")] for m in d.kids if m.tag == "TEXTMAP"][:MAX_TEXTS]
    rows = [[a, a if b is None else b, text] for a, b, text in rows if a is not None and text]
    if comp is not None:
        f, o, div = _float(comp.attr.get("F", "1")), _float(comp.attr.get("O", "0")), _float(comp.attr.get("DIV", "1"))
        conv = {"kind": "ratio", "parts": [{"num": [o, f / div], "den": [1.0], "lo": None, "hi": None}]} if f and o is not None and div \
            else {"kind": "unknown"}
        if rows:
            conv["rows"] = rows
    elif rows:
        conv = {"kind": "text", "rows": rows}
    p = d.one("PVALUETYPE")
    return {"bits": bits * count if count else None, "one": bits, "type": kind, "little": c.attr.get("BO") == "12",
            "unit": _clip(p.value("UNIT"), 20) if p is not None else "", "conv": conv}


def _cdd_fields(inst: El, types: dict[str, dict], shared: dict[str, El]) -> list[dict]:
    """The data objects of one instance, one after the other."""
    objs: list[El] = []
    lists = [k for k in inst.kids if k.tag == "SIMPLECOMPCONT"]
    refs = [r for c in lists for r in c.kids if r.tag == "DIDDATAREF"]
    for c in lists:
        objs += [k for k in c.kids if k.tag in ("DATAOBJ", "GAPDATAOBJ")]
        for u in [k for k in c.kids if k.tag == "UNION"]:
            first = next((s for s in u.kids if s.tag == "STRUCT"), None)
            objs += [k for k in first.kids if k.tag in ("DATAOBJ", "GAPDATAOBJ")] if first is not None else []
        if not refs:
            objs += [k for s in c.kids if s.tag == "STRUCT" for k in s.kids if k.tag in ("DATAOBJ", "GAPDATAOBJ")]
    for r in refs:
        did = shared.get(r.attr.get("DIDREF", ""))
        box = did.one("STRUCTURE") if did is not None else None
        objs += [k for k in box.kids if k.tag in ("DATAOBJ", "GAPDATAOBJ")] if box is not None else []
    out, at = [], 0
    for o in objs[:MAX_FIELDS]:
        if o.tag == "GAPDATAOBJ":
            gap = _int(o.attr.get("BL"))
            if not gap:
                break
            at += gap
            continue
        ty = types.get(o.attr.get("DTREF", ""))
        if ty is None:
            break                                                     # where the next one starts is then unknown too
        f = {"name": _tuv(o) or _clip(o.value("QUAL")), "byte": at // 8, "bit": at % 8, "bits": ty["bits"], "type": ty["type"],
             "little": ty["little"], "unit": ty["unit"], "conv": ty["conv"], "packed": True}
        out.append(f)
        if ty["bits"] is None:
            break
        at += ty["bits"]
    return out


# ---- both --------------------------------------------------------------------------------------------------------------------
def _result(ecus: list[dict], skipped: int) -> dict:
    ecus = [e for e in ecus if e["dids"] or e["dtcs"] or e["routines"]]
    if not ecus:
        raise DescError(_t("In dit bestand staan geen waarden, foutcodes of routines die AutoCAN kan gebruiken."))
    return {"ecus": ecus, "left_out": skipped}


def parse(data: bytes, filename: str = "") -> dict:
    """{"ecus": [...], "left_out": services that were ignored on purpose, "kind"}."""
    if len(data) > MAX_FILE:
        raise DescError(_t("Het bestand is te groot."))
    if data[:4] == b"PK\x03\x04":
        docs = [d for d in _zip_docs(data)]
        if not docs:
            raise DescError(_t("Dit pakket bevat geen beschrijving van een computer."))
        cdd = next((d for d in docs if b"<CANDELA" in d[:4096]), None)
        return {**(parse_cdd(cdd) if cdd else parse_odx(docs)), "kind": "pdx"}
    if b"<CANDELA" in data[:4096]:
        return {**parse_cdd(data), "kind": "cdd"}
    return {**parse_odx([data]), "kind": "odx"}


# ---- values -------------------------------------------------------------------------------------------------------------------
def _raw(f: dict, data: bytes) -> tuple[int | None, bytes | None]:
    """(number, bytes) of a field, or (None, None) when it does not fit in the answer."""
    byte, bit, bits = f["byte"], f["bit"], f["bits"]
    if bits is None:                                                  # the rest of the answer
        return None, data[byte:] if byte < len(data) else None
    n = (bit + bits + 7) // 8
    part = data[byte:byte + n]
    if len(part) < n:
        return None, None
    if bits > 64:
        return None, part if bit == 0 else None
    v = int.from_bytes(part, "little" if f["little"] else "big")
    return v >> bit & (1 << bits) - 1, part


def _apply(conv: dict, x: float) -> float | None:
    if conv["kind"] == "same":
        return x
    if conv["kind"] == "ratio":
        for p in conv["parts"]:
            if (p["lo"] is None or x >= p["lo"]) and (p["hi"] is None or x <= p["hi"]):
                low = sum(c * x ** i for i, c in enumerate(p["den"]))
                return sum(c * x ** i for i, c in enumerate(p["num"])) / low if low else None
        return None
    if conv["kind"] == "table":
        pts = conv["points"]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= x <= x1:
                return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 > x0 else y0
    return None


def decode(item: dict, data: bytes) -> list[dict]:
    """[{"name", "text", "value", "unit"}] of one answer. What does not fit or is not understood is shown as raw bytes."""
    out = []
    for f in item["fields"]:
        v, part = _raw(f, data)
        row = {"name": f["name"], "unit": f["unit"], "value": None, "text": None}
        out.append(row)
        if part is None:
            row["text"] = _t("niet in het antwoord")
            row["unit"] = ""
            continue
        kind = f["type"]
        if kind in ("text", "utf8", "utf16"):
            code = {"text": "latin-1", "utf8": "utf-8", "utf16": "utf-16-be"}[kind]
            row["text"] = _clip(part.decode(code, "replace").split("\0")[0], 400)
            continue
        if kind == "bcd":
            digits = part.hex()
            row["text"] = digits if digits.isdigit() else part.hex(" ").upper()
            continue
        if v is None or kind == "bytes":
            row["text"] = part.hex(" ").upper()
            continue
        x: float = v
        if kind == "int" and v >> (f["bits"] - 1):
            x = v - (1 << f["bits"])
        elif kind == "float":
            if f["bits"] not in (32, 64):
                row["text"] = part.hex(" ").upper()
                continue
            x = struct.unpack(">f" if f["bits"] == 32 else ">d", v.to_bytes(f["bits"] // 8, "big"))[0]
        text = next((r[2] for r in f["conv"].get("rows", ()) if r[0] <= x <= r[1]), None)
        if text is not None:
            row["text"], row["value"], row["unit"] = text, x, ""
            continue
        try:
            y = _apply(f["conv"], x)
        except (OverflowError, ValueError):
            y = None
        if y is None or not math.isfinite(y):
            row["text"] = _t("{hex} (betekenis onbekend)", hex=part.hex(" ").upper())
            row["unit"] = ""
        else:
            row["value"] = round(y, 6) if isinstance(y, float) else y
    return out


# ---- the person's own collection -------------------------------------------------------------------------------------------------
class Descriptions:
    """Files that were read in, and which description belongs to which computer of the car."""

    def __init__(self, home: Path):
        self.dir = Path(home) / "descriptions"
        self.store = JsonStore(self.dir / "index.json", lambda: {"files": [], "links": {}})
        if not isinstance(self.store.data, dict) or not isinstance(self.store.data.get("files"), list):
            self.store.data = {"files": [], "links": {}}
        self.store.data.setdefault("links", {})
        self.open: dict[str, dict] = {}

    def items(self) -> dict:
        return {"files": self.store.data["files"], "links": self.store.data["links"]}

    def add(self, data: bytes, filename: str) -> dict:
        got = parse(data, filename)
        if len(self.store.data["files"]) >= MAX_FILES_KEPT:
            raise DescError(_t("Hoogstens {n} beschrijvingen. Verwijder er eerst een.", n=MAX_FILES_KEPT))
        ident = new_id()
        box = JsonStore(self.dir / f"{ident}.json", dict)
        box.data = got
        box.save()
        head = {"id": ident, "name": _clip(Path(filename).name, 120) or "beschrijving", "kind": got["kind"], "added": time.time(),
                "left_out": got["left_out"], "ecus": [{"name": e["name"], "tx": e["tx"], "rx": e["rx"], "dids": len(e["dids"]), "dtcs": len(e["dtcs"]),
                                                      "routines": len(e["routines"])} for e in got["ecus"]]}
        self.store.data["files"].append(head)
        self.store.save()
        return head

    def remove(self, ident: str) -> None:
        if not any(f["id"] == ident for f in self.store.data["files"]):
            raise NotFound(_t("Deze beschrijving bestaat niet (meer)."))
        self.store.data["files"] = [f for f in self.store.data["files"] if f["id"] != ident]
        self.store.data["links"] = {k: v for k, v in self.store.data["links"].items() if v[0] != ident}
        self.open.pop(ident, None)
        self.store.save()
        (self.dir / f"{ident}.json").unlink(missing_ok=True)

    def ecu(self, ident: str, number: int) -> dict:
        if not any(f["id"] == ident for f in self.store.data["files"]):
            raise NotFound(_t("Deze beschrijving bestaat niet (meer)."))
        if ident not in self.open:
            while len(self.open) >= 3:
                self.open.pop(next(iter(self.open)))
            self.open[ident] = JsonStore(self.dir / f"{ident}.json", dict).data
        ecus = self.open[ident].get("ecus") or []
        if not 0 <= number < len(ecus):
            raise NotFound(_t("Deze beschrijving bestaat niet (meer)."))
        return ecus[number]

    def link(self, module: str, ident: str | None, number: int = 0) -> None:
        module = _clip(module, 120)
        if not module:
            raise BadRequest(_t("Kies eerst een computer."))
        if ident:
            self.ecu(ident, number)
            self.store.data["links"][module] = [ident, number]
        else:
            self.store.data["links"].pop(module, None)
        self.store.save()

    def of(self, module: str, tx: int | None = None, rx: int | None = None) -> tuple[str, int, bool] | None:
        """(file, number, chosen by the person) for a computer: the person's choice, else the one with the same two addresses."""
        got = self.store.data["links"].get(module)
        if got:
            return got[0], got[1], True
        if tx is not None and rx is not None:
            hits = [(f["id"], i) for f in self.store.data["files"] for i, e in enumerate(f["ecus"]) if (e["tx"], e["rx"]) == (tx, rx)]
            if len(hits) == 1:
                return *hits[0], False
        return None

    def dtc(self, module: str, number: str, tx: int | None = None, rx: int | None = None) -> dict | None:
        """{"code", "text"} for a fault code (6 hex digits; a description with 2 byte codes knows the first four)."""
        hit = self.of(module, tx, rx)
        if hit is None:
            return None
        table = self.ecu(hit[0], hit[1])["dtcs"]
        number = number.upper()
        return table.get(number) or table.get(number[:4])
