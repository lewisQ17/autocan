"""Map finder for calibration images WITHOUT a definition (a WinOLS-like "potential maps" search, own heuristics).

What it does, in order:
1. Axis candidates: strictly increasing runs of u8, u16 and s16 values (big- and little-endian, both byte alignments for 16 bit)
   with 4..32 points (u8 from 6 points: shorter u8 runs are too common in code). s16 runs that start below zero (crossing zero
   or all negative, e.g. -40..-5 degC) are read as s16; a u16 run whose values all lie in 0xF000..0xFFFF is left to that
   s16 reading (small negative numbers, not huge positive ones). A value right before an axis that equals
   the number of points is split off as a possible length word ("count_word"); this is a heuristic, not a known format.
2. Layouts after an axis: 2D (axis X, directly followed by axis Y, then X*Y values) and 1D (axis, then the same number of
   values). The data type of the values is tried as the axis type, its signed/unsigned twin and u8.
3. Score: smoothness of the values (mean neighbour step relative to the value range, rows and columns), regularity of the
   axis steps, 2D over 1D. Confidence "hoog" | "middel" | "laag". Downgraded to "laag" (with the reason): a 16-bit
   candidate at an odd address (most ECUs store 16-bit data aligned; not all), and an "axis" that fits the value block as one
   more row or column (probably a data row taken for an axis).
3b. Tables without any axis: a long run of small steps in an aligned 16-bit view that reads as a smooth block of rows and
   columns becomes a "laag" 2D candidate without axes; the width comes from where the values wrap, else it is a guess.
4. Overlap: the best candidate wins; identical contents at different addresses share a `group` (possible copy).
5. Compare with the original: changed byte regions, the candidates that overlap them, and for the rest a raw proposal
   (2D/1D/single value) with a guessed element size and byte order.

Never guessed: physical meaning, unit, scale, category or role. A found map is "overig" without a role until a human names it;
policy.classify still applies to the name the human gives, and a name that classifies as forbidden (T2) is refused here.
Export writes the AutoCAN JSON definition (tune/defs/json_def.py) so every existing feature can read it.

Pure Python (numpy is not a dependency). Nothing here has been tested on a real ECU file or car.
"""
from __future__ import annotations

from ...i18n import t as _t
import bisect
import hashlib
import math
import re
import struct
import sys
from array import array
from dataclasses import dataclass, field
from operator import sub

from ..defs._common import validate_scale
from ..defs.json_def import to_json_def
from ..model import ROLES, Axis, CalDef, CalImage, DataType, TableDef
from ..policy import classify

MIN_LEN = 4
MAX_LEN = 32
MIN_LEN_U8 = 6
MIN_SCORE = 0.6
MAX_CANDIDATES = 5000
MAX_REGIONS = 500
MAX_RUN = 2 * MAX_LEN + 2            # longer increasing runs are ramps/data, not axes
LEAD_TRIM = 2                         # leading elements a run may carry that are not part of the axis
_NATIVE_BIG = sys.byteorder == "big"

# Dutch texts
TXT_HONEST = ("Gevonden met eigen vuistregels (geen definitie). Wat een kaart betekent, de eenheid en de schaal weet AutoCAN "
              "niet: dat geef jij op. Niet getest op een echte auto.")


class MapFindError(ValueError):
    """Bad input; the message is Dutch and shown to the user."""


@dataclass(slots=True)
class FoundAxis:
    address: int
    count: int
    dtype: str
    big_endian: bool
    values: list[int]
    count_word: bool = False          # a length word right before the axis (heuristic)

    def to_json(self) -> dict:
        return {"address": self.address, "count": self.count, "dtype": self.dtype, "big_endian": self.big_endian,
                "values": list(self.values), "count_word": self.count_word}


@dataclass(slots=True)
class Candidate:
    id: str
    kind: str                          # "2d" | "1d" | "waarde"
    address: int
    rows: int
    cols: int
    dtype: str
    big_endian: bool
    column_major: bool = False
    x_axis: FoundAxis | None = None
    y_axis: FoundAxis | None = None
    score: float = 0.0
    confidence: str = "laag"
    smoothness: float = 0.0
    reasons: list[str] = field(default_factory=list)
    group: str | None = None
    data_hash: str = ""
    origin: str = "zoeken"             # "zoeken" | "vergelijken"
    category: str = "overig"           # never guessed
    role: str | None = None            # never guessed
    name: str = ""                     # given by a human at export

    @property
    def elsize(self) -> int:
        return DataType(self.dtype).size

    @property
    def span(self) -> tuple[int, int]:
        lo, hi = self.address, self.address + self.rows * self.cols * self.elsize
        for ax in (self.x_axis, self.y_axis):
            if ax is not None:
                start = ax.address - (DataType(ax.dtype).size if ax.count_word else 0)
                lo, hi = min(lo, start), max(hi, ax.address + ax.count * DataType(ax.dtype).size)
        return lo, hi

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "address": self.address, "address_hex": f"0x{self.address:X}",
                "rows": self.rows, "cols": self.cols, "dtype": self.dtype, "big_endian": self.big_endian,
                "column_major": self.column_major,
                "x_axis": self.x_axis.to_json() if self.x_axis else None,
                "y_axis": self.y_axis.to_json() if self.y_axis else None,
                "score": round(self.score, 3), "confidence": self.confidence, "smoothness": round(self.smoothness, 3),
                "reasons": list(self.reasons), "group": self.group, "origin": self.origin,
                "category": self.category, "role": self.role, "span": list(self.span)}


