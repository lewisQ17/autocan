"""Professional table editing (pure functions + an in-memory editing session).

Everything here works on physical-unit matrices (rows x cols). Results are turned into an `EditSet` that goes through the
existing `policy.check_editset` and the existing apply path (`TuneManager.apply` / `POST /api/tune/apply`): this module has
NO write path of its own, never touches the image and never changes a limit. Nothing here was tested on a real car.

Algorithms are textbook (linear / bilinear interpolation, separable [1,2,1] binomial smoothing, TSV as written by Excel);
see docs/research/tune-pro-bronnen.md.
"""
from __future__ import annotations

from ...i18n import t as _t
import copy
import math
import re
from dataclasses import dataclass, field

from autocan.tune.model import AxisEdit, CalDef, Edit, EditSet, TableDef

Matrix = list[list[float]]
MAX_HISTORY = 200
MAX_TABLE_CELLS = 65536


class EditorError(ValueError):
    """Dutch message, shown to the human."""


# ---------------------------------------------------------------- selection
@dataclass(frozen=True, slots=True)
class Rect:
    r0: int
    c0: int
    r1: int
    c1: int

    @property
    def rows(self) -> int:
        return self.r1 - self.r0 + 1

    @property
    def cols(self) -> int:
        return self.c1 - self.c0 + 1

    def cells(self):
        for r in range(self.r0, self.r1 + 1):
            for c in range(self.c0, self.c1 + 1):
                yield r, c


def make_rect(m: Matrix, sel) -> Rect:
    """`sel` = {r0,c0,r1,c1} (any corner order), or None for the whole table. Validated against the matrix size."""
    rows, cols = len(m), (len(m[0]) if m else 0)
    if rows == 0 or cols == 0:
        raise EditorError(_t("De tabel is leeg."))
    if sel is None:
        return Rect(0, 0, rows - 1, cols - 1)
    try:
        r0, c0, r1, c1 = (sel[k] for k in ("r0", "c0", "r1", "c1"))
    except (KeyError, TypeError):
        raise EditorError(_t("De selectie is onvolledig (r0, c0, r1, c1).")) from None
    for v in (r0, c0, r1, c1):
        if isinstance(v, bool) or not isinstance(v, int):
            raise EditorError(_t("De selectie moet uit gehele getallen bestaan."))
    r0, r1, c0, c1 = min(r0, r1), max(r0, r1), min(c0, c1), max(c0, c1)
    if r0 < 0 or c0 < 0 or r1 >= rows or c1 >= cols:
        raise EditorError(_t("De selectie ligt buiten de tabel ({rows} rijen x {cols} kolommen).", rows=rows, cols=cols))
    return Rect(r0, c0, r1, c1)


def _num(v, what="waarde") -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise EditorError(_t("De {what} moet een getal zijn.", what=what))
    return float(v)


def _clone(m: Matrix) -> Matrix:
    return [list(r) for r in m]


# ---------------------------------------------------------------- basic operations
def op_set(m: Matrix, rect: Rect, value) -> Matrix:
    v = _num(value)
    out = _clone(m)
    for r, c in rect.cells():
        out[r][c] = v
    return out


def op_add(m: Matrix, rect: Rect, delta) -> Matrix:
    d = _num(delta, "optelwaarde")
    out = _clone(m)
    for r, c in rect.cells():
        out[r][c] = m[r][c] + d
    return out


def op_multiply(m: Matrix, rect: Rect, factor) -> Matrix:
    f = _num(factor, "factor")
    out = _clone(m)
    for r, c in rect.cells():
        out[r][c] = m[r][c] * f
    return out


def op_add_pct(m: Matrix, rect: Rect, pct) -> Matrix:
    """value * (1 + pct/100): +5 raises by 5 %, -5 lowers by 5 %."""
    p = _num(pct, "percentage")
    if p <= -100:
        raise EditorError(_t("Een verlaging van 100 % of meer kan niet; kies een percentage boven -100."))
    return op_multiply(m, rect, 1 + p / 100.0)


