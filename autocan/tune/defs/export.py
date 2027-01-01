"""Writers for the definition formats next to the readers: XDF, RomRaider XML, a CSV map list (docs/V8.md), and since V9 A2L and
the JSON map list ("mappack").

`export_def(caldef, fmt)` -> (bytes, skipped). A table a format cannot express is left out and named in `skipped`; nothing
is written approximately. The XML writers follow what the readers in this folder understand (see xdf.py and romraider.py,
which say what is not verified against real files).
"""
from __future__ import annotations

import csv
import io
import json
import re
from xml.sax.saxutils import escape, quoteattr

from ...i18n import t as _t
from ..model import Axis, CalDef, DataType, TableDef
from ..scaling import RAW_RANGE, ScaleError, compile_scale
from ._common import DefError

EXPORT_FORMATS = ("xdf", "romraider", "csv", "a2l", "mappack")
_RR_TYPES = {DataType.U8: "uint8", DataType.S8: "int8", DataType.U16: "uint16", DataType.S16: "int16",
             DataType.U32: "uint32", DataType.S32: "int32", DataType.F32: "float"}
CSV_AXIS = ("name", "unit", "address", "count", "type", "endian", "scale", "values")
CSV_COLUMNS = ("name", "address", "rows", "cols", "type", "endian", "scale", "unit", "category", "role", "description",
               "column_major", "min", "max", *[f"x_{k}" for k in CSV_AXIS], *[f"y_{k}" for k in CSV_AXIS])


def _clean(s: str) -> str:
    return "".join(c for c in str(s) if c in "\t\n" or ord(c) >= 32)


def _x(s: str) -> str:
    return escape(_clean(s))


def _a(s: str) -> str:
    return quoteattr(_clean(s))


# ---- XDF -------------------------------------------------------------------------------------------------------------
def _xdf_data(dtype: DataType, big: bool, address: int, rows: int, cols: int, major: int) -> str:
    flags = (1 if dtype in (DataType.S8, DataType.S16, DataType.S32) else 0) | (0 if big else 2)
    return (f'<EMBEDDEDDATA mmedaddress="0x{address:X}" mmedelementsizebits="{dtype.size * 8}" mmedrowcount="{rows}" '
            f'mmedcolcount="{cols}" mmedmajorstridebits="{major}" mmedminorstridebits="0" mmedtypeflags="0x{flags:02X}"/>')


def _xdf_axis(ident: str, ax: Axis, base: int) -> str:
    head = f'  <XDFAXIS id="{ident}"><units>{_x(ax.unit)}</units><indexcount>{ax.count}</indexcount>'
    if ax.address is None:
        labels = "".join(f'<LABEL index="{i}" value="{v!r}"/>' for i, v in enumerate(ax.values or []))
        return head + labels + "</XDFAXIS>"
    return (head + _xdf_data(ax.dtype, ax.big_endian, ax.address + base, 1, ax.count, 0)
            + f'<MATH equation={_a(ax.scale)}><VAR id="X"/></MATH></XDFAXIS>')


