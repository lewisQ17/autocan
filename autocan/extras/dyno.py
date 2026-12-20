"""Virtual dyno: an ESTIMATE of power and torque from how fast the car accelerates. Not a measurement, never labelled as one.

Method (basic vehicle dynamics, textbook): at speed v with acceleration a the wheels deliver
    P_wheel = ( m_eff * a + 0.5 * rho * CdA * v^2 + Crr * m * g ) * v
with m_eff = m * (1 + rot) (the spinning parts also have to be accelerated), air density rho, drag area CdA and rolling-resistance
coefficient Crr. Engine power is estimated as P_wheel / (1 - drivetrain loss); torque = P / (2 pi n / 60).
Nothing about YOUR car is known except what you enter (weight) and what the OBD port reports (speed in whole km/h, rpm, pedal).
The other numbers are assumptions with typical values (general reference values: Wikipedia "Rolling resistance" for passenger-car
tyres roughly 0.010-0.015; "Automobile drag coefficient" Cd about 0.25-0.35 for a modern car with a frontal area of about 2-2.4 m2,
so CdA about 0.6-0.8 m2; drivetrain losses are commonly quoted at around 10-20 %). They are shown to the user and can be changed.
The result can easily be off by tens of percent. It is only useful to compare your own runs, on the same road, in the same
conditions. Wind, slope, tyre pressure, a wrong weight and the coarse speed signal all move it. Two runs in opposite directions on a
flat road average out wind and slope.

Quality ("laag" / "matig" / "redelijk") follows from the sample rate, the number of samples and whether rpm and pedal were known. The
word "hoog" is never used.
"""
from __future__ import annotations

import asyncio
import logging
import math
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest, NotFound
from ..session.signals import Signal, SignalBus
from .common import JsonStore, new_id, nl, num

log = logging.getLogger("autocan.extras.dyno")

G = 9.80665
RHO = 1.2                    # kg/m3, air at about 20 degC and sea level
KW_PER_PK = 0.73549875       # 1 metric horsepower (PS / pk) in kW
DEFAULTS = {"cda_m2": 0.65, "crr": 0.012, "drivetrain_loss": 0.15, "rot": 0.04}
MIN_RUN_S = 3.0
MIN_SAMPLES = 8
MIN_KMH = 20.0
MIN_ACCEL = 0.5              # m/s2 smoothed, to count as a pull
# Pedal position (OBD PID 0x49) as the car reports it. Many cars do not reach 100 % at full throttle (the sensor range is about
# 15 % to 80 % on some designs; the simulator models that), so "full gas" cannot be "at least 85 %": that never triggers there.
# 70 % is still clearly more than half gas; the pull below warns when the highest value seen was well under 100 %.
PEDAL_FULL = 70.0            # % pedal: below this it is not a full-throttle run
PEDAL_START = 70.0           # % pedal that starts a live pull
PEDAL_KEEP = 60.0            # % pedal that keeps it going (the sensor value jitters by a few percent)
PEDAL_NOT_100 = 90.0         # highest pedal value below this: say so
MAX_GAP_S = 1.6              # a longer hole in the readings ends a run. While a trip records, the poller reads the fast values in bursts
                             # and then the slow ones: about one second without a speed reading is normal there (measured on the simulator)
RPM_BIN = 250
SPLIT_RATIO = 0.10           # rpm/speed ratio jump between two samples that means a gear change
MAX_RESULTS = 60
EXPLAIN_NL = ("Een virtuele dyno rekent uit hoe snel je optrekt hoeveel kracht daarvoor nodig was. Het is een schatting, geen "
              "rollenbankmeting. Gebruik het om je eigen runs met elkaar te vergelijken, op dezelfde weg en in dezelfde omstandigheden.")
