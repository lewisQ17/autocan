"""The battery test read again for the battery that is really in the car: type, temperature, charging under load, alternator ripple, history.

Input is the normal battery test (session/insights.py) plus what the person adds. Limits are public rules of thumb, not of one brand:
- rest voltage per type: the open-circuit table that battery makers and the "Car and Deep Cycle Battery FAQ" repeat;
- lowest voltage while cranking per temperature: the load-test table 9.6 V at 21 C down to 8.9 V at -7 C (Clore/SOLAR, East Penn); colder than
  that the table stops and so do we;
- charging with lights and blower on: 13.5 V or more is good, under 13.0 V the alternator does not keep up;
- ripple: under 0.1 V (effective) is normal, from 0.3 V a diode or winding is suspect (Fluke guidance).
"""
from __future__ import annotations

import asyncio
import csv
import io
import math
import re
import statistics
import time
from pathlib import Path
from typing import Any, Callable

from ...extras.common import JsonStore, nl, num
from ...i18n import t as _t
from ...session.errors import BadRequest

TYPES = ("nat", "efb", "agm", "gel", "lithium")
REST = {"nat": ((11.8, 0), (12.0, 25), (12.2, 50), (12.4, 75), (12.6, 100)), "agm": ((11.8, 0), (12.0, 25), (12.3, 50), (12.6, 75), (12.8, 100)),
        "gel": ((11.8, 0), (12.0, 25), (12.35, 50), (12.65, 75), (12.85, 100))}
REST["efb"] = REST["nat"]                                       # a stronger flooded battery: same acid, same voltage
CRANK = ((-7, 8.9), (-1, 9.1), (4, 9.3), (10, 9.4), (16, 9.5), (21, 9.6))
RANK = {"goed": 0, "let op": 1, "slecht": 2}
MAX_TESTS = 60                                                  # per car
MAX_CSV = 20_000_000
MAX_POINTS = 200_000
FRESH_S = 3600.0
LOAD_BASE_S, LOAD_ON_S, LOAD_SETTLE_S = 8.0, 20.0, 8.0


def _between(table: tuple, x: float) -> float:
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def charge_percent(volts: float, kind: str) -> int | None:
    return round(_between(REST[kind], volts)) if kind in REST else None


def crank_limit(temp: float | None) -> float | None:
    return None if temp is None or temp < CRANK[0][0] else round(_between(CRANK, temp), 2)


