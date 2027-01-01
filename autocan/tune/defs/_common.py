"""Shared helpers of the definition parsers: errors, hardened XML reader, number parsing, caps.

Hardened XML: the file is parsed with pyexpat directly. DOCTYPE and ENTITY declarations are refused (so no entity expansion,
no external entities, no billion-laughs), plus caps on bytes, depth and element count. No network or file access is possible.
One exception, verified against a real RomRaider definition (docs/research/tune-defs-validatie.md): `<!DOCTYPE roms [...]>`
with an internal subset (ELEMENT/ATTLIST plus at most 20 general entities whose value is plain text of at most 8 characters without '&' (expat resolves numeric character references itself),
e.g. `<!ENTITY deg "&#176;">`) and no SYSTEM/PUBLIC id. Parameter entities, external ids and any other entity value stay refused.
"""
from __future__ import annotations

from ...i18n import t as _t
import re
from dataclasses import dataclass, field
from pyexpat import ExpatError, ParserCreate
from typing import Any

from ..model import CATEGORIES, Axis, DataType, TableDef

MAX_DEF_BYTES = 20 * 1024 * 1024
MAX_XML_DEPTH = 64
MAX_XML_ELEMENTS = 1_500_000
MAX_TABLES = 20000
MAX_CELLS = 262144           # per table (e.g. 512 x 512)
MAX_AXIS = 4096
MAX_ADDRESS = 0xFFFFFFFF
MAX_WARNINGS = 60
_PLAIN_ENTITY = re.compile(r"[^&<>%\x00-\x1f]{1,8}")      # expat has already resolved numeric char refs in the value


class DefError(ValueError):
    """Definition cannot be loaded. str(e) is a Dutch sentence."""


@dataclass(slots=True)
class Node:
    tag: str                                   # lower-case
    attrib: dict[str, str] = field(default_factory=dict)   # keys lower-case
    children: list["Node"] = field(default_factory=list)
    text: str = ""

    def find(self, tag: str) -> "Node | None":
        for c in self.children:
            if c.tag == tag:
                return c
        return None

    def findall(self, tag: str) -> list["Node"]:
        return [c for c in self.children if c.tag == tag]

    def child_text(self, tag: str) -> str:
        c = self.find(tag)
        return c.text.strip() if c is not None else ""

    def get(self, key: str, default: str | None = None) -> str | None:
        return self.attrib.get(key, default)


