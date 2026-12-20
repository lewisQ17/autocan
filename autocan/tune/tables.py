"""Read and encode calibration tables of a CalImage (docs/V4.md). Pure functions, no I/O.

Layout: `rows x cols` cells of `dtype` from `TableDef.address` (row-major: consecutive cells are consecutive columns), or
column-major when `column_major` is set. Axes: x_axis = columns (count must equal cols), y_axis = rows (count must equal rows);
an axis has either fixed `values` or an address. Everything is validated against the image size.
Nothing here has been tested on a real ECU image.
"""
from __future__ import annotations

from ..i18n import t as _t
import math
import struct
from typing import Sequence

from .model import Axis, CalImage, DataType, TableDef, TableValues
from .scaling import ScaleError, compile_scale, raw_range


class TableError(ValueError):
    """str(e) is a Dutch sentence."""


_INT_FMT = {DataType.U8: "B", DataType.S8: "b", DataType.U16: "H", DataType.S16: "h", DataType.U32: "I", DataType.S32: "i",
            DataType.F32: "f"}
MAX_CELLS = 262144


def _fmt(dtype: DataType, big: bool) -> str:
    return (">" if big else "<") + _INT_FMT[dtype]


def _check_dims(t: TableDef) -> None:
    if t.rows < 1 or t.cols < 1 or t.rows * t.cols > MAX_CELLS:
        raise TableError(_t("De afmetingen van '{name}' zijn ongeldig ({rows} x {cols}).", name=t.name, rows=t.rows, cols=t.cols))
    if t.address < 0:
        raise TableError(_t("Het adres van '{name}' is ongeldig.", name=t.name))


def table_span(t: TableDef) -> tuple[int, int]:
    """(start, end) byte range [start, end) of the cell data (axes excluded)."""
    _check_dims(t)
    return t.address, t.address + t.rows * t.cols * t.dtype.size


def axis_span(ax: Axis) -> tuple[int, int] | None:
    if ax.address is None:
        return None
    return ax.address, ax.address + ax.count * ax.dtype.size


def cell_offset(t: TableDef, row: int, col: int) -> int:
    if not (0 <= row < t.rows and 0 <= col < t.cols):
        raise TableError(_t("Cel ({row}, {col}) ligt buiten '{name}' ({rows} x {cols}).", row=row, col=col, name=t.name, rows=t.rows, cols=t.cols))
    idx = col * t.rows + row if t.column_major else row * t.cols + col
    return t.address + idx * t.dtype.size


def _need(data: bytes | bytearray, start: int, end: int, what: str) -> None:
    if start < 0 or end > len(data):
        raise TableError(_t("{what} ligt buiten het beeld (bytes {start}..{end}, beeldgrootte {v}).", what=what, start=start, end=end, v=len(data)))


def _read_raw(data: bytes | bytearray, address: int, n: int, dtype: DataType, big: bool, what: str) -> list[int | float]:
    end = address + n * dtype.size
    _need(data, address, end, what)
    vals = list(struct.unpack_from(f"{'>' if big else '<'}{n}{_INT_FMT[dtype]}", data, address))
    if dtype is DataType.F32:
        for v in vals:
            if not math.isfinite(v):
                raise TableError(_t("{what} bevat een ongeldig kommagetal (NaN of oneindig).", what=what))
    return vals


def _scale_for(expr: str, dtype: DataType, what: str):
    try:
        return compile_scale(expr, dtype)
    except ScaleError as e:
        raise TableError(_t("De formule van {what} is onbruikbaar: {e}", what=what, e=e)) from None


def read_axis(data: bytes | bytearray, ax: Axis, expected: int | None, what: str) -> list[float]:
    if ax.address is None:
        if ax.values is None:
            raise TableError(_t("As '{name}' van {what} heeft geen adres en geen vaste waarden.", name=ax.name, what=what))
        vals = [float(v) for v in ax.values]
        if any(not math.isfinite(v) for v in vals):
            raise TableError(_t("As '{name}' van {what} bevat ongeldige waarden.", name=ax.name, what=what))
    else:
        if ax.count < 1 or ax.count > 4096:
            raise TableError(_t("As '{name}' van {what} heeft een ongeldig aantal punten ({count}).", name=ax.name, what=what, count=ax.count))
        raw = _read_raw(data, ax.address, ax.count, ax.dtype, ax.big_endian, f"As '{ax.name}' van {what}")
        sc = _scale_for(ax.scale, ax.dtype, f"as '{ax.name}' van {what}")
        try:
            vals = [sc.to_phys(r) for r in raw]
        except ScaleError as e:
            raise TableError(str(e)) from None
    if expected is not None and len(vals) != expected:
        raise TableError(_t("As '{name}' van {what} heeft {v} punten maar de kaart heeft er {expected}.", name=ax.name, what=what, v=len(vals), expected=expected))
    return vals


