"""The drive battery of an electric or hybrid car: cells compared with each other, at rest and while it delivers power.

A battery is as good as its weakest cell. At rest the cells should be almost equal; a cell with a high inner resistance only shows under load,
because it then drops further than the others. The limits are workshop rules of thumb (the make's own limits are not public) and the screen says so:
- lithium cells: up to 0,05 V apart at rest is ordinary, from 0,10 V on a cell is clearly behind;
- blocks of cells (older hybrids): up to 1 % apart is ordinary, from 2 % on (0,3 V on a block of 15 V) a block is weak;
- a cell that drops at least half further than the middle one under load has a higher resistance.
Near empty and near full the cells always drift apart, so there no verdict is given about the difference.
"""
from __future__ import annotations

import asyncio
import statistics
import time
from typing import Any

from ...extras.common import nl
from ...i18n import t as _t
from ...session.errors import BadRequest
from . import read

RANK = {"goed": 0, "let op": 1, "slecht": 2}
REST_A = 10.0                   # more current than this is not "at rest"
LOAD_A = 25.0                   # less than this says nothing about resistance
LOAD_S = 45.0
SOC_OK = (15.0, 92.0)
MIN_CELLS = 4
TEMP_SPREAD = 10.0
SWEEP_DRIFT_A = 8.0             # the current may change this much while the cells are read one after the other


def summary(values: list[read.Value], extra: dict[str, float]) -> dict:
    """One reading: the whole battery and its cells. What the car did not give is None or empty."""
    def get(role: str, tol: float) -> float | None:
        v = read.one(values, role, tol)
        return round(v.value, 3) if v else extra.get(role)
    cells = read.numbered(values, "cell", 0.06)
    small = {n: v for n, v in cells.items() if v.value < 4.7}
    block = len(small) < MIN_CELLS <= len(cells)
    use = cells if block else small
    temps = read.numbered(values, "temp", 5)
    lo, hi = get("cell_min", 0.06), get("cell_max", 0.06)
    return {"soh": get("soh", 5), "soc": get("soc", 8), "volt": get("pack_v", 15), "amp": get("pack_a", 15), "block": block,
            "cells": {n: round(v.value, 3) for n, v in sorted(use.items(), key=lambda x: [int(p) if p.isdigit() else 0 for p in x[0].split(".")])},
            "step": round(max((v.step for v in use.values()), default=0.0), 4), "sure": bool(use) and all(v.sure for v in use.values()),
            "min": lo, "max": hi, "temps": {n: round(v.value, 1) for n, v in temps.items()},
            "temp_min": get("temp_min", 5), "temp_max": get("temp_max", 5)}


def spread(r: dict) -> float | None:
    v = list(r["cells"].values())
    if len(v) >= MIN_CELLS:
        return round(max(v) - min(v), 3)
    return round(r["max"] - r["min"], 3) if r.get("max") is not None and r.get("min") is not None and r["max"] >= r["min"] else None


def judge(rest: dict | None, load: dict | None, soh: float | None = None) -> dict:
    """{verdict, parts, missing}: each part is one plain sentence with its own verdict; `missing` says what a better answer needs."""
    parts: list[dict] = []
    missing: list[str] = []

    def add(pid: str, verdict: str | None, text: str) -> None:
        parts.append({"id": pid, "verdict": verdict, "text": text})
    soh = next((x for x in (soh, (rest or {}).get("soh"), (load or {}).get("soh")) if x is not None), None)
    if soh is not None:
        v = "slecht" if soh < 70 else "let op" if soh < 80 else "goed"
        add("soh", v, _t("Volgens de auto heeft de accu nog {v} van zijn inhoud.", v=nl(soh, 0, "%")) + " " +
            (_t("Onder 70 % valt een accu bij veel merken onder de garantie.") if v == "slecht" else _t("De accu is merkbaar versleten.") if v == "let op" else _t("Dat is goed.")))
    else:
        missing.append(_t("De auto geeft niet door hoeveel van de inhoud nog over is."))
    if rest is None:
        missing.append(_t("Er is nog geen meting in rust. Zet de auto stil met de verwarming uit en meet."))
    elif (d := spread(rest)) is None:
        missing.append(_t("Voor dit model kent AutoCAN geen spanning per cel, of de auto gaf ze niet."))
    else:
        _rest_part(rest, d, add, missing)
    if load is None:
        missing.append(_t("Er is nog geen meting onder belasting. Die toont cellen die pas inzakken als de accu moet werken."))
    elif rest is not None:
        _load_part(rest, load, add, missing)
    temps = list((rest or load or {}).get("temps", {}).values()) + [x for k in ("temp_min", "temp_max") if (x := (rest or load or {}).get(k)) is not None]
    if len(temps) >= 2:
        d = max(temps) - min(temps)
        add("temp", "let op" if d > TEMP_SPREAD else "goed", _t("De temperatuur in de accu loopt van {a} tot {b}.", a=nl(min(temps), 0, "°C"), b=nl(max(temps), 0, "°C")) +
            (" " + _t("Dat verschil is groot: kijk of de koeling van de accu werkt.") if d > TEMP_SPREAD else ""))
    ranks = [RANK[p["verdict"]] for p in parts if p["verdict"] and p["id"] != "temp"]
    return {"verdict": ("goed", "let op", "slecht")[max(RANK[p["verdict"]] for p in parts if p["verdict"])] if ranks else "onbekend", "parts": parts, "missing": missing}