HOWTO_NL = ["Kies een vlakke, rechte, rustige en veilige weg waar het mag. Respecteer altijd de verkeersregels: AutoCAN vraagt nooit om te hard te rijden.",
            "Rij in één versnelling (bv. 3e of 4e) vanaf laag toerental met het gaspedaal volledig in, zo lang het veilig en toegestaan is.",
            "Doe de run in beide richtingen: dat middelt wind en helling grotendeels uit.",
            "Geef je gewicht correct op (auto, bestuurder en brandstof): een fout van 100 kg geeft ongeveer evenveel procent fout in het vermogen."]


def polling_hint() -> dict:
    """For INTEGRATOR: the fastest useful polling while a run is armed."""
    return {"pids": [0x0D, 0x0C, 0x49], "interval_ms": 50,
            "uitleg_nl": ("Voor een bruikbare run moeten snelheid, toerental en gaspedaal zo vaak mogelijk binnenkomen: zet andere "
                          "live-waarden even uit. Heeft de auto geen gaspedaalwaarde (PID 49), dan weten we niet zeker of je vol gas gaf: "
                          "de gasklep zegt daar te weinig over.")}


def clean_params(body: dict) -> dict:
    if not isinstance(body, dict):
        raise BadRequest("Verwacht een JSON-object.")
    w = num(body.get("weight_kg"), "Het gewicht", 300, 6000)
    if w is None:
        raise BadRequest("Geef het gewicht van de auto op (in kg, inclusief bestuurder en brandstof). Zonder gewicht kan geen "
                         "vermogen geschat worden.")
    p = {"weight_kg": float(w), "extra_kg": float(num(body.get("extra_kg"), "Het extra gewicht", 0, 2000) or 0.0)}
    ranges = {"cda_m2": (0.2, 2.0), "crr": (0.003, 0.05), "drivetrain_loss": (0.0, 0.4), "rot": (0.0, 0.2)}
    labels = {"cda_m2": "CdA", "crr": "De rolweerstand", "drivetrain_loss": "Het aandrijfverlies", "rot": "De rotatie-opslag"}
    for k, (lo, hi) in ranges.items():
        v = num(body.get(k), labels[k], lo, hi)
        p[k] = float(v) if v is not None else DEFAULTS[k]
    p["assumed"] = [k for k in ranges if body.get(k) is None]
    return p


# ---- analysis (pure) --------------------------------------------------------------------------------------------------------
Sample = tuple  # (t seconds, speed km/h, rpm | None, pedal % | None)


def _accels(s: list[Sample], half: float = 0.75) -> list[float | None]:
    """Smoothed acceleration (m/s2): least-squares slope of speed over a +-half second window; None when < 3 points or when they
    span less than half a second (speed comes in whole km/h: a slope over a very short burst of readings is mostly rounding noise)."""
    out: list[float | None] = []
    n = len(s)
    lo = 0
    for i in range(n):
        while s[lo][0] < s[i][0] - half:
            lo += 1
        hi = i
        while hi + 1 < n and s[hi + 1][0] <= s[i][0] + half:
            hi += 1
        pts = s[lo:hi + 1]
        if len(pts) < 3 or pts[-1][0] - pts[0][0] < 0.5:
            out.append(None)
            continue
        tm = sum(p[0] for p in pts) / len(pts)
        vm = sum(p[1] for p in pts) / len(pts)
        den = sum((p[0] - tm) ** 2 for p in pts)
        out.append(sum((p[0] - tm) * (p[1] - vm) for p in pts) / den / 3.6 if den > 0 else None)
    return out


def _runs(s: list[Sample], acc: list[float | None]) -> list[list[int]]:
    """Index runs that look like a full-throttle pull in one gear."""
    runs: list[list[int]] = []
    cur: list[int] = []
    for i, (t, v, n, p) in enumerate(s):
        a = acc[i]
        ok = a is not None and a >= MIN_ACCEL and v >= MIN_KMH and (p is None or p >= PEDAL_FULL)
        if ok and cur:
            pt = s[cur[-1]][0]
            known = next((s[j] for j in reversed(cur[-6:]) if s[j][2] is not None and s[j][1] > 5), None)   # last reading with an rpm
            if t - pt > MAX_GAP_S:
                ok = False
            elif n is not None and known is not None and v > 5:
                r0, r1 = known[2] / known[1], n / v
                if abs(r1 - r0) / r0 > SPLIT_RATIO:          # rpm/speed jumped: a gear change (or a clutch dip)
                    runs.append(cur)
                    cur = []
        if ok:
            cur.append(i)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return [r for r in runs if len(r) >= MIN_SAMPLES and s[r[-1]][0] - s[r[0]][0] >= MIN_RUN_S]