def write_xdf(d: CalDef) -> tuple[bytes, list[str]]:
    skipped: list[str] = []
    all_float = bool(d.tables) and all(t.dtype is DataType.F32 for t in d.tables)
    cats = list(dict.fromkeys(t.category for t in d.tables))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<XDFFORMAT version="1.60">', " <XDFHEADER>",
           f"  <deftitle>{_x(d.name)}</deftitle>",
           f'  <DEFAULTS datasizeinbits="16" signed="0" lsbfirst="0" float="{int(all_float)}"/>']
    if d.image_size:
        out.append(f'  <REGION type="0xFFFFFFFF" startaddress="0x0" size="0x{d.image_size:X}" name="Binary File"/>')
    out += [f'  <CATEGORY index="0x{i:X}" name={_a(c)}/>' for i, c in enumerate(cats)]
    out.append(" </XDFHEADER>")
    for t in d.tables:
        axes = [a for a in (t.x_axis, t.y_axis) if a is not None]
        floats = [t.dtype is DataType.F32] + [a.dtype is DataType.F32 for a in axes if a.address is not None]
        if any(f != all_float for f in floats):
            skipped.append(t.name)
            continue
        major = t.dtype.size * 8 if t.column_major and t.rows > 1 and t.cols > 1 else 0
        out += [f' <XDFTABLE uniqueid={_a(t.source_id or t.name)}>', f"  <title>{_x(t.name)}</title>",
                f"  <description>{_x(t.description)}</description>",
                f'  <CATEGORYMEM index="0" category="{cats.index(t.category) + 1}"/>']
        if t.x_axis is not None:
            out.append(_xdf_axis("x", t.x_axis, d.base_address))
        if t.y_axis is not None:
            out.append(_xdf_axis("y", t.y_axis, d.base_address))
        out += [f'  <XDFAXIS id="z">{_xdf_data(t.dtype, t.big_endian, t.address + d.base_address, t.rows, t.cols, major)}'
                f'<units>{_x(t.unit)}</units><MATH equation={_a(t.scale)}><VAR id="X"/></MATH></XDFAXIS>', " </XDFTABLE>"]
    out.append("</XDFFORMAT>")
    return "\n".join(out).encode("utf-8"), skipped


# ---- RomRaider ---------------------------------------------------------------------------------------------------------
def _rr_axis(which: str, ax: Axis, base: int) -> str:
    name = _a(ax.name)
    if ax.address is None:
        data = "".join(f"<data>{v!r}</data>" for v in ax.values or [])
        return (f'   <table type="Static {which} Axis" name={name} sizex="{ax.count}">'
                f"<scaling units={_a(ax.unit)}/>{data}</table>")
    return (f'   <table type="{which} Axis" name={name} storagetype="{_RR_TYPES[ax.dtype]}" '
            f'endian="{"big" if ax.big_endian else "little"}" storageaddress="{ax.address + base:X}">'
            f'<scaling units={_a(ax.unit)} expression={_a(ax.scale)}/></table>')


def write_romraider(d: CalDef) -> tuple[bytes, list[str]]:
    skipped: list[str] = []
    ident = dict(d.ecu_match)
    ident.setdefault("xmlid", d.name)
    if d.image_size:
        ident["filesize"] = str(d.image_size)
    rom = "".join(f"<{k}>{_x(v)}</{k}>" for k, v in ident.items()
                  if k in ("xmlid", "internalidaddress", "internalidstring", "ecuid", "make", "model", "year", "filesize"))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', "<roms>", " <rom>", f"  <romid>{rom}</romid>"]
    for t in d.tables:
        two = t.rows == 1
        if two and t.y_axis is not None:
            skipped.append(t.name)          # a one-row table has no place for a row axis in this format
            continue
        attrs = [f'type="{("2d" if t.x_axis is not None else "1d") if two else "3d"}"', f"name={_a(t.name)}",
                 f"category={_a(t.category)}", f'storagetype="{_RR_TYPES[t.dtype]}"',
                 f'endian="{"big" if t.big_endian else "little"}"', f'storageaddress="{t.address + d.base_address:X}"',
                 f'sizex="{t.cols}"'] + ([] if two else [f'sizey="{t.rows}"'])
        if t.column_major and t.rows > 1 and t.cols > 1:
            attrs.append('swapxy="true"')
        limits = "".join(f' {k}="{v!r}"' for k, v in (("min", t.phys_min), ("max", t.phys_max)) if v is not None)
        out.append(f"  <table {' '.join(attrs)}>")
        out.append(f"   <scaling units={_a(t.unit)} expression={_a(t.scale)}{limits}/>")
        out.append(f"   <description>{_x(t.description)}</description>")
        if t.x_axis is not None:
            out.append(_rr_axis("X", t.x_axis, d.base_address))
        if t.y_axis is not None:
            out.append(_rr_axis("Y", t.y_axis, d.base_address))
        out.append("  </table>")
    out += [" </rom>", "</roms>"]
    return "\n".join(out).encode("utf-8"), skipped