@dataclass(slots=True)
class ScanResult:
    size: int
    candidates: list[Candidate]
    summary: dict
    extra: dict[str, Candidate] = field(default_factory=dict)   # proposals from compare(), exportable too

    def get(self, cid: str) -> Candidate | None:
        for c in self.candidates:
            if c.id == cid:
                return c
        return self.extra.get(cid)


# ---------------------------------------------------------------------------------------------------------------------
# Low level
# ---------------------------------------------------------------------------------------------------------------------
_FMT = {"u8": "B", "s8": "b", "u16": "H", "s16": "h", "u32": "I", "s32": "i", "f32": "f"}


_SIZE = {"u8": 1, "s8": 1, "u16": 2, "s16": 2, "u32": 4, "s32": 4, "f32": 4}
_STRUCTS: dict = {}


def read_values(data: bytes, address: int, count: int, dtype: str, big: bool) -> list[int] | None:
    if address < 0 or count <= 0 or address + count * _SIZE[dtype] > len(data):
        return None
    key = (dtype, big, count)
    st = _STRUCTS.get(key)
    if st is None:
        st = _STRUCTS[key] = struct.Struct(f"{'>' if big else '<'}{count}{_FMT[dtype]}")
    return list(st.unpack_from(data, address))


def roughness(rows: list[list[int]]) -> tuple[float, float] | None:
    """(mean |neighbour step|, max |neighbour step|) over rows and columns, both relative to the value range.
    None for a constant block (no information)."""
    lo, hi = min(map(min, rows)), max(map(max, rows))
    rng = hi - lo
    if rng <= 0:
        return None
    total, n, mx = 0, 0, 0
    pairs = [(r[1:], r) for r in rows if len(r) > 1] + list(zip(rows[1:], rows))
    for nxt, cur in pairs:
        st = list(map(abs, map(sub, nxt, cur)))
        if st:
            total += sum(st)
            n += len(st)
            mx = max(mx, max(st))
    if n == 0:
        return None
    return total / n / rng, mx / rng


def smooth_score(rows: list[list[int]]) -> float:
    """1 = very smooth, 0 = noise. A single big jump (an axis value or other data inside the block) costs extra."""
    r = roughness(rows)
    if r is None:
        return 0.0
    mean_rel, max_rel = r
    return max(0.0, min(1.0, 1.0 - 2.5 * mean_rel - max(0.0, max_rel - 0.45)))


def axis_quality(values: list[int]) -> float:
    steps = [b - a for a, b in zip(values, values[1:])]
    if not steps or min(steps) <= 0:
        return 0.0
    ratio = max(steps) / min(steps)
    if ratio <= 3:
        return 1.0
    return max(0.0, 1.0 - math.log(ratio / 3) / math.log(20))


_SIGN_FLIP = bytes((i ^ 0x80) for i in range(256))


def _views(data: bytes):
    """(dtype, big_endian, byte offset, element size, values, high bytes, low bytes) per view. The byte strings feed the
    flag computation; s16 uses the high byte with the sign bit flipped so that an unsigned compare equals a signed one."""
    yield "u8", True, 0, 1, data, None, data
    for big in (True, False):
        for off in (0, 1):
            n = (len(data) - off) // 2
            if n < MIN_LEN:
                continue
            first, second = data[off:off + 2 * n:2], data[off + 1:off + 2 * n:2]
            hi, lo = (first, second) if big else (second, first)
            for code, dt in (("H", "u16"), ("h", "s16")):
                a = array(code)
                a.frombytes(data[off:off + 2 * n])
                if big != _NATIVE_BIG:
                    a.byteswap()
                yield dt, big, off, 2, a, (hi if dt == "u16" else hi.translate(_SIGN_FLIP)), lo


def _lanes(hi: bytes | None, lo: bytes) -> bytearray:
    """Each element as one 32-bit big-endian lane [0, 0, hi, lo] (values < 2**16)."""
    buf = bytearray(4 * len(lo))
    buf[3::4] = lo
    if hi is not None:
        buf[2::4] = hi
    return buf


_CONSTS: dict = {}


def _const(n: int, value: int) -> int:
    key = (n, value)
    c = _CONSTS.get(key)
    if c is None:
        if len(_CONSTS) > 64:
            _CONSTS.clear()
        c = _CONSTS[key] = int.from_bytes(value.to_bytes(4, "big") * n, "big")
    return c


def _bits(x: int, n: int) -> bytes:
    """Bit 0 of every 32-bit lane as one byte 0/1."""
    return x.to_bytes(4 * n, "big")[3::4]