def _rest_part(rest: dict, d: float, add: Any, missing: list[str]) -> None:
    amp, soc = rest["amp"], rest["soc"]
    unit = _t("blokken") if rest["block"] else _t("cellen")
    said = _t("In rust liggen de {u} {v} uit elkaar.", u=unit, v=nl(d * 1000, 0, "mV") if d < 1 else nl(d, 2, "V"))
    if amp is not None and abs(amp) > REST_A:
        add("rest", None, said)
        missing.append(_t("Er liep {a} tijdens de meting, dus dit is geen rust. Zet verbruikers uit en meet opnieuw.", a=nl(abs(amp), 0, "A")))
        return
    if soc is not None and not SOC_OK[0] <= soc <= SOC_OK[1]:
        add("rest", None, said)
        missing.append(_t("De accu is bijna leeg of bijna vol. Dan verschillen cellen altijd meer. Meet opnieuw tussen 20 en 90 %."))
        return
    v = list(rest["cells"].values())
    mid = statistics.median(v) if v else (rest["min"] + rest["max"]) / 2
    warn, bad = (0.01 * mid, 0.02 * mid) if rest["block"] else (0.05, 0.10)
    # one step of the meter can be all there is between two equal cells
    verdict = "slecht" if d - rest["step"] >= bad else "let op" if d - rest["step"] > warn else "goed"
    low = min(rest["cells"], key=rest["cells"].get) if rest["cells"] else None
    behind = low is not None and mid - rest["cells"][low] > 0.6 * d
    add("rest", verdict, said + " " + (_t("Dat is gewoon.") if verdict == "goed" else
        _t("Dat is te veel.") if verdict == "slecht" else _t("Dat is meer dan gewoon. Meet over enkele weken opnieuw.")) +
        (" " + _t("Nummer {n} blijft achter bij de rest.", n=low) if behind and verdict != "goed" else ""))


