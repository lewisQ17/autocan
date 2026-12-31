"""Writers for the definition formats next to the readers: XDF, RomRaider XML and a CSV map list (docs/V8.md).

`export_def(caldef, fmt)` -> (bytes, skipped). A table a format cannot express is left out and named in `skipped`; nothing
is written approximately. The XML writers follow what the readers in this folder understand (see xdf.py and romraider.py,
which say what is not verified against real files).
"""
from __future__ import annotations

import csv
import io
from xml.sax.saxutils import escape, quoteattr

from ...i18n import t as _t
from ..model import Axis, CalDef, DataType, TableDef
from ._common import DefError

EXPORT_FORMATS = ("xdf", "romraider", "csv")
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


def export_def(d: CalDef, fmt: str) -> tuple[bytes, list[str]]:
    if fmt == "xdf":
        return write_xdf(d)
    if fmt == "romraider":
        return write_romraider(d)
    if fmt == "csv":
        return write_csv(d)
    raise DefError(_t("Kies als formaat xdf, romraider of csv."))