def step_flags(hi: bytes | None, lo: bytes, limit: int) -> tuple[bytes, bytes]:
    """(inc, small) per neighbour pair: inc = next > current, small = |next - current| <= limit.

    Pure Python at C speed: every element sits in its own 32-bit lane of one big integer, so one big-integer subtraction
    computes all differences at once (lane = next - current + 2**16, always positive, so no borrow crosses lanes)."""
    buf = _lanes(hi, lo)
    n = len(lo) - 1
    if n <= 0:
        return b"", b""
    cur = int.from_bytes(buf[:-4], "big")
    nxt = int.from_bytes(buf[4:], "big")
    one = _const(n, 1)
    d = nxt + _const(n, 1 << 16) - cur                     # lane in [1, 2**17 - 1]
    low = d & _const(n, 0xFFFF)
    inc = (d >> 16) & ((low + _const(n, 0xFFFF)) >> 16) & one
    e = d + _const(n, (1 << 20) - (1 << 16) + limit)       # bit 20 set  <=> next - current >= -limit
    f = _const(n, (1 << 21) + (1 << 20) + 2 * limit) - e   # bit 21 set  <=> next - current <= +limit
    small = (e >> 20) & (f >> 21) & one
    return _bits(inc, n), _bits(small, n)


def _window3(small: bytes) -> bytes:
    """1 where three consecutive small steps start (four values without a big jump)."""
    n = len(small)
    if n < 3:
        return b""
    a = int.from_bytes(small, "big")
    w = a & (a << 8) & (a << 16)            # as n + 2 bytes, byte j = small[j] & small[j+1] & small[j+2]
    return w.to_bytes(n + 2, "big")[:n - 2]


def _or(*flags: bytes) -> bytes:
    n = min(len(f) for f in flags)
    acc = 0
    for f in flags:
        acc |= int.from_bytes(f[:n], "big")
    return acc.to_bytes(n, "big")


def _runs(inc: bytes, min_len: int):
    """Maximal strictly increasing runs from the inc flags: (start index, length)."""
    for m in re.finditer(rb"\x01{%d,}" % (min_len - 1), inc):
        yield m.start(), m.end() - m.start() + 1


# ---------------------------------------------------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------------------------------------------------
def _data_types(axis_dtype: str) -> list[str]:
    if axis_dtype == "u8":
        return ["u8"]
    return [axis_dtype, "s16" if axis_dtype == "u16" else "u16", "u8"]


def _conf(score: float) -> str:
    return "hoog" if score >= 0.8 else "middel" if score >= 0.65 else "laag"


def _cid(kind: str, addr: int, dtype: str, big: bool, rows: int, cols: int) -> str:
    return f"{kind}-{addr:x}-{dtype}{'be' if big else 'le'}-{rows}x{cols}"


def _matrix(flat: list[int], rows: int, cols: int, column_major: bool) -> list[list[int]]:
    if column_major:
        return [[flat[c * rows + r] for c in range(cols)] for r in range(rows)]
    return [flat[r * cols:(r + 1) * cols] for r in range(rows)]


_SPAN = {"u8": 256, "s8": 256, "u16": 65536, "s16": 65536}
HEAD_MAX_STEP = 0.15   # a first row whose neighbour steps exceed 15 % of the type's range is treated as noise (heuristic)


class _Ctx:
    """Per-scan state: the image, per view a byte flag per element step (|step| small enough / step not zero) for a
    C-speed first-row test, and the raw candidates."""

    __slots__ = ("data", "flags", "found")             # flags: (dtype, big, offset) -> small-step flags

    def __init__(self, data: bytes):
        self.data = data
        self.flags: dict = {}
        self.found: list[Candidate] = []

    def head_ok(self, addr: int, dt: str, big: bool, k: int, allow_const: bool) -> bool:
        es = _SIZE[dt]
        off = addr % es
        small = self.flags.get((dt, big if dt != "u8" else True, off))
        if small is None or k < 2:
            return False
        j = (addr - off) // es
        if j < 0 or j + k - 1 > len(small):
            return False
        if 0 in small[j:j + k - 1]:
            return False
        if allow_const:
            return True
        vals = read_values(self.data, addr, k, dt, big)
        return vals is not None and max(vals) != min(vals)

    def best_data(self, addr: int, rows: int, cols: int, axis_dtype: str, big: bool):
        """Best (smoothness, dtype, column_major, elsize) for a value block at addr; None when nothing plausible."""
        best = None
        n = rows * cols
        for dt in _data_types(axis_dtype):
            if not self.head_ok(addr, dt, big, min(cols, 8), rows > 1):
                continue
            flat = read_values(self.data, addr, n, dt, big)
            if flat is None or max(flat) == min(flat):
                continue
            sc = smooth_score(_matrix(flat, rows, cols, False))
            if rows > 1:                          # column after column only when clearly smoother (row-major is usual)
                sc_cm = smooth_score(_matrix(flat, rows, cols, True))
                cand = (sc_cm, dt, True, _SIZE[dt]) if sc_cm > sc + 0.05 else (sc, dt, False, _SIZE[dt])
            else:
                cand = (sc, dt, False, _SIZE[dt])
            if best is None or cand[0] > best[0] + 1e-9:
                best = cand
        return best


