"""Log data in the axes of a table (histogram), and the fuel/air correction proposal.

A measurement belongs to the nearest axis point; further than half a step beyond the first or last point it is left out.
The correction is only a proposal: it goes through the normal check and apply (profile limits, stock image, forbidden
tables). Nothing here has been tried on a real engine.
"""
from __future__ import annotations

import bisect
import math

from ..i18n import t as _t
from ..session.errors import BadRequest
from ..tune.datalog import DatalogError, Log, parse_where
from ..tune.policy import classify
from ..tune.tables import TableError, read_table

_OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
        "==": lambda a, b: a == b, "!=": lambda a, b: a != b}
LAMBDA_VALID = (0.5, 1.6)
MAX_CORRECTION_PCT = 25.0


def nearest(axis: list[float], v: float) -> int | None:
    """Index of the axis point for v, or None when v is more than half a step outside the axis."""
    if not axis or v is None:
        return None
    n = len(axis)
    if n == 1:
        return 0
    rev = axis[-1] < axis[0]
    a = axis[::-1] if rev else axis
    if v < a[0] - (a[1] - a[0]) / 2 or v > a[-1] + (a[-1] - a[-2]) / 2:
        return None
    i = bisect.bisect_left(a, v)
    if i >= n:
        i = n - 1
    elif i > 0 and v - a[i - 1] <= a[i] - v:
        i -= 1
    return n - 1 - i if rev else i


def _col(log: Log, name, what: str) -> list:
    if not isinstance(name, str) or name not in log.cols:
        raise BadRequest(_t("Kies voor {what} een kolom die in deze log staat.", what=what))
    return log.cols[name]


def filtered(log: Log, where) -> list[int]:
    try:
        conds = parse_where(where)
    except DatalogError as e:
        raise BadRequest(str(e)) from None
    for c, _o, _v in conds:
        _col(log, c, _t("het filter"))
    return [i for i in range(len(log.t))
            if all(log.cols[c][i] is not None and _OPS[o](log.cols[c][i], v) for c, o, v in conds)]


def axis_list(raw, what: str) -> list[float]:
    ok = isinstance(raw, list) and 1 <= len(raw) <= 256 and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in raw)
    if not ok:
        raise BadRequest(_t("{what}: geef 1 tot 256 getallen.", what=what))
    vals = [float(v) for v in raw]
    steps = [b - a for a, b in zip(vals, vals[1:])]
    if not (all(s > 0 for s in steps) or all(s < 0 for s in steps)):
        raise BadRequest(_t("{what}: de waarden moeten oplopen of aflopen.", what=what))
    return vals


def histogram(log: Log, x: str, y: str | None, z: str, xs: list[float], ys: list[float] | None, where=None) -> dict:
    xc, zc = _col(log, x, "X"), _col(log, z, _t("de waarde"))
    yc = _col(log, y, "Y") if ys and len(ys) > 1 else None
    rows = len(ys) if yc is not None else 1
    cells: list[list[list[float]]] = [[[] for _ in xs] for _ in range(rows)]
    outside = used = 0
    for i in filtered(log, where):
        if xc[i] is None or zc[i] is None or (yc is not None and yc[i] is None):
            continue
        c = nearest(xs, xc[i])
        r = nearest(ys, yc[i]) if yc is not None else 0
        if c is None or r is None:
            outside += 1
            continue
        cells[r][c].append(zc[i])
        used += 1

    def grid(f):
        return [[f(v) if v else None for v in row] for row in cells]
    return {"x": xs, "y": ys if yc is not None else None, "mean": grid(lambda v: round(sum(v) / len(v), 4)),
            "min": grid(min), "max": grid(max), "count": [[len(v) for v in row] for row in cells],
            "used": used, "outside": outside, "total": len(log.t)}


def table_axes(mgr, image_id, def_id, name):
    img, d = mgr._pair(image_id, def_id)
    t = next((t for t in d.tables if t.name == name), None)
    if t is None:
        raise BadRequest(_t("Deze tabel staat niet in de definitie."))
    try:
        tv = read_table(img, t)
    except TableError as e:
        raise BadRequest(str(e)) from None
    return t, tv


def _rate(log: Log, col: list, i: int) -> float | None:
    """Change per second against the previous sample; unknown when either is unknown."""
    if i == 0 or col[i] is None or col[i - 1] is None or log.t[i] <= log.t[i - 1]:
        return None
    return abs(col[i] - col[i - 1]) / (log.t[i] - log.t[i - 1])


def _setting(cfg: dict, key: str, default, lo: float, hi: float):
    v = cfg.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise BadRequest(_t("{key}: kies een getal van {lo} tot {hi}.", key=key, lo=lo, hi=hi))
    return float(v)


