"""Hand-written expression language for custom PIDs (no eval, no Python access).

Inputs are the data bytes of one answer. Grammar (precedence low -> high):
    compare: a < b, a <= b, a > b, a >= b, a == b, a != b (gives 1 or 0; one comparison per level, use ( ) to combine)
    or:  a | b      xor: a ^ b      and: a & b      shift: a << b, a >> b
    sum: a + b, a - b      product: a * b, a / b, a % b      unary: -a, +a      primary: number, byte, [..], f(..), (..)
Bytes: `A`..`Z` = data byte 0..25 (A = first data byte after the service and PID/DID bytes; the convention of Torque
and Car Scanner, see docs/research/datasources.md section 4). `[A:B]` = bytes A..B read as one big-endian number.
`[B4:B5]` = answer bytes 4..5 counted from the first byte of the answer *including* the service byte (so B0 is 0x62
for a service-22 answer); for a service-22 answer with a 2-byte DID that makes B3 the same byte as A. `[B4]` is one byte.
WiCAN style (docs/research/datasources.md section 5, https://meatpihq.github.io/wican-fw/config/automate/usage): a bare `B0`..`B63` is
one answer byte (same numbering as `[B4:B5]`), `S0` is that byte as a signed 8-bit number and `[S0:S1]` is a signed big-endian
range (sign extended over the range size). Whether WiCAN counts from the same byte as AutoCAN (B0 = service byte) is not
confirmed by its documentation; the importer says so. WiCAN bit selectors (`B0:3`) are refused: write `(B0>>3)&1`.
Functions: min, max, abs, round, int, signed8, signed16, signed32 (the last three are an AutoCAN extension) and
`if(test, then, else)`: the test is a comparison (or any number: 0 = no), only the chosen branch is evaluated, so a byte that is
missing in the other branch does no harm. Combine tests with the bit operators on comparisons: `(A>5)&(B<3)`.
Numbers: decimal, `0x` hexadecimal, decimals with a point. Everything else (names, attributes, strings, calls to other
functions) is refused at compile time. Limits keep a hostile or broken formula cheap: 300 characters, 400 nodes, depth 40.
Torque-specific functions (LOOKUP, bit selectors `{A:7}`) and virtual PID references (`[220011]`) are not portable and are
refused with a clear Dutch message instead of being guessed.
Division by zero, a missing byte or a non-finite result raise ExprError at evaluation time; callers show "onbekend".
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable

MAX_LEN = 300
MAX_NODES = 400
MAX_DEPTH = 40
MAX_BYTES_REF = 64


class ExprError(ValueError):
    """str(e) is a Dutch sentence."""


_TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>0[xX][0-9A-Fa-f]+|\d+\.\d*|\.\d+|\d+)
    | (?P<br>\[[^\]]*\])
    | (?P<name>[A-Za-z_][A-Za-z_0-9]*)
    | (?P<op><<|>>|<=|>=|==|!=|[-+*/%&|^(),<>])
    | (?P<bad>\S)
    )""", re.X)

_FUNCS: dict[str, tuple[Callable[..., float], int, int]] = {
    "min": (min, 1, 8), "max": (max, 1, 8), "abs": (abs, 1, 1),
    "round": (lambda x, n=0: round(x, int(n)), 1, 2), "int": (lambda x: float(math.trunc(x)), 1, 1),
    "signed8": (lambda x: float(int(x) - 256 if int(x) & 0x80 else int(x)), 1, 1),
    "signed16": (lambda x: float(int(x) - 65536 if int(x) & 0x8000 else int(x)), 1, 1),
    "signed32": (lambda x: float(int(x) - (1 << 32) if int(x) & 0x80000000 else int(x)), 1, 1),
}
_UNSUPPORTED = {"lookup": "LOOKUP is een Torque-eigen functie en wordt niet ondersteund",
                "sin": "goniometrische functies worden niet ondersteund",
                "pow": "machtsverheffing wordt niet ondersteund"}


@dataclass(frozen=True, slots=True)
class Compiled:
    text: str
    _tree: tuple
    uses: frozenset[int]          # highest byte index of the data bytes (A=0) or answer bytes the formula needs

    def evaluate(self, data: bytes, answer: bytes | None = None) -> float:
        """`data` = bytes after service+PID/DID. `answer` = whole answer (needed for `[Bn:Bm]`)."""
        try:
            v = _eval(self._tree, data, answer)
        except ExprError:
            raise
        except (ArithmeticError, ValueError, TypeError):      # OverflowError (inf into int()/round()), NaN, ...
            raise ExprError("De formule geeft geen bruikbaar getal.") from None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ExprError("De formule geeft geen bruikbaar getal.")
        return float(v)