def _mean_step(seqs: list[list[int]]) -> float | None:
    st = [abs(b - a) for q in seqs for a, b in zip(q, q[1:])]
    return sum(st) / len(st) if st else None


def _axis_is_data(data: bytes, addr: int, rows: int, cols: int, dt: str, big: bool, cm: bool, xa, ya) -> bool:
    """True when an 'axis' looks like one more row (X) or column (Y) of the value block: its values lie close to the first
    row (column) and it steps like it (within a factor 2). A real axis (rpm, load) differs from the values it indexes."""
    flat = read_values(data, addr, rows * cols, dt, big)
    if flat is None:
        return False
    mat = _matrix(flat, rows, cols, cm)
    for ax, line in ((xa, mat[0]), (ya, [r[0] for r in mat])):
        if ax is None or len(ax.values) < 2 or len(line) < 2:
            continue
        lo, hi = min(line), max(line)
        span = max(hi - lo, 1)
        if not all(lo - 2 * span <= v <= hi + 2 * span for v in ax.values):
            continue
        a_step, l_step = _mean_step([list(ax.values)]), _mean_step([list(line)])
        if a_step and l_step and 0.5 <= a_step / l_step <= 2.0:
            return True
    return False


def _make(kind, addr, rows, cols, best, big, xa, ya, axq, lead=0, data: bytes | None = None) -> Candidate | None:
    s, dt, cm, _es = best
    score = 0.55 * s + 0.3 * axq + (0.15 if kind == "2d" else 0.08) - 0.03 * lead
    if (xa and xa.count_word) or (ya and ya.count_word):
        score += 0.03
    score = min(score, 1.0)
    if score < MIN_SCORE:
        return None
    downgrade = []
    if _SIZE[dt] == 2 and addr % 2:
        downgrade.append("Oneven adres voor 16-bit waarden: de meeste motorcomputers bewaren ze op een even adres")
    if data is not None and _axis_is_data(data, addr, rows, cols, dt, big, cm, xa, ya):
        downgrade.append("De 'as' past als extra rij of kolom in het blok: waarschijnlijk een gegevensrij, geen as")
    if data is not None and _SIZE[dt] == 2:
        other = read_values(data, addr, rows * cols, dt, not big)
        if other is not None and max(other) != min(other) and smooth_score(_matrix(other, rows, cols, cm)) > s + 0.01:
            downgrade.append("In de andere bytevolgorde verlopen deze waarden geleidelijker: waarschijnlijk verkeerd gelezen")
    if downgrade:
        score = max(MIN_SCORE, min(score - 0.1, 0.645))
    reasons = [f"Gladheid van de waarden {round(s * 100)} %", f"Regelmaat van de as {round(axq * 100)} %"]
    if kind == "2d":
        reasons.append("Twee assen direct na elkaar, daarna precies X*Y waarden")
    else:
        reasons.append("As gevolgd door evenveel waarden (kromme)")
    if (xa and xa.count_word) or (ya and ya.count_word):
        reasons.append("Vóór de as staat een getal gelijk aan het aantal punten (mogelijk een lengteveld)")
    if cm:
        reasons.append("Waarden per kolom opgeslagen (kolom na kolom)")
    reasons += downgrade
    return Candidate(id=_cid(kind, addr, dt, big, rows, cols), kind=kind, address=addr, rows=rows, cols=cols, dtype=dt,
                     big_endian=big, column_major=cm, x_axis=xa, y_axis=ya, score=score, confidence=_conf(score),
                     smoothness=s, reasons=reasons)


def scan(data: bytes, *, min_len: int = MIN_LEN, max_len: int = MAX_LEN, min_len_u8: int = MIN_LEN_U8) -> ScanResult:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 8:
        raise MapFindError(_t("Het beeld is te klein om kaarten in te zoeken."))
    if not 2 <= min_len <= max_len <= 64:
        raise MapFindError(_t("Ongeldige aslengtes (2 t/m 64)."))
    ctx = _Ctx(bytes(data))
    views = []
    for dt, big, off, es, vals, hi, lo in _views(ctx.data):
        inc, small = step_flags(hi, lo, int(HEAD_MAX_STEP * _SPAN[dt]))
        ctx.flags[(dt, big, off)] = small
        views.append((dt, big, off, es, vals, inc))
    win8 = _window3(ctx.flags[("u8", True, 0)])
    for dt, big, off, es, vals, inc in views:
        mlen = max(min_len, min_len_u8) if dt == "u8" else min_len
        runs = [(i, n) for i, n in _runs(inc, mlen) if n <= MAX_RUN]
        if dt == "s16":                           # only runs that start below zero; the rest is the same as the u16 run
            runs = [(i, n) for i, n in runs if vals[i] < 0]
        elif dt == "u16":                         # all in 0xF000..0xFFFF: small negative numbers, read by the s16 view
            runs = [(i, n) for i, n in runs if vals[i] < 0xF000]
        if not runs:
            continue
        # cheap prefilter: may a smooth value block start at element e (any data type tried for this axis type)?
        if es == 1:
            maybe = win8
        else:
            twin = "s16" if dt == "u16" else "u16"
            maybe = _or(_window3(ctx.flags[(dt, big, off)]), _window3(ctx.flags[(twin, big, off)]), win8[off::2])
        starts = dict(runs)
        view = (vals, off, es, dt, big, starts, mlen, max_len)
        nm = len(maybe)
        for i, n in runs:
            run_end = i + n
            for lead in range(0, min(LEAD_TRIM, n - mlen) + 1):
                s0 = i + lead
                for e in range(s0 + mlen, min(run_end, s0 + max_len) + 1):
                    if (e < nm and maybe[e]) or e + mlen <= run_end or e in starts or (e + 1) in starts:
                        _layouts(ctx, view, i, s0, e, run_end, lead)
        if len(ctx.found) > MAX_CANDIDATES * 4:
            break
    _blocks(ctx)
    return _finish(ctx.data, ctx.found)


