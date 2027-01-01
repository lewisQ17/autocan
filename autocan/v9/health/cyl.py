"""Cylinders compared with each other: what the engine computer counted (mode 06), what it corrects per cylinder, and how evenly the engine idles.

Mode 06 (SAE J1979): monitor A2 is cylinder 1, A3 cylinder 2 and so on; test 0B is the average number of misfires over the last ten trips, test 0C
the number of this trip. The corrections come from the signal lists of the make. Their unit differs per make, so a cylinder is compared with the
other cylinders of the same list, never with a fixed number. The idle analysis needs fast engine speed values from CAN traffic: one weak cylinder
slows the crankshaft once per two turns, which shows as a wave of half the engine speed. It tells that a cylinder is behind, not which one.
"""
from __future__ import annotations

import math
import re
import statistics
import time
from typing import Any

from ...core.model import AdapterError, NotConnected
from ...extras import mode06
from ...extras.common import nl
from ...i18n import t as _t
from ...protocols.obd import Obd
from ...session.errors import BadRequest
from . import read

RANK = {"goed": 0, "let op": 1, "slecht": 2}
FEW = 10                        # counts in ten trips that every engine may have
WARM_UPS = 10                   # fewer warm-ups since the codes were cleared: the average has not been built up again
IDLE = (450.0, 1300.0)
MIN_IDLE_S = 8.0


# ---- what the car counted and corrects --------------------------------------------------------------------------------------------------
def misfires(raw: dict) -> dict[str, dict]:
    """{cylinder: {avg, now, fails, max}} from the raw mode 06 records."""
    out: dict[str, dict] = {}
    for recs in raw.values():
        for r in recs:
            no = r["mid"] - 0xA1
            if not 1 <= no <= 12 or r["tid"] not in (0x0B, 0x0C):
                continue
            c = out.setdefault(str(no), {"avg": None, "now": None, "fails": False, "max": None})
            sc = mode06.converted(r)
            c["avg" if r["tid"] == 0x0B else "now"] = round(sc["value"] if sc else r["value"], 2)
            if mode06.judge(r)["status"] == "faalt":
                c["fails"] = True
            if r["max"] < 65535:
                c["max"] = r["max"]
    return out


def lists(values: list[read.Value], count: int | None) -> list[dict]:
    """Per-cylinder lists of the make: [{kind, name, unit, sure, values: {cylinder: number}}], only lists with at least three cylinders."""
    out = []
    for kind in ("correction", "misfire"):
        fams: dict[str, list[read.Value]] = {}
        for v in values:
            if v.found.role == kind and (not count or int(v.found.no) <= count):
                fams.setdefault(v.found.family, []).append(v)
        for vs in fams.values():
            per = {no: round(x.value, 4) for no, x in read.numbered(vs, kind, 1e9).items()}
            if len(per) >= 3:
                # the English name of the list as the source gives it, without the cylinder number: the only way to look it up
                name = " ".join(re.sub(r"(?:,?\s*(?:cylinder|cyl)\.?|for|#)?\s*\d+\s*:?", " ", vs[0].name, flags=re.I).split()).strip(" ,:")
                out.append({"kind": kind, "name": name, "unit": vs[0].unit, "sure": all(v.sure for v in vs), "values": dict(sorted(per.items(), key=lambda x: int(x[0])))})
    return out


def outlier(per: dict[str, float]) -> tuple[str, float] | None:
    """(cylinder, how many times further from the middle than the others spread) for the one that stands out, else None."""
    no = max(per, key=lambda n: abs(per[n] - statistics.median(v for m, v in per.items() if m != n)))
    rest = [v for m, v in per.items() if m != no]
    away = abs(per[no] - statistics.median(rest))
    room = max(max(rest) - min(rest), 0.1 * max(abs(v) for v in rest), 1e-9)
    return (no, away / room) if away >= 3 * room and away > 0 else None