def judge(test: dict, kind: str, temp: float | None, load: dict | None = None, ripple: dict | None = None) -> dict:
    """{parts: [{id, verdict, text}], percent, verdict}. A part that was not measured is left out; nothing is filled in."""
    parts: list[dict] = []

    def add(ident: str, verdict: str | None, text: str) -> None:
        parts.append({"id": ident, "verdict": verdict, "text": text})
    rest, start, charge = ((test.get(k) or {}).get(f) for k, f in (("rust", "volt"), ("start", "min_volt"), ("laden", "mediaan")))
    pct = charge_percent(rest, kind) if rest is not None else None
    if rest is not None:
        if pct is None:
            add("rust", None, _t("Rustspanning {v}. Voor een lithium startaccu zegt de spanning bijna niets over de lading, dus geen oordeel.", v=nl(rest, 2, "V")))
        else:
            add("rust", "goed" if pct >= 75 else "let op" if pct >= 50 else "slecht",
                _t("Rustspanning {v}: ongeveer {p} % geladen voor dit soort accu.", v=nl(rest, 2, "V"), p=pct))
    limit = crank_limit(temp)
    if start is not None:
        if kind == "lithium":
            add("start", None, _t("Laagste spanning bij het starten {v}. Voor lithium bestaat geen algemene grens.", v=nl(start, 2, "V")))
        elif limit is None:
            add("start", None, _t("Laagste spanning bij het starten {v}. {why}", v=nl(start, 2, "V"),
                                  why=_t("Vul de temperatuur van de accu in voor een oordeel.") if temp is None else
                                  _t("Kouder dan 7 graden onder nul bestaat er geen betrouwbare grens. Test opnieuw als de accu warmer is.")))
        else:
            add("start", "goed" if start >= limit + 0.4 else "let op" if start >= limit else "slecht",
                _t("Laagste spanning bij het starten {v}. Bij {t} graden is {lim} de grens.", v=nl(start, 2, "V"), t=nl(temp, 0), lim=nl(limit, 1, "V")))
    if charge is not None:
        # cold batteries ask for a higher charging voltage: about 18 mV per degree for six cells (3 mV per cell)
        top = 14.9 + 0.018 * max(0.0, 25 - temp) if temp is not None else 14.9
        if kind == "lithium":
            top = 14.6
        add("laden", "goed" if 13.4 <= charge <= top else "let op" if 12.8 <= charge <= top + 0.2 else "slecht",
            _t("Laadspanning {v}. Voor deze accu en temperatuur is 13,4 tot {top} gewoon.", v=nl(charge, 2, "V"), top=nl(top, 1, "V")))
    if load:
        on = load["on"]
        add("last", "goed" if on >= 13.5 else "let op" if on >= 13.0 else "slecht",
            _t("Met grote verbruikers aan zakt de spanning van {a} naar {b}.", a=nl(load["off"], 2, "V"), b=nl(on, 2, "V")) + " " +
            (_t("De dynamo houdt het bij.") if on >= 13.5 else _t("De dynamo houdt het net bij. Meet nog eens met de motor op 2000 toeren.") if on >= 13.0
             else _t("De dynamo houdt het niet bij: laat dynamo, riem en kabels nakijken.")))
    if ripple:
        bad = ripple["rms"] >= 0.3
        v = "slecht" if bad else "let op" if ripple["rms"] >= 0.1 or ripple["uneven"] else "goed"
        add("rimpel", v, _t("Rimpel van de dynamo {v} (effectief).", v=nl(ripple["rms"], 3, "V")) + " " +
            (_t("Dat is te veel: waarschijnlijk is een diode of wikkeling van de dynamo stuk.") if bad else
             _t("De golfjes zijn niet even diep. Dat past bij een diode die stuk is.") if ripple["uneven"] else
             _t("Iets meer dan gewoon. Meet opnieuw met grote verbruikers aan.") if v == "let op" else _t("Dat is gewoon.")))
    ranks = [RANK[p["verdict"]] for p in parts if p["verdict"]]
    return {"parts": parts, "percent": pct, "verdict": ("goed", "let op", "slecht")[max(ranks)] if ranks else "onbekend"}


# ---- alternator ripple from an oscilloscope file -----------------------------------------------------------------
_UNIT = re.compile(r"\(?\b(ns|us|µs|μs|ms|s|mv|v|kv)\b\)?", re.I)
_SCALE = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ms": 1e-3, "s": 1.0, "mv": 1e-3, "v": 1.0, "kv": 1e3}


def read_scope(text: Any) -> tuple[list[float], list[float]]:
    """(seconds, volts) from a scope export: the first column is time, the second the voltage; units are taken from the heading."""
    if not isinstance(text, str) or not text.strip():
        raise BadRequest(_t("Het bestand is leeg."))
    if len(text) > MAX_CSV:
        raise BadRequest(_t("Het bestand is te groot."))
    first = next((ln for ln in text.splitlines()[:50] if re.search(r"\d[;,\t ]+-?\d", ln)), "")
    sep = ";" if ";" in first else "\t" if "\t" in first else ","
    comma = sep != "," and "," in first
    t: list[float] = []
    v: list[float] = []
    scale = [1.0, 1.0]
    for row in csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=sep):
        cells = [c.strip() for c in row[:2]]
        if len(cells) < 2:
            continue
        try:
            a, b = (float(c.replace(",", ".") if comma else c) for c in cells)
        except ValueError:
            if not t:
                for i, c in enumerate(cells):
                    u = _UNIT.search(c)
                    if u:
                        scale[i] = _SCALE[u.group(1).lower()]
            continue
        if math.isfinite(a) and math.isfinite(b):
            t.append(a * scale[0])
            v.append(b * scale[1])
            if len(t) >= MAX_POINTS:
                break
    if len(t) < 100:
        raise BadRequest(_t("Geen bruikbare meting gevonden. Nodig: een kolom tijd, een kolom spanning en minstens 100 punten."))
    if any(b <= a for a, b in zip(t, t[1:])):
        raise BadRequest(_t("De eerste kolom is geen oplopende tijd."))
    return t, v


