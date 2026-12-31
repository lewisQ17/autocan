"""Safe scaling expressions for calibration tables (raw ECU value <-> physical value).

An expression is written in one variable (default `X`, case-insensitive; A2L uses `X1`) and gives the physical value from the
raw value. No eval, no attribute access, no names except the variable and the functions below.

Grammar (low -> high): sum `+ -`, product `* / %`, unary `+ -`, power `** ^` (right-associative; `^` is POWER here, as in
the equation editors of tuning tools, never XOR), primary: number (decimal, `.5`, `1e-3`, `0x1F`), variable, `(..)`, call.
Functions: abs, min, max, round, floor, ceil, sqrt, pow, exp, ln, log10, log2. `log` alone is refused (ambiguous).
Limits: 300 characters, 400 nodes, depth 40.

Inverse (`Scale.to_raw`): an expression that is linear in the variable (a*X + b, detected symbolically, exact) is solved
exactly. Anything else is solved numerically (bisection) over the raw range of the DataType; if the sampled function is not
strictly monotonic over that range `ScaleError` is raised (no guess). The monotonic check is a dense sample (not a proof).
Nothing here has been tested against a real ECU.
"""
from __future__ import annotations

from ..i18n import t as _t
import bisect
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

from .model import DataType

MAX_LEN = 300
MAX_NODES = 400
MAX_DEPTH = 40


class ScaleError(ValueError):
    """str(e) is a Dutch sentence."""


_TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>0[xX][0-9A-Fa-f]+|(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)
    | (?P<name>[A-Za-z_][A-Za-z_0-9]*)
    | (?P<op>\*\*|[-+*/%^(),])
    | (?P<bad>\S)
    )""", re.X)

_FUNCS = {
    "abs": (abs, 1, 1), "min": (min, 1, 8), "max": (max, 1, 8),
    "round": (lambda x, n=0: round(x, int(n)), 1, 2),
    "floor": (lambda x: float(math.floor(x)), 1, 1), "ceil": (lambda x: float(math.ceil(x)), 1, 1),
    "sqrt": (math.sqrt, 1, 1), "pow": (math.pow, 2, 2), "exp": (math.exp, 1, 1),
    "ln": (math.log, 1, 1), "log10": (math.log10, 1, 1), "log2": (math.log2, 1, 1),
}

RAW_RANGE: dict[DataType, tuple[float, float]] = {
    DataType.U8: (0, 255), DataType.S8: (-128, 127),
    DataType.U16: (0, 65535), DataType.S16: (-32768, 32767),
    DataType.U32: (0, 4294967295), DataType.S32: (-2147483648, 2147483647),
    DataType.F32: (-3.4028234663852886e38, 3.4028234663852886e38),
}
_DEFAULT_RANGE = (-2147483648.0, 4294967295.0)


def raw_range(dtype: DataType | None) -> tuple[float, float]:
    return RAW_RANGE[dtype] if dtype is not None else _DEFAULT_RANGE


def _tokens(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise ScaleError(_t("De formule bevat een teken dat niet begrepen wordt."))
        pos = m.end()
        kind = m.lastgroup
        if kind == "bad":
            raise ScaleError(_t("Het teken '{v}' is niet toegestaan in een formule.", v=m.group('bad')))
        out.append((kind, m.group(kind)))
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], variable: str, names: frozenset[str] = frozenset()):
        self.names = names                   # extra variables of a calculated log channel (compile_formula)
        self.t = tokens
        self.i = 0
        self.nodes = 0
        self.var = variable.lower()

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self):
        tok = self.peek()
        if tok is None:
            raise ScaleError(_t("De formule is onvolledig."))
        self.i += 1
        return tok

    def node(self, n: tuple) -> tuple:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ScaleError(_t("De formule is te ingewikkeld."))
        return n

    def parse(self) -> tuple:
        if not self.t:
            raise ScaleError(_t("De formule is leeg."))
        tree = self.sum_(0)
        if self.peek() is not None:
            raise ScaleError(_t("De formule heeft overtollige tekens na het einde."))
        return tree

    def sum_(self, depth: int) -> tuple:
        left = self.prod(depth)
        while (tok := self.peek()) and tok[0] == "op" and tok[1] in ("+", "-"):
            self.take()
            left = self.node(("bin", tok[1], left, self.prod(depth)))
        return left

    def prod(self, depth: int) -> tuple:
        left = self.unary(depth)
        while (tok := self.peek()) and tok[0] == "op" and tok[1] in ("*", "/", "%"):
            self.take()
            left = self.node(("bin", tok[1], left, self.unary(depth)))
        return left

    def unary(self, depth: int) -> tuple:
        if depth > MAX_DEPTH:
            raise ScaleError(_t("De formule is te diep genest."))
        tok = self.peek()
        if tok and tok[0] == "op" and tok[1] in ("+", "-"):
            self.take()
            inner = self.unary(depth + 1)
            return self.node(("neg", inner)) if tok[1] == "-" else inner
        return self.power(depth)

    def power(self, depth: int) -> tuple:
        base = self.primary(depth)
        tok = self.peek()
        if tok and tok[0] == "op" and tok[1] in ("**", "^"):
            self.take()
            if depth > MAX_DEPTH:
                raise ScaleError(_t("De formule is te diep genest."))
            exp = self.unary(depth + 1)          # right-associative, allows 2**-1
            return self.node(("bin", "**", base, exp))
        return base

    def primary(self, depth: int) -> tuple:
        kind, val = self.take()
        if kind == "num":
            try:
                num = float(int(val, 16)) if val[:2].lower() == "0x" else float(val)
            except (OverflowError, ValueError):
                raise ScaleError(_t("Dit getal is veel te groot voor een formule.")) from None
            if not math.isfinite(num):
                raise ScaleError(_t("Dit getal is veel te groot voor een formule."))
            return self.node(("num", num))
        if kind == "name":
            low = val.lower()
            if self.peek() == ("op", "("):
                return self.call(low, val, depth)
            if low == self.var:
                return self.node(("var",))
            if low in self.names:
                return self.node(("name", low))
            if low == "log":
                raise ScaleError(_t("'log' is dubbelzinnig: gebruik ln (natuurlijk), log10 of log2."))
            raise ScaleError(_t("'{val}' is onbekend in een formule (toegestaan: {v}, getallen, abs, min, max, round, floor, ceil, sqrt, pow, exp, ln, log10, log2).", val=val, v=self.var.upper()))
        if (kind, val) == ("op", "("):
            if depth > MAX_DEPTH:
                raise ScaleError(_t("De formule is te diep genest."))
            inner = self.sum_(depth + 1)
            if self.take() != ("op", ")"):
                raise ScaleError(_t("Een haakje is niet gesloten."))
            return inner
        raise ScaleError(_t("Onverwacht teken '{val}' in de formule.", val=val))

    def call(self, low: str, name: str, depth: int) -> tuple:
        if low not in _FUNCS:
            raise ScaleError(_t("De functie '{name}' wordt niet ondersteund.", name=name))
        self.take()                                  # (
        args: list[tuple] = []
        if self.peek() == ("op", ")"):
            self.take()
        else:
            if depth > MAX_DEPTH:
                raise ScaleError(_t("De formule is te diep genest."))
            while True:
                args.append(self.sum_(depth + 1))
                tok = self.take()
                if tok == ("op", ")"):
                    break
                if tok != ("op", ","):
                    raise ScaleError(_t("Verwacht een komma of haakje in de aanroep van {name}.", name=name))
        _, lo, hi = _FUNCS[low]
        if not lo <= len(args) <= hi:
            raise ScaleError(f"{name} verwacht {lo}" + (f" tot {hi}" if hi != lo else "") + " waarde(n).")
        return self.node(("call", low, tuple(args)))


def _eval(node: tuple, x: float) -> float:
    k = node[0]
    if k == "num":
        return node[1]
    if k == "var":
        return x
    if k == "name":
        return x[node[1]]                            # x is a mapping for compile_formula
    if k == "neg":
        return -_eval(node[1], x)
    if k == "call":
        return float(_FUNCS[node[1]][0](*[_eval(a, x) for a in node[2]]))
    op, a, b = node[1], _eval(node[2], x), _eval(node[3], x)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op in ("/", "%"):
        if b == 0:
            raise ZeroDivisionError
        return a / b if op == "/" else math.fmod(a, b)
    return math.pow(a, b)                            # ValueError/OverflowError on domain errors (never complex)


def _linear(node: tuple):
    """('c', value) | ('l', a, b) meaning a*X+b | None when not (provably) linear."""
    k = node[0]
    if k == "num":
        return ("c", node[1])
    if k == "var":
        return ("l", 1.0, 0.0)
    if k == "neg":
        r = _linear(node[1])
        if r is None:
            return None
        return ("c", -r[1]) if r[0] == "c" else ("l", -r[1], -r[2])
    if k == "call":
        args = [_linear(a) for a in node[2]]
        if all(a is not None and a[0] == "c" for a in args):
            try:
                return ("c", float(_FUNCS[node[1]][0](*[a[1] for a in args])))
            except (ArithmeticError, ValueError):
                return None
        return None
    op, a, b = node[1], _linear(node[2]), _linear(node[3])
    if a is None or b is None:
        return None
    if op in ("+", "-"):
        sgn = 1.0 if op == "+" else -1.0
        if a[0] == "c" and b[0] == "c":
            return ("c", a[1] + sgn * b[1])
        aa, ab = (0.0, a[1]) if a[0] == "c" else (a[1], a[2])
        ba, bb = (0.0, b[1]) if b[0] == "c" else (b[1], b[2])
        return ("l", aa + sgn * ba, ab + sgn * bb)
    if op == "*":
        if a[0] == "c" and b[0] == "c":
            return ("c", a[1] * b[1])
        if a[0] == "c":
            return ("l", a[1] * b[1], a[1] * b[2])
        if b[0] == "c":
            return ("l", b[1] * a[1], b[1] * a[2])
        return None
    if op == "/":
        if b[0] != "c" or b[1] == 0:
            return None
        if a[0] == "c":
            return ("c", a[1] / b[1])
        return ("l", a[1] / b[1], a[2] / b[1])
    if a[0] == "c" and b[0] == "c":                    # % and ** on constants only
        try:
            return ("c", math.fmod(a[1], b[1]) if op == "%" else math.pow(a[1], b[1]))
        except (ArithmeticError, ValueError):
            return None
    return None


@lru_cache(maxsize=512)
def _compile_tree(expr: str, variable: str) -> tuple[tuple, tuple[float, float] | None]:
    if not isinstance(expr, str) or not expr.strip():
        raise ScaleError(_t("De formule is leeg."))
    if len(expr) > MAX_LEN:
        raise ScaleError(_t("De formule is te lang (maximaal {MAX_LEN} tekens).", MAX_LEN=MAX_LEN))
    tree = _Parser(_tokens(expr), variable).parse()
    lin = _linear(tree)
    coeffs = None
    if lin is not None and lin[0] == "l" and all(math.isfinite(v) for v in lin[1:]):
        coeffs = (lin[1], lin[2])
    return tree, coeffs


def compile_formula(expr: str, names) -> "Callable[[dict], float | None]":
    """A formula over named values (a calculated log channel). Same grammar and limits as a scaling expression, never eval.
    The result is None when an input is unknown or the outcome is not a finite number (never an invented value)."""
    if not isinstance(expr, str) or not expr.strip():
        raise ScaleError(_t("De formule is leeg."))
    if len(expr) > MAX_LEN:
        raise ScaleError(_t("De formule is te lang (maximaal {MAX_LEN} tekens).", MAX_LEN=MAX_LEN))
    low = frozenset(str(n).lower() for n in names)
    parser = _Parser(_tokens(expr.strip()), "\0", low)
    tree = parser.parse()
    used = tuple(sorted({tok[1].lower() for i, tok in enumerate(parser.t)
                         if tok[0] == "name" and tok[1].lower() in low and parser.t[i + 1:i + 2] != [("op", "(")]}))

    def run(values: dict) -> float | None:
        if any(values.get(n) is None for n in used):
            return None
        try:
            v = _eval(tree, values)
        except (ArithmeticError, ValueError):
            return None
        return v if math.isfinite(v) else None

    run.names = used
    return run


def compile_scale(expr: str, dtype: DataType | None = None, variable: str = "X") -> "Scale":
    """Compile `expr` (raw -> physical). `dtype` bounds the raw range used by the numeric inverse."""
    expr = expr.strip() if isinstance(expr, str) else expr
    tree, coeffs = _compile_tree(expr, variable.lower())
    return Scale(expr, variable, dtype, tree, coeffs)


class Scale:
    __slots__ = ("expr", "variable", "dtype", "_tree", "_coeffs", "_mono")

    def __init__(self, expr: str, variable: str, dtype: DataType | None, tree: tuple, coeffs):
        self.expr = expr
        self.variable = variable
        self.dtype = dtype
        self._tree = tree
        self._coeffs = coeffs
        self._mono: dict[tuple[float, float], tuple] = {}

    def __repr__(self) -> str:
        return f"Scale({self.expr!r})"

    @property
    def is_linear(self) -> bool:
        return self._coeffs is not None

    @property
    def is_identity(self) -> bool:
        return self._coeffs == (1.0, 0.0)

    @property
    def coefficients(self) -> tuple[float, float] | None:
        """(a, b) with phys = a*raw + b when the expression is linear, else None."""
        return self._coeffs

    def to_phys(self, raw: float) -> float:
        try:
            v = _eval(self._tree, float(raw))
        except (ArithmeticError, ValueError):
            raise ScaleError(_t("De formule '{expr}' geeft geen bruikbaar getal voor {raw}.", expr=self.expr, raw=raw)) from None
        if not math.isfinite(v):
            raise ScaleError(_t("De formule '{expr}' geeft geen bruikbaar getal voor {raw}.", expr=self.expr, raw=raw))
        return v

    def to_raw(self, phys: float, dtype: DataType | None = None) -> float:
        """Unrounded raw value for `phys`. Raises ScaleError when no (unique) raw value exists."""
        phys = float(phys)
        if not math.isfinite(phys):
            raise ScaleError(_t("De waarde is geen bruikbaar getal."))
        if self._coeffs is not None:
            a, b = self._coeffs
            if a == 0:
                raise ScaleError(_t("De formule '{expr}' is niet omkeerbaar (de uitkomst hangt niet van {variable} af).", expr=self.expr, variable=self.variable))
            return (phys - b) / a
        return self._numeric_inverse(phys, raw_range(dtype or self.dtype))

    # -- numeric inverse -----------------------------------------------------------------------------------------------
    def _safe(self, x: float) -> float | None:
        try:
            v = _eval(self._tree, x)
        except (ArithmeticError, ValueError):
            return None
        return v if math.isfinite(v) else None

    def _analyse(self, lo: float, hi: float):
        key = (lo, hi)
        if key in self._mono:
            return self._mono[key]
        pts = {lo, hi}
        n = 512
        pts.update(lo + (hi - lo) * i / n for i in range(n + 1))
        k = 1e-3
        while k < max(abs(lo), abs(hi)) * 2:               # geometric points: wide float ranges, steep functions
            for s in (k, -k):
                if lo <= s <= hi:
                    pts.add(s)
            k *= 4
        xs, ys = [], []
        for x in sorted(pts):
            y = self._safe(x)
            if y is not None:
                xs.append(x)
                ys.append(y)
        if len(xs) < 2:
            raise ScaleError(_t("De formule '{expr}' is in het bereik van de ruwe waarden niet te berekenen.", expr=self.expr))
        diffs = [b - a for a, b in zip(ys, ys[1:])]
        if all(d > 0 for d in diffs):
            direction = 1
        elif all(d < 0 for d in diffs):
            direction = -1
        else:
            raise ScaleError(_t("De formule '{expr}' is niet eenduidig omkeerbaar (niet stijgend of dalend over het hele bereik).", expr=self.expr))
        res = (direction, xs, ys)
        self._mono[key] = res
        return res

    def _numeric_inverse(self, phys: float, rng: tuple[float, float]) -> float:
        direction, xs, ys = self._analyse(*rng)
        yy = ys if direction > 0 else [-y for y in ys]
        target = phys if direction > 0 else -phys
        if target < yy[0] or target > yy[-1]:
            raise ScaleError(_t("De waarde {phys} ligt buiten wat de formule '{expr}' kan geven.", phys=format(phys, "g"), expr=self.expr))
        j = bisect.bisect_left(yy, target)
        if j < len(yy) and yy[j] == target:
            return xs[j]
        a, b = xs[j - 1], xs[j]
        for _ in range(200):
            m = (a + b) / 2
            if m in (a, b):
                break
            y = self._safe(m)
            if y is None:
                raise ScaleError(_t("De formule '{expr}' is niet overal te berekenen.", expr=self.expr))
            y = y if direction > 0 else -y
            if y < target:
                a = m
            else:
                b = m
        # pick the closer end
        ya, yb = self._safe(a), self._safe(b)
        if ya is None or yb is None:
            return (a + b) / 2
        return a if abs(ya - phys) <= abs(yb - phys) else b