def judge(d: dict) -> dict:
    """{verdict, parts, missing, weak}: weak is the cylinder that stands out in the counts, or None."""
    parts: list[dict] = []
    missing: list[str] = []
    weak = None

    def add(pid: str, verdict: str | None, text: str) -> None:
        parts.append({"id": pid, "verdict": verdict, "text": text})
    mis = d.get("misfires") or {}
    fresh = d.get("warmups") is not None and d["warmups"] < WARM_UPS
    if not mis:
        missing.append(_t("De auto geeft geen tellingen per cilinder. Auto's van voor 2008 en veel diesels doen dat niet."))
    else:
        total = {n: max(c["avg"] or 0, c["now"] or 0) for n, c in mis.items()}
        all_, worst = sum(total.values()), max(total, key=total.get)
        bad = [n for n, c in mis.items() if c["fails"]]
        others = [v for n, v in total.items() if n != worst]
        alone = total[worst] >= FEW and total[worst] >= 0.6 * all_ and len(mis) > 1
        if bad:
            weak = worst if alone or len(bad) == 1 else None
            add("misfire", "slecht", _t("Cilinder {n} slaat vaker over dan de auto toelaat.", n=", ".join(sorted(bad))))
        elif alone:
            weak = worst
            add("misfire", "let op", _t("Bijna alle gemiste verbrandingen zitten in cilinder {n} ({a} van {b}).", n=worst, a=nl(total[worst], 0), b=nl(all_, 0)))
        elif all_ >= FEW * len(mis):
            add("misfire", "let op", _t("Alle cilinders slaan soms over. Dat wijst eerder op iets gezamenlijks: brandstofdruk, een luchtlek of slechte benzine."))
        elif fresh:
            add("misfire", None, _t("Nog bijna geen gemiste verbrandingen geteld."))
        else:
            add("misfire", "goed", _t("De auto telde bijna geen gemiste verbrandingen in de laatste ritten."))
        if fresh:
            missing.append(_t("De tellers zijn pas gewist ({n} keer opgewarmd sindsdien). Rij nog enkele ritten voor een zeker oordeel.", n=int(d["warmups"])))
        if weak:
            add("next", None, _t("Wissel de bobine en de bougie van cilinder {n} met een andere cilinder. Verhuist de fout mee, dan is dat onderdeel stuk. Blijft ze, kijk dan naar de verstuiver en de compressie.", n=weak) if not others or d.get("fuel") != "diesel"
                else _t("Meet de retourhoeveelheid van verstuiver {n} en de compressie van die cilinder.", n=weak))
    for i, x in enumerate(d.get("lists") or []):
        hit = outlier(x["values"])
        if x["kind"] == "misfire":
            if not mis and hit and max(x["values"].values()) >= FEW:
                weak = weak or hit[0]
                add(f"list{i}", "let op", _t("In de telling van het merk steekt cilinder {n} erboven uit.", n=hit[0]))
        elif hit:
            add(f"list{i}", "let op", _t("De motorcomputer corrigeert cilinder {n} veel sterker dan de andere.", n=hit[0]) +
                (" " + _t("Dat is dezelfde cilinder die overslaat.") if hit[0] == weak else ""))
        else:
            add(f"list{i}", "goed", _t("De motorcomputer corrigeert alle cilinders ongeveer evenveel."))
    if not any(x["kind"] == "correction" for x in d.get("lists") or []):
        missing.append(_t("Dit model geeft geen correctie per cilinder, of AutoCAN kent die waarde nog niet."))
    if (i := d.get("idle")):
        add("idle", i["verdict"], tell_idle(i))
    ranks = [RANK[p["verdict"]] for p in parts if p["verdict"]]
    return {"verdict": ("goed", "let op", "slecht")[max(ranks)] if ranks else "onbekend", "parts": parts, "missing": missing, "weak": weak}


async def measure(session: Any, job: Any) -> dict:
    job.update(0.02, _t("De zelftests van de motor lezen…"))
    try:
        raw = await Obd(session._diag()).mode6()
    except NotConnected:
        raise
    except AdapterError:
        raw = {}
    std = await read.standard(session, (0x30, 0x0C))
    todo = read.wanted(session.vehicles.profile(), "cyl", known=(session.vehicles.probe_result() or {}).get("commands"))
    mis = misfires(raw)
    rd = read.Reader(session, lambda p, text: job.update(0.15 + 0.85 * p, text))
    got = await rd.ask(todo)
    return {"t": time.time(), "misfires": mis, "lists": lists(got, max(map(int, mis)) if mis else None), "warmups": std.get("warmups"), "rpm": std.get("rpm"), "truncated": rd.truncated}


