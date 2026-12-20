"""Give a found field a meaning by comparing it with live OBD values. Pure functions.

Method from ACTT / LibreCAN as summed up in docs/research/datasources.md section 9: Pearson correlation on 1 Hz resampled
data, then a linear fit raw -> physical for scale and offset. A small lag search covers the delay of OBD polling.

Own addition: two values that only drift (a warming engine and an odometer) correlate without having anything to do with
each other. So a value with real dynamics must also match in its second-by-second changes, and a slow one (coolant) is
at best reported as "mogelijk", with low confidence.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

BIN_S = 1.0
MIN_BINS = 20
MIN_R2 = 0.90
MIN_DIFF_R = 0.3
PREFILTER_R = 0.7
MAX_LAG_BINS = 2
TENTATIVE_CONF = 0.5


@dataclass(frozen=True, slots=True)
class Reference:
    key: str            # SignalBus key
    label_nl: str
    unit: str
    min_span: float     # the value must move at least this much in the window to say anything
    slow: bool = False  # no useful second-by-second changes


REFERENCES: dict[str, Reference] = {r.key: r for r in (
    Reference("speed", "snelheid", "km/h", 5.0),
    Reference("rpm", "toerental", "rpm", 200.0),
    Reference("pedal_d", "gaspedaal", "%", 5.0),
    Reference("pedal_rel", "gaspedaal", "%", 5.0),
    Reference("afgeleid.gaspedaal", "gaspedaal", "%", 5.0),
    Reference("throttle", "gasklep", "%", 5.0),
    Reference("coolant_temp", "koelvloeistof", "°C", 5.0, slow=True),
)}


@dataclass(frozen=True, slots=True)
class Match:
    key: str
    label_nl: str
    unit: str
    scale: float
    offset: float
    r2: float
    n: int
    lag: int
    tentative: bool
    confidence: float


def bins(series: list[tuple[float, float]], width: float = BIN_S) -> dict[int, float]:
    """Mean value per time bin."""
    sums: dict[int, list[float]] = {}
    for t, v in series:
        slot = sums.setdefault(int(t // width), [0.0, 0.0])
        slot[0] += v
        slot[1] += 1
    return {k: s[0] / s[1] for k, s in sums.items()}


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = syy = sxy = 0.0
    for x, y in zip(xs, ys):
        dx, dy = x - mx, y - my
        sxx += dx * dx
        syy += dy * dy
        sxy += dx * dy
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float] | None:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    scale = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return scale, my - scale * mx


def _diff_r(xs: list[float], ys: list[float]) -> float | None:
    return pearson([b - a for a, b in zip(xs, xs[1:])], [b - a for a, b in zip(ys, ys[1:])])


def _aligned(field: dict[int, float], ref: dict[int, float], lag: int) -> tuple[list[float], list[float]]:
    xs, ys = [], []
    for k in sorted(field):
        y = ref.get(k + lag)
        if y is not None:
            xs.append(field[k])
            ys.append(y)
    return xs, ys


def match_reference(field: dict[int, float], ref_bins: dict[int, float], ref: Reference) -> Match | None:
    xs, ys = _aligned(field, ref_bins, 0)
    if len(xs) < MIN_BINS or max(ys) - min(ys) < ref.min_span or max(xs) == min(xs):
        return None
    r0 = pearson(xs, ys)
    best: tuple[float, int] | None = (r0, 0) if r0 is not None else None
    if r0 is None or abs(r0) < PREFILTER_R:
        return None
    for lag in range(-MAX_LAG_BINS, MAX_LAG_BINS + 1):
        if lag == 0:
            continue
        lx, ly = _aligned(field, ref_bins, lag)
        if len(lx) < MIN_BINS:
            continue
        r = pearson(lx, ly)
        if r is not None and (best is None or abs(r) > abs(best[0])):
            best = (r, lag)
    assert best is not None
    r, lag = best
    r2 = r * r
    if r2 < MIN_R2:
        return None
    xs, ys = _aligned(field, ref_bins, lag)
    tentative = ref.slow
    if not ref.slow:
        d = _diff_r(xs, ys)
        if d is None or abs(d) < MIN_DIFF_R:
            return None
    fit = linear_fit(xs, ys)
    if fit is None:
        return None
    n = len(xs)
    conf = min(0.95, r2 * (1.0 - 1.0 / math.sqrt(n)))
    if tentative:
        conf = min(conf, TENTATIVE_CONF)
    return Match(ref.key, ref.label_nl, ref.unit, float(f"{fit[0]:.6g}"), float(f"{fit[1]:.6g}"), round(r2, 4), n, lag, tentative, round(conf, 2))


def reference_bins(refs: dict[str, list[tuple[float, float]]]) -> dict[str, dict[int, float]]:
    return {k: bins(s) for k, s in refs.items() if k in REFERENCES and len(s) >= MIN_BINS}


def best_match(field_series: list[tuple[float, float]], refs: dict[str, list[tuple[float, float]]]) -> Match | None:
    return best_match_bins(field_series, reference_bins(refs))


def best_match_bins(field_series: list[tuple[float, float]], ref_bins: dict[str, dict[int, float]]) -> Match | None:
    """The reference this field follows best, or None. An unmatched field stays unknown."""
    if len(field_series) < MIN_BINS:
        return None
    field = bins(field_series)
    if len(field) < MIN_BINS:
        return None
    best: Match | None = None
    for key, rb in ref_bins.items():
        m = match_reference(field, rb, REFERENCES[key])
        if m is None:
            continue
        if best is None or (m.tentative, -m.r2) < (best.tentative, -best.r2):
            best = m
    return best
