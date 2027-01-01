"""The MEASUREMENT part of an A2L file: names, addresses and scales of what a control unit can show while it runs, and how to reach it
over XCP or CCP on CAN. The tables (CHARACTERISTIC) are read by tune/defs/a2l.py; its tokenizer and formulas are used here too."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest
from ...tune import policy
from ...tune.defs import a2l
from ...tune.defs._common import DefError, parse_float, parse_int
from ...tune.scaling import ScaleError, compile_scale

MAX_SIZE, MAX_ITEMS, MAX_DEPTH = 20 * 1024 * 1024, 60_000, 64
TYPES = {"UBYTE": "B", "SBYTE": "b", "UWORD": "H", "SWORD": "h", "ULONG": "I", "SLONG": "i", "FLOAT32_IEEE": "f"}
_KEEP = {"PROJECT", "MODULE", "MOD_COMMON", "MEASUREMENT", "COMPU_METHOD", "FORMULA", "COMPU_VTAB", "IF_DATA", "XCP_ON_CAN", "DAQ", "EVENT", "TP_BLOB"}


@dataclass(slots=True)
class Measurement:
    name: str
    text: str
    code: str                     # struct letter
    address: int
    extension: int
    unit: str
    scale: Any                    # tune.scaling.Scale
    big: bool | None              # None = the file does not say: what the control unit says at CONNECT
    mask: int | None
    words: dict[int, str] | None

    @property
    def size(self) -> int:
        return struct.calcsize(self.code)

    def value(self, raw: bytes, big: bool) -> tuple[Any, float | None]:
        """(what to show, number)."""
        v = struct.unpack((">" if (self.big if self.big is not None else big) else "<") + self.code, raw[:self.size])[0]
        if self.mask and self.code not in "f":
            v = (v & self.mask) >> ((self.mask & -self.mask).bit_length() - 1)
        if self.words and v in self.words:
            return self.words[v], v
        try:
            out = self.scale.to_phys(v)
        except (ScaleError, ArithmeticError, ValueError):
            return None, None
        return (round(out, 6), out) if out == out and abs(out) != float("inf") else (None, None)


@dataclass
class A2l:
    items: dict[str, Measurement]
    protocol: str | None = None             # "xcp" | "ccp"
    tx: int | None = None
    rx: int | None = None
    extended: bool = False
    station: int = 0
    events: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _blocks(text: str) -> a2l._Block:
    """The blocks in _KEEP as a tree; everything else is stepped over."""
    root = a2l._Block("ROOT")
    stack, skip, begin, it = [root], 0, False, iter(a2l._tokens(text))
    for tok in it:
        low = "" if isinstance(tok, a2l._S) else tok.lower()
        if begin:
            begin = False
            if skip or tok.upper() not in _KEEP:
                skip += 1
                continue
            if len(stack) > MAX_DEPTH:
                raise BadRequest(_t("Het A2L-bestand is te diep genest."))
            stack.append(a2l._Block(tok.upper()))
            stack[-2].kids.append(stack[-1])
        elif low == "/begin":
            begin = True
        elif low == "/end":
            next(it, None)
            if skip:
                skip -= 1
            elif len(stack) > 1:
                stack.pop()
        elif not skip:
            stack[-1].toks.append(tok)
    return root


def _after(toks: list, key: str, n: int = 1) -> list[str] | None:
    for i, tok in enumerate(toks):
        if not isinstance(tok, a2l._S) and tok.upper() == key:
            return [str(x) for x in toks[i + 1:i + 1 + n]]
    return None


def _walk(b: a2l._Block, kind: str):
    for k in b.kids:
        if k.kind == kind:
            yield k
        yield from _walk(k, kind)


def _order(toks: list) -> bool | None:
    word = (_after(toks, "BYTE_ORDER") or [""])[0].upper()
    return True if word in ("MSB_FIRST", "BIG_ENDIAN") else False if word in ("MSB_LAST", "LITTLE_ENDIAN") else None


def parse(data: bytes) -> A2l:
    if len(data) > MAX_SIZE:
        raise BadRequest(_t("Dit bestand is te groot."))
    from .described import text_of
    try:
        root = _blocks(text_of(data))
    except DefError as e:
        raise BadRequest(str(e)) from e
    module = next(_walk(root, "MODULE"), None)
    if module is None:
        raise BadRequest(_t("Dit is geen A2L-bestand."))
    out = A2l({})
    common = next(_walk(module, "MOD_COMMON"), None)
    default = _order(common.toks) if common else None
    methods = {str(b.toks[0]): b for b in _walk(module, "COMPU_METHOD") if b.toks}
    tables: dict[str, dict[int, str]] = {}
    for b in _walk(module, "COMPU_VTAB"):                     # name, text, TAB_VERB, count, then value + word
        try:
            tables[str(b.toks[0])] = {int(parse_float(k)): str(v) for k, v in zip(b.toks[4::2], b.toks[5::2]) if isinstance(v, a2l._S)}
        except (DefError, IndexError):
            continue
    skipped = 0
    for b in _walk(module, "MEASUREMENT"):
        t = b.toks
        try:
            name, text, kind, method = str(t[0]), str(t[1]), str(t[2]).upper(), str(t[3])
            where = _after(t, "ECU_ADDRESS")
            arrays = _after(t, "ARRAY_SIZE"), _after(t, "MATRIX_DIM", 3)
            dims = [parse_int(x) for group in arrays if group for x in group if x[:1].isdigit()]
            if kind not in TYPES or not where or any(d > 1 for d in dims) or len(out.items) >= MAX_ITEMS:
                raise ValueError
            hit = policy.forbidden_reason(*policy._variants(f"{name} {text}"))
            if hit and hit[0] == "verboden_immobilizer":      # keys and codes of the immobiliser are never read
                raise ValueError
            expr, unit = ("X", "") if method == "NO_COMPU_METHOD" else a2l._compu(methods[method])
            vtab = _after(methods[method].toks, "COMPU_TAB_REF") if method in methods else None
            mask, ext = _after(t, "BIT_MASK"), _after(t, "ECU_ADDRESS_EXTENSION")
            order = _order(t)
            out.items[name] = Measurement(name, text[:200], TYPES[kind], parse_int(where[0]), parse_int(ext[0]) & 0xFF if ext else 0, unit,
                                          compile_scale(expr), default if order is None else order, parse_int(mask[0]) if mask else None,
                                          tables.get(vtab[0]) if vtab else None)
        except (ValueError, KeyError, IndexError, DefError, ScaleError, a2l._Skip):
            skipped += 1
    if not out.items:
        raise BadRequest(_t("In dit A2L-bestand staat geen enkele meetwaarde met een adres."))
    if skipped:
        out.warnings.append(_t("{n} meetwaarden zijn overgeslagen: een lijst, een onbekende formule, geen adres of een beveiligd gegeven.", n=skipped))
    _transport(module, out)
    return out


def _transport(module: a2l._Block, out: A2l) -> None:
    """CAN ids and measuring rhythms from IF_DATA; what is missing the user fills in."""
    try:
        for b in _walk(module, "XCP_ON_CAN"):
            tx, rx = _after(b.toks, "CAN_ID_MASTER"), _after(b.toks, "CAN_ID_SLAVE")
            if tx and rx:
                a, c = parse_int(tx[0]), parse_int(rx[0])
                out.protocol, out.tx, out.rx = "xcp", a & 0x1FFFFFFF, c & 0x1FFFFFFF
                out.extended = bool(a >> 31) or out.tx > 0x7FF
                break
        for b in _walk(module, "EVENT"):                      # "name" "short" number DAQ|STIM|DAQ_STIM max-lists cycle unit priority
            t = b.toks
            if len(t) >= 7 and isinstance(t[0], a2l._S) and str(t[3]).upper() in ("DAQ", "DAQ_STIM"):
                out.events.append({"id": parse_int(t[2]), "name": str(t[0])[:60], "ms": _ms(parse_int(t[5]), parse_int(t[6]))})
        if out.protocol is None:
            for b in _walk(module, "TP_BLOB"):                # CCP version, blob version, id to, id from, station address
                n = [parse_int(x) for x in b.toks[:5]]
                out.protocol, out.tx, out.rx, out.station = "ccp", n[2] & 0x1FFFFFFF, n[3] & 0x1FFFFFFF, n[4] & 0xFFFF
                out.extended = bool(n[2] >> 31) or out.tx > 0x7FF
                break
    except (DefError, IndexError):
        out.warnings.append(_t("De CAN-adressen in dit bestand zijn niet leesbaar. Vul ze zelf in."))


def _ms(cycle: int, unit: int) -> float | None:
    """Unit 0 = 1 ns, 1 = 10 ns ... 9 = 1 s. Cycle 0 = not at a fixed pace."""
    return round(cycle * 10 ** (unit - 6), 3) if cycle and 0 <= unit <= 9 else None