def _tokens(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise ExprError("De formule bevat een teken dat niet begrepen wordt.")
        pos = m.end()
        kind = m.lastgroup
        if kind is None:
            break
        if kind == "bad":
            ch = m.group("bad")
            if ch == "{":
                raise ExprError("Torque-bitkiezers zoals {A:7} worden niet ondersteund; schrijf (A>>7)&1.")
            if ch == ":":
                raise ExprError("Bitkiezers zoals B0:3 worden niet ondersteund; schrijf (B0>>3)&1.")
            raise ExprError(f"Het teken '{ch}' is niet toegestaan in een formule.")
        out.append((kind, m.group(kind)))
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.t = tokens
        self.i = 0
        self.nodes = 0
        self.uses: set[int] = set()

    def peek(self) -> tuple[str, str] | None:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self) -> tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise ExprError("De formule is onvolledig.")
        self.i += 1
        return tok

    def _node(self, n: tuple) -> tuple:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ExprError("De formule is te ingewikkeld.")
        return n

    def parse(self) -> tuple:
        if not self.t:
            raise ExprError("De formule is leeg.")
        tree = self.level(0, 0)
        if self.peek() is not None:
            raise ExprError("De formule heeft overtollige tekens na het einde.")
        return tree

    _LEVELS = [("<", "<=", ">", ">=", "==", "!="), ("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/", "%")]

    def level(self, lvl: int, depth: int) -> tuple:
        if depth > MAX_DEPTH:
            raise ExprError("De formule is te diep genest.")
        if lvl >= len(self._LEVELS):
            return self.unary(depth)
        left = self.level(lvl + 1, depth)          # precedence levels are not nesting: only (), calls and unary signs count
        while (tok := self.peek()) and tok[0] == "op" and tok[1] in self._LEVELS[lvl]:
            self.take()
            right = self.level(lvl + 1, depth)
            left = self._node(("bin", tok[1], left, right))
            if lvl == 0 and (nxt := self.peek()) and nxt[0] == "op" and nxt[1] in self._LEVELS[0]:
                raise ExprError("Zet een vergelijking tussen haakjes als je er meer dan één gebruikt: (A>5)&(B<3).")
        return left

    def unary(self, depth: int) -> tuple:
        if depth > MAX_DEPTH:
            raise ExprError("De formule is te diep genest.")
        tok = self.peek()
        if tok and tok[0] == "op" and tok[1] in "+-":
            self.take()
            return self._node(("neg", self.unary(depth + 1))) if tok[1] == "-" else self.unary(depth + 1)
        return self.primary(depth)

    def primary(self, depth: int) -> tuple:
        kind, val = self.take()
        if kind == "num":
            try:
                num = float(int(val, 16)) if val[:2].lower() == "0x" else float(val)
            except (OverflowError, ValueError):
                raise ExprError("Dit getal is veel te groot voor een formule.") from None
            return self._node(("num", num))
        if kind == "br":
            return self._node(self._bracket(val))
        if kind == "name":
            nxt = self.peek()
            if nxt == ("op", "("):
                return self._call(val, depth)
            if len(val) == 1 and val.isalpha() and val.isupper():
                idx = ord(val) - 65
                self.uses.add(idx)
                return self._node(("byte", idx))
            m = re.fullmatch(r"([BS])(\d{1,2})", val)
            if m and int(m.group(2)) < MAX_BYTES_REF:                 # WiCAN style: B0 = answer byte 0, S0 = the same, signed
                n = int(m.group(2))
                self.uses.add(-1 - n)
                return self._node(("range", "answer", n, n, m.group(1) == "S"))
            low = val.lower()
            if low in _UNSUPPORTED:
                raise ExprError(_UNSUPPORTED[low].capitalize() + ".")
            raise ExprError(f"'{val}' is onbekend in een formule (toegestaan: A tot Z, B0 tot B63, S0 tot S63, getallen, [A:B], min, max, abs, round).")
        if (kind, val) == ("op", "("):
            inner = self.level(0, depth + 1)
            if self.take() != ("op", ")"):
                raise ExprError("Een haakje is niet gesloten.")
            return inner
        raise ExprError(f"Onverwacht teken '{val}' in de formule.")

    def _call(self, name: str, depth: int) -> tuple:
        low = name.lower()
        if low == "if":
            return self._if(depth)
        if low not in _FUNCS:
            raise ExprError(_UNSUPPORTED.get(low, f"De functie '{name}' bestaat niet.").capitalize() + ("" if low in _UNSUPPORTED else "."))
        self.take()                                   # (
        args: list[tuple] = []
        if self.peek() != ("op", ")"):
            while True:
                args.append(self.level(0, depth + 1))
                tok = self.take()
                if tok == ("op", ")"):
                    break
                if tok != ("op", ","):
                    raise ExprError(f"Verwacht een komma of haakje in de aanroep van {name}.")
        else:
            self.take()
        _, lo, hi = _FUNCS[low]
        if not lo <= len(args) <= hi:
            raise ExprError(f"{name} verwacht {lo}" + (f" tot {hi}" if hi != lo else "") + " waarde(n).")
        return self._node(("call", low, tuple(args)))

    def _if(self, depth: int) -> tuple:
        self.take()                                   # (
        args: list[tuple] = []
        while True:
            args.append(self.level(0, depth + 1))
            tok = self.take()
            if tok == ("op", ")"):
                break
            if tok != ("op", ","):
                raise ExprError("Verwacht een komma of haakje in de aanroep van if.")
        if len(args) != 3:
            raise ExprError("if verwacht drie delen: if(test, dan, anders), bijvoorbeeld if(A>127, A-256, A).")
        return self._node(("if", args[0], args[1], args[2]))

    def _bracket(self, text: str) -> tuple:
        body = text[1:-1].strip()
        m = re.fullmatch(r"([A-Za-z]+\d*)\s*(?::\s*([A-Za-z]+\d*))?", body)
        if not m:
            if re.fullmatch(r"[0-9A-Fa-f]{4,}", body):
                raise ExprError("Verwijzingen naar andere PID's ([220011]) worden niet ondersteund.")
            raise ExprError(f"Ongeldige bytebereik-notatie {text}; gebruik [A:B] of [B4:B5].")
        a, b = m.group(1), m.group(2) or m.group(1)
        ia, ka, sa = self._ref(a)
        ib, kb, sb = self._ref(b)
        if ka != kb or sa != sb:
            raise ExprError(f"Meng geen letters, B-nummers en S-nummers in {text}.")
        if ib < ia or ib - ia + 1 > 8:
            raise ExprError(f"Het bytebereik {text} loopt achteruit of is langer dan 8 bytes.")
        self.uses.add(ib if ka == "data" else -1 - ib)
        return ("range", ka, ia, ib, sa)

    @staticmethod
    def _ref(s: str) -> tuple[int, str, bool]:
        """(index, "data" | "answer", signed)"""
        if len(s) == 1 and s.isalpha():
            return ord(s.upper()) - 65, "data", False
        m = re.fullmatch(r"([BbSs])(\d{1,2})", s)
        if m and int(m.group(2)) < MAX_BYTES_REF:
            return int(m.group(2)), "answer", m.group(1) in "Ss"
        raise ExprError(f"'{s}' is geen byte-aanduiding (A tot Z, B0 tot B{MAX_BYTES_REF - 1} of S0 tot S{MAX_BYTES_REF - 1}).")