def read_table(img: CalImage, t: TableDef) -> TableValues:
    data = img.data
    _check_dims(t)
    n = t.rows * t.cols
    flat = _read_raw(data, t.address, n, t.dtype, t.big_endian, f"Kaart '{t.name}'")
    sc = _scale_for(t.scale, t.dtype, f"kaart '{t.name}'")
    try:
        phys_flat = [sc.to_phys(r) for r in flat]
    except ScaleError as e:
        raise TableError(_t("Kaart '{name}': {e}", name=t.name, e=e)) from None
    if t.column_major:
        raw = [[flat[c * t.rows + r] for c in range(t.cols)] for r in range(t.rows)]
        values = [[phys_flat[c * t.rows + r] for c in range(t.cols)] for r in range(t.rows)]
    else:
        raw = [flat[r * t.cols:(r + 1) * t.cols] for r in range(t.rows)]
        values = [phys_flat[r * t.cols:(r + 1) * t.cols] for r in range(t.rows)]
    x = read_axis(data, t.x_axis, t.cols, f"kaart '{t.name}'") if t.x_axis is not None else None
    y = read_axis(data, t.y_axis, t.rows, f"kaart '{t.name}'") if t.y_axis is not None else None
    return TableValues(name=t.name, values=values, raw=raw, x=x, y=y, unit=t.unit)


def is_editable(t: TableDef) -> tuple[bool, str | None]:
    """(True, None) when edits can be encoded; else (False, Dutch reason). Does not look at policy (forbidden tables)."""
    try:
        sc = compile_scale(t.scale, t.dtype)
    except ScaleError as e:
        return False, f"De formule is onbruikbaar: {e}"
    if sc.is_linear:
        if sc.coefficients[0] == 0:
            return False, "De formule is niet omkeerbaar."
        return True, None
    try:
        lo, hi = raw_range(t.dtype)
        sc.to_raw(sc.to_phys(0.0 if t.dtype is DataType.F32 else math.floor((lo + hi) / 2)), t.dtype)
    except ScaleError as e:
        return False, f"De formule is niet omkeerbaar: {e}"
    return True, None


def _encode_cell(t: TableDef, sc, phys: float, row: int, col: int):
    where = f"'{t.name}' (rij {row}, kolom {col})"
    if isinstance(phys, bool) or not isinstance(phys, (int, float)) or not math.isfinite(phys):
        raise TableError(_t("De waarde voor {where} is geen bruikbaar getal.", where=where))
    try:
        raw_f = sc.to_raw(phys, t.dtype)
    except ScaleError as e:
        raise TableError(_t("De waarde {phys} voor {where} kan niet worden omgerekend: {e}", phys=format(phys, "g"), where=where, e=e)) from None
    lo, hi = raw_range(t.dtype)
    if t.dtype is DataType.F32:
        if abs(raw_f) > hi or not math.isfinite(raw_f):
            raise TableError(_t("De waarde {phys} voor {where} past niet in een kommagetal van 32 bit.", phys=format(phys, "g"), where=where))
        return raw_f
    raw_i = math.floor(raw_f + 0.5)
    if raw_i < lo or raw_i > hi:
        raise TableError(_t("De waarde {phys} voor {where} past niet in {value} (ruwe waarde {raw_f}, toegestaan {v}..{v2}).", phys=format(phys, "g"), where=where, value=t.dtype.value, raw_f=format(raw_f, ".6g"), v=int(lo), v2=int(hi)))
    back = sc.to_phys(raw_i)
    nb = raw_i + 1 if raw_i < hi else raw_i - 1
    lsb = abs(sc.to_phys(nb) - back)
    if abs(back - phys) > lsb * (1 + 1e-9) + 1e-12:
        raise TableError(_t("De waarde {phys} voor {where} wordt door afronding {back} (meer dan 1 stap verschil).", phys=format(phys, "g"), where=where, back=format(back, "g")))
    return raw_i