# ---- CSV map list --------------------------------------------------------------------------------------------------------
def _cell(v) -> str:
    """Free text that a spreadsheet would run as a formula gets a leading quote (csvlist strips it again)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "@", "\t") or (s[:1] == "-" and not s[1:2].isdigit()) else s


def write_csv(d: CalDef) -> tuple[bytes, list[str]]:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for t in d.tables:
        row = [_cell(t.name), f"0x{t.address + d.base_address:X}", t.rows, t.cols, t.dtype.value,
               "big" if t.big_endian else "little", _cell(t.scale), _cell(t.unit), t.category, t.role or "",
               _cell(t.description), int(t.column_major), "" if t.phys_min is None else repr(t.phys_min),
               "" if t.phys_max is None else repr(t.phys_max)]
        for ax in (t.x_axis, t.y_axis):
            if ax is None:
                row += [""] * len(CSV_AXIS)
            elif ax.address is None:
                row += [_cell(ax.name), _cell(ax.unit), "", ax.count, "", "", "", " ".join(repr(v) for v in ax.values or [])]
            else:
                row += [_cell(ax.name), _cell(ax.unit), f"0x{ax.address + d.base_address:X}", ax.count, ax.dtype.value,
                        "big" if ax.big_endian else "little", _cell(ax.scale), ""]
        w.writerow(row)
    return buf.getvalue().encode("utf-8"), []


# ---- A2L (ASAP2) ----------------------------------------------------------------------------------------------------------
# The same part of ASAP2 that a2l.py reads: VALUE, VAL_BLK, CURVE and MAP with own axis records (COM_AXIS) or fixed values.
_A2L_TYPES = {DataType.U8: "UBYTE", DataType.S8: "SBYTE", DataType.U16: "UWORD", DataType.S16: "SWORD", DataType.U32: "ULONG",
              DataType.S32: "SLONG", DataType.F32: "FLOAT32_IEEE"}


class _A2l:
    def __init__(self, d: CalDef):
        self.d = d
        self.used: set[str] = set()
        self.methods: dict[tuple[str, str], str] = {}
        self.layouts: dict[str, str] = {}
        self.out: list[str] = []
        self.end: list[str] = []

    def ident(self, name: str) -> str:
        """A name as ASAP2 allows it: letters, digits and _ . [ ]; the readable name goes in the description."""
        base = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")[:100] or "kaart"
        base = base if not base[0].isdigit() else "_" + base
        out, n = base, 2
        while out.lower() in self.used:
            out, n = f"{base}_{n}", n + 1
        self.used.add(out.lower())
        return out

    @staticmethod
    def text(s: str) -> str:
        return '"' + " ".join(_clean(s).split()).replace('"', "'")[:400] + '"'

    def method(self, scale: str, unit: str) -> str:
        key = (scale, unit)
        if key not in self.methods:
            lin = compile_scale(scale).coefficients
            name = self.methods[key] = f"CM_{len(self.methods) + 1}"
            kind, how = ("FORM", f'/begin FORMULA "{re.sub(r"(?<![A-Za-z0-9_])[xX](?![A-Za-z0-9_])", "X1", scale)}" /end FORMULA') if lin is None \
                else ("RAT_FUNC", f"COEFFS 0 1 {-lin[1]!r} 0 0 {lin[0]!r}")          # the raw number as a function of the value
            if lin is not None and lin[0] == 0:
                raise ScaleError("factor 0")
            self.end.append(f'    /begin COMPU_METHOD {name} "" {kind} "%8.3" {self.text(unit)} {how} /end COMPU_METHOD')
        return self.methods[key]

    def layout(self, dtype: DataType, what: str, major: bool = False) -> str:
        name = f"RL_{what}_{_A2L_TYPES[dtype]}{'_C' if major else ''}"
        if name not in self.layouts:
            how = f"AXIS_PTS_X 1 {_A2L_TYPES[dtype]} INDEX_INCR DIRECT" if what == "AXIS" else \
                f"FNC_VALUES 1 {_A2L_TYPES[dtype]} {'COLUMN_DIR' if major else 'ROW_DIR'} DIRECT"
            self.layouts[name] = name
            self.end.append(f"    /begin RECORD_LAYOUT {name} {how} /end RECORD_LAYOUT")
        return name

    def limits(self, scale: str, dtype: DataType, lo: float | None, hi: float | None) -> str:
        if lo is None or hi is None:
            ends = []
            for raw in RAW_RANGE[dtype]:
                try:
                    ends.append(compile_scale(scale).to_phys(raw))
                except ScaleError:
                    ends.append(0.0)
            lo, hi = (min(ends) if lo is None else lo), (max(ends) if hi is None else hi)
        return f"{lo!r} {hi!r}"

    def axis(self, ax: Axis | None, count: int, table: str) -> str:
        if ax is None:                                    # ASAP2 wants an axis here: the place of the column or row, counted from 0
            return f'      /begin AXIS_DESCR FIX_AXIS NO_INPUT_QUANTITY NO_COMPU_METHOD {count} 0 {count - 1} FIX_AXIS_PAR_DIST 0 1 {count} /end AXIS_DESCR'
        if ax.address is None:
            vals = [float(v) for v in ax.values or []]
            cm = self.method("X", ax.unit)
            return (f"      /begin AXIS_DESCR FIX_AXIS NO_INPUT_QUANTITY {cm} {len(vals)} {min(vals)!r} {max(vals)!r} "
                    f"/begin FIX_AXIS_PAR_LIST {' '.join(repr(v) for v in vals)} /end FIX_AXIS_PAR_LIST /end AXIS_DESCR")
        cm, name = self.method(ax.scale, ax.unit), self.ident(f"{table}_{ax.name or 'as'}")
        self.end.append(f"    /begin AXIS_PTS {name} {self.text(ax.name)} 0x{ax.address + self.d.base_address:X} NO_INPUT_QUANTITY "
                        f"{self.layout(ax.dtype, 'AXIS')} 0 {cm} {ax.count} {self.limits(ax.scale, ax.dtype, None, None)} "
                        f"BYTE_ORDER {'MSB_FIRST' if ax.big_endian else 'MSB_LAST'} /end AXIS_PTS")
        return f"      /begin AXIS_DESCR COM_AXIS NO_INPUT_QUANTITY {cm} {ax.count} {self.limits(ax.scale, ax.dtype, None, None)} AXIS_PTS_REF {name} /end AXIS_DESCR"

    def table(self, t: TableDef) -> bool:
        if t.rows > 1 and t.cols == 1 or t.rows == 1 and t.y_axis is not None:
            return False                                  # a standing row: ASAP2 would turn it on its side
        kind = "MAP" if t.rows > 1 else "CURVE" if t.x_axis is not None else "VAL_BLK" if t.cols > 1 else "VALUE"
        name = self.ident(t.name)
        cm = self.method(t.scale, t.unit)
        lay = self.layout(t.dtype, "VAL", t.column_major and kind == "MAP")
        text = t.name if not t.description or t.description == t.name else f"{t.name}. {t.description}"
        rows = [f"    /begin CHARACTERISTIC {name} {self.text(text)} {kind} 0x{t.address + self.d.base_address:X} {lay} 0 {cm} "
                f"{self.limits(t.scale, t.dtype, t.phys_min, t.phys_max)} BYTE_ORDER {'MSB_FIRST' if t.big_endian else 'MSB_LAST'}"
                + (f" NUMBER {t.cols}" if kind == "VAL_BLK" else "")]
        if kind in ("CURVE", "MAP"):
            rows.append(self.axis(t.x_axis, t.cols, name))
        if kind == "MAP":
            rows.append(self.axis(t.y_axis, t.rows, name))
        self.out += [*rows, "    /end CHARACTERISTIC"]
        return True


def write_a2l(d: CalDef) -> tuple[bytes, list[str]]:
    w, skipped = _A2l(d), []
    for t in d.tables:
        try:
            if not w.table(t):
                skipped.append(t.name)
        except ScaleError:
            skipped.append(t.name)
    if not w.out:
        raise DefError(_t("Geen enkele tabel past in dit formaat."))
    name = w.ident(d.name)
    head = ["ASAP2_VERSION 1 61", f'/begin PROJECT {name} {w.text(d.name)}', f'  /begin MODULE {name}_1 ""',
            '    /begin MOD_COMMON "" BYTE_ORDER MSB_FIRST /end MOD_COMMON']
    return "\n".join([*head, *w.out, *w.end, "  /end MODULE", "/end PROJECT", ""]).encode("latin-1", "replace"), skipped


# ---- JSON map list ("mappack") ------------------------------------------------------------------------------------------------
_MAP_ORG = {(1, True, False): "eByte", (1, False, False): "eByte", (2, False, False): "eLoHi", (2, True, False): "eHiLo",
            (4, False, False): "eLoHiLoHi", (4, True, False): "eHiLoHiLo", (4, False, True): "eFloatLoHi", (4, True, True): "eFloatHiLo"}


def _map_numbers(dtype: DataType, big: bool, scale: str, prefix: str, org: str) -> dict | None:
    lin = compile_scale(scale).coefficients
    if lin is None or lin[0] == 0:
        return None
    return {org: _MAP_ORG[(dtype.size, big, dtype is DataType.F32)], prefix + "Factor": lin[0], prefix + "Offset": lin[1]}


def write_mappack(d: CalDef) -> tuple[bytes, list[str]]:
    signed = (DataType.S8, DataType.S16, DataType.S32)
    maps, skipped = [], []
    for t in d.tables:
        nums = _map_numbers(t.dtype, t.big_endian, t.scale, "Fieldvalues.", "DataOrg")
        ok = nums is not None and not (t.column_major and t.rows > 1 and t.cols > 1)
        m = {"Name": t.name, "IdName": t.source_id or "", "FolderName": t.category, "Comment": t.description, "Rows": t.rows,
             "Columns": t.cols, "bSigned": t.dtype in signed, "bReciprocal": False, "Fieldvalues.StartAddr": f"${t.address + d.base_address:X}",
             "Fieldvalues.Unit": t.unit, **(nums or {})}
        for p, ax, n in (("AxisX", t.x_axis, t.cols), ("AxisY", t.y_axis, t.rows)):
            if ax is None:
                continue
            nums = _map_numbers(ax.dtype, ax.big_endian, ax.scale, f"{p}.", f"{p}.DataOrg") if ax.address else None
            if nums is None or n < 2:                     # fixed values and bent scales have no place in this format
                ok = False
                break
            m.update({f"{p}.Name": ax.name, f"{p}.Unit": ax.unit, f"{p}.DataAddr": f"${ax.address + d.base_address:X}", f"{p}.DataSrc": "eRom",
                      f"{p}.bSigned": ax.dtype in signed, f"{p}.bReciprocal": False, **nums})
        (maps.append(m) if ok else skipped.append(t.name))
    if not maps:
        raise DefError(_t("Geen enkele tabel past in dit formaat."))
    return json.dumps({"maps": maps}, ensure_ascii=False, indent=1).encode("utf-8"), skipped


def export_def(d: CalDef, fmt: str) -> tuple[bytes, list[str]]:
    if fmt == "xdf":
        return write_xdf(d)
    if fmt == "romraider":
        return write_romraider(d)
    if fmt == "csv":
        return write_csv(d)
    if fmt == "a2l":
        return write_a2l(d)
    if fmt == "mappack":
        return write_mappack(d)
    raise DefError(_t("Kies als formaat xdf, romraider, csv, a2l of mappack."))