def _load_part(rest: dict, load: dict, add: Any, missing: list[str]) -> None:
    amp = load["amp"]
    both = [n for n in rest["cells"] if n in load["cells"]]
    drop = {n: rest["cells"][n] - load["cells"][n] for n in both}
    if amp is not None and abs(amp) < LOAD_A:
        missing.append(_t("Onder belasting liep er maar {a}. Trek wat harder op tijdens de meting (minstens {m}).", a=nl(abs(amp), 0, "A"), m=nl(LOAD_A, 0, "A")))
        return
    lost = [n for n in rest["cells"] if n not in load["cells"]] if len(both) >= MIN_CELLS else []
    if 0 < len(lost) <= 3:                                  # a reading that is far out of range is dropped: at rest this cell did answer
        add("load_lost", "let op", _t("Nummer {n} gaf onder belasting geen geloofwaardige spanning meer. Meet opnieuw.", n=", ".join(lost)))
    if len(both) >= MIN_CELLS:
        mid = statistics.median(drop.values())
        if mid <= 0:
            missing.append(_t("De spanning zakte niet tijdens de meting onder belasting. Werd de auto geladen of remde hij?"))
            return
        worst = max(drop, key=drop.get)
        more = drop[worst] - mid
        step = max(rest["step"], load["step"])
        sag = drop[worst] / mid
        clear = more >= max(2 * step, 0.03 if not rest["block"] else 0.01 * statistics.median(rest["cells"].values()))
        verdict = "goed" if not clear or sag < 1.5 else "slecht" if sag >= 2.5 else "let op"
        text = _t("Onder belasting ({a}) zakken de cellen {v}.", a=nl(abs(amp), 0, "A") if amp is not None else _t("stroom onbekend"), v=nl(mid * 1000, 0, "mV"))
        add("load", verdict, text + " " + (_t("Ze zakken ongeveer even diep: geen zwakke cel te zien.") if verdict == "goed" else
            _t("Nummer {n} zakt {x} keer zo diep: die cel heeft een hogere inwendige weerstand.", n=worst, x=nl(sag, 1))))
        return
    a, b = spread(rest), spread(load)
    if a is None or b is None:
        return
    grow = b - a - max(rest["step"], load["step"])
    verdict = "slecht" if grow >= 0.15 else "let op" if grow >= 0.06 else "goed"
    add("load", verdict, _t("Onder belasting groeit het verschil tussen de hoogste en de laagste cel van {a} naar {b}.", a=nl(a * 1000, 0, "mV"), b=nl(b * 1000, 0, "mV")) +
        ("" if verdict == "goed" else " " + _t("Minstens een cel zakt dieper weg dan de rest.")))


def _work(r: dict, first: dict) -> float:
    """How hard the battery works in this reading: the current, or without it how far the voltage dropped. Charging and braking count as nothing."""
    sag = (first["volt"] or 0) - r["volt"] if first["volt"] and r["volt"] else (first["min"] or 0) - r["min"] if first["min"] and r["min"] else None
    if sag is not None and sag < 0:
        return 0.0
    return abs(r["amp"]) if r["amp"] is not None else sag or 0.0


# ---- reading ------------------------------------------------------------------------------------------------------------------------------
async def measure(session: Any, job: Any, phase: str, done: list | None = None, seconds: float = LOAD_S) -> dict:
    """phase "rest": one round. phase "load": keep reading for a while and keep the moment with the most current."""
    if phase not in ("rest", "load"):
        raise BadRequest(_t("Kies een meting in rust of onder belasting."))
    todo = [(c, h) for c, h in (done or [])] or read.wanted(session.vehicles.profile(), "ev", known=(session.vehicles.probe_result() or {}).get("commands"))
    extra = await read.standard(session, (0x9A, 0x5B, 0xB2))
    extra = {**extra, "soh": extra.get("hv_battery_health"), "soc": extra.get("hybrid_batt_life")}
    rd = read.Reader(session, lambda p, text: job.update(p * (0.9 if phase == "rest" else 0.15), text))
    first = summary(await rd.ask(todo), extra)
    if phase == "rest" or not rd.answered:
        return {**first, "t": time.time(), "answered": rd.answered, "truncated": rd.truncated}
    # cells of cars that put them in a few answers are read again every time; else only the whole battery and the extremes
    whole = [x for x in rd.answered if any(f.role in ("pack_a", "cell_min", "cell_max", "pack_v") for _, f in x[1])]
    again = rd.answered if len(rd.answered) <= 12 else whole
    best, t0 = first, time.monotonic()
    while (el := time.monotonic() - t0) < seconds:
        job.update(0.15 + 0.85 * el / seconds, _t("Trek nu stevig op of zet de verwarming op vol. Hoogste stroom tot nu: {a}.", a=nl(abs(best["amp"] or 0), 0, "A")))
        now = summary(await read.Reader(session).ask(again), extra)
        after = summary(await read.Reader(session).ask(whole), {}) if whole and len(again) > len(whole) else now
        steady = now["amp"] is None or after["amp"] is None or abs(now["amp"] - after["amp"]) <= SWEEP_DRIFT_A
        if steady and _work(now, first) > _work(best, first):
            best = now
        await asyncio.sleep(0.2)
    return {**best, "t": time.time(), "answered": rd.answered, "truncated": rd.truncated}