def op_fill(m: Matrix, rect: Rect, direction: str = "down") -> Matrix:
    """Fill the selection from its first row ("down"), last row ("up"), first column ("right") or last column ("left")."""
    out = _clone(m)
    if direction == "down":
        for r, c in rect.cells():
            out[r][c] = m[rect.r0][c]
    elif direction == "up":
        for r, c in rect.cells():
            out[r][c] = m[rect.r1][c]
    elif direction == "right":
        for r, c in rect.cells():
            out[r][c] = m[r][rect.c0]
    elif direction == "left":
        for r, c in rect.cells():
            out[r][c] = m[r][rect.c1]
    else:
        raise EditorError(_t("Onbekende vulrichting (down, up, left, right)."))
    return out


# ---------------------------------------------------------------- interpolation
def _weights(axis: list[float] | None, lo: int, hi: int, use_axis: bool) -> list[float]:
    """Fractions 0..1 for index lo..hi. Axis values when strictly monotonic and wanted, else index spacing."""
    n = hi - lo
    if use_axis and axis and len(axis) > hi:
        a0, a1 = axis[lo], axis[hi]
        seg = axis[lo:hi + 1]
        mono = all(seg[i] < seg[i + 1] for i in range(n)) or all(seg[i] > seg[i + 1] for i in range(n))
        if mono and a1 != a0:
            return [(axis[i] - a0) / (a1 - a0) for i in range(lo, hi + 1)]
    return [(i - lo) / n for i in range(n + 1)]


def op_interp_rows(m: Matrix, rect: Rect, x: list[float] | None = None, use_axis: bool = False) -> Matrix:
    """Per row: linear between the first and last selected column."""
    if rect.cols < 3:
        raise EditorError(_t("Kies minstens 3 kolommen om tussen de eerste en laatste te interpoleren."))
    w = _weights(x, rect.c0, rect.c1, use_axis)
    out = _clone(m)
    for r in range(rect.r0, rect.r1 + 1):
        a, b = m[r][rect.c0], m[r][rect.c1]
        for i, c in enumerate(range(rect.c0, rect.c1 + 1)):
            out[r][c] = a + (b - a) * w[i]
    return out


def op_interp_cols(m: Matrix, rect: Rect, y: list[float] | None = None, use_axis: bool = False) -> Matrix:
    """Per column: linear between the first and last selected row."""
    if rect.rows < 3:
        raise EditorError(_t("Kies minstens 3 rijen om tussen de eerste en laatste te interpoleren."))
    w = _weights(y, rect.r0, rect.r1, use_axis)
    out = _clone(m)
    for c in range(rect.c0, rect.c1 + 1):
        a, b = m[rect.r0][c], m[rect.r1][c]
        for i, r in enumerate(range(rect.r0, rect.r1 + 1)):
            out[r][c] = a + (b - a) * w[i]
    return out


def op_interp_bilinear(m: Matrix, rect: Rect, x: list[float] | None = None, y: list[float] | None = None,
                       use_axis: bool = False) -> Matrix:
    """Bilinear between the four corners of the selection (the corners themselves stay)."""
    if rect.rows < 2 or rect.cols < 2 or (rect.rows < 3 and rect.cols < 3):
        raise EditorError(_t("Kies een blok van minstens 2 x 3 of 3 x 2 cellen; de vier hoeken blijven staan."))
    wx = _weights(x, rect.c0, rect.c1, use_axis)
    wy = _weights(y, rect.r0, rect.r1, use_axis)
    q00, q01 = m[rect.r0][rect.c0], m[rect.r0][rect.c1]
    q10, q11 = m[rect.r1][rect.c0], m[rect.r1][rect.c1]
    out = _clone(m)
    for i, r in enumerate(range(rect.r0, rect.r1 + 1)):
        for j, c in enumerate(range(rect.c0, rect.c1 + 1)):
            u, v = wx[j], wy[i]
            out[r][c] = q00 * (1 - u) * (1 - v) + q01 * u * (1 - v) + q10 * (1 - u) * v + q11 * u * v
    return out


# ---------------------------------------------------------------- smoothing
KERNELS = {"binomial3": (1.0, 2.0, 1.0), "box3": (1.0, 1.0, 1.0), "binomial5": (1.0, 4.0, 6.0, 4.0, 1.0)}