def correction(mgr, log: Log, cfg: dict) -> dict:
    t, tv = table_axes(mgr, cfg.get("image"), cfg.get("def"), cfg.get("table"))
    category, forbidden = classify(t)
    if forbidden:
        raise BadRequest(_t("'{n}' is verboden terrein en blijft alleen-lezen: {forbidden}", n=t.name, forbidden=forbidden))
    if category not in ("brandstof", "lucht_turbo", "overig"):
        raise BadRequest(_t("Dit is geen brandstof- of luchttabel; een lambdacorrectie hoort daar niet op."))
    if tv.x is None or (t.rows > 1 and tv.y is None):
        raise BadRequest(_t("Deze tabel heeft geen assen; zonder assen weet AutoCAN niet bij welke cel een meting hoort."))
    measured = _col(log, cfg.get("measured"), _t("gemeten lambda"))
    target = cfg.get("target")
    if isinstance(target, str):
        targets = _col(log, target, _t("gewenste lambda"))
    elif isinstance(target, (int, float)) and not isinstance(target, bool) and LAMBDA_VALID[0] <= target <= LAMBDA_VALID[1]:
        targets = [float(target)] * len(log.t)
    else:
        raise BadRequest(_t("Kies als gewenste lambda een kolom of een getal van 0,5 tot 1,6."))
    min_hits = int(_setting(cfg, "min_hits", 20, 1, 10000) or 20)
    max_pct = _setting(cfg, "max_pct", 8, 0.5, MAX_CORRECTION_PCT) or 8.0
    strength = _setting(cfg, "strength", 1.0, 0.1, 1.0) or 1.0
    warm = _setting(cfg, "warm_c", 70, -40, 130)
    rpm_rate = _setting(cfg, "steady_rpm", 300, 10, 100000)
    load_rate = _setting(cfg, "steady_load", 10, 1, 100000)
    coolant = _col(log, "coolant", _t("het warm-filter (koelvloeistof)")) if warm is not None else None
    rpm = _col(log, "rpm", _t("het rustig-filter (toerental)")) if rpm_rate is not None else None
    pedal = next((log.col(c) for c in ("pedal", "throttle", "load") if log.col(c) is not None), None)
    notes = []
    if load_rate is not None and pedal is None:
        notes.append(_t("Geen gaspedaal, gasklep of belasting in deze log: alleen het toerental bewaakt of je rustig reed."))
    trims = [log.col(c) for c in ("stft", "ltft") if log.col(c) is not None] if cfg.get("trims", True) else []
    xc = _col(log, cfg.get("x"), "X")
    yc = _col(log, cfg.get("y"), "Y") if t.rows > 1 else None
    cells: dict[tuple[int, int], list[float]] = {}
    rejected = {"filter": 0, "cold": 0, "moving": 0, "sensor": 0, "outside": 0}
    keep = filtered(log, cfg.get("where"))
    rejected["filter"] = len(log.t) - len(keep)
    for i in keep:
        if coolant is not None and (coolant[i] is None or coolant[i] < warm):
            rejected["cold"] += 1
            continue
        if rpm is not None:
            r = _rate(log, rpm, i)
            p = _rate(log, pedal, i) if pedal is not None and load_rate is not None else 0.0
            if r is None or r > rpm_rate or p is None or (load_rate is not None and p > load_rate):
                rejected["moving"] += 1
                continue
        m, want = measured[i], targets[i]
        tr = [c[i] for c in trims]
        if m is None or want is None or None in tr or not all(LAMBDA_VALID[0] <= v <= LAMBDA_VALID[1] for v in (m, want)):
            rejected["sensor"] += 1
            continue
        c = nearest(tv.x, xc[i]) if xc[i] is not None else None
        r = 0 if yc is None else (nearest(tv.y, yc[i]) if yc[i] is not None else None)
        if c is None or r is None:
            rejected["outside"] += 1
            continue
        cells.setdefault((r, c), []).append(m / want * (1 + sum(tr) / 100.0))
    count = [[len(cells.get((r, c), [])) for c in range(t.cols)] for r in range(t.rows)]
    edits, pct, limited = [], [[None] * t.cols for _ in range(t.rows)], 0
    for (r, c), vals in sorted(cells.items()):
        if len(vals) < min_hits:
            continue
        change = (sum(vals) / len(vals) - 1.0) * strength * 100.0
        if abs(change) > max_pct:
            change = math.copysign(max_pct, change)
            limited += 1
        pct[r][c] = round(change, 2)
        old = tv.values[r][c]
        new = old * (1 + change / 100.0)
        if abs(change) >= 0.5 and old != 0:
            edits.append({"table": t.name, "row": r, "col": c, "value": round(new, 4),
                          "reason": _t("Lambdacorrectie uit log {log}: {n} metingen, {p} %", log=log.name, n=len(vals),
                                       p=f"{change:+.1f}")})
    return {"table": t.name, "unit": t.unit, "x": tv.x, "y": tv.y, "values": tv.values, "count": count, "pct": pct,
            "edits": edits, "rejected": rejected, "used": sum(map(len, cells.values())), "total": len(log.t),
            "limited": limited, "min_hits": min_hits, "trims": bool(trims), "notes": notes,
            "warning": None if category == "brandstof" else _t(
                "AutoCAN weet niet of dit een brandstoftabel is. Controleer dat een hogere waarde echt meer brandstof geeft.")}