def ripple(t: list[float], v: list[float]) -> dict:
    """Effective and top-to-top ripple without the DC part and slow drift, and whether the waves are equally deep.

    A healthy rectifier gives six equal waves per turn of the field; with a dead diode one wave is missing and leaves a deep hole."""
    n = len(v)
    half = max(1, n // 20)
    acc = [0.0]
    for x in v:
        acc.append(acc[-1] + x)
    # the drift is a moving average over a tenth of the record: slower than any ripple worth seeing
    ac = [v[i] - (acc[min(n, i + half + 1)] - acc[max(0, i - half)]) / (min(n, i + half + 1) - max(0, i - half)) for i in range(n)]
    ac = ac[half:n - half] if n > 4 * half else ac
    rms = math.sqrt(sum(x * x for x in ac) / len(ac))
    srt = sorted(ac)
    pp = srt[int(0.995 * (len(ac) - 1))] - srt[int(0.005 * (len(ac) - 1))]
    depths: list[float] = []
    step = 0.1 * pp
    if step > 0:
        hi = lo = ac[0]
        falling = False
        for x in ac:
            if falling:
                if x < lo:
                    lo = x
                elif x > lo + step:
                    depths.append(hi - lo)
                    falling, hi = False, x
            elif x > hi:
                hi = x
            elif x < hi - step:
                falling, lo = True, x
    uneven = len(depths) >= 12 and statistics.quantiles(depths, n=20)[18] >= 2 * statistics.median(depths)
    span = t[-1] - t[0]
    return {"rms": round(rms, 4), "pp": round(pp, 4), "waves": len(depths), "uneven": uneven, "seconds": round(span, 4), "points": n,
            "dc": round(statistics.median(v), 2)}


# ---- per car -----------------------------------------------------------------------------------------------------
class Tests:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._store = JsonStore(Path(home) / "accu.json", lambda: {"cars": {}})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("cars"), dict):
            self._store.data = {"cars": {}}
        self.extra: dict[str, tuple[float, dict]] = {}          # last load step and ripple, used for an hour

    def _car(self, car: str) -> dict:
        return self._store.data["cars"].setdefault(car, {"kind": None, "tests": []})

    def keep(self, what: str, res: dict) -> None:
        self.extra[what] = (self._clock(), res)

    def _recent(self, what: str) -> dict | None:
        t, res = self.extra.get(what, (0.0, None))
        return res if self._clock() - t <= FRESH_S else None

    def last(self, car: str) -> dict | None:
        tests = self._store.data["cars"].get(car, {}).get("tests") or []
        return tests[-1] if tests else None

    def drop_car(self, car: str) -> None:
        if self._store.data["cars"].pop(car, None) is not None:
            self._store.save()

    def view(self, car: str) -> dict:
        c = self._store.data["cars"].get(car, {"kind": None, "tests": []})
        return {"car": car, "kind": c["kind"], "tests": list(reversed(c["tests"])), "trend": trend(c["tests"]),
                "load": self._recent("load"), "ripple": self._recent("ripple")}

    def judge(self, car: str, body: dict, test: dict | None, simulated: bool) -> dict:
        kind = body.get("kind")
        if kind not in TYPES:
            raise BadRequest(_t("Kies welke accu in de auto zit."))
        temp = num(body.get("temp"), _t("De temperatuur"), -40, 70)
        load, rip = self._recent("load"), self._recent("ripple")
        if test is not None and self._clock() - float(test.get("t", 0)) > 12 * 3600:
            test = None                                          # yesterday's test says nothing about today's temperature
        if not test and not load and not rip:
            raise BadRequest(_t("Doe eerst de accutest. Een test van langer dan twaalf uur geleden telt niet meer."))
        res = judge(test or {}, kind, temp, load, rip)
        c = self._car(car)
        c["kind"] = kind
        t = float((test or {}).get("t") or self._clock())
        row = {"t": t, "kind": kind, "temp": temp, "rest": ((test or {}).get("rust") or {}).get("volt"), "start": ((test or {}).get("start") or {}).get("min_volt"),
               "charge": ((test or {}).get("laden") or {}).get("mediaan"), "load": (load or {}).get("on"), "ripple": (rip or {}).get("rms"),
               "percent": res["percent"], "verdict": res["verdict"], "simulated": simulated}
        c["tests"] = [x for x in c["tests"] if x["t"] != t][-(MAX_TESTS - 1):] + [row]
        self._store.save()
        return {**res, "view": self.view(car)}