def encode_table(img_bytes: bytearray, t: TableDef, phys: Sequence[Sequence[float]]) -> None:
    """Write `phys` (rows x cols, physical units) into `img_bytes`. All-or-nothing: on error the buffer is unchanged.
    Clamps nothing: TableError when a value is outside the DataType range or when rounding changes it by more than 1 LSB."""
    _check_dims(t)
    if len(phys) != t.rows or any(len(r) != t.cols for r in phys):
        raise TableError(_t("De waarden voor '{name}' hebben niet de vorm {rows} x {cols}.", name=t.name, rows=t.rows, cols=t.cols))
    _need(img_bytes, t.address, t.address + t.rows * t.cols * t.dtype.size, f"Kaart '{t.name}'")
    sc = _scale_for(t.scale, t.dtype, f"kaart '{t.name}'")
    raws = [[_encode_cell(t, sc, phys[r][c], r, c) for c in range(t.cols)] for r in range(t.rows)]
    fmt = _fmt(t.dtype, t.big_endian)
    for r in range(t.rows):
        for c in range(t.cols):
            struct.pack_into(fmt, img_bytes, cell_offset(t, r, c), raws[r][c])


def encode_cell(img_bytes: bytearray, t: TableDef, row: int, col: int, value: float) -> None:
    """Write one cell (same rules as encode_table). Used to apply an EditSet."""
    _check_dims(t)
    off = cell_offset(t, row, col)
    _need(img_bytes, off, off + t.dtype.size, f"Kaart '{t.name}'")
    sc = _scale_for(t.scale, t.dtype, f"kaart '{t.name}'")
    struct.pack_into(_fmt(t.dtype, t.big_endian), img_bytes, off, _encode_cell(t, sc, value, row, col))


def outside_def_range(t: TableDef, phys: Sequence[Sequence[float]]) -> list[tuple[int, int]]:
    """Cells whose value is outside the definition's own phys_min/phys_max (policy decides what to do with it)."""
    bad = []
    for r, row in enumerate(phys):
        for c, v in enumerate(row):
            if (t.phys_min is not None and v < t.phys_min) or (t.phys_max is not None and v > t.phys_max):
                bad.append((r, c))
    return bad


def check_def_against_size(tables: Sequence[TableDef], size: int) -> list[str]:
    """Dutch notes for tables or axes that lie (partly) outside an image of `size` bytes."""
    notes = []
    for t in tables:
        try:
            s, e = table_span(t)
        except TableError:
            notes.append(f"'{t.name}': ongeldige afmetingen of adres.")
            continue
        if e > size:
            notes.append(f"'{t.name}' ligt buiten het beeld (tot byte {e}, beeld is {size} bytes).")
        for ax in (t.x_axis, t.y_axis):
            sp = axis_span(ax) if ax is not None else None
            if sp and sp[1] > size:
                notes.append(f"As '{ax.name}' van '{t.name}' ligt buiten het beeld.")
    return notes


# ---- axes (docs/V5.md, as-bewerking) --------------------------------------------------------------------------------
def axis_formula_ok(ax: Axis) -> tuple[bool, str | None]:
    """Same invertibility test as is_editable, for an axis stored in the image."""
    if ax.address is None:
        return False, "Deze as heeft vaste waarden in de definitie, niet in het beeld."
    probe = TableDef(name=ax.name, address=0, dtype=ax.dtype, scale=ax.scale)
    return is_editable(probe)


def mark_axes_editable(tables: Sequence[TableDef]) -> None:
    """Set Axis.editable for every axis that lives in the image (address set) with an invertible formula."""
    for t in tables:
        for ax in (t.x_axis, t.y_axis):
            if ax is not None:
                ax.editable = axis_formula_ok(ax)[0]


def encode_axis_point(img_bytes: bytearray, ax: Axis, index: int, value: float, what: str):
    """Write one axis point (same encoding rules as a table cell). Returns the raw value written."""
    if ax.address is None:
        raise TableError(_t("As '{name}' van {what} staat niet in het beeld (vaste waarden).", name=ax.name, what=what))
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < ax.count:
        raise TableError(_t("Punt {index} ligt buiten as '{name}' van {what} ({count} punten).", index=index, name=ax.name, what=what, count=ax.count))
    probe = TableDef(name=f"{what}, as {ax.name}", address=ax.address, rows=1, cols=ax.count, dtype=ax.dtype,
                     big_endian=ax.big_endian, scale=ax.scale)
    off = ax.address + index * ax.dtype.size
    _need(img_bytes, off, off + ax.dtype.size, f"As '{ax.name}' van {what}")
    sc = _scale_for(ax.scale, ax.dtype, f"as '{ax.name}' van {what}")
    raw = _encode_cell(probe, sc, value, 0, index)
    struct.pack_into(_fmt(ax.dtype, ax.big_endian), img_bytes, off, raw)
    return raw