# ---- idling evenly ------------------------------------------------------------------------------------------------------------------------
def _idle_part(t: list[float], rpm: list[float]) -> tuple[int, int] | None:
    """The longest stretch in which the engine idles: engine speed in the idle range and no more than 15 % away from its own average."""
    best, start = None, None
    mean = 0.0
    for i, v in enumerate(rpm):
        gap = i > 0 and t[i] - t[i - 1] > 1.0
        if start is not None and not gap and IDLE[0] <= v <= IDLE[1] and abs(v - mean) <= 0.15 * mean:
            mean += (v - mean) / min(i - start + 1, 500)
            if best is None or t[i] - t[start] > t[best[1]] - t[best[0]]:
                best = (start, i)
        else:
            start, mean = (i, v) if IDLE[0] <= v <= IDLE[1] else (None, 0.0)
    return best


def _amplitude(angle: list[float], v: list[float], order: float) -> float:
    c = sum(x * math.cos(2 * math.pi * order * a) for a, x in zip(angle, v))
    s = sum(x * math.sin(2 * math.pi * order * a) for a, x in zip(angle, v))
    return 2 * math.hypot(c, s) / len(v)


def idle(t: list[float], rpm: list[float]) -> dict:
    """{rate, rpm, seconds, wave, noise, verdict}. `angle` counts full engine cycles (two turns), so order 1 is once per cycle: one cylinder."""
    span = _idle_part(t, rpm)
    if span is None or t[span[1]] - t[span[0]] < MIN_IDLE_S:
        raise BadRequest(_t("Geen {n} seconden stationair draaien gevonden in deze opname. Laat de motor warm en zonder gas draaien en neem opnieuw op.", n=int(MIN_IDLE_S)))
    t, rpm = t[span[0]:span[1] + 1][:60000], rpm[span[0]:span[1] + 1][:60000]
    sec = t[-1] - t[0]
    # a value that is repeated in every message but refreshed less often carries no more information than its refresh rate
    fresh = 1 + sum(a != b for a, b in zip(rpm, rpm[1:]))
    rate, mean = len(t) / sec, statistics.fmean(rpm)
    need = 5 * mean / 120
    if rate < need:
        raise BadRequest(_t("Het toerental komt {a} keer per seconde binnen. Voor deze meting is minstens {b} nodig. Gewone OBD-waarden zijn te traag: neem het CAN-verkeer op.", a=nl(rate, 1), b=nl(need, 0)))
    angle, v, slow = [0.0], [], rpm[0]
    for a, b, x in zip(t, t[1:], rpm):
        angle.append(angle[-1] + x / 120 * (b - a))
    k = min(1.0, mean / 120 / rate / 4)                     # the slow wander of the idle control is not the engine shaking
    for x in rpm:
        slow += (x - slow) * k
        v.append(x - slow)
    avg = statistics.fmean(v)
    v = [x - avg for x in v]
    wave = _amplitude(angle, v, 1.0)
    noise = statistics.median(_amplitude(angle, v, o) for o in (0.72, 0.79, 0.86, 1.14, 1.21, 1.28))
    clear = wave >= 4 * noise and fresh / sec >= need / 2
    share = 100 * wave / mean
    verdict = "goed" if not clear or share < 0.5 else "slecht" if share >= 2 else "let op"
    return {"rate": round(rate, 1), "rpm": round(mean), "seconds": round(sec, 1), "wave": round(wave, 2), "noise": round(noise, 2), "verdict": verdict}


def tell_idle(i: dict) -> str:
    return _t("Stationair bij {r} toeren: een golf van {w} toeren per twee omwentelingen.", r=nl(i["rpm"], 0), w=nl(i["wave"], 1)) + " " + (
        _t("De cilinders leveren ongeveer evenveel.") if i["verdict"] == "goed" else _t("Een cilinder levert minder dan de andere. Welke, zie je aan de tellingen of de correcties."))