def op_smooth(m: Matrix, rect: Rect, kernel: str = "binomial3", iterations=1, strength=1.0) -> Matrix:
    """Separable kernel smoothing of the selected cells; neighbours outside the selection count as input but are not changed.
    Edges use only the neighbours that exist (weights renormalised). strength 0..1 blends between old and smoothed."""
    k = KERNELS.get(kernel)
    if k is None:
        raise EditorError(_t("Onbekende kernel (binomial3, box3, binomial5)."))
    if isinstance(iterations, bool) or not isinstance(iterations, int) or not 1 <= iterations <= 20:
        raise EditorError(_t("Het aantal herhalingen moet een geheel getal van 1 tot 20 zijn."))
    s = _num(strength, "sterkte")
    if not 0.0 <= s <= 1.0:
        raise EditorError(_t("De sterkte moet tussen 0 en 1 liggen."))
    rows, cols, h = len(m), len(m[0]), len(k) // 2
    cur = _clone(m)
    for _ in range(iterations):
        tmp = _clone(cur)
        for r in range(rows):                       # horizontal pass
            for c in range(cols):
                acc = wsum = 0.0
                for d in range(-h, h + 1):
                    cc = c + d
                    if 0 <= cc < cols:
                        acc += k[d + h] * cur[r][cc]
                        wsum += k[d + h]
                tmp[r][c] = acc / wsum
        nxt = _clone(cur)
        for r, c in rect.cells():                   # vertical pass, only selected cells change
            acc = wsum = 0.0
            for d in range(-h, h + 1):
                rr = r + d
                if 0 <= rr < rows:
                    acc += k[d + h] * tmp[rr][c]
                    wsum += k[d + h]
            nxt[r][c] = cur[r][c] + (acc / wsum - cur[r][c]) * s
        cur = nxt
    return cur


# ---------------------------------------------------------------- copy / paste (TSV, as Excel does it)
def to_tsv(m: Matrix, rect: Rect, decimals: int = 6) -> str:
    def f(v: float) -> str:
        s = f"{v:.{decimals}f}".rstrip("0").rstrip(".")
        return "0" if s in ("", "-0") else s
    return "\n".join("\t".join(f(m[r][c]) for c in range(rect.c0, rect.c1 + 1)) for r in range(rect.r0, rect.r1 + 1))


_NUM = re.compile(r"^[-+]?(\d+([.,]\d*)?|[.,]\d+)([eE][-+]?\d+)?$")


def parse_tsv(text: str) -> Matrix:
    """Excel text: tab-separated, \\n or \\r\\n rows, decimal comma or point, optional % sign and spaces. Empty cell = error."""
    if not isinstance(text, str) or not text.strip():
        raise EditorError(_t("Er is niets om te plakken."))
    if len(text) > 2_000_000:
        raise EditorError(_t("De tekst is te groot om te plakken."))
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    out: Matrix = []
    for ln, line in enumerate(lines, 1):
        row = []
        for cell in line.split("\t"):
            s = cell.strip().replace(" ", "").replace(" ", "")
            if s.endswith("%"):
                s = s[:-1]
            if not _NUM.match(s):
                raise EditorError(_t("Regel {ln}: '{v}' is geen getal.", ln=ln, v=cell.strip()[:20]))
            row.append(float(s.replace(",", ".")))
        out.append(row)
    if len({len(r) for r in out}) != 1:
        raise EditorError(_t("De geplakte rijen hebben niet allemaal evenveel kolommen."))
    return out


def op_paste(m: Matrix, row: int, col: int, text: str) -> Matrix:
    """Paste TSV with its top-left at (row, col). Must fit; one pasted value is repeated over `fill_rect` by the route."""
    block = parse_tsv(text)
    rows, cols = len(m), len(m[0])
    if isinstance(row, bool) or isinstance(col, bool) or not isinstance(row, int) or not isinstance(col, int):
        raise EditorError(_t("Rij en kolom van het plakken moeten gehele getallen zijn."))
    if row < 0 or col < 0 or row + len(block) > rows or col + len(block[0]) > cols:
        raise EditorError(_t("Het geplakte blok ({v} x {v2}) past niet vanaf rij {v3}, kolom {v4} in de tabel ({rows} x {cols}).", v=len(block), v2=len(block[0]), v3=row + 1, v4=col + 1, rows=rows, cols=cols))
    out = _clone(m)
    for i, line in enumerate(block):
        for j, v in enumerate(line):
            out[row + i][col + j] = v
    return out


