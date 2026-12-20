"""ASAP2 / A2L subset reader. Own tokenizer and interpreter (no pyA2L / a2lparser: those are GPL).

Reads (docs/research/tune-ecu.md 3.3): MODULE (first only), MOD_COMMON (BYTE_ORDER, ALIGNMENT_*), CHARACTERISTIC of type
VALUE, VAL_BLK (one-dimensional only), CURVE and MAP with STD_AXIS or COM_AXIS (AXIS_PTS_REF), AXIS_PTS, RECORD_LAYOUT
(FNC_VALUES, AXIS_PTS_X/Y, NO_AXIS_PTS_X/Y, RESERVED, IDENTIFICATION, ALIGNMENT_*), COMPU_METHOD (IDENTICAL, LINEAR via
COEFFS_LINEAR, RAT_FUNC via COEFFS, FORM via FORMULA, TAB_VERB shown as raw). MEASUREMENT, FUNCTION, GROUP, MOD_PAR, COMPU_TAB,
... are skipped without being parsed. `/include` is NOT followed (no file access): a warning says so.

Interpretation choices (from the ASAP2 standard as generally known; NOT verified against a real A2L of this ECU - every load
says so in `warnings`; verify with a known cell before trusting anything):
 * COEFFS a..f describe INT = f(PHYS) = (a*P^2 + b*P + c) / (d*P^2 + e*P + f). Only a = d = 0 is supported; it is inverted
   algebraically to PHYS = (c - f*INT) / (e*INT - b) (e = 0: PHYS = (f*INT - c) / b). COEFFS_LINEAR a b: PHYS = a*INT + b.
 * FORMULA "f(X1)" gives PHYS from X1 = INT. Functions that scaling.py does not know make the characteristic be skipped.
 * FNC_VALUES indexMode ROW_DIR = row after row (x varies fastest); COLUMN_DIR = column after column (column_major).
   ALTERNATE_* , INDEX_DECR and non-DIRECT addressing are not supported (skipped).
 * BYTE_ORDER MSB_FIRST = big endian, MSB_LAST = little endian (CHARACTERISTIC/AXIS_PTS, else MOD_COMMON, else the
   `big_endian` argument, else big endian with a warning).
 * The number of axis points is taken from AXIS_DESCR max_axis_points; where a layout stores the actual count (NO_AXIS_PTS_X)
   that count may be smaller in the image - warned.
 * Fixed axes FIX_AXIS with FIX_AXIS_PAR_DIST (offset + i*distance), FIX_AXIS_PAR (offset + i*2^shift) or FIX_AXIS_PAR_LIST are
   read as fixed physical axis values (ASAP2 standard, ASAM; values taken as given, a warning says to verify).
   RES_AXIS and CURVE_AXIS are not supported: the table is kept without that axis (warning).
 * Features noted as unsupported (summary warning): SRC_ADDR_X/Y, FLOAT64_IEEE, BIT_MASK, TAB_INTP, FIX_AXIS with other forms.
 * A2L addresses are ECU addresses. `base_address` (image offset 0 in ECU address space) is subtracted; without it addresses
   are used as is (a warning appears for addresses above 16 MB).
Limits: 20 MB, 8 million tokens, block depth 64.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterator

from ..model import Axis, CalDef, DataType, TableDef
from ..scaling import ScaleError, compile_scale
from ._common import (MAX_ADDRESS, MAX_AXIS, MAX_DEF_BYTES, MAX_TABLES, DefError, NameBook, Warnings, check_dims, clip,
                      parse_float, parse_int)

UNVERIFIED = ("A2L-bestanden worden ingelezen met een eigen, beperkte lezer volgens de ASAP2-standaard, gecontroleerd op echte, "
              "openbare A2L-bestanden (o.a. het ASAM-voorbeeld V1.61: kaarten, conversies, MATRIX_DIM, record layouts); "
              "varianten die daarin niet voorkwamen zijn niet gecontroleerd en worden overgeslagen. Niets is gecontroleerd tegen "
              "de echte motorcomputer: controleer een paar waarden tegen een bekende referentie.")
MAX_TOKENS = 8_000_000
MAX_DEPTH = 64


class _S(str):
    """A quoted string token."""


# unterminated comment/string run to the end of the file (keeps tokenizing linear, no quadratic rescans)
_TOK = re.compile(r'/\*(?:.*?\*/|.*\Z)|//[^\n]*|"((?:[^"\\]|\\.|"")*)(?:"|\Z)|/(?![*/])[^\s"/]*|[^\s"/]+', re.S)
_DTYPE = {"UBYTE": DataType.U8, "SBYTE": DataType.S8, "UWORD": DataType.U16, "SWORD": DataType.S16,
          "ULONG": DataType.U32, "SLONG": DataType.S32, "FLOAT32_IEEE": DataType.F32}
_ALIGN_KEY = {DataType.U8: "BYTE", DataType.S8: "BYTE", DataType.U16: "WORD", DataType.S16: "WORD", DataType.U32: "LONG",
              DataType.S32: "LONG", DataType.F32: "FLOAT32_IEEE"}
_WANTED = {"PROJECT", "MODULE", "MOD_COMMON", "CHARACTERISTIC", "AXIS_PTS", "AXIS_DESCR", "RECORD_LAYOUT", "COMPU_METHOD",
           "FORMULA", "FIX_AXIS_PAR_LIST"}


class _Skip(Exception):
    pass


@dataclass(slots=True)
class _Block:
    kind: str
    toks: list = field(default_factory=list)
    kids: list["_Block"] = field(default_factory=list)


def _tokens(text: str) -> Iterator[str]:
    n = 0
    for m in _TOK.finditer(text):
        s = m.group(0)
        if s[0] == "/" and s[1:2] in ("*", "/"):
            continue
        n += 1
        if n > MAX_TOKENS:
            raise DefError(_t("Het A2L-bestand heeft te veel tokens."))
        if s[0] == '"':
            yield _S(m.group(1).replace('\\"', '"').replace('""', '"'))
        else:
            yield s


def _parse_blocks(text: str, w: Warnings) -> _Block:
    """Tree of the wanted blocks only; the rest is skipped by depth counting."""
    root = _Block("ROOT")
    stack = [root]
    skip_depth = 0
    it = iter(_tokens(text))
    seen_module = False
    pending_begin = False
    pending_include = False
    for tok in it:
        isstr = isinstance(tok, _S)
        low = tok.lower() if not isstr else ""
        if pending_include:
            pending_include = False
            if not skip_depth:
                w.add(f"/include '{clip(tok, 40)}' is niet gevolgd (geen bestandstoegang); die onderdelen ontbreken.")
            continue
        if not isstr and low == "/include":
            pending_include = True
            continue
        if pending_begin:
            pending_begin = False
            kind = tok.upper() if not isstr else ""
            if skip_depth:
                skip_depth += 1
                continue
            if kind == "MODULE":
                if seen_module:
                    w.add("Het A2L-bestand bevat meer dan één MODULE; alleen de eerste is gelezen.")
                    skip_depth = 1
                    continue
                seen_module = True
            if kind not in _WANTED:
                skip_depth = 1
                continue
            if len(stack) >= MAX_DEPTH:
                raise DefError(_t("Het A2L-bestand is te diep genest."))
            b = _Block(kind)
            stack[-1].kids.append(b)
            stack.append(b)
            continue
        if not isstr and low == "/begin":
            pending_begin = True
            continue
        if not isstr and low == "/end":
            try:
                next(it)                          # the kind after /end
            except StopIteration:
                break
            if skip_depth:
                skip_depth -= 1
            elif len(stack) > 1:
                stack.pop()
            continue
        if skip_depth:
            continue
        stack[-1].toks.append(tok)
    return root


def _walk(block: _Block, kind: str) -> Iterator[_Block]:
    for k in block.kids:
        if k.kind == kind:
            yield k
        yield from _walk(k, kind)


def _flt(tok, what: str) -> float:
    try:
        return parse_float(tok, what)
    except DefError:
        raise _Skip(f"{what} is ongeldig") from None


def _kw(toks: list, key: str, n: int, start: int = 0) -> list | None:
    """Arguments (n tokens) after keyword `key` in a flat token list, or None."""
    for i in range(start, len(toks)):
        if not isinstance(toks[i], _S) and toks[i] == key:
            return toks[i + 1:i + 1 + n]
    return None


def _matrix_dims(toks: list, start: int = 0) -> list[int] | None:
    """MATRIX_DIM takes 1 to 3 integers (xDim [yDim [zDim]]); verified on real A2L files that write just `MATRIX_DIM 5`."""
    a = _kw(toks, "MATRIX_DIM", 3, start)
    if not a:
        return None
    out: list[int] = []
    for x in a:
        if isinstance(x, _S):
            break
        try:
            out.append(parse_int(x))
        except DefError:
            break
    return (out + [1, 1, 1])[:3] if out else None


def _has(toks: list, key: str, start: int = 0) -> bool:
    return any(not isinstance(t, _S) and t == key for t in toks[start:])


def _byte_order(toks: list, start: int = 0) -> bool | None:
    a = _kw(toks, "BYTE_ORDER", 1, start)
    if not a:
        return None
    if a[0] == "MSB_FIRST":
        return True
    if a[0] == "MSB_LAST":
        return False
    raise _Skip(f"onbekende BYTE_ORDER {clip(str(a[0]), 20)!r}")


# ---- conversions ------------------------------------------------------------------------------------------------------------
def _fmt(v: float) -> str:
    return f"({v!r})" if v < 0 else repr(v)


def _compu(b: _Block) -> tuple[str, str]:
    """(scale expression in X, unit) of a COMPU_METHOD block; raises _Skip."""
    t = b.toks
    if len(t) < 5:
        raise _Skip("onvolledige COMPU_METHOD")
    ctype, unit = str(t[2]).upper(), clip(str(t[4]), 40)
    if ctype == "IDENTICAL":
        return "X", unit
    if ctype == "TAB_VERB":
        return "X", unit
    if ctype == "LINEAR":
        a = _kw(t, "COEFFS_LINEAR", 2, 5)
        if not a or len(a) < 2:
            raise _Skip("COEFFS_LINEAR ontbreekt")
        return f"{_fmt(_flt(a[0], 'coëfficiënt'))}*X+{_fmt(_flt(a[1], 'coëfficiënt'))}", unit
    if ctype == "RAT_FUNC":
        a = _kw(t, "COEFFS", 6, 5)
        if not a or len(a) < 6:
            raise _Skip("COEFFS ontbreekt")
        ca, cb, cc, cd, ce, cf = (_flt(x, "coëfficiënt") for x in a[:6])
        if ca != 0 or cd != 0:
            raise _Skip("een kwadratische RAT_FUNC wordt niet ondersteund")
        if ce == 0:
            if cb == 0:
                raise _Skip("RAT_FUNC is niet omkeerbaar (b = 0)")
            return f"({_fmt(cf)}*X-{_fmt(cc)})/{_fmt(cb)}", unit
        return f"({_fmt(cc)}-{_fmt(cf)}*X)/({_fmt(ce)}*X-{_fmt(cb)})", unit
    if ctype == "FORM":
        f = [k for k in b.kids if k.kind == "FORMULA"]
        if not f or not f[0].toks or not isinstance(f[0].toks[0], _S):
            raise _Skip("FORMULA ontbreekt")
        expr = str(f[0].toks[0])
        try:
            compile_scale(expr, None, "X1")
        except ScaleError as e:
            raise _Skip(f"formule '{clip(expr, 50)}' is niet bruikbaar: {e}") from None
        return re.sub(r"(?<![A-Za-z0-9_])X1(?![A-Za-z0-9_(])", "X", expr, flags=re.I), unit
    raise _Skip(f"conversie {clip(ctype, 20)} wordt niet ondersteund")


# ---- record layouts ---------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class _Layout:
    items: list[tuple[int, str, DataType | None]] = field(default_factory=list)   # (position, kind, dtype)
    align: dict[str, int] = field(default_factory=dict)
    index_mode: str = "ROW_DIR"
    unsupported: str | None = None


_ARITY = {"FNC_VALUES": 4, "AXIS_PTS_X": 4, "AXIS_PTS_Y": 4, "NO_AXIS_PTS_X": 2, "NO_AXIS_PTS_Y": 2,
          "RESERVED": 2, "IDENTIFICATION": 2}
_RES_SIZE = {"BYTE": DataType.U8, "WORD": DataType.U16, "LONG": DataType.U32}


def _layout(b: _Block) -> _Layout:
    lay = _Layout()
    t, i = b.toks, 1
    while i < len(t):
        k = str(t[i]).upper() if not isinstance(t[i], _S) else ""
        if k.startswith("ALIGNMENT_"):
            try:
                lay.align[k[len("ALIGNMENT_"):]] = parse_int(t[i + 1])
            except (IndexError, DefError):
                lay.unsupported = f"{k} is ongeldig"
                return lay
            i += 2
            continue
        n = _ARITY.get(k)
        if n is None:
            lay.unsupported = f"de record layout gebruikt {clip(k or '?', 30)} (niet ondersteund)"
            return lay
        a = t[i + 1:i + 1 + n]
        if len(a) < n:
            lay.unsupported = "onvolledige record layout"
            return lay
        try:
            pos = parse_int(a[0])
        except DefError:
            lay.unsupported = "ongeldige positie in record layout"
            return lay
        dt_name = str(a[1]).upper()
        dtype = _DTYPE.get(dt_name) if k not in ("RESERVED",) else _RES_SIZE.get(dt_name)
        if k == "IDENTIFICATION":
            dtype = _DTYPE.get(dt_name)
        if dtype is None:
            lay.unsupported = f"gegevenstype {clip(dt_name, 20)} wordt niet ondersteund"
            return lay
        if k == "FNC_VALUES":
            lay.index_mode = str(a[2]).upper()
            if lay.index_mode not in ("ROW_DIR", "COLUMN_DIR") or str(a[3]).upper() != "DIRECT":
                lay.unsupported = f"{lay.index_mode}/{str(a[3]).upper()} wordt niet ondersteund"
                return lay
        elif k.startswith("AXIS_PTS_"):
            if str(a[2]).upper() != "INDEX_INCR" or str(a[3]).upper() != "DIRECT":
                lay.unsupported = f"{str(a[2]).upper()}/{str(a[3]).upper()} wordt niet ondersteund"
                return lay
        lay.items.append((pos, k, dtype))
        i += 1 + n
    return lay


def _places(lay: _Layout, address: int, nx: int, ny: int, mod_align: dict[str, int], w: Warnings) -> dict[str, tuple[int, DataType]]:
    """Absolute address + dtype of each element kind of one record."""
    out: dict[str, tuple[int, DataType]] = {}
    off = 0
    for pos, kind, dtype in sorted(lay.items, key=lambda x: x[0]):
        al = lay.align.get(_ALIGN_KEY[dtype], mod_align.get(_ALIGN_KEY[dtype], 1))
        if al > 1:
            w.add("Een record layout gebruikt uitlijning (ALIGNMENT); controleer de adressen met een bekende cel.")
            off = (address + off + al - 1) // al * al - address
        out[kind] = (address + off, dtype)
        count = {"FNC_VALUES": nx * ny, "AXIS_PTS_X": nx, "AXIS_PTS_Y": ny}.get(kind, 1)
        off += count * dtype.size
    return out


# ---- main -------------------------------------------------------------------------------------------------------------------
def parse_a2l(data: bytes, name_hint: str = "", base_address: int | None = None, big_endian: bool | None = None) -> CalDef:
    if len(data) > MAX_DEF_BYTES:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=MAX_DEF_BYTES // (1024 * 1024)))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    w = Warnings()
    root = _parse_blocks(text, w)
    modules = list(_walk(root, "MODULE"))
    if not modules:
        raise DefError(_t("Dit is geen A2L-bestand (geen MODULE gevonden)."))
    mod = modules[0]
    w.add(UNVERIFIED)
    proj = next(_walk(root, "PROJECT"), None)
    name = (str(mod.toks[0]) if mod.toks else "") or (str(proj.toks[0]) if proj is not None and proj.toks else "") or name_hint or "A2L-definitie"

    mod_big: bool | None = None
    mod_align: dict[str, int] = {}
    for mc in mod.kids:
        if mc.kind == "MOD_COMMON":
            try:
                mod_big = _byte_order(mc.toks)
            except _Skip as e:
                w.add(f"MOD_COMMON: {e}.")
            for i, tk in enumerate(mc.toks):
                if not isinstance(tk, _S) and str(tk).startswith("ALIGNMENT_") and i + 1 < len(mc.toks):
                    try:
                        mod_align[str(tk)[len("ALIGNMENT_"):]] = parse_int(mc.toks[i + 1])
                    except DefError:
                        pass
    default_big = mod_big if mod_big is not None else big_endian
    if default_big is None:
        default_big = True
        w.add("De byte-volgorde staat niet in de A2L en is niet opgegeven; big-endian is aangenomen. Controleer dit.")

    compu: dict[str, _Block] = {str(b.toks[0]): b for b in mod.kids if b.kind == "COMPU_METHOD" and b.toks}
    layouts: dict[str, _Layout] = {str(b.toks[0]): _layout(b) for b in mod.kids if b.kind == "RECORD_LAYOUT" and b.toks}
    axis_pts: dict[str, _Block] = {str(b.toks[0]): b for b in mod.kids if b.kind == "AXIS_PTS" and b.toks}
    scale_cache: dict[str, tuple[str, str]] = {}

    def scale_of(cname: str) -> tuple[str, str]:
        if cname in scale_cache:
            return scale_cache[cname]
        if cname == "NO_COMPU_METHOD":
            res = ("X", "")
        elif cname in compu:
            res = _compu(compu[cname])
        else:
            raise _Skip(f"conversie '{clip(cname, 40)}' bestaat niet")
        scale_cache[cname] = res
        return res

    names = NameBook(w)
    tables: list[TableDef] = []
    skipped: Counter[str] = Counter()
    used_count_in_image = False
    max_addr = 0
    addrs: list[int] = []

    def axis_for(descr: _Block, kind: str, label: str, places: dict, big: bool, ctx_tname: str) -> Axis | None:
        nonlocal used_count_in_image
        d = descr.toks
        if len(d) < 6:
            raise _Skip("onvolledige AXIS_DESCR")
        attr = str(d[0]).upper()
        npts = parse_int(d[3], "max_axis_points")
        if not 1 <= npts <= MAX_AXIS:
            raise _Skip(f"ongeldig aantal assenpunten ({npts})")
        expr, unit = scale_of(str(d[2]))
        if attr == "STD_AXIS":
            if kind not in places:
                raise _Skip(f"de record layout bevat geen {kind}")
            addr, dt = places[kind]
            if ("NO_" + kind) in places:
                used_count_in_image = True
            return Axis(name=label, unit=unit, address=addr, count=npts, dtype=dt, big_endian=big, scale=expr)
        if attr == "COM_AXIS":
            ref = _kw(d, "AXIS_PTS_REF", 1, 6)
            ap = axis_pts.get(str(ref[0])) if ref else None
            if ap is None:
                raise _Skip("AXIS_PTS_REF verwijst naar een onbekende AXIS_PTS")
            at = ap.toks
            if len(at) < 10:
                raise _Skip("onvolledige AXIS_PTS")
            lay = layouts.get(str(at[4]))
            if lay is None or lay.unsupported:
                raise _Skip((lay.unsupported if lay else "record layout van AXIS_PTS ontbreekt"))
            ab = _byte_order(at, 10)
            pl = _places(lay, check_addr(parse_int(at[2], "adres")), npts, 1, mod_align, w)
            if "AXIS_PTS_X" not in pl:
                raise _Skip("de layout van AXIS_PTS bevat geen AXIS_PTS_X")
            if "NO_AXIS_PTS_X" in pl:
                used_count_in_image = True
            a_expr, a_unit = scale_of(str(at[6]))
            return Axis(name=label, unit=a_unit or unit, address=pl["AXIS_PTS_X"][0], count=npts, dtype=pl["AXIS_PTS_X"][1],
                        big_endian=default_big if ab is None else ab, scale=a_expr)
        if attr == "FIX_AXIS":
            vals: list[float] | None = None
            dist, par = _kw(d, "FIX_AXIS_PAR_DIST", 3, 6), _kw(d, "FIX_AXIS_PAR", 3, 6)
            lst = [k for k in descr.kids if k.kind == "FIX_AXIS_PAR_LIST"]
            if dist and len(dist) == 3:
                off, step, n = _flt(dist[0], "offset"), _flt(dist[1], "afstand"), parse_int(dist[2], "aantal punten")
                vals = [off + i * step for i in range(n)] if 1 <= n <= MAX_AXIS else None
            elif par and len(par) == 3:
                off, sh, n = _flt(par[0], "offset"), parse_int(par[1], "shift"), parse_int(par[2], "aantal punten")
                vals = [off + i * 2.0 ** sh for i in range(n)] if 1 <= n <= MAX_AXIS and 0 <= sh <= 30 else None
            elif lst:
                vals = [_flt(x, "aswaarde") for x in lst[0].toks]
            if not vals or len(vals) != npts:
                raise _Skip("de vaste as (FIX_AXIS) is onvolledig of heeft een ander aantal punten dan max_axis_points")
            w.add(f"As '{label}' van '{ctx_tname}' is een vaste as (FIX_AXIS); de waarden zijn zoals in de A2L genomen. Controleer ze.")
            return Axis(name=label, unit=unit, address=None, count=len(vals), values=vals)
        w.add(f"As '{label}' van '{ctx_tname}' ({clip(attr, 20)}) wordt niet ondersteund; de kaart heeft die as niet.")
        return None

    def check_addr(a: int) -> int:
        if a < 0 or a > MAX_ADDRESS:
            raise _Skip("adres buiten bereik")
        return a

    chars = [b for b in mod.kids if b.kind == "CHARACTERISTIC"]
    if len(chars) > MAX_TABLES:
        raise DefError(_t("Te veel kaarten in de definitie."))
    for ch in chars:
        t = ch.toks
        cname = clip(str(t[0]), 120) if t else "?"
        try:
            if len(t) < 9:
                raise _Skip("onvolledige CHARACTERISTIC")
            ctype = str(t[2]).upper()
            if ctype not in ("VALUE", "VAL_BLK", "CURVE", "MAP"):
                skipped[ctype] += 1
                continue
            if _has(t, "BIT_MASK", 9):
                raise _Skip("BIT_MASK (bitveld) wordt niet ondersteund")
            address = check_addr(parse_int(t[3], "adres"))
            lay = layouts.get(str(t[4]))
            if lay is None:
                raise _Skip(f"record layout '{clip(str(t[4]), 40)}' bestaat niet")
            if lay.unsupported:
                raise _Skip(lay.unsupported)
            bo = _byte_order(t, 9)
            big = default_big if bo is None else bo
            expr, unit = scale_of(str(t[6]))
            descrs = [k for k in ch.kids if k.kind == "AXIS_DESCR"]
            if ctype == "VALUE":
                nx = ny = 1
            elif ctype == "VAL_BLK":
                md = _matrix_dims(t, 9)
                num = _kw(t, "NUMBER", 1, 9)
                dims = md or ([parse_int(num[0]), 1, 1] if num else None)
                if dims is None:
                    raise _Skip("VAL_BLK zonder MATRIX_DIM of NUMBER")
                big_dims = [d for d in dims if d > 1]
                if len(big_dims) > 1:
                    raise _Skip("een meerdimensionale VAL_BLK wordt niet ondersteund")
                nx, ny = max(big_dims[0] if big_dims else 1, 1), 1
            elif ctype == "CURVE":
                if len(descrs) != 1:
                    raise _Skip("een CURVE heeft precies één AXIS_DESCR nodig")
                nx, ny = parse_int(descrs[0].toks[3]), 1
            else:
                if len(descrs) != 2:
                    raise _Skip("een MAP heeft precies twee AXIS_DESCR nodig")
                nx, ny = parse_int(descrs[0].toks[3]), parse_int(descrs[1].toks[3])
            check_dims(ny, nx, f"'{cname}'")
            places = _places(lay, address, nx, ny, mod_align, w)
            if "FNC_VALUES" not in places:
                raise _Skip("de record layout bevat geen FNC_VALUES")
            faddr, fdt = places["FNC_VALUES"]
            xa = ya = None
            if ctype in ("CURVE", "MAP"):
                xa = axis_for(descrs[0], "AXIS_PTS_X", "X", places, big, cname)
            if ctype == "MAP":
                ya = axis_for(descrs[1], "AXIS_PTS_Y", "Y", places, big, cname)
            pu = _kw(t, "PHYS_UNIT", 1, 9)
            if pu:
                unit = clip(str(pu[0]), 40)
            lo, hi = _flt(t[7], "ondergrens"), _flt(t[8], "bovengrens")
            ext = _kw(t, "EXTENDED_LIMITS", 2, 9)
            if ext and len(ext) == 2:
                lo, hi = _flt(ext[0], "ondergrens"), _flt(ext[1], "bovengrens")
            pmin, pmax = (lo, hi) if lo < hi else (None, None)
            desc = clip(str(t[1]), 400)
            if _has(t, "READ_ONLY", 9):
                desc = (desc + " " if desc else "") + "(alleen-lezen volgens de definitie)"
            compile_scale(expr, fdt, "X")
            addrs.append(faddr)
            tables.append(TableDef(
                name=names.unique(cname), address=faddr, rows=ny, cols=nx, dtype=fdt, big_endian=big, scale=expr, unit=unit,
                description=desc, category="overig", role=None, x_axis=xa, y_axis=ya,
                column_major=(lay.index_mode == "COLUMN_DIR" and nx > 1 and ny > 1), phys_min=pmin, phys_max=pmax, source_id=cname))
        except (_Skip, DefError, ScaleError) as e:
            skipped["fout"] += 1
            w.add(f"Kaart '{cname}' overgeslagen: {str(e).rstrip('.')}.")
    for kind, n in skipped.items():
        if kind != "fout":
            w.add(f"{n} kaart(en) van type {clip(kind, 20)} zijn overgeslagen (niet ondersteund).")
    if skipped.get("fout"):
        w.add(f"{skipped['fout']} kaart(en) overgeslagen omdat ze niet veilig te lezen zijn.")
    present = [k for k in ("SRC_ADDR_X", "SRC_ADDR_Y", "FLOAT64_IEEE", "BIT_MASK", "TAB_INTP") if k in text]
    if present:
        w.add("Niet ondersteund in deze A2L (kaarten die dit gebruiken zijn overgeslagen of missen een as): " + ", ".join(present) + ".")
    if used_count_in_image:
        w.add("Het werkelijke aantal assenpunten staat in het beeld (NO_AXIS_PTS); hier is het maximum uit de A2L gebruikt.")
    if tables:
        w.add("A2L: de cellen zijn gelezen als rij voor rij (ROW_DIR) of kolom voor kolom (COLUMN_DIR) volgens de standaard; "
              "controleer dit met een bekende cel.")
    base = 0
    if base_address is not None:
        base = check_base(base_address)
        kept: list[TableDef] = []
        for tb in tables:
            if _rebase(tb, base):
                kept.append(tb)
            else:
                w.add(f"Kaart '{tb.name}' ligt onder het basisadres en is weggelaten.")
        tables = kept
    elif addrs and max(addrs) >= 1 << 24:
        w.add(f"De adressen zijn waarschijnlijk ECU-adressen (laagste 0x{min(addrs):X}); geef het basisadres van het beeld op, "
              "anders kunnen de kaarten niet uit een beeld gelezen worden.")
    return CalDef(id=hashlib.sha256(data).hexdigest(), name=clip(name, 160), fmt="a2l", tables=tables, base_address=base,
                  image_size=None, warnings=w.result())


def check_base(base: int) -> int:
    if not isinstance(base, int) or isinstance(base, bool) or not 0 <= base <= MAX_ADDRESS:
        raise DefError(_t("Het basisadres is ongeldig."))
    return base


def _rebase(t: TableDef, base: int) -> bool:
    from ._common import rebase_table
    return rebase_table(t, base)
