"""Measurements with their own clocks on one time axis: for logs, formulas, exports and merging two logs.

A group is {"t": times, "cols": [(name, unit, values)]}. The axis is that of the busiest group. Another signal keeps its last
value until the next one, but never longer than `hold` (a few of its own periods): after that it is unknown, not repeated.
"""
from __future__ import annotations

import statistics
from typing import Any, Iterable

HOLD_MIN = 0.5
HOLD_PERIODS = 3.0


def period(t: list[float]) -> float:
    gaps = [b - a for a, b in zip(t[:2000], t[1:2001]) if b > a]
    return statistics.median(gaps) if gaps else 0.0


def hold_of(t: list[float]) -> float:
    return max(HOLD_MIN, HOLD_PERIODS * period(t))


def ordered(t: list[float], cols: list[list]) -> tuple[list[float], list[list]]:
    """Sorted by time, one row per moment."""
    if all(a < b for a, b in zip(t, t[1:])):
        return t, cols
    order = sorted(range(len(t)), key=t.__getitem__)
    keep = [i for k, i in enumerate(order) if k == 0 or t[i] > t[order[k - 1]]]
    return [t[i] for i in keep], [[c[i] for i in keep] for c in cols]


def onto(axis: Iterable[float], t: list[float], v: list, hold: float | None = None) -> list:
    """The value known at every moment of `axis` (sorted): the last one at or before it, None when that is too old."""
    hold = hold_of(t) if hold is None else hold
    out, j, n = [], -1, len(t)
    for x in axis:
        while j + 1 < n and t[j + 1] <= x + 1e-9:
            j += 1
        out.append(v[j] if j >= 0 and x - t[j] <= hold else None)
    return out


def table(groups: list[dict], max_rows: int) -> dict[str, Any]:
    """{"t", "cols": [(name, unit, values)], "step"}: every group on the axis of the busiest one, thinned to max_rows."""
    ready = []
    for g in groups:
        t, cols = ordered(g["t"], [c[2] for c in g["cols"]])
        ready.append((t, [(n, u, v) for (n, u, _old), v in zip(g["cols"], cols)]))
    if not ready:
        return {"t": [], "cols": [], "step": 1}
    axis = max((t for t, _c in ready), key=len)
    step = max(1, -(-len(axis) // max_rows))
    axis = axis[::step]
    out = []
    for t, cols in ready:
        hold = hold_of(t)
        out += [(n, u, onto(axis, t, v, hold)) for n, u, v in cols]
    return {"t": axis, "cols": out, "step": step}
