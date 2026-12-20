"""RomRaider / ECUFlash XML definition reader. Own implementation, no third-party code (RomRaider itself is GPL-2.0).

Based on docs/research/tune-ecu.md 3.4 (root `roms`, `scalingbase`/`scaling` elements, `rom` blocks with `table` elements,
table attributes storagetype / endian / sizex / sizey / storageaddress (hex) / scaling, scaling attributes units / expression
(raw -> physical) / to_byte) plus general knowledge of the format that is NOT verified against real files (child axis tables
of type "X Axis" / "Y Axis" / "Static X Axis" / "Static Y Axis" with <data> values, <romid> block, <include>, `toexpr` /
`frexpr` as the ECUFlash spelling, `base` on scaling). Every load warns about this. Anything unclear => table skipped with a
Dutch warning (fail closed):
 * storagetype other than uint8/int8/uint16/int16/uint32/int32/float -> skipped
 * flipx / flipy set -> skipped (reversed memory order); swapxy on a 3D table -> column-major (column_major, warned, unverified)
 * type Switch / unknown type -> skipped
 * 1D/2D tables: one row; the single axis child (X or Y Axis) is taken as the column axis.
The stored inverse (`to_byte`) is NOT used: AutoCAN derives the inverse from the expression itself (tune/scaling.py).
The `min`/`max` attributes of a scaling are taken as physical limits (phys_min/phys_max) - unverified.
A `rom` that includes another `rom` of the same file (<include>) inherits its tables; includes of other files are not read.
Without `rom_id` the first rom that no other rom includes is loaded, and the others are listed in a warning.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib
import re

from ..model import Axis, CalDef, DataType, TableDef
from ..scaling import ScaleError, compile_scale
from ._common import (MAX_ADDRESS, MAX_AXIS, MAX_TABLES, DefError, NameBook, Node, Warnings, check_dims, clip,
                      guess_category, one_line, parse_float, parse_int, parse_xml_safe)

UNVERIFIED = ("RomRaider/ECUFlash-definities worden ingelezen met een eigen lezer die is gecontroleerd op echte, openbare "
              "definitiebestanden (hexadecimale adressen, geneste schaal, base/include, DOCTYPE met karakters); varianten die daarin "
              "niet voorkwamen zijn niet gecontroleerd en worden overgeslagen. Niets is gecontroleerd op een echte motorcomputer: "
              "controleer een paar waarden tegen een bekende referentie.")

_STORAGE = {"uint8": DataType.U8, "int8": DataType.S8, "uint16": DataType.U16, "int16": DataType.S16,
            "uint32": DataType.U32, "int32": DataType.S32, "float": DataType.F32}
_ID_FIELDS = ("xmlid", "internalidaddress", "internalidstring", "caseid", "ecuid", "make", "market", "model", "submodel",
              "transmission", "year", "flashmethod", "memmodel", "checksummodule")


class _Skip(Exception):
    pass


def _hex_addr(v: str | None) -> int:
    """storageaddress / address are hexadecimal, with or without a 0x prefix ("C0B4C", "0xC1038", "02a018"): verified on real
    RomRaider and ECUFlash files (letters appear without prefix). Digits-only values are hex too (RomRaider convention)."""
    s = (v or "").strip()
    if s[:2].lower() == "0x":
        s = s[2:]
    if not re.fullmatch(r"[0-9a-fA-F]{1,8}", s):
        raise _Skip("storageaddress ontbreekt of is ongeldig")
    return int(s, 16)


def _scaling_of(node: Node, scalings: dict) -> dict | None:
    """Scaling of a table/axis: the named one (attribute scaling="x" -> <scalingbase>/<scaling name=>) overlaid with a nested
    <scaling units= expression= .../> child (the form used in real RomRaider definitions)."""
    named = scalings.get(node.attrib.get("scaling", ""))
    nested = [c for c in node.children if c.tag == "scaling"]
    if not nested:
        return named
    out = dict(named or {})
    out.update(nested[0].attrib)                  # several (category="Metric"/"Imperial"): the first one, see _build
    return out


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("true", "1", "yes")


def _parse_size(text: str) -> int | None:
    m = re.fullmatch(r"\s*(\d+)\s*(kb|k|mb|m|b)?\s*", text or "", re.I)
    if not m:
        return None
    mult = {"kb": 1024, "k": 1024, "mb": 1024 * 1024, "m": 1024 * 1024, "b": 1, None: 1}[(m.group(2) or "").lower() or None]
    return int(m.group(1)) * mult


# ---- inheritance -----------------------------------------------------------------------------------------------------------
def _merge_node(base: Node, over: Node) -> Node:
    """`over` wins: attributes are merged, child <table>s are merged by (name, type), other children come from `over`
    when it has any, else from `base`."""
    out = Node(over.tag, {**base.attrib, **over.attrib}, [], over.text if over.text.strip() else base.text)
    seen: dict[tuple[str, str], Node] = {}
    for c in base.findall("table") + over.findall("table"):
        typ = c.attrib.get("type", "").lower()
        key = ("", typ) if typ.endswith("axis") else (c.attrib.get("name", ""), c.attrib.get("type", ""))   # one X and one Y axis per table
        seen[key] = _merge_node(seen[key], c) if key in seen else c
    others = [c for c in over.children if c.tag != "table"] or [c for c in base.children if c.tag != "table"]
    out.children = others + list(seen.values())
    return out


def _rom_tables(rom: Node, roms: dict[str, Node], w: Warnings, depth: int = 0, chain: tuple[str, ...] = ()) -> dict[str, Node]:
    tables: dict[str, Node] = {}
    if depth > 8:
        w.add("Te diep geneste <include>-verwijzingen; de rest is genegeerd.")
        return tables
    refs = [i.text.strip() for i in rom.findall("include")]
    if rom.attrib.get("base"):
        refs.insert(0, rom.attrib["base"].strip())          # <rom base="X"> (RomRaider) behaves like <include>X</include>
    for ref in refs:
        if ref in chain:
            w.add(f"Circulaire <include> '{ref}' genegeerd.")
        elif ref in roms:
            for k, v in _rom_tables(roms[ref], roms, w, depth + 1, chain + (ref,)).items():
                tables[k] = _merge_node(tables[k], v) if k in tables else v
        else:
            w.add(f"De basisdefinitie '{clip(ref, 40)}' (include/base) staat niet in dit bestand en is niet gelezen: kaarten waarvan "
                  "het gegevenstype of de schaal daar staat, zijn overgeslagen. Laad ook dat bestand.")
    for t in rom.findall("table"):
        name = t.attrib.get("name", "")
        if not name:
            continue
        tables[name] = _merge_node(tables[name], t) if name in tables else t
    return tables


# ---- scalings ---------------------------------------------------------------------------------------------------------------
def _collect_scalings(scopes: list[Node]) -> dict[str, dict]:
    raw: dict[str, dict] = {}
    for scope in scopes:
        for n in scope.children:
            if n.tag in ("scalingbase", "scaling") and n.attrib.get("name"):
                raw[n.attrib["name"]] = dict(n.attrib)
    out: dict[str, dict] = {}
    for name, attrs in raw.items():
        merged, seen, cur = {}, {name}, attrs
        chain = [attrs]
        while cur.get("base") and cur["base"] in raw and cur["base"] not in seen:
            seen.add(cur["base"])
            cur = raw[cur["base"]]
            chain.append(cur)
        for a in reversed(chain):
            merged.update(a)
        out[name] = merged
    return out


def _resolve_type(attr: dict, scal: dict | None, key: str, default: str | None = None) -> str | None:
    if attr.get(key):
        return attr[key]
    if scal and scal.get(key):
        return scal[key]
    return default


def _numeric_cells(node: Node, kind: str, scal: dict | None, w: Warnings, defaults_used: list[str]):
    """-> (address, dtype, big, scale expr, unit, count_attr) for a table/axis node; raises _Skip."""
    a = node.attrib
    st = (_resolve_type(a, scal, "storagetype") or "").lower()
    if st not in _STORAGE:
        raise _Skip(f"storagetype {clip(st, 20)!r} wordt niet ondersteund" if st else "storagetype ontbreekt")
    endian = (_resolve_type(a, scal, "endian") or "").lower()
    if endian not in ("big", "little"):
        if endian:
            raise _Skip(f"endian {clip(endian, 12)!r} wordt niet ondersteund")
        defaults_used.append("endian")
        endian = "big"
    addr = _hex_addr(a.get("storageaddress") if a.get("storageaddress") is not None else a.get("address"))
    if not 0 <= addr <= MAX_ADDRESS:
        raise _Skip("storageaddress is ongeldig")
    dtype = _STORAGE[st]
    expr = (scal or {}).get("expression") or (scal or {}).get("toexpr") or "X"
    try:
        compile_scale(expr, dtype, "x")
    except ScaleError as e:
        raise _Skip(f"de formule '{clip(expr, 60)}' is niet bruikbaar: {e}") from None
    return addr, dtype, endian == "big", expr.strip(), clip((scal or {}).get("units", ""), 40)


def _axis(child: Node, count: int, scalings: dict, w: Warnings, used: list[str], tname: str) -> Axis | None:
    ttype = child.attrib.get("type", "").lower()
    name = clip(child.attrib.get("name", "") or ttype, 120)
    scal = _scaling_of(child, scalings)
    try:
        if ttype.startswith("static"):
            try:
                vals = [parse_float(d.text.strip(), "aswaarde") for d in child.findall("data")]
            except DefError:
                raise _Skip("de vaste aslabels zijn tekst (bv. namen van rijen), geen getallen") from None
            if len(vals) != count:
                raise _Skip(f"{len(vals)} vaste waarden maar {count} verwacht")
            return Axis(name=name, unit=clip((scal or {}).get("units", ""), 40), address=None, count=count, values=vals)
        addr, dtype, big, expr, unit = _numeric_cells(child, "axis", scal, w, used)
        return Axis(name=name, unit=unit, address=addr, count=count, dtype=dtype, big_endian=big, scale=expr)
    except (_Skip, DefError) as e:
        w.add(f"As '{name}' van '{tname}' overgeslagen: {str(e).rstrip('.')}.")
        return None


def _build(t: Node, scalings: dict, w: Warnings, names: NameBook, used: list[str]) -> TableDef:
    a = t.attrib
    name = clip(a["name"], 120)
    ttype = a.get("type", "").lower()
    if ttype in ("switch", ) or ttype.endswith("axis"):
        raise _Skip(f"type {a.get('type')!r} is geen kaart")
    if _truthy(a.get("flipx")) or _truthy(a.get("flipy")):
        raise _Skip("flipx/flipy wordt niet ondersteund (omgekeerde geheugenvolgorde)")
    swap = _truthy(a.get("swapxy"))
    if swap and ttype != "3d":
        raise _Skip("swapxy bij een andere kaart dan 3D wordt niet ondersteund")
    scal = _scaling_of(t, scalings)
    if a.get("scaling") and scalings.get(a["scaling"]) is None:
        raise _Skip(f"scaling '{clip(a['scaling'], 40)}' bestaat niet")
    addr, dtype, big, expr, unit = _numeric_cells(t, "table", scal, w, used)
    multi = [c.attrib.get("category") or c.attrib.get("units", "?") for c in t.children if c.tag == "scaling"]
    if len(multi) > 1:
        w.add(f"Kaart '{name}' heeft meerdere schalen ({', '.join(clip(m, 20) for m in multi[:4])}); de eerste is gebruikt "
              f"(eenheid: {unit or '?'}).")

    def size(key: str) -> int:
        try:
            return parse_int(a[key], key) if key in a else 0
        except DefError:
            raise _Skip(f"{key} is ongeldig") from None
    sx, sy = size("sizex"), size("sizey")
    axes = [c for c in t.findall("table") if c.attrib.get("type", "").lower().endswith("axis")]
    xa = ya = None
    if ttype in ("3d", ""):
        if ttype == "" and not (sx and sy):
            raise _Skip("type ontbreekt en sizex/sizey ook")
        if not (sx and sy):
            raise _Skip("sizex/sizey ontbreken voor een 3D-kaart")
        rows, cols = sy, sx
        for c in axes:
            tt = c.attrib.get("type", "").lower()
            if "x axis" in tt:
                xa = _axis(c, cols, scalings, w, used, name)
            elif "y axis" in tt:
                ya = _axis(c, rows, scalings, w, used, name)
    elif ttype in ("2d", "1d"):
        if min(sx, sy) > 1:
            raise _Skip("een 1D/2D-kaart met zowel sizex als sizey groter dan 1")
        rows, cols = 1, max(sx, sy, 1)
        if axes:
            xa = _axis(axes[0], cols, scalings, w, used, name)
    else:
        raise _Skip(f"type {a.get('type')!r} wordt niet ondersteund")
    try:
        check_dims(rows, cols, f"'{name}'")
    except DefError as e:
        raise _Skip(str(e)) from None
    pmin = pmax = None
    for key in ("min", "max"):
        v = (scal or {}).get(key)
        if v not in (None, ""):
            try:
                f = parse_float(v, key)
            except DefError:
                continue
            if key == "min":
                pmin = f
            else:
                pmax = f
    if pmin is not None and pmax is not None and pmin > pmax:
        pmin = pmax = None
    desc = one_line(t.child_text("description"))
    cat = clip(a.get("category", ""), 80)
    if cat:
        desc = (desc + " " if desc else "") + f"Categorie in definitie: {cat}."
    colmajor = swap and rows > 1 and cols > 1
    if colmajor:
        w.add(f"Kaart '{name}' heeft swapxy: de cellen zijn gelezen als kolom voor kolom (opgeslagen volgorde); dit is niet "
              "gecontroleerd tegen een echt bestand. Controleer met een bekende cel.")
    return TableDef(name=names.unique(name), address=addr, rows=rows, cols=cols, dtype=dtype, big_endian=big, scale=expr,
                    unit=unit, description=desc, category=guess_category(cat), x_axis=xa, y_axis=ya, column_major=colmajor,
                    phys_min=pmin, phys_max=pmax, source_id=name)


def from_tree(root: Node, data: bytes, name_hint: str = "", rom_id: str | None = None) -> CalDef:
    if root.tag == "roms":
        rom_nodes = root.findall("rom")
        scopes = [root]
    elif root.tag == "rom":
        rom_nodes, scopes = [root], []
    else:
        raise DefError(_t("Dit is geen RomRaider/ECUFlash-bestand (hoofdelement 'roms' ontbreekt)."))
    if not rom_nodes:
        raise DefError(_t("De definitie bevat geen <rom>."))
    w = Warnings()
    w.add(UNVERIFIED)

    def xmlid(r: Node) -> str:
        rid = r.find("romid")
        return rid.child_text("xmlid") if rid is not None else ""
    by_id: dict[str, Node] = {}
    for r in rom_nodes:
        if xmlid(r):
            by_id.setdefault(xmlid(r), r)           # real files repeat an xmlid for e.g. a 512 kB and a 32 kB image: first wins
    included = {i.text.strip() for r in rom_nodes for i in r.findall("include")} | {r.attrib["base"].strip() for r in rom_nodes if r.attrib.get("base")}
    if rom_id is not None and rom_id not in by_id and "@" in rom_id:
        want_id, _, want_size = rom_id.partition("@")          # "0110AD@32kb": the same xmlid with another filesize
        match = [r for r in rom_nodes if xmlid(r) == want_id and (r.find("romid") is not None and
                 r.find("romid").child_text("filesize").lower() == want_size.strip().lower())]
        if not match:
            raise DefError(_t("ROM '{v}' staat niet in deze definitie.", v=clip(rom_id, 40)))
        rom = match[0]
    elif rom_id is not None:
        if rom_id not in by_id:
            raise DefError(_t("ROM '{v}' staat niet in deze definitie.", v=clip(rom_id, 40)))
        rom = by_id[rom_id]
    else:
        cands = [r for r in rom_nodes if xmlid(r) not in included] or rom_nodes
        rom = cands[0]
        others = [(xmlid(r) or "?") + (f"@{r.find('romid').child_text('filesize')}" if r.find("romid") is not None
                                       and r.find("romid").child_text("filesize") else "") for r in cands[1:]]
        if others:
            w.add(f"Het bestand bevat meer ROM's; '{xmlid(rom) or '?'}' is geladen. Andere: " + ", ".join(clip(o, 30) for o in others[:10])
                  + (" ..." if len(others) > 10 else "") + ".")
    scalings = _collect_scalings(scopes + [rom])
    # scalings of included roms are available too
    for ref in {i.text.strip() for i in rom.findall("include")} | ({rom.attrib["base"].strip()} if rom.attrib.get("base") else set()):
        if ref in by_id:
            for k, v in _collect_scalings([by_id[ref]]).items():
                scalings.setdefault(k, v)
    tnodes = _rom_tables(rom, by_id, w)
    if len(tnodes) > MAX_TABLES:
        raise DefError(_t("Te veel kaarten in de definitie."))
    names = NameBook(w)
    used: list[str] = []
    tables: list[TableDef] = []
    skipped = 0
    for t in tnodes.values():
        if t.attrib.get("type", "").lower().endswith("axis"):
            continue
        try:
            tables.append(_build(t, scalings, w, names, used))
        except _Skip as e:
            skipped += 1
            w.add(f"Kaart '{clip(t.attrib.get('name'), 60)}' overgeslagen: {str(e).rstrip('.')}.")
    if used:
        w.add("Bij sommige kaarten stond geen 'endian' in de definitie; big-endian is aangenomen.")
    if skipped:
        w.add(f"{skipped} kaart(en) overgeslagen omdat ze niet veilig te lezen zijn.")
    rid = rom.find("romid")
    ecu = {}
    if rid is not None:
        for f in _ID_FIELDS:
            v = rid.child_text(f)
            if v:
                ecu[f] = clip(v, 120)
    size = _parse_size(rid.child_text("filesize")) if rid is not None else None
    name = ecu.get("xmlid") or ecu.get("model") or name_hint or "RomRaider-definitie"
    return CalDef(id=hashlib.sha256(data).hexdigest(), name=name, fmt="romraider", tables=tables, base_address=0,
                  image_size=size, ecu_match=ecu, warnings=w.result())


def parse_romraider(data: bytes, name_hint: str = "", rom_id: str | None = None) -> CalDef:
    return from_tree(parse_xml_safe(data), data, name_hint, rom_id)
