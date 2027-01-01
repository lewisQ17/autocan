"""Measurement files and decoded recordings as logs of Tunen: import, merge two logs, find the time shift, write .ld and .vbo.

Everything becomes one table on one time axis (align.py) and goes through the normal log importer, so the column names, the units,
the checks and the report are those of every other imported log.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest
from ...tabletools.logtools import _safe_header, import_ecu_log, load
from ...tune.datalog import MAX_ROWS, Log, _units_of
from ...tune.logimport import MAX_IMPORT_COLUMNS, SYNONYMS, TIME_NAMES, _norm
from . import align, mdf, motec_ld, trackfiles

MAX_CELLS = 2_000_000
MAX_TABLE_BYTES = 64 * 1024 * 1024
MAX_IN_MEMORY = 64 * 1024 * 1024
_KNOWN = {n for group in SYNONYMS.values() for n in group}
SPEED_COLUMNS = ("speed", "gps_speed")


def choose(found: list[tuple[str, str]]) -> list[int]:
    """Which columns to keep when there are more than a log can hold: the ones AutoCAN knows by name go first."""
    order = sorted(range(len(found)), key=lambda i: (_norm(_safe_header(*found[i]))[0] not in _KNOWN, i))
    return sorted(order[:MAX_IMPORT_COLUMNS - 1])


def store(mgr: Any, groups: list[dict], filename: str, *, name: str = "", start: float = 0.0, notes: list[str] | None = None) -> dict:
    """Write measurements as a log. `groups` as in align.py."""
    names = [(n, u) for g in groups for n, u, _v in g["cols"]]
    keep = set(choose(names))
    k, kept = 0, []
    for g in groups:
        cols = []
        for c in g["cols"]:
            if k in keep:
                cols.append(c)
            k += 1
        if cols:
            kept.append({"t": g["t"], "cols": cols})
    warnings = list(notes or [])
    if len(names) > len(keep):
        warnings.append(_t("{n} kolommen weggelaten (hoogstens {max}); herkende kolommen gingen voor.", n=len(names) - len(keep),
                           max=MAX_IMPORT_COLUMNS - 1))
    got = align.table(kept, min(MAX_ROWS, MAX_CELLS // max(1, len(keep))))
    if len(got["t"]) < 2:
        raise BadRequest(_t("Er zijn te weinig metingen voor een log."))
    if got["step"] > 1:
        warnings.append(_t("Het bestand heeft meer metingen dan een log kan bewaren: één op de {n} is overgenomen.", n=got["step"]))
    used: dict[str, int] = {}
    heads = []
    for n, u, _v in got["cols"]:
        plain = "value of " + n if _norm(n)[0] in TIME_NAMES else n          # a second clock in the file is a value, not the time axis
        used[plain] = used.get(plain, 0) + 1
        heads.append(_cell(_safe_header(plain if used[plain] == 1 else f"{plain} {used[plain]}", u)))
    t0 = got["t"][0]
    rows = [",".join(["Time (s)", *heads])]
    for i, t in enumerate(got["t"]):
        rows.append(",".join([repr(round(t - t0, 6)), *["" if c[2][i] is None else repr(round(c[2][i], 7)) for c in got["cols"]]]))
    res = mgr.import_log("\n".join(rows) + "\n", filename, {"name": name or Path(filename).stem}, human=True,
                         started=start + t0 if start else None, max_bytes=MAX_TABLE_BYTES)
    return {**res, "warnings": [*warnings, *(res.get("warnings") or [])]}


def _cell(text: str) -> str:
    return '"' + text.replace('"', "'").replace("\n", " ").replace("\r", " ") + '"'


def import_file(mgr: Any, path: Path, filename: str, name: str = "") -> dict:
    """Any measurement file AutoCAN can read, as a log. The content decides, not the extension."""
    with open(path, "rb") as fh:
        head = fh.read(4096)
    if not head:
        raise BadRequest(_t("Kies een logbestand."))
    if mdf.is_mdf(head):
        got = mdf.read_signals(path, choose, MAX_ROWS)
        notes = got["notes"]
        if got["left_out"]:
            notes.append(_t("{n} signalen weggelaten (hoogstens {max}); herkende signalen gingen voor.", n=got["left_out"],
                            max=MAX_IMPORT_COLUMNS - 1))
        if got["texts"]:
            notes.append(_t("Bij {n} signalen hoort een tekst in plaats van een getal. Die staan als het ruwe getal in het log.", n=got["texts"]))
        return store(mgr, got["groups"], filename, name=name, start=got["start"], notes=notes)
    if path.stat().st_size > MAX_IN_MEMORY:
        raise BadRequest(_t("Het bestand is te groot."))
    data = path.read_bytes()
    if motec_ld.is_ld(head):
        got = motec_ld.parse(data)
        return store(mgr, got["groups"], filename, name=name, start=got["start"], notes=got["notes"])
    lower = filename.lower()
    if data[:5] == b"MLVLG" or lower.endswith((".mlg", ".msl")):
        return import_ecu_log(mgr, data, filename, name)
    if trackfiles.kind_of(data, filename):
        got = trackfiles.parse(data, filename)
        return store(mgr, trackfiles.as_groups(got), filename, name=name, start=got["start"], notes=got["notes"])
    if lower.endswith(".csv"):
        return mgr.import_log(data, filename, {"name": name or Path(filename).stem}, human=True)
    if lower.endswith((".txt", ".log")):
        return import_ecu_log(mgr, data, filename, name)
    raise BadRequest(_t("Dit logbestand herkennen we niet. AutoCAN leest MF4, MDF3, .ld, .msl, .mlg, VBO, GPX, NMEA en CSV."))


# ---- two logs ------------------------------------------------------------------------------------------------------------------
def _group(log: Log) -> dict:
    units = _units_of(log)
    return {"t": log.t, "cols": [(n, units.get(n, ""), log.cols[n]) for n in log.cols if log.col(n) is not None]}


def _start(log: Log) -> float | None:
    """When this log really started, when that is known."""
    info = log.meta.get("import")
    if isinstance(info, dict) and not info.get("start_known"):
        return None
    v = log.meta.get("started")
    return float(v) if isinstance(v, (int, float)) and v > 1e8 else None


def shift_of(a: Log, b: Log) -> dict:
    """How many seconds log b has to move to lie on log a: from both clocks, or from the speed in both."""
    sa, sb = _start(a), _start(b)
    by_clock = round(sb - sa, 1) if sa and sb and abs(sb - sa) < 86400 else None
    va = next((a.cols[c] for c in SPEED_COLUMNS if a.col(c) is not None), None)
    vb = next((b.cols[c] for c in SPEED_COLUMNS if b.col(c) is not None), None)
    out = {"clock": by_clock, "speed": None, "match": None}
    if va is None or vb is None:
        return out
    found = _best_shift(a.t, va, b.t, vb, by_clock)
    if found:
        out["speed"], out["match"] = round(found[0], 1), round(found[1], 3)
    return out


def _best_shift(ta: list[float], va: list, tb: list[float], vb: list, near: float | None = None) -> tuple[float, float] | None:
    """(shift, correlation) where two speed lines fit best. First in whole steps over everything, then finer around the best.
    Laps of the same length fit equally well one lap further: then the place closest to `near` (what the clocks say) counts."""
    step = max(1.0, ta[-1] / 1500, tb[-1] / 1500)
    need = 20

    def line(t: list[float], v: list, dt: float) -> list:
        return align.onto([i * dt for i in range(int(t[-1] / dt) + 1)], t, v)

    def fit(x: list, y: list, lag: int) -> float:
        n = sx = sy = sxx = syy = sxy = 0.0
        for i in range(max(0, lag), min(len(x), len(y) + lag)):
            p, q = x[i], y[i - lag]
            if p is None or q is None:
                continue
            n += 1
            sx += p
            sy += q
            sxx += p * p
            syy += q * q
            sxy += p * q
        den = (n * sxx - sx * sx) * (n * syy - sy * sy)
        if n < need or n < 0.3 * min(len(x), len(y)) or den <= 0:
            return -1.0
        return (n * sxy - sx * sy) / math.sqrt(den)

    x, y = line(ta, va, step), line(tb, vb, step)
    lags = range(-len(y) + need, len(x) - need)
    scores = {k: fit(x, y, k) for k in lags}
    # the best few places: on a circuit one lap further looks almost as good in whole steps
    tops = sorted((k for k in lags if scores[k] >= 0.6 and scores[k] >= max(scores.get(k - 1, -1), scores.get(k + 1, -1))),
                  key=scores.__getitem__, reverse=True)
    good = [k for k in tops if scores[k] >= scores[tops[0]] - 0.05]
    tops = [*tops[:6], *sorted(good, key=lambda k: abs(k * step - (near or 0.0)))[:2]]
    fine = step / 10
    x, y = line(ta, va, fine), line(tb, vb, fine)
    found = []
    for k in tops:
        centre = round(k * step / fine)
        first = max(0, centre)                                    # the fine search needs only a part of a long drive
        part = x[first:first + 6000]
        found.append(max((fit(part, y, j - first), j) for j in range(centre - 12, centre + 13)))
    top = max(found, default=(-1.0, 0))[0]
    score, shift = min((f for f in found if f[0] >= top - (0.0005 if near is None else 0.01)), key=lambda f: abs(f[1] * fine - (near or 0.0)), default=(-1.0, 0))
    return (shift * fine, score) if score >= 0.8 else None


def merge(mgr: Any, a_id: Any, b_id: Any, shift: float, name: str = "") -> dict:
    """One log with the columns of both; log b moves `shift` seconds."""
    if a_id == b_id:
        raise BadRequest(_t("Kies twee verschillende logs."))
    a, b = load(mgr, a_id), load(mgr, b_id)
    ga, gb = _group(a), _group(b)
    taken = {c[0] for c in ga["cols"]}
    gb = {"t": [x + shift for x in gb["t"]], "cols": [(f"{n} 2" if n in taken else n, u, v) for n, u, v in gb["cols"]]}
    lo, hi = a.t[0], a.t[-1]
    if gb["t"][-1] < lo or gb["t"][0] > hi:
        raise BadRequest(_t("Met deze verschuiving overlappen de twee logs elkaar nergens."))
    return store(mgr, [ga, gb], f"{a.name} + {b.name}", name=name or f"{a.name} + {b.name}"[:80], start=_start(a) or 0.0)


# ---- writing ---------------------------------------------------------------------------------------------------------------------
def even(t: list[float], cols: list[tuple[str, str, list]], rate: float) -> tuple[list[float], list[tuple[str, str, list]]]:
    """On a regular clock of `rate` per second, for formats that only know a start and a rate."""
    n = int((t[-1] - t[0]) * rate) + 1
    axis = [t[0] + i / rate for i in range(n)]
    hold = align.hold_of(t)
    return [i / rate for i in range(n)], [(name, unit, align.onto(axis, t, v, hold)) for name, unit, v in cols]


def rate_of(t: list[float], most: float = 100.0) -> float:
    p = align.period(t)
    return float(max(1, min(most, round(1 / p)))) if p > 0 else 1.0


def log_ld(log: Log) -> bytes:
    g = _group(log)
    rate = rate_of(g["t"])
    if (g["t"][-1] - g["t"][0]) * rate * max(1, len(g["cols"])) > motec_ld.MAX_SAMPLES:
        raise BadRequest(_t("Dit log is te groot voor een .ld-bestand."))
    t, cols = even(g["t"], g["cols"], rate)
    data, _left = motec_ld.write(t, cols, start=log.meta.get("started") or 0.0, rate=rate, comment=f"AutoCAN: {log.name}")
    return data


def laps_ld(fixes: list[dict], session: dict | None, vehicle: str = "") -> bytes:
    fx = sorted((f for f in fixes if isinstance(f.get("t"), (int, float))), key=lambda f: f["t"])
    if len(fx) < 2:
        raise BadRequest(_t("Er is geen route bewaard, dus er is niets om op te slaan."))
    t0 = fx[0]["t"]
    t = [f["t"] - t0 for f in fx]
    cols = [("GPS Latitude", "deg", [f["lat"] for f in fx]), ("GPS Longitude", "deg", [f["lon"] for f in fx]),
            ("Ground Speed", "km/h", [None if f.get("spd") is None else f["spd"] * 3.6 for f in fx])]
    rate = rate_of(t, 50.0)
    axis, cols = even(t, cols, rate)
    passed = [x["t"] - t0 for x in (session or {}).get("laps", []) if isinstance(x.get("t"), (int, float))]
    if session and isinstance(session.get("timed_from"), (int, float)):
        passed.insert(0, session["timed_from"] - t0)
        cols.append(("Lap Number", "", [float(sum(1 for p in passed if p <= x)) for x in axis]))
    line = (session or {}).get("line") or {}
    data, _left = motec_ld.write(axis, cols, start=t0, rate=rate, vehicle=vehicle, venue=line.get("name") or "", comment="AutoCAN")
    return data