def trend(tests: list[dict]) -> str | None:
    """Decline while cranking, with the temperature taken out: the distance to the limit of that day."""
    pts = [(x["t"], x["start"] - crank_limit(x["temp"])) for x in tests
           if x.get("start") is not None and x["kind"] != "lithium" and crank_limit(x.get("temp")) is not None and x["kind"] == tests[-1]["kind"]]
    if len(pts) < 2:
        return None
    d = pts[-1][1] - pts[0][1]
    when = time.strftime("%d-%m-%Y", time.localtime(pts[0][0]))
    if d <= -0.3:
        return _t("De spanning bij het starten zakt nu {v} dieper dan op {d}, ook als je de temperatuur meerekent. De accu gaat achteruit.", v=nl(-d, 2, "V"), d=when)
    return _t("Bij het starten houdt de accu het even goed vol als op {d}.", d=when) if d < 0.3 else _t("Bij het starten gaat het beter dan op {d}.", d=when)


async def load_step(session: Any, job: Any, base_s: float = LOAD_BASE_S, on_s: float = LOAD_ON_S, settle_s: float = LOAD_SETTLE_S) -> dict:
    """Two voltage readings with the engine running: everything off, then lights, rear window and blower on. The person switches them."""
    keys = ("ecu_voltage", "systeem.accu")
    got: list[tuple[float, float]] = []
    src: list[str] = []

    def note(sig: Any) -> None:
        if sig.key in keys and isinstance(sig.value, (int, float)) and not isinstance(sig.value, bool) and 6 < sig.value < 20:
            if not src:
                src.append(sig.key)
            if sig.key == src[0]:
                got.append((time.monotonic(), float(sig.value)))
    off = session.bus.subscribe(note)
    try:
        async def watch(seconds: float, text: str, lo: float, hi: float) -> float:
            t0 = time.monotonic()
            while (el := time.monotonic() - t0) < seconds:
                job.update(lo + (hi - lo) * el / seconds, text)
                await asyncio.sleep(min(0.25, seconds))
            return t0
        t0 = await watch(base_s, _t("Laat de motor draaien en zet alles uit: lichten, blazer, verwarming."), 0.0, 0.35)
        rpm = session.bus.fresh("rpm", 5.0)
        if isinstance(rpm, (int, float)) and rpm < 400:
            raise BadRequest(_t("De motor draait niet. Start hem en begin opnieuw."))
        base = [v for t, v in got if t >= t0]
        t1 = await watch(on_s, _t("Zet nu groot licht, achterruitverwarming en blazer op de hoogste stand."), 0.35, 1.0)
        loaded = [v for t, v in got if t >= t1 + min(settle_s, on_s / 2)]
    finally:
        off()
    if len(base) < 2 or len(loaded) < 2:
        raise BadRequest(_t("Er kwamen te weinig spanningsmetingen binnen."))
    return {"off": round(statistics.median(base), 2), "on": round(statistics.median(loaded), 2), "low": round(min(loaded), 2), "n": len(base) + len(loaded)}