PASTE_MODES = ("add", "multiply", "percent")


def op_paste_special(m: Matrix, row: int, col: int, text: str, mode: str, sel=None) -> Matrix:
    """Combine the pasted numbers with what is there: add them, multiply by them, or raise by that percentage. One pasted
    number works on the whole selection."""
    if mode not in PASTE_MODES:
        raise EditorError(_t("Kies bij plakken speciaal optellen, vermenigvuldigen of procent."))
    block = parse_tsv(text)
    if len(block) == 1 and len(block[0]) == 1:
        rect = make_rect(m, sel)
        return {"add": op_add, "multiply": op_multiply, "percent": op_add_pct}[mode](m, rect, block[0][0])
    pasted = op_paste(m, row, col, text)          # checks the fit
    out = _clone(m)
    for i, line in enumerate(block):
        for j in range(len(line)):
            a, b = m[row + i][col + j], pasted[row + i][col + j]
            if mode == "percent" and b <= -100:
                raise EditorError(_t("Een verlaging van 100 % of meer kan niet; kies een percentage boven -100."))
            out[row + i][col + j] = a + b if mode == "add" else a * b if mode == "multiply" else a * (1 + b / 100.0)
    return out


def op_replace(m: Matrix, values) -> Matrix:
    """All values of the table from somewhere else (taking a table over from another file). Same shape or refused."""
    if not isinstance(values, list) or len(values) != len(m) or any(
            not isinstance(r, list) or len(r) != len(m[0]) for r in values):
        raise EditorError(_t("De tabel uit het andere bestand heeft een andere vorm."))
    return [[_num(v) for v in row] for row in values]


# ---------------------------------------------------------------- axes
def axis_edit_allowed(t: TableDef, which: str) -> tuple[bool, str]:
    """An axis is editable when the definition loader marked it (Axis.editable: it lives in the image and its formula can
    be inverted). The result goes as AxisEdit through policy.check_editset and the apply path (docs/V5.md)."""
    ax = t.x_axis if which == "x" else t.y_axis
    if ax is None:
        return False, "Deze tabel heeft deze as niet."
    if ax.address is None:
        return False, "Deze as heeft vaste waarden in de definitie (niet in het beeld): er valt niets in het beeld te wijzigen."
    if not bool(getattr(ax, "editable", False)):
        return False, "De formule van deze as is niet omkeerbaar: AutoCAN kan een nieuwe waarde niet terugrekenen."
    return True, ""


def validate_axis(values: list[float]) -> list[str]:
    """Dutch problems of an axis vector: needs >= 2 finite values, strictly monotonic."""
    bad = []
    if len(values) < 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        return ["Een as heeft minstens 2 eindige waarden nodig."]
    inc = all(values[i] < values[i + 1] for i in range(len(values) - 1))
    dec = all(values[i] > values[i + 1] for i in range(len(values) - 1))
    if not (inc or dec):
        bad.append("De aswaarden moeten strikt stijgend (of dalend) zijn.")
    return bad


# ---------------------------------------------------------------- operation dispatch
OPS = ("set", "add", "multiply", "add_pct", "fill", "interp_rows", "interp_cols", "interp_bilinear", "smooth", "paste",
       "paste_special", "replace")


def run_op(m: Matrix, op: str, sel, params: dict | None, x=None, y=None) -> Matrix:
    p = params or {}
    if op == "paste":
        return op_paste(m, p.get("row", sel and sel.get("r0", 0) or 0), p.get("col", sel and sel.get("c0", 0) or 0),
                        p.get("text", ""))
    if op == "paste_special":
        return op_paste_special(m, p.get("row", sel and sel.get("r0", 0) or 0), p.get("col", sel and sel.get("c0", 0) or 0),
                                p.get("text", ""), p.get("mode"), sel)
    if op == "replace":
        return op_replace(m, p.get("values"))
    rect = make_rect(m, sel)
    use_axis = bool(p.get("use_axis", False))
    if op == "set":
        return op_set(m, rect, p.get("value"))
    if op == "add":
        return op_add(m, rect, p.get("value"))
    if op == "multiply":
        return op_multiply(m, rect, p.get("value"))
    if op == "add_pct":
        return op_add_pct(m, rect, p.get("value"))
    if op == "fill":
        return op_fill(m, rect, p.get("direction", "down"))
    if op == "interp_rows":
        return op_interp_rows(m, rect, x, use_axis)
    if op == "interp_cols":
        return op_interp_cols(m, rect, y, use_axis)
    if op == "interp_bilinear":
        return op_interp_bilinear(m, rect, x, y, use_axis)
    if op == "smooth":
        return op_smooth(m, rect, p.get("kernel", "binomial3"), p.get("iterations", 1), p.get("strength", 1.0))
    raise EditorError(_t("Onbekende bewerking '{op}'. Kies uit: {v}.", op=op, v=', '.join(OPS)))