def analyze(samples: list[Sample], params: dict, source: str = "live") -> dict:
    """Best pull in `samples` -> estimate. Raises BadRequest (Dutch) when there is nothing usable."""
    s = sorted((x for x in samples if x[1] is not None and x[0] is not None), key=lambda x: x[0])
    s = [x for i, x in enumerate(s) if i == 0 or x[0] > s[i - 1][0]]
    if len(s) < MIN_SAMPLES:
        raise BadRequest("Te weinig metingen om iets uit te rekenen. Laat snelheid en toerental vaker binnenkomen.")
    acc = _accels(s)
    runs = _runs(s, acc)
    if not runs:
        raise BadRequest("Geen bruikbare optrekrun gevonden: we zochten minstens 3 seconden vol optrekken boven 20 km/u in één "
                         "versnelling, zonder schakelen.")
    def span(r: list[int]) -> float:
        rp = [s[i][2] for i in r if s[i][2] is not None]
        return (max(rp) - min(rp)) if len(rp) >= 2 else s[r[-1]][0] - s[r[0]][0]
    run = max(runs, key=span)
    m = params["weight_kg"] + params.get("extra_kg", 0.0)
    m_eff = m * (1.0 + params["rot"])
    pts = []
    for i in run:
        t, kmh, rpm, ped = s[i]
        v = kmh / 3.6
        force = m_eff * acc[i] + 0.5 * RHO * params["cda_m2"] * v * v + params["crr"] * m * G
        pw = max(0.0, force * v)
        pe = pw / (1.0 - params["drivetrain_loss"])
        pts.append({"t": t, "kmh": kmh, "rpm": rpm, "kw_wheel": pw / 1000, "kw_engine": pe / 1000,
                    "nm": (pe / (2 * math.pi * rpm / 60)) if rpm and rpm > 300 else None})
    dur = s[run[-1]][0] - s[run[0]][0]
    hz = (len(run) - 1) / dur if dur > 0 else 0.0
    rpm_pts = [p for p in pts if p["rpm"] is not None]
    has_rpm = len(rpm_pts) >= max(MIN_SAMPLES, len(pts) // 2)          # a few readings without rpm do not spoil the curve
    has_pedal = sum(1 for i in run if s[i][3] is not None) >= max(1, len(run) // 2)
    curve: list[dict] = []
    if has_rpm:
        bins: dict[int, list[dict]] = {}
        for p in rpm_pts:
            bins.setdefault(int(round(p["rpm"] / RPM_BIN)) * RPM_BIN, []).append(p)
        for r in sorted(bins):
            b = bins[r]
            if len(b) >= 2:
                curve.append({"rpm": r, "kw_wheel": round(statistics.median(x["kw_wheel"] for x in b), 1),
                              "kw_engine": round(statistics.median(x["kw_engine"] for x in b), 1),
                              "nm": round(statistics.median(x["nm"] for x in b if x["nm"] is not None), 0)
                              if any(x["nm"] is not None for x in b) else None, "n": len(b)})
    warns: list[str] = []
    if curve:
        pk = max(curve, key=lambda c: c["kw_engine"])
        tq = max((c for c in curve if c["nm"] is not None), key=lambda c: c["nm"], default=None)
        peak = {"kw": pk["kw_engine"], "pk": round(pk["kw_engine"] / KW_PER_PK, 0), "rpm": pk["rpm"],
                "kw_wheel": pk["kw_wheel"], "nm": tq["nm"] if tq else None, "nm_rpm": tq["rpm"] if tq else None}
    else:
        best = max(pts, key=lambda p: p["kw_engine"])
        peak = {"kw": round(best["kw_engine"], 1), "pk": round(best["kw_engine"] / KW_PER_PK, 0), "rpm": None,
                "kw_wheel": round(best["kw_wheel"], 1), "nm": None, "nm_rpm": None}
        warns.append("Het toerental was niet bekend: geen koppel en geen vermogen per toerental, alleen de piek.")
    if not has_pedal:
        warns.append("De gaspedaalstand was niet bekend: we weten niet zeker of je vol gas gaf. Een run met half gas geeft te lage waarden.")
    if has_pedal:
        top = max(s[i][3] for i in run if s[i][3] is not None)
        if top < PEDAL_NOT_100:
            warns.append(f"Het gaspedaal meldde hoogstens {nl(top, 0, '%')}. Sommige auto's melden bij vol gas geen 100 %: dan klopt dit. "
                         "Gaf je niet vol gas, dan is de uitkomst te laag.")
    gap = max((b[0] - a[0] for a, b in zip((s[i] for i in run), (s[i] for i in run[1:]))), default=0.0)
    if gap > 0.6:
        warns.append(f"Er zat tot {nl(gap, 1, 's')} tussen twee metingen: de adapter las ook andere waarden. Zet andere live-waarden uit "
                     "voor een nauwkeurigere schatting.")
    if hz < 4:
        warns.append(f"Slechts {nl(hz, 1)} metingen per seconde: de uitkomst is grof. Zet andere live-waarden uit voor meer.")
    if len(runs) > 1:
        warns.append(f"{len(runs)} optrekstukken gevonden; het langste/meest toerenrijke is gebruikt.")
    quality = "redelijk" if (hz >= 8 and len(run) >= 25 and has_rpm and has_pedal) else ("matig" if hz >= 4 and has_rpm else "laag")
    return {"peak": peak, "curve": curve, "quality": quality, "warnings_nl": warns, "samples": len(run), "duration_s": round(dur, 1),
            "hz": round(hz, 1), "speed_from_kmh": round(s[run[0]][1], 0), "speed_to_kmh": round(s[run[-1]][1], 0),
            "source": source, "params": {k: v for k, v in params.items() if k != "assumed"}, "assumed": params.get("assumed", []),
            "label_nl": "Schatting, geen meting",
            "text_nl": (f"Geschat motorvermogen: ongeveer {nl(peak['kw'], 0, 'kW')} ({nl(peak['pk'], 0, 'pk')})"
                        + (f" bij {nl(peak['rpm'], 0, 'tpm')}" if peak["rpm"] else "")
                        + (f"; geschat koppel ongeveer {nl(peak['nm'], 0, 'Nm')}." if peak["nm"] else ".")
                        + " Dit is een schatting die tientallen procenten kan afwijken; vergelijk alleen met je eigen runs."),
            "assumptions_nl": [f"Luchtweerstand (CdA) {nl(params['cda_m2'], 2, 'm²')}, rolweerstand {nl(params['crr'], 3)}, "
                               f"aandrijfverlies {nl(params['drivetrain_loss'] * 100, 0, '%')}, draaiende delen +{nl(params['rot'] * 100, 0, '%')} massa."
                               + (" Dit zijn gemiddelde aannames, niet van jouw auto." if params.get("assumed") else "")]}


# ---- live capture ---------------------------------------------------------------------------------------------------------
class PullDetector:
    """Feed it (t, kmh, rpm, pedal) in time order; it returns the samples of a complete pull once one has ended."""

    def __init__(self) -> None:
        self.recent: deque[Sample] = deque(maxlen=64)
        self.run: list[Sample] | None = None
        self.low_since: float | None = None
        self.phase = "wacht"

    def push(self, t: float, kmh: float, rpm: float | None, pedal: float | None) -> list[Sample] | None:
        sample = (t, kmh, rpm, pedal)
        self.recent.append(sample)
        window = [x for x in self.recent if x[0] >= t - 0.8]
        a = None
        if len(window) >= 3 and window[-1][0] > window[0][0]:
            a = (window[-1][1] - window[0][1]) / 3.6 / (window[-1][0] - window[0][0])
        if self.run is None:
            if a is not None and a >= 1.0 and kmh >= MIN_KMH and (pedal is None or pedal >= PEDAL_START):
                self.run, self.low_since, self.phase = list(window), None, "meten"
            return None
        self.run.append(sample)
        if a is not None and a >= 0.2 and (pedal is None or pedal >= PEDAL_KEEP):
            self.low_since = None
        elif self.low_since is None:
            self.low_since = t
        ended = (self.low_since is not None and t - self.low_since >= 0.5) or (t - self.run[0][0] > 30)
        if not ended:
            return None
        run, self.run, self.phase = self.run, None, "wacht"
        return run if run[-1][0] - run[0][0] >= MIN_RUN_S else None


class DynoStore:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._store = JsonStore(Path(home) / "dyno.json", lambda: {"version": 1, "results": []})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("results"), list):
            self._store.data = {"version": 1, "results": []}

    def add(self, result: dict, car_id: str | None) -> dict:
        rec = {"id": new_id(), "t": self._clock(), "car_id": car_id, **result}
        res = self._store.data["results"]
        res.append(rec)
        del res[:-MAX_RESULTS]
        self._store.save()
        return rec

    def list(self, car_id: str | None = None) -> list[dict]:
        return [dict(r) for r in self._store.data["results"] if car_id is None or r.get("car_id") == car_id]

    def delete(self, rid: str) -> None:
        before = len(self._store.data["results"])
        self._store.data["results"] = [r for r in self._store.data["results"] if r["id"] != rid]
        if len(self._store.data["results"]) == before:
            raise NotFound("Dit resultaat bestaat niet (meer).")
        self._store.save()


class LiveDyno:
    """Waits (cancel-safe, with a deadline) for a full-throttle pull on the SignalBus and analyses it."""

    FRESH = 0.6

    def __init__(self, bus: SignalBus, clock: Callable[[], float] = time.time):
        self._bus = bus
        self._clock = clock
        self.phase = "uit"

    async def run(self, params: dict, job: Any = None, max_wait_s: float = 120.0) -> dict:
        max_wait_s = max(10.0, min(600.0, float(max_wait_s)))
        det = PullDetector()
        latest: dict[str, Signal] = {}
        found: list[list[Sample]] = []

        def on(sig: Signal) -> None:
            if sig.key in ("rpm", "pedal_d", "pedal_e", "pedal_rel", "throttle", "afgeleid.gaspedaal"):
                latest[sig.key] = sig
                return
            if sig.key != "speed" or isinstance(sig.value, bool) or not isinstance(sig.value, (int, float)):
                return
            rpm = latest.get("rpm")
            pedal = next((latest[k] for k in ("afgeleid.gaspedaal", "pedal_d", "pedal_e", "pedal_rel") if k in latest
                          and sig.t - latest[k].t <= self.FRESH), None)       # a throttle plate is not a pedal: never used
            run = det.push(sig.t, float(sig.value), rpm.value if rpm is not None and sig.t - rpm.t <= self.FRESH else None,
                           pedal.value if pedal is not None else None)
            if run:
                found.append(run)

        off = self._bus.subscribe(on)
        deadline = time.monotonic() + max_wait_s
        last_phase = ""
        try:
            self.phase = "wacht"
            while not found:
                if time.monotonic() > deadline:
                    raise BadRequest("Er kwam geen volledige optrekrun binnen de wachttijd. Rij een vlakke, veilige weg in één "
                                     "versnelling vol door (waar dat mag) en probeer opnieuw.")
                if job is not None and det.phase != last_phase:
                    last_phase = det.phase
                    job.update(step="Meten… blijf doorrijden." if det.phase == "meten" else "Wacht op een run met vol gas…")
                await asyncio.sleep(0.1)
            return analyze(found[0], params, "live")
        finally:
            off()
            self.phase = "uit"