BLOCK_MIN = 24          # elements: at least 3 rows of 8 (or 6 of 4)
BLOCK_SCORE = 0.649     # always "laag": without an axis the shape is a guess
MAX_BLOCKS = 200
_WIDTHS = (8, 16, 12, 10, 6, 4, 14, 20, 24, 32)


def _wrap_period(vals: list[int]) -> int | None:
    """Row width from where a smooth block 'wraps': the positions where the step goes against the usual direction."""
    steps = [b - a for a, b in zip(vals, vals[1:])]
    pos = sum(1 for d in steps if d > 0)
    neg = sum(1 for d in steps if d < 0)
    usual = 1 if pos >= neg else -1
    breaks = [k for k, d in enumerate(steps) if d * usual < 0]
    if len(breaks) < 2:
        return None
    gaps = {b - a for a, b in zip(breaks, breaks[1:])}
    if len(gaps) != 1:
        return None
    g = gaps.pop()
    return g if 4 <= g <= 32 else None


def _blocks(ctx: _Ctx) -> None:
    """Axis-less tables (docs/V5.md): smooth aligned 16-bit blocks become 'laag' 2D candidates without axes."""
    made = 0
    for dt in ("u16",):
        for big in (True, False):
            small = ctx.flags.get((dt, big, 0))
            if not small:
                continue
            for m in re.finditer(rb"\x01{%d,}" % (BLOCK_MIN - 1), small):
                j, n = m.start(), min(m.end() - m.start() + 1, 32 * 32)
                vals = read_values(ctx.data, 2 * j, n, dt, big)
                if vals is None or max(vals) == min(vals):
                    continue
                steps = [b - a for a, b in zip(vals, vals[1:])]
                if all(d > 0 for d in steps) or all(d < 0 for d in steps):
                    continue                       # one long ramp: an axis or a counter, not a table
                p = _wrap_period(vals)
                widths = [p] if p else [w for w in _WIDTHS if n // w >= 3]
                best = None
                for w in widths:
                    rows = min(n // w, 32)
                    if rows < 3:
                        continue
                    mat = _matrix(vals[:rows * w], rows, w, False)
                    sc = smooth_score(mat)
                    if best is None or sc > best[0] + 0.02:
                        best = (sc, w, rows)
                if best is None or best[0] < 0.7:
                    continue
                sc, w, rows = best
                addr = 2 * j
                reasons = [f"Gladheid van de waarden {round(sc * 100)} %",
                           "Geen as gevonden: een blok waarvan rijen en kolommen geleidelijk verlopen",
                           ("Breedte uit waar de waarden terugspringen (nieuwe rij)" if p else
                            "Breedte is een gok (de waarden springen nergens regelmatig terug)"),
                           "Zonder as: betekenis, assen en vorm bevestigt een mens"]
                ctx.found.append(Candidate(id=_cid("2d", addr, dt, big, rows, w), kind="2d", address=addr, rows=rows, cols=w,
                                           dtype=dt, big_endian=big, score=BLOCK_SCORE, confidence="laag", smoothness=sc,
                                           reasons=reasons))
                made += 1
                if made >= MAX_BLOCKS:
                    return


def _layouts(ctx: _Ctx, view, run_start: int, s0: int, e: int, run_end: int, lead: int) -> None:
    vals, off, es, dt, big, starts, mlen, max_len = view
    nx = e - s0
    xa = None
    xq = 0.0

    def x_axis():
        nonlocal xa, xq
        if xa is None:
            xs = list(vals[s0:e])
            xq = axis_quality(xs)
            cw = (lead == 0 and s0 > 0 and vals[s0 - 1] == nx and nx < xs[0]) or (lead == 1 and vals[run_start] == nx)
            xa = FoundAxis(off + s0 * es, nx, dt, big, xs, cw)
        return xa, xq

    # 1D: axis then nx values
    addr = off + e * es
    if ctx.head_ok(addr, dt, big, min(nx, 8), False) or (es == 2 and ctx.head_ok(addr, "u8", big, min(nx, 8), False)) \
            or (dt in ("u16", "s16") and ctx.head_ok(addr, "s16" if dt == "u16" else "u16", big, min(nx, 8), False)):
        ax, q = x_axis()
        if q > 0.05:
            best = ctx.best_data(addr, 1, nx, dt, big)
            if best is not None:
                c = _make("1d", addr, 1, nx, best, big, ax, None, q, lead, ctx.data)
                if c is not None:
                    ctx.found.append(c)
    # 2D: a second axis directly after X: at e (inside the same run when values keep increasing, or a new run), or at
    # e + 1 when the element at e equals the number of Y points (a possible length word).
    for ys, count_word in ((e, False), (e + 1, True)):
        if ys < run_end:
            yend = run_end
        elif ys in starts:
            yend = ys + starts[ys]
        elif count_word and e in starts:
            yend = e + starts[e]
        else:
            continue
        for m in range(mlen, min(yend - ys, max_len) + 1):
            if count_word and vals[e] != m:
                continue
            daddr = off + (ys + m) * es
            if not any(ctx.head_ok(daddr, d, big, min(nx, 8), True) for d in _data_types(dt)):
                continue
            ax, q = x_axis()
            if q <= 0.05:
                return
            yv = list(vals[ys:ys + m])
            yq = axis_quality(yv)
            if yq <= 0.05:
                continue
            ya = FoundAxis(off + ys * es, m, dt, big, yv, count_word)
            best = ctx.best_data(daddr, m, nx, dt, big)
            if best is None:
                continue
            # X and Y inside one increasing run is possible (all Y values above X) but less likely than a clear break
            c = _make("2d", daddr, m, nx, best, big, ax, ya, (q + yq) / 2, lead + (2 if ys < run_end else 0), ctx.data)
            if c is not None:
                ctx.found.append(c)


def _magnitude(c: Candidate) -> int:
    """Largest absolute axis value: between two equal readings of the same bytes (big/little-endian), the one with the
    smaller numbers is the more natural one (e.g. -40..-5 rather than -9985..-1025)."""
    vals = [abs(v) for a in (c.x_axis, c.y_axis) if a is not None for v in a.values]
    return max(vals) if vals else 0


def _prefer_natural_byte_order(found: list[Candidate]) -> None:
    """The same bytes read big- and little-endian can both look like an axis + values (e.g. -40..-5 and -9985..-1025).
    When their scores are within 0.05, the reading with the smaller numbers gets the higher score (and says why)."""
    by: dict = {}
    for c in found:
        if c.elsize == 2 and c.x_axis is not None:
            by.setdefault((c.kind, c.address, c.rows, c.cols, c.x_axis.address), []).append(c)
    for cs in by.values():
        if len({c.big_endian for c in cs}) < 2:
            continue
        top = max(c.score for c in cs)
        near = [c for c in cs if top - c.score <= 0.05]
        if len(near) < 2:
            continue
        best = min(near, key=_magnitude)
        if best.score < top:
            best.score = min(1.0, top + 0.001)
            best.confidence = _conf(best.score)
            best.reasons.append("Deze bytevolgorde geeft kleinere, natuurlijkere getallen dan de andere")


def _drop_axes_inside_blocks(found: list[Candidate]) -> list[Candidate]:
    """An 'axis' that lies inside a smooth axis-less block is a row of that block: such candidates make way for the block."""
    blocks = [(c.span, c) for c in found if c.x_axis is None and c.y_axis is None and c.kind == "2d"]
    if not blocks:
        return found
    out = []
    for c in found:
        axes = [a.address for a in (c.x_axis, c.y_axis) if a is not None]
        if axes and any(lo <= a < hi for (lo, hi), _b in blocks for a in axes) and \
                any(lo <= c.address < hi for (lo, hi), _b in blocks):
            continue
        out.append(c)
    return out


def _finish(data: bytes, found: list[Candidate]) -> ScanResult:
    _prefer_natural_byte_order(found)
    found = _drop_axes_inside_blocks(found)
    found.sort(key=lambda c: (-round(c.score, 3), -(c.span[1] - c.span[0]), c.address, _magnitude(c)))
    kept: list[Candidate] = []
    taken: list[tuple[int, int]] = []          # sorted spans of kept candidates (few thousand at most)
    for c in found:
        lo, hi = c.span
        k = bisect.bisect_left(taken, (lo, lo))
        clash = False
        for j in (k - 1, k):
            if 0 <= j < len(taken) and taken[j][0] < hi and lo < taken[j][1]:
                clash = True
        if not clash:                          # kept spans never overlap, so the two neighbours decide
            bisect.insort(taken, (lo, hi))
            kept.append(c)
        if len(kept) >= MAX_CANDIDATES:
            break
    kept.sort(key=lambda c: c.address)
    groups: dict[str, list[Candidate]] = {}
    for c in kept:
        raw = data[c.address:c.address + c.rows * c.cols * c.elsize]
        axes = b"".join(struct.pack(f">{a.count}q", *a.values) for a in (c.x_axis, c.y_axis) if a is not None)
        c.data_hash = hashlib.sha256(raw + b"|" + axes + f"|{c.rows}x{c.cols}{c.dtype}".encode()).hexdigest()[:16]
        groups.setdefault(c.data_hash, []).append(c)
    for h, cs in groups.items():
        if len(cs) > 1:
            for c in cs:
                c.group = h
                others = ", ".join(f"0x{o.address:X}" for o in cs if o is not c)
                c.reasons.append(f"Zelfde inhoud ook op {others}: mogelijk een kopie (welke de computer gebruikt: onbekend)")
    by_type: dict[str, int] = {}
    for c in kept:
        k = f"{c.dtype} {'big-endian' if c.big_endian else 'little-endian'}" if c.elsize > 1 else c.dtype
        by_type[k] = by_type.get(k, 0) + 1
    dtypes = sorted(by_type.items(), key=lambda kv: -kv[1])
    summary = {"count": len(kept), "size": len(data),
               "by_confidence": {k: sum(1 for c in kept if c.confidence == k) for k in ("hoog", "middel", "laag")},
               "by_kind": {k: sum(1 for c in kept if c.kind == k) for k in ("2d", "1d")},
               "dtypes": [{"type": k, "count": v} for k, v in dtypes],
               "dominant": dtypes[0][0] if dtypes else "onbekend",
               "groups": sum(1 for cs in groups.values() if len(cs) > 1),
               "note": TXT_HONEST}
    return ScanResult(size=len(data), candidates=kept, summary=summary)


# ---------------------------------------------------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------------------------------------------------
def preview(data: bytes, c: Candidate) -> dict:
    flat = read_values(data, c.address, c.rows * c.cols, c.dtype, c.big_endian)
    if flat is None:
        raise MapFindError(_t("Deze kaart valt buiten het beeld."))
    return {"id": c.id, "raw": _matrix(flat, c.rows, c.cols, c.column_major),
            "x": list(c.x_axis.values) if c.x_axis else None, "y": list(c.y_axis.values) if c.y_axis else None,
            "candidate": c.to_json()}


# ---------------------------------------------------------------------------------------------------------------------
# Compare with the original
# ---------------------------------------------------------------------------------------------------------------------
def changed_regions(a: bytes, b: bytes, gap: int = 8, limit: int = MAX_REGIONS) -> tuple[list[tuple[int, int]], bool]:
    out: list[tuple[int, int]] = []
    n, chunk, i = len(a), 4096, 0
    while i < n:
        j = min(n, i + chunk)
        if a[i:j] != b[i:j]:
            k = i
            while k < j:
                if a[k] != b[k]:
                    s = k
                    while k < j and a[k] != b[k]:
                        k += 1
                    if out and s - out[-1][1] <= gap:
                        out[-1] = (out[-1][0], k)
                    else:
                        if len(out) >= limit:
                            return out, True
                        out.append((s, k))
                else:
                    k += 1
        i = j
    # a run that touched a chunk border is merged above (k == j then the next chunk continues with s - end == 0)
    return out, False


def _propose(data: bytes, start: int, end: int) -> Candidate:
    length = end - start
    options = []
    if length >= 2:
        s2 = start - (start % 2) if length % 2 else start
        n2 = (end - s2 + 1) // 2
        for big in (True, False):
            for dt in ("u16", "s16"):
                vals = read_values(data, s2, n2, dt, big)
                if vals:
                    options.append((smooth_score([vals]) if n2 > 1 else 0.5, dt, big, s2, n2))
    vals8 = read_values(data, start, length, "u8", True)
    options.append(((smooth_score([vals8]) if length > 1 else 0.5) - 0.05, "u8", True, start, length))
    s, dt, big, addr, n = max(options, key=lambda o: o[0])
    reasons = [f"Gewijzigd t.o.v. het origineel: {length} bytes vanaf 0x{start:X}",
               "Elementgrootte en bytevolgorde geschat uit de gladheid; geen assen gevonden"]
    if n == 1:
        c = Candidate(id=_cid("waarde", addr, dt, big, 1, 1), kind="waarde", address=addr, rows=1, cols=1, dtype=dt,
                      big_endian=big, score=0.5, confidence="laag", reasons=reasons + ["Losse waarde"], origin="vergelijken")
        return c
    flat = read_values(data, addr, n, dt, big) or []
    rows, cols, best = 1, n, s
    if n >= 8:
        for w in range(4, min(32, n // 2) + 1):
            if n % w:
                continue
            sc = smooth_score(_matrix(flat, n // w, w, False))
            if sc > best + 0.05:
                rows, cols, best = n // w, w, sc
    kind = "2d" if rows > 1 else "1d"
    return Candidate(id=_cid(kind, addr, dt, big, rows, cols), kind=kind, address=addr, rows=rows, cols=cols, dtype=dt,
                     big_endian=big, score=0.4 + 0.3 * best, confidence="laag", smoothness=best, reasons=reasons,
                     origin="vergelijken")


def compare(a: bytes, b: bytes, scan_a: ScanResult | None = None) -> dict:
    """Changed regions between the original `a` and the modified `b`, with overlapping candidates and raw proposals."""
    if len(a) != len(b):
        raise MapFindError(_t("De beelden zijn niet even groot ({v} en {v2} bytes); vergelijken kan alleen bij dezelfde software.", v=len(a), v2=len(b)))
    regions, truncated = changed_regions(a, b)
    cands = scan_a.candidates if scan_a else []
    out = []
    for s, e in regions:
        hits = [c.id for c in cands if c.span[0] < e and s < c.span[1]]
        item = {"start": s, "end": e, "size": e - s, "start_hex": f"0x{s:X}", "candidates": hits, "proposal": None}
        if not hits:
            p = _propose(b, s, e)
            if scan_a is not None:
                scan_a.extra[p.id] = p
            item["proposal"] = p.to_json()
        out.append(item)
    return {"regions": out, "truncated": truncated, "changed_bytes": sum(e - s for s, e in regions),
            "note": "Alleen bytes die verschillen; wat de wijziging doet weet AutoCAN niet."}


# ---------------------------------------------------------------------------------------------------------------------
# Export as AutoCAN JSON definition
# ---------------------------------------------------------------------------------------------------------------------
def _text(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def _axis_def(ax: FoundAxis | None, spec: dict, which: str) -> Axis | None:
    if ax is None:
        return None
    scale = _text(spec.get(f"{which}_scale"), 200) or "X"
    msg = validate_scale(scale, DataType(ax.dtype))
    if msg:
        raise MapFindError(_t("Schaal van de {which}-as: {msg}", which=which, msg=msg))
    return Axis(name=_text(spec.get(f"{which}_name"), 120) or ("Kolommen" if which == "x" else "Rijen"),
                unit=_text(spec.get(f"{which}_unit"), 40), address=ax.address, count=ax.count,
                dtype=DataType(ax.dtype), big_endian=ax.big_endian, scale=scale)


def build_tables(res: ScanResult, maps: list, *, human: bool) -> tuple[list[TableDef], list[str]]:
    if not isinstance(maps, list) or not maps:
        raise MapFindError(_t("Kies minstens één gevonden kaart en geef ze een naam."))
    if len(maps) > 2000:
        raise MapFindError(_t("Te veel kaarten in één keer (maximaal 2000)."))
    warnings: list[str] = []
    tables: list[TableDef] = []
    names: set[str] = set()
    for spec in maps:
        if not isinstance(spec, dict):
            raise MapFindError(_t("Elke kaart moet een object zijn met 'id' en 'name'."))
        c = res.get(str(spec.get("id", "")))
        if c is None:
            raise MapFindError(_t("Onbekende kaart {v}; zoek opnieuw.", v=repr(str(spec.get('id'))[:60])))
        name = _text(spec.get("name"), 120)
        if not name:
            raise MapFindError(_t("Geef de kaart op 0x{address} een naam.", address=format(c.address, "X")))
        if name.lower() in names:
            raise MapFindError(_t("De naam '{name}' komt twee keer voor.", name=name))
        names.add(name.lower())
        scale = _text(spec.get("scale"), 200) or "X"
        msg = validate_scale(scale, DataType(c.dtype))
        if msg:
            raise MapFindError(_t("Kaart '{name}': {msg}", name=name, msg=msg))
        role = spec.get("role")
        if role in ("", None):
            role = None
        elif role not in ROLES:
            raise MapFindError(_t("Kaart '{name}': onbekende rol {v}.", name=name, v=repr(str(role)[:30])))
        elif not human:
            warnings.append(f"Kaart '{name}': een rol geeft alleen een mens; de rol is weggelaten.")
            role = None
        t = TableDef(name=name, address=c.address, rows=c.rows, cols=c.cols, dtype=DataType(c.dtype),
                     big_endian=c.big_endian, scale=scale, unit=_text(spec.get("unit"), 40),
                     description=_text(spec.get("description"), 600) or f"Gevonden door AutoCAN-kaartzoeker ({c.id}).",
                     category="overig", role=role, x_axis=_axis_def(c.x_axis, spec, "x"),
                     y_axis=_axis_def(c.y_axis, spec, "y"), column_major=c.column_major, source_id=c.id)
        cat, forbidden = classify(t)
        if forbidden:
            raise MapFindError(_t("Kaart '{name}' valt onder een verboden categorie ({forbidden}). AutoCAN neemt die niet op in een definitie.", name=name, forbidden=forbidden))
        if cat != "overig":
            warnings.append(f"Kaart '{name}': AutoCAN leest de categorie '{cat}' af uit de naam.")
        tables.append(t)
    return tables, warnings


def export_def(image: CalImage, res: ScanResult, maps: list, *, human: bool, def_name: str = "",
               family: str | None = None) -> tuple[bytes, list[str]]:
    if res.size != image.size:
        raise MapFindError(_t("De zoekresultaten horen bij een ander beeld; zoek opnieuw."))
    tables, warnings = build_tables(res, maps, human=human)
    d = CalDef(id="", name=_text(def_name, 160) or f"Gevonden kaarten {image.label or image.id[:8]}".strip(), fmt="json",
               tables=tables, base_address=0, image_size=image.size, family=family)
    return to_json_def(d), warnings


__all__ = ["Candidate", "FoundAxis", "MapFindError", "ScanResult", "changed_regions", "compare", "export_def",
           "build_tables", "preview", "read_values", "roughness", "scan", "smooth_score"]