# ---------------------------------------------------------------- editing session with undo/redo
@dataclass(slots=True)
class TableState:
    name: str
    base: Matrix                      # values in the image when the session started (physical)
    values: Matrix
    x: list[float] | None = None
    y: list[float] | None = None
    editable: bool = True
    reason: str = ""
    x_base: list[float] | None = None     # axis values in the image when the session started
    y_base: list[float] | None = None
    x_editable: bool = False
    y_editable: bool = False
    x_reason: str = ""
    y_reason: str = ""

    def snap(self) -> tuple:
        return (_clone(self.values), list(self.x) if self.x is not None else None, list(self.y) if self.y is not None else None)

    def restore(self, st) -> None:
        if isinstance(st, tuple):
            self.values, self.x, self.y = st[0], st[1], st[2]
        else:                                   # a bare matrix (older snapshot form)
            self.values = st


@dataclass(slots=True)
class EditorSession:
    """In-memory working copy of one or more tables of one image. Not persisted, not a write path."""
    id: str
    image: str
    def_id: str
    tables: dict[str, TableState] = field(default_factory=dict)
    undo: list[dict] = field(default_factory=list)       # each entry: {table: previous Matrix}
    redo: list[dict] = field(default_factory=list)
    log: list[str] = field(default_factory=list)

    def _table(self, name: str) -> TableState:
        ts = self.tables.get(name)
        if ts is None:
            raise EditorError(_t("Deze tabel zit niet in deze bewerksessie."))
        if not ts.editable:
            raise EditorError(ts.reason or "Deze tabel is niet aanpasbaar.")
        return ts

    def _push(self, snap: dict) -> None:
        self.undo.append(snap)
        if len(self.undo) > MAX_HISTORY:
            del self.undo[0]
        self.redo.clear()

    def apply_op(self, table: str, op: str, sel=None, params: dict | None = None, label: str = "") -> list[tuple[str, int, int]]:
        """Run one operation on one table; returns the cells that changed. Atomic: errors leave the session unchanged."""
        ts = self._table(table)
        new = run_op(ts.values, op, sel, params, ts.x, ts.y)
        changed = [(table, r, c) for r in range(len(new)) for c in range(len(new[0]))
                   if not _same(new[r][c], ts.values[r][c])]
        if changed:
            self._push({table: ts.snap()})
            ts.values = new
            self.log.append(label or op)
        return changed

    def set_axis(self, table: str, which: str, index=None, value=None, values=None) -> list[int]:
        """Change one axis point (index + value) or the whole axis (values). One undo step. The axis must stay strictly
        monotonic; the +/-10 % rule and the forbidden-table rule are checked by policy.check_editset (not here)."""
        ts = self.tables.get(table)
        if ts is None:
            raise EditorError(_t("Deze tabel zit niet in deze bewerksessie."))
        if which not in ("x", "y"):
            raise EditorError(_t("Kies as x (kolommen) of y (rijen)."))
        if not (ts.x_editable if which == "x" else ts.y_editable):
            raise EditorError((ts.x_reason if which == "x" else ts.y_reason) or "Deze as is niet aanpasbaar.")
        cur = list(ts.x if which == "x" else ts.y or [])
        if values is not None:
            if not isinstance(values, list) or len(values) != len(cur):
                raise EditorError(_t("Geef precies {v} aswaarden.", v=len(cur)))
            new = [_num(v, "aswaarde") for v in values]
        else:
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(cur):
                raise EditorError(_t("Punt {index} ligt buiten de as ({v} punten).", index=index, v=len(cur)))
            new = list(cur)
            new[index] = _num(value, "aswaarde")
        problems = validate_axis(new)
        if problems:
            raise EditorError(problems[0])
        changed = [i for i in range(len(new)) if not _same(new[i], cur[i])]
        if changed:
            self._push({table: ts.snap()})
            if which == "x":
                ts.x = new
            else:
                ts.y = new
            self.log.append(f"as {which}")
        return changed

    def apply_pack_op(self, tables: list[str], op: str, sel=None, params: dict | None = None) -> list[tuple[str, int, int]]:
        """Same operation on several tables at once ("map pack"), one undo step. All-or-nothing."""
        if not tables:
            raise EditorError(_t("Kies minstens één tabel."))
        news = {}
        for name in tables:
            ts = self._table(name)
            news[name] = run_op(ts.values, op, sel, params, ts.x, ts.y)
        snap = {n: self.tables[n].snap() for n in news}
        changed = [(n, r, c) for n, m in news.items() for r in range(len(m)) for c in range(len(m[0]))
                   if not _same(m[r][c], self.tables[n].values[r][c])]
        if changed:
            self._push(snap)
            for n, m in news.items():
                self.tables[n].values = m
            self.log.append(f"{op} x {len(tables)}")
        return changed

    def do_undo(self) -> bool:
        if not self.undo:
            return False
        snap = self.undo.pop()
        self.redo.append({n: self.tables[n].snap() for n in snap})
        for n, m in snap.items():
            self.tables[n].restore(m)
        return True

    def do_redo(self) -> bool:
        if not self.redo:
            return False
        snap = self.redo.pop()
        self.undo.append({n: self.tables[n].snap() for n in snap})
        for n, m in snap.items():
            self.tables[n].restore(m)
        return True

    def reset(self, table: str | None = None) -> None:
        names = [n for n in ([table] if table else list(self.tables)) if n in self.tables]
        snap = {n: self.tables[n].snap() for n in names}

        def dirty(ts: TableState) -> bool:
            return (not _same_m(ts.base, ts.values) or (ts.x_base is not None and not _same_v(ts.x_base, ts.x))
                    or (ts.y_base is not None and not _same_v(ts.y_base, ts.y)))
        if any(dirty(self.tables[n]) for n in names):
            self._push(snap)
            for n in names:
                ts = self.tables[n]
                ts.values = _clone(ts.base)
                if ts.x_base is not None:
                    ts.x = list(ts.x_base)
                if ts.y_base is not None:
                    ts.y = list(ts.y_base)

    def to_editset(self, note: str = "", author: str = "mens", reason: str = "") -> EditSet:
        return editset_from(self, note=note, author=author, reason=reason)

    def summary(self) -> dict:
        return {"id": self.id, "image": self.image, "def": self.def_id, "can_undo": bool(self.undo),
                "can_redo": bool(self.redo), "steps": len(self.undo),
                "tables": {n: {"values": ts.values, "base": ts.base, "x": ts.x, "y": ts.y, "editable": ts.editable,
                               "reason": ts.reason, "x_base": ts.x_base, "y_base": ts.y_base,
                               "x_editable": ts.x_editable, "y_editable": ts.y_editable,
                               "x_reason": ts.x_reason, "y_reason": ts.y_reason,
                               "axis_changed": _axis_changed(ts),
                               "changed": sum(1 for r in range(len(ts.values)) for c in range(len(ts.values[0]))
                                              if not _same(ts.values[r][c], ts.base[r][c]))}
                           for n, ts in self.tables.items()}}


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _same_m(a: Matrix, b: Matrix) -> bool:
    return all(_same(x, y) for ra, rb in zip(a, b) for x, y in zip(ra, rb))