def parse_xml_safe(data: bytes, max_bytes: int = MAX_DEF_BYTES) -> Node:
    if len(data) > max_bytes:
        raise DefError(_t("Het bestand is te groot (maximaal {v} MB).", v=max_bytes // (1024 * 1024)))
    encoding = None
    try:
        for _ in range(3):                                        # each repair at most once
            try:
                return _parse(data, encoding)
            except ExpatError as e:
                err = str(e).lower()
                if "duplicate attribute" in err:                  # written by a real exporter: the same attribute twice, same number
                    fixed = _TAG.sub(_drop_same_attributes, data)
                    if fixed != data:
                        data = fixed
                        continue
                elif encoding is None and ("unknown encoding" in err or not _is_utf8(data)):
                    encoding = "iso-8859-1"                       # windows-1252 declared, or Latin text without saying so
                    continue
                raise
        raise DefError(_t("Het XML-bestand is ongeldig ({v}).", v="?"))
    except ExpatError as e:
        raise DefError(_t("Het XML-bestand is ongeldig ({v}).", v=_short(e))) from None
    except RecursionError:
        raise DefError(_t("Het XML-bestand is te diep genest.")) from None


_TAG = re.compile(rb"<[A-Za-z][^<>]*>")
_ATTR = re.compile(rb"\s([\w:.-]+)=(\"[^\"]*\"|'[^']*')")


def _drop_same_attributes(tag: re.Match) -> bytes:
    """A second attribute of the same name goes only when it says the same; two different values stay an error."""
    seen: dict[bytes, object] = {}

    def value(raw: bytes) -> object:
        try:
            return int(raw[1:-1], 0)
        except ValueError:
            return raw[1:-1]

    def one(m: re.Match) -> bytes:
        v = value(m[2])
        if m[1] in seen and seen[m[1]] == v:
            return b""
        seen.setdefault(m[1], v)
        return m[0]
    return _ATTR.sub(one, tag[0])


def _is_utf8(data: bytes) -> bool:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _short(e: Exception) -> str:
    return str(e)[:120]


def _parse(data: bytes, encoding: str | None) -> Node:
    p = ParserCreate(encoding)
    p.buffer_text = True
    root: list[Node] = []
    stack: list[Node] = []
    count = [0]

    def forbid(*_a: Any) -> None:
        raise DefError(_t("Het bestand bevat een DOCTYPE of ENTITY. Dat is om veiligheidsredenen niet toegestaan."))

    ents = [0]

    def doctype(name: str, sysid: str | None, pubid: str | None, has_internal: int) -> None:
        if name != "roms" or sysid or pubid or not has_internal:
            forbid()

    def entity(_name: str, is_param: int, value: str | None, _base: Any, sysid: str | None, pubid: str | None,
               notation: str | None) -> None:
        ents[0] += 1
        if is_param or sysid or pubid or notation or value is None or ents[0] > 20 or not _PLAIN_ENTITY.fullmatch(value):
            forbid()

    def start(name: str, attrs: dict[str, str]) -> None:
        count[0] += 1
        if count[0] > MAX_XML_ELEMENTS:
            raise DefError(_t("Het XML-bestand heeft te veel elementen."))
        if len(stack) >= MAX_XML_DEPTH:
            raise DefError(_t("Het XML-bestand is te diep genest."))
        n = Node(name.lower(), {k.lower(): v for k, v in attrs.items()})
        if stack:
            stack[-1].children.append(n)
        elif root:
            raise DefError(_t("Het XML-bestand heeft meer dan één hoofdelement."))
        else:
            root.append(n)
        stack.append(n)

    def end(_name: str) -> None:
        stack.pop()

    def chars(text: str) -> None:
        if stack and len(stack[-1].text) < 100_000:
            stack[-1].text += text

    p.StartDoctypeDeclHandler = doctype
    p.EntityDeclHandler = entity
    p.NotationDeclHandler = forbid
    p.ExternalEntityRefHandler = forbid
    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CharacterDataHandler = chars
    p.Parse(data, True)
    if not root:
        raise DefError(_t("Het XML-bestand is leeg."))
    return root[0]


# ---- numbers -------------------------------------------------------------------------------------------------------------
def parse_int(v: Any, what: str = "getal") -> int:
    """Decimal, 0x hex (also bare 'h' suffix / '$' prefix are NOT accepted: unknown). bool and floats with fraction refused."""
    if isinstance(v, bool):
        raise DefError(_t("Ongeldig {what}.", what=what))
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if v != int(v):
            raise DefError(_t("Ongeldig {what}: {v}.", what=what, v=v))
        return int(v)
    if isinstance(v, str):
        s = v.strip().replace("_", "")
        try:
            if s[:2].lower() == "0x" or s[:3].lower() in ("-0x", "+0x"):
                return int(s, 16)
            return int(s, 10)
        except ValueError:
            pass
        try:
            f = float(s)
            if f == int(f):
                return int(f)
        except (ValueError, OverflowError):
            pass
    raise DefError(_t("Ongeldig {what}: {v}.", what=what, v=repr(str(v)[:40])))


def parse_float(v: Any, what: str = "getal") -> float:
    if isinstance(v, bool):
        raise DefError(_t("Ongeldig {what}.", what=what))
    try:
        f = float(int(v, 16)) if isinstance(v, str) and v.strip()[:2].lower() == "0x" else float(v)
    except (ValueError, TypeError, OverflowError):
        raise DefError(_t("Ongeldig {what}: {v}.", what=what, v=repr(str(v)[:40]))) from None
    if f != f or f in (float("inf"), float("-inf")):
        raise DefError(_t("Ongeldig {what}: {v}.", what=what, v=repr(str(v)[:40])))
    return f


def check_address(addr: int, what: str) -> int:
    if addr < 0 or addr > MAX_ADDRESS:
        raise DefError(_t("Het adres van {what} ({addr}) is ongeldig.", what=what, addr=addr))
    return addr


def check_dims(rows: int, cols: int, what: str) -> None:
    if rows < 1 or cols < 1:
        raise DefError(_t("De afmetingen van {what} zijn ongeldig ({rows} x {cols}).", what=what, rows=rows, cols=cols))
    if rows * cols > MAX_CELLS or rows > MAX_AXIS * 4 or cols > MAX_AXIS * 4:
        raise DefError(_t("De tabel {what} is te groot ({rows} x {cols}).", what=what, rows=rows, cols=cols))


# ---- data types ----------------------------------------------------------------------------------------------------------
def dtype_from_bits(bits: int, signed: bool, is_float: bool) -> DataType:
    if is_float:
        if bits == 32:
            return DataType.F32
        raise DefError(_t("Kommagetal van {bits} bit wordt niet ondersteund (alleen 32).", bits=bits))
    table = {(8, False): DataType.U8, (8, True): DataType.S8, (16, False): DataType.U16, (16, True): DataType.S16,
             (32, False): DataType.U32, (32, True): DataType.S32}
    if (bits, signed) not in table:
        raise DefError(_t("Elementgrootte van {bits} bit wordt niet ondersteund (alleen 8, 16 of 32).", bits=bits))
    return table[(bits, signed)]


def parse_dtype(v: Any) -> DataType:
    try:
        return DataType(str(v).strip().lower())
    except ValueError:
        raise DefError(_t("Onbekend gegevenstype {v} (toegestaan: u8, s8, u16, s16, u32, s32, f32).", v=repr(str(v)[:20]))) from None


# ---- categories ----------------------------------------------------------------------------------------------------------
_CAT_KEYS = (
    ("brandstof", ("fuel", "brandstof", "inject", "kraftstoff", "carburant", "benzina")),
    ("ontsteking", ("ignition", "spark", "timing", "ontsteking", "zuend", "zünd", "knock", "accensione")),
    ("lucht_turbo", ("boost", "turbo", "air", "lucht", "wastegate", "charge", "ladedruck", "map")),
    ("koppel", ("torque", "koppel", "drehmoment", "coppia")),
    ("begrenzers", ("limit", "begrenz", "rev", "speed", "cutoff")),
    ("pedaal", ("pedal", "pedaal", "throttle", "accel", "fahrpedal")),
    ("versnellingsbak", ("gear", "trans", "shift", "versnelling", "getriebe")),
    ("koeling", ("cool", "koeling", "fan", "thermo", "temperatur")),
    ("diagnose", ("diag", "dtc", "obd", "monitor")),
)


def guess_category(text: str) -> str:
    """Best-effort mapping of a definition's category label to CATEGORIES. policy.classify makes the final call
    (it should also read the description, where the original label is kept). Never returns a verboden_* value."""
    t = (text or "").lower()
    if t in CATEGORIES and not t.startswith("verboden_"):
        return t
    for cat, keys in _CAT_KEYS:
        if any(k in t for k in keys):
            return cat
    return "overig"


# ---- bookkeeping ---------------------------------------------------------------------------------------------------------
class Warnings:
    """Collects Dutch warnings, capped; aggregated count for the rest."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self.dropped = 0

    def add(self, msg: str) -> None:
        if msg in self.items:
            return
        if len(self.items) >= MAX_WARNINGS:
            self.dropped += 1
        else:
            self.items.append(msg)

    def result(self) -> list[str]:
        out = list(self.items)
        if self.dropped:
            out.append(f"... en nog {self.dropped} andere waarschuwingen.")
        return out


class NameBook:
    """Makes TableDef names unique (edits address tables by name)."""

    def __init__(self, warn: Warnings) -> None:
        self.seen: dict[str, int] = {}
        self.warn = warn

    def unique(self, name: str) -> str:
        name = (name or "").strip()[:120] or "naamloos"
        n = self.seen.get(name, 0) + 1
        self.seen[name] = n
        if n == 1:
            return name
        new = f"{name} ({n})"
        self.warn.add(f"Meerdere kaarten heten '{name}'; de volgende zijn hernoemd met een nummer.")
        return new


def clip(s: str | None, n: int = 2000) -> str:
    return (s or "").strip()[:n]


_WS = re.compile(r"\s+")


def one_line(s: str | None, n: int = 600) -> str:
    return _WS.sub(" ", s or "").strip()[:n]


def rebase_table(t: TableDef, base: int) -> bool:
    """Subtract `base` from every address of the table (in place). False when something would become negative."""
    if t.address < base:
        return False
    for ax in (t.x_axis, t.y_axis):
        if ax is not None and ax.address is not None and ax.address < base:
            return False
    t.address -= base
    for ax in (t.x_axis, t.y_axis):
        if ax is not None and ax.address is not None:
            ax.address -= base
    return True


def axis_end(ax: Axis | None) -> int:
    return 0 if ax is None or ax.address is None else ax.address + ax.count * ax.dtype.size


def validate_scale(expr: str, dtype: DataType, variable: str = "X") -> str | None:
    """None when the expression compiles, else the Dutch reason."""
    from ..scaling import ScaleError, compile_scale
    try:
        compile_scale(expr, dtype, variable)
    except ScaleError as e:
        return str(e)
    return None


def ensure_axis_count(ax: Axis | None, n: int) -> bool:
    return ax is None or ax.count == n or (ax.values is not None and len(ax.values) == n)


def protected(name: str, words: str, spans: list[tuple[int, int]], size: int) -> tuple[str, list[dict]] | None:
    """A table that cannot be read exactly is left out, but when policy T2 forbids touching it (emissions, odometer, immobiliser, VIN) its bytes
    must stay out of reach of every other table that overlaps them. Those bytes stay in the definition as plain read-only numbers, with
    the category that is always refused. None: nothing forbidden here. A forbidden table whose place is unknown refuses the file."""
    from ..policy import forbidden_reason, _variants        # policy imports the model of this package: only when needed
    hit = forbidden_reason(*_variants(f"{name} | {words}"))
    if hit is None:
        return None
    out = []
    for at, length in spans:
        if size and at >= size:
            continue                                        # nothing of it lies in the image
        length = min(length, size - at) if size else length
        if at < 0 or length < 1 or length > MAX_CELLS * 8:
            raise DefError(_t("Kaart '{name}' mag nooit gewijzigd worden, maar haar plaats is niet te lezen. AutoCAN neemt dit bestand daarom niet over.", name=clip(name, 60)))
        whole = length // MAX_AXIS                          # as few tables as possible: blocks of whole rows and what is left
        blocks = [(r * MAX_AXIS, min(MAX_CELLS // MAX_AXIS, whole - r), MAX_AXIS) for r in range(0, whole, MAX_CELLS // MAX_AXIS)]
        blocks += [(whole * MAX_AXIS, 1, length % MAX_AXIS)] if length % MAX_AXIS else []
        for part, rows, cols in blocks:
            out.append({"name": f"{name} ({len(out) + 1})" if out else name, "address": at + part, "rows": rows, "cols": cols, "dtype": "u8", "big_endian": True,
                        "scale": "X", "unit": "", "category": hit[0], "description": words[:600]})
    return hit[0], out
