"""TunerPro XDF reader (XML, version 5 style). Own implementation, no third-party code.

IMPORTANT: the XDF format is not formally documented (docs/research/tune-ecu.md 3.2). The element and attribute names used
here (XDFTABLE, XDFAXIS id=x|y|z, EMBEDDEDDATA mmedaddress / mmedelementsizebits / mmedrowcount / mmedcolcount /
mmedmajorstridebits / mmedminorstridebits / mmedtypeflags, MATH equation + VAR, LABEL, CATEGORY / CATEGORYMEM, XDFCONSTANT,
BASEOFFSET offset + subtract, DEFAULTS datasizeinbits / signed / lsbfirst / float, REGION) come from general knowledge of
XDF files and are NOT verified against real files. Every load therefore carries a warning saying so. Anything not understood
makes the table be SKIPPED with a warning (fail closed); nothing is guessed:
 * mmedtypeflags: only bit 0x01 (signed) and 0x02 (LSB first) are read; other bits -> table skipped.
 * strides other than contiguous -> skipped; element size other than 8/16/32 -> skipped.
 * MATH with more than one VAR or with a VAR that is not the raw value -> skipped.
 * row/column order is read as row-by-row (no XDF flag for it is interpreted) -> warning.
Category labels are mapped to CATEGORIES best-effort and the original label is appended to the description.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib

from ..model import Axis, CalDef, DataType, TableDef
from ..scaling import ScaleError, compile_scale
from ._common import (MAX_AXIS, MAX_TABLES, DefError, NameBook, Node, Warnings, check_dims, clip, dtype_from_bits,
                      guess_category, one_line, parse_float, parse_int, parse_xml_safe, MAX_ADDRESS)

UNVERIFIED = ("XDF-bestanden worden ingelezen met een eigen lezer die is gecontroleerd op echte, openbare XDF-bestanden (kaarten, "
              "constanten, assen met adres of vaste labels, categorieën, schaalformules); varianten die daarin niet voorkwamen zijn "
              "niet gecontroleerd en worden overgeslagen. Niets is gecontroleerd op een echte motorcomputer: controleer een paar "
              "waarden tegen een bekende referentie voordat je iets exporteert.")


class _Skip(Exception):
    """Table cannot be used; str(e) is a Dutch reason."""


def _num(v: str | None, what: str, default: int | None = None) -> int:
    if v is None or v == "":
        if default is None:
            raise _Skip(f"{what} ontbreekt")
        return default
    try:
        return parse_int(v, what)
    except DefError as e:
        raise _Skip(str(e)) from None


def _flag(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes")


class _Ctx:
    def __init__(self, root: Node, w: Warnings):
        self.w = w
        hdr = root.find("xdfheader")
        self.bits = 8
        self.signed = False
        self.lsb = False
        self.is_float = False
        self.offset = 0
        self.cats: dict[int, str] = {}
        self.regions: list[Node] = []
        self.title = ""
        if hdr is not None:
            self.title = hdr.child_text("deftitle")
            d = hdr.find("defaults")
            if d is not None:
                self.bits = _num(d.get("datasizeinbits"), "datasizeinbits", 8)
                self.signed = _flag(d.get("signed"))
                self.lsb = _flag(d.get("lsbfirst"))
                self.is_float = _flag(d.get("float"))
            b = hdr.find("baseoffset")
            if b is not None:
                # attribute form <BASEOFFSET offset= subtract= /> (TunerPro 1.60 files) or plain text <baseoffset>0</baseoffset>
                # (older 1.50 files, e.g. MxT converter output)
                off = _num(b.get("offset") if b.get("offset") is not None else (b.text.strip() or None), "BASEOFFSET", 0)
                self.offset = -off if _flag(b.get("subtract")) else off
                if self.offset:
                    w.add(f"BASEOFFSET ({self.offset:+d}) is toegepast op alle adressen; controleer of dit klopt.")
            for c in hdr.findall("category"):
                try:
                    self.cats[parse_int(c.get("index", "0"))] = c.get("name") or ""
                except DefError:
                    pass
            self.regions = hdr.findall("region")

    def category_of(self, node: Node) -> str:
        m = node.find("categorymem")
        if m is None:
            return ""
        try:
            return self.cats.get(parse_int(m.get("category", "")) - 1, "")
        except DefError:
            return ""


def _data(ctx: _Ctx, ed: Node, what: str) -> tuple[int, DataType, bool]:
    """(address, dtype, big_endian) of an EMBEDDEDDATA element; raises _Skip."""
    addr = _num(ed.get("mmedaddress"), f"adres van {what}") + ctx.offset
    if addr < 0 or addr > MAX_ADDRESS:
        raise _Skip(f"adres van {what} is ongeldig")
    bits = _num(ed.get("mmedelementsizebits"), f"elementgrootte van {what}", ctx.bits)
    if ed.get("mmedtypeflags") is not None:
        flags = _num(ed.get("mmedtypeflags"), "mmedtypeflags")
        if flags & ~0x03:
            raise _Skip(f"{what} gebruikt onbekende type-vlaggen ({flags:#x})")
        signed, lsb, is_float = bool(flags & 1), bool(flags & 2), ctx.is_float
    else:
        signed, lsb, is_float = ctx.signed, ctx.lsb, ctx.is_float
    try:
        dtype = dtype_from_bits(bits, signed, is_float)
    except DefError as e:
        raise _Skip(f"{what}: {e}") from None
    minor, major = _num(ed.get("mmedminorstridebits"), "stride", 0), _num(ed.get("mmedmajorstridebits"), "stride", 0)
    if minor not in (0, bits) or major < 0:
        raise _Skip(f"{what} is niet aaneengesloten opgeslagen (stride)")
    return addr, dtype, not lsb


def _scale(ctx: _Ctx, node: Node, dtype: DataType, what: str) -> str:
    m = node.find("math")
    if m is None:
        return "X"
    eq = m.get("equation")
    vars_ = m.findall("var")
    if not eq or not eq.strip():
        return "X"
    if len(vars_) > 1 or (vars_ and (vars_[0].get("type") or "").lower() not in ("", "native")):
        raise _Skip(f"de formule van {what} verwijst naar andere gegevens (niet ondersteund)")
    var = (vars_[0].get("id") or "X") if vars_ else "X"
    try:
        compile_scale(eq, dtype, var)
    except ScaleError as e:
        raise _Skip(f"de formule van {what} is niet bruikbaar: {e}") from None
    if var.lower() != "x":
        # rename the variable to X so the stored scale is always in X (token-wise, via the compiler's own variable name)
        import re
        eq = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(var)}(?![A-Za-z0-9_(])", "X", eq, flags=re.I)
    return eq.strip()


def _axis(ctx: _Ctx, node: Node | None, ident: str, w: Warnings, tname: str) -> Axis | None:
    if node is None:
        return None
    unit = clip(node.child_text("units"), 40)
    try:
        count = _num(node.child_text("indexcount") or None, "indexcount", 0)
        ed = node.find("embeddeddata")
        labels = node.findall("label")
        if ed is not None and (ed.get("mmedaddress") not in (None, "") or not labels):
            addr, dtype, big = _data(ctx, ed, f"as {ident} van '{tname}'")
            if count == 0:
                count = max(_num(ed.get("mmedcolcount"), "kolommen", 0), _num(ed.get("mmedrowcount"), "rijen", 0)) or 1
            if not 1 <= count <= MAX_AXIS:
                raise _Skip("ongeldig aantal punten")
            return Axis(name=ident.upper(), unit=unit, address=addr, count=count, dtype=dtype, big_endian=big,
                        scale=_scale(ctx, node, dtype, f"as {ident} van '{tname}'"))
        if labels:
            vals: dict[int, float] = {}
            for lb in labels:
                raw = (lb.get("value") or "").strip()
                if raw in ("", "(null)"):                       # seen in real files: LABEL value="" / "(null)" = no value
                    raise _Skip("de aslabels zijn leeg (geen waarden in de definitie)")
                vals[_num(lb.get("index"), "label-index")] = parse_float(raw, "aslabel")
            n = count or len(vals)
            if not 1 <= n <= MAX_AXIS or sorted(vals) != list(range(n)):
                raise _Skip("de labels van de as zijn onvolledig")
            return Axis(name=ident.upper(), unit=unit, address=None, count=n, values=[vals[i] for i in range(n)])
        if count > 1:
            raise _Skip("geen gegevens voor de as gevonden")
        return None
    except (_Skip, DefError) as e:
        w.add(f"As {ident.upper()} van '{tname}' overgeslagen: {str(e).rstrip('.')}.")
        return None


def _build_table(ctx: _Ctx, tnode: Node, w: Warnings, names: NameBook) -> TableDef:
    title = clip(tnode.child_text("title"), 120) or "naamloos"
    axes = {(a.get("id") or "").lower(): a for a in tnode.findall("xdfaxis")}
    z = axes.get("z")
    if z is None or z.find("embeddeddata") is None:
        raise _Skip("geen gegevensas (z) met adres")
    ed = z.find("embeddeddata")
    addr, dtype, big = _data(ctx, ed, f"kaart '{title}'")
    xa = _axis(ctx, axes.get("x"), "x", w, title)
    ya = _axis(ctx, axes.get("y"), "y", w, title)
    cols = _num(ed.get("mmedcolcount"), "kolommen", 0) or (xa.count if xa else 1)
    rows = _num(ed.get("mmedrowcount"), "rijen", 0) or (ya.count if ya else 1)
    try:
        check_dims(rows, cols, f"'{title}'")
    except DefError as e:
        raise _Skip(str(e)) from None
    major = _num(ed.get("mmedmajorstridebits"), "stride", 0)
    column_major = False
    if rows > 1 and major not in (0, dtype.size * 8 * cols):
        if major == dtype.size * 8 and cols > 1:
            column_major = True
            w.add(f"Kaart '{title}' staat kolom voor kolom opgeslagen (afgeleid uit de stride); controleer dit met een bekende cel.")
        else:
            raise _Skip("de rijen liggen niet direct achter elkaar (stride)")
    if xa is not None and xa.count != cols:
        w.add(f"As X van '{title}' heeft {xa.count} punten maar de kaart {cols} kolommen: as weggelaten.")
        xa = None
    if ya is not None and ya.count != rows:
        w.add(f"As Y van '{title}' heeft {ya.count} punten maar de kaart {rows} rijen: as weggelaten.")
        ya = None
    scale = _scale(ctx, z, dtype, f"kaart '{title}'")
    desc = one_line(tnode.child_text("description"))
    cat_label = ctx.category_of(tnode)
    if cat_label:
        desc = (desc + " " if desc else "") + f"Categorie in definitie: {clip(cat_label, 80)}."
    return TableDef(
        name=names.unique(title), address=addr, rows=rows, cols=cols, dtype=dtype, big_endian=big, scale=scale,
        unit=clip(z.child_text("units"), 40), description=desc, category=guess_category(cat_label), role=None,
        x_axis=xa, y_axis=ya, column_major=column_major, source_id=clip(tnode.get("uniqueid") or "", 60))


def _build_constant(ctx: _Ctx, cnode: Node, w: Warnings, names: NameBook) -> TableDef:
    title = clip(cnode.child_text("title"), 120) or "naamloos"
    ed = cnode.find("embeddeddata")
    if ed is None:
        raise _Skip("geen adres")
    addr, dtype, big = _data(ctx, ed, f"constante '{title}'")
    desc = one_line(cnode.child_text("description"))
    cat_label = ctx.category_of(cnode)
    if cat_label:
        desc = (desc + " " if desc else "") + f"Categorie in definitie: {clip(cat_label, 80)}."
    return TableDef(
        name=names.unique(title), address=addr, rows=1, cols=1, dtype=dtype, big_endian=big,
        scale=_scale(ctx, cnode, dtype, f"constante '{title}'"), unit=clip(cnode.child_text("units"), 40), description=desc,
        category=guess_category(cat_label), source_id=clip(cnode.get("uniqueid") or "", 60))


def from_tree(root: Node, data: bytes, name_hint: str = "") -> CalDef:
    if root.tag != "xdfformat":
        raise DefError(_t("Dit is geen XDF-bestand (hoofdelement XDFFORMAT ontbreekt)."))
    w = Warnings()
    ctx = _Ctx(root, w)
    w.add(UNVERIFIED)
    w.add("XDF: de volgorde van de cellen is gelezen als rij voor rij; kaarten met een andere volgorde tonen verkeerde waarden.")
    names = NameBook(w)
    tables: list[TableDef] = []
    skipped = 0
    items = [n for n in root.children if n.tag in ("xdftable", "xdfconstant")]
    if len(items) > MAX_TABLES:
        raise DefError(_t("Te veel kaarten in de definitie."))
    for n in items:
        try:
            tables.append(_build_table(ctx, n, w, names) if n.tag == "xdftable" else _build_constant(ctx, n, w, names))
        except _Skip as e:
            skipped += 1
            w.add(f"Kaart '{clip(n.child_text('title'), 60) or '?'}' overgeslagen: {str(e).rstrip('.')}.")
    flags = len(root.findall("xdfflag"))
    if flags:
        w.add(f"{flags} bitvlaggen (XDFFLAG) zijn niet ingelezen.")
    if skipped:
        w.add(f"{skipped} kaart(en) overgeslagen omdat ze niet veilig te lezen zijn.")
    size = None
    if len(ctx.regions) == 1:
        try:
            if parse_int(ctx.regions[0].get("startaddress", "0")) == 0:
                size = parse_int(ctx.regions[0].get("size", ""))
        except DefError:
            size = None
    return CalDef(id=hashlib.sha256(data).hexdigest(), name=clip(ctx.title, 160) or name_hint or "XDF-definitie", fmt="xdf",
                  tables=tables, base_address=0, image_size=size, warnings=w.result())


def parse_xdf(data: bytes, name_hint: str = "") -> CalDef:
    return from_tree(parse_xml_safe(data), data, name_hint)