def _same_v(a: list[float] | None, b: list[float] | None) -> bool:
    if a is None or b is None:
        return a is b
    return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))


def _axis_changed(ts: TableState) -> dict:
    out = {}
    for which, base, cur in (("x", ts.x_base, ts.x), ("y", ts.y_base, ts.y)):
        if base is not None and cur is not None:
            out[which] = [i for i in range(min(len(base), len(cur))) if not _same(base[i], cur[i])]
    return out


def editset_from(sess: EditorSession, note: str = "", author: str = "mens", reason: str = "") -> EditSet:
    """Changed cells (against the values in the image) as an EditSet. Goes through policy.check_editset + the apply path."""
    edits: list[Edit] = []
    for n, ts in sess.tables.items():
        if not ts.editable:
            continue
        for r in range(len(ts.values)):
            for c in range(len(ts.values[0])):
                if not _same(ts.values[r][c], ts.base[r][c]):
                    edits.append(Edit(table=n, row=r, col=c, value=round(float(ts.values[r][c]), 9),
                                      reason=reason or "Bewerking in de tabeleditor"))
    axis_edits: list[AxisEdit] = []
    for n, ts in sess.tables.items():
        for which, idx in _axis_changed(ts).items():
            cur = ts.x if which == "x" else ts.y
            axis_edits += [AxisEdit(table=n, axis=which, index=i, value=round(float(cur[i]), 9),
                                    reason=reason or "Asbewerking in de tabeleditor") for i in idx]
    return EditSet(edits=edits, author=author, note=note, axis_edits=axis_edits)