def compile_expr(text: str) -> Compiled:
    if not isinstance(text, str) or not text.strip():
        raise ExprError("De formule is leeg.")
    if len(text) > MAX_LEN:
        raise ExprError(f"De formule is te lang (maximaal {MAX_LEN} tekens).")
    p = _Parser(_tokens(text))
    tree = p.parse()
    return Compiled(text.strip(), tree, frozenset(p.uses))


_COMPARE = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
            "==": lambda a, b: a == b, "!=": lambda a, b: a != b}


def _byte(src: bytes | None, idx: int, label: str) -> int:
    if src is None or idx >= len(src):
        raise ExprError(f"Het antwoord is te kort: byte {label} ontbreekt.")
    return src[idx]


def _eval(node: tuple, data: bytes, answer: bytes | None) -> float:
    k = node[0]
    if k == "num":
        return node[1]
    if k == "byte":
        return float(_byte(data, node[1], chr(65 + node[1])))
    if k == "range":
        _, kind, a, b, signed = node
        src = data if kind == "data" else answer
        v = 0
        for i in range(a, b + 1):
            v = v << 8 | _byte(src, i, chr(65 + i) if kind == "data" else f"B{i}")
        if signed:
            bits = 8 * (b - a + 1)
            if v >= 1 << (bits - 1):
                v -= 1 << bits
        return float(v)
    if k == "neg":
        return -_eval(node[1], data, answer)
    if k == "if":                                                # only the chosen branch is evaluated
        return _eval(node[2] if _eval(node[1], data, answer) != 0 else node[3], data, answer)
    if k == "call":
        fn = _FUNCS[node[1]][0]
        return float(fn(*[_eval(a, data, answer) for a in node[2]]))
    op, left, right = node[1], _eval(node[2], data, answer), _eval(node[3], data, answer)
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    if op in ("/", "%"):
        if right == 0:
            raise ExprError("Deling door nul.")
        return left / right if op == "/" else math.fmod(left, right)
    if op in _COMPARE:
        return 1.0 if _COMPARE[op](left, right) else 0.0
    li, ri = _to_int(left), _to_int(right)
    if op == "&":
        return float(li & ri)
    if op == "|":
        return float(li | ri)
    if op == "^":
        return float(li ^ ri)
    if ri < 0 or ri > 64:
        raise ExprError("Een bitverschuiving moet tussen 0 en 64 liggen.")
    return float(li << ri if op == "<<" else li >> ri)


def _to_int(v: float) -> int:
    if v != math.floor(v) or abs(v) > 2 ** 63:
        raise ExprError("Bit-bewerkingen werken alleen met hele getallen.")
    return int(v)