def edits_json(es: EditSet) -> list[dict]:
    return [{"table": e.table, "row": e.row, "col": e.col, "value": e.value, "reason": e.reason} for e in es.edits]


def axis_edits_json(es: EditSet) -> list[dict]:
    return [{"table": e.table, "axis": e.axis, "index": e.index, "value": e.value, "reason": e.reason}
            for e in es.axis_edits]


# ---------------------------------------------------------------- multi-image compare
def compare_matrices(named: list[tuple[str, Matrix]], ref: int = 0) -> dict:
    """Compare one table across N images. Reference = index `ref` (stock normally first). delta_pct is None where the reference
    is 0 (a percentage of zero is undefined); delta_abs is always given."""
    if not named:
        raise EditorError(_t("Kies minstens één beeld om te vergelijken."))
    if not 0 <= ref < len(named):
        raise EditorError(_t("Het referentiebeeld ligt niet in de lijst."))
    base = named[ref][1]
    shape = (len(base), len(base[0]) if base else 0)
    out = []
    for label, m in named:
        if (len(m), len(m[0]) if m else 0) != shape:
            raise EditorError(_t("Beeld '{label}' heeft een andere tabelvorm; vergelijken kan alleen bij dezelfde vorm.", label=label))
        dabs = [[m[r][c] - base[r][c] for c in range(shape[1])] for r in range(shape[0])]
        dpct = [[(None if base[r][c] == 0 else (m[r][c] - base[r][c]) / abs(base[r][c]) * 100.0) for c in range(shape[1])]
                for r in range(shape[0])]
        flat = [v for row in dpct for v in row if v is not None]
        cells = sum(1 for row in dabs for v in row if abs(v) > 1e-9)
        out.append({"label": label, "values": m, "delta_abs": dabs, "delta_pct": dpct, "changed_cells": cells,
                    "max_pct": max(flat) if flat else None, "min_pct": min(flat) if flat else None,
                    "mean_pct": (sum(flat) / len(flat)) if flat else None})
    return {"reference": ref, "rows": shape[0], "cols": shape[1], "items": out}


# ---------------------------------------------------------------- map packs
def build_packs(d: CalDef, classify) -> list[dict]:
    """Group the editable, non-forbidden tables of a definition into packs: by policy category and by role.
    `classify` = policy.classify. A table may be in one category pack and one role pack."""
    cats: dict[str, list[str]] = {}
    roles: dict[str, list[str]] = {}
    for t in d.tables:
        cat, forbidden = classify(t)
        if forbidden:
            continue
        cats.setdefault(cat, []).append(t.name)
        if t.role:
            roles.setdefault(t.role, []).append(t.name)
    packs = [{"id": f"cat:{k}", "kind": "categorie", "key": k, "tables": v} for k, v in sorted(cats.items()) if len(v) > 1]
    packs += [{"id": f"role:{k}", "kind": "rol", "key": k, "tables": v} for k, v in sorted(roles.items()) if len(v) > 1]
    return packs


def deep(m: Matrix) -> Matrix:
    return copy.deepcopy(m)
