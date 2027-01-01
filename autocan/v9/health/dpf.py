"""The particulate filter and AdBlue: how full, how long since the last cleaning burn, and a watch while driving that says when to keep driving.

Only looking: AutoCAN starts no cleaning burn and switches nothing off. A percentage is judged only when the car itself gives a percentage (or a mass and the
limit that goes with it); a mass without its limit is shown, not judged, because every filter has another size.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from ...core.model import AdapterError
from ...extras.common import nl
from ...i18n import t as _t
from . import read

log = logging.getLogger("autocan.v9.health")
PIDS = (0x7A, 0x7B, 0x7C, 0x83, 0x85, 0x8B, 0x9B, 0x30)
RANK = {"goed": 0, "let op": 1, "slecht": 2}
TOO_OFTEN_KM = 200.0            # rule of thumb: a healthy filter goes 300 to 1000 km between two cleaning burns
MIN_WATCHED_KM = 100.0
TICK_S = 20.0
MOVING_KMH, GAP_S = 3.0, 120.0
ROLES = (("soot_pct", 15), ("ash_pct", 10), ("soot_mass", 2), ("soot_calc", 2), ("soot_limit", 2), ("since_km", 5), ("avg_km", 30), ("dp_kpa", 3),
         ("adblue_pct", 8), ("adblue_km", 100), ("interrupted", 0), ("active", 0))


def summary(values: list[read.Value], std: dict[str, float]) -> dict:
    out: dict[str, float] = {}
    for role, tol in ROLES:
        if role in std:
            out[role] = std[role]
            continue
        per = [v.value for v in read.numbered(values, role, tol).values()]
        if per:                                             # two banks: the one that is worst off counts
            out[role] = round(min(per) if role in ("since_km", "avg_km", "adblue_pct", "adblue_km") else max(per), 2)
    out.update({k: v for k, v in std.items() if k.startswith(("nox_", "dpf_temp", "nox_reagent_level")) or k == "warmups"})
    return out


def _regen_part(now: dict, add: Callable) -> None:
    if now.get("active"):
        add("active", "let op", _t("De auto brandt het filter nu schoon. Rij rustig door en zet de motor niet af tot het klaar is, meestal tien tot twintig minuten."))
    if (n := now.get("interrupted")):
        add("interrupted", "let op", _t("De auto telde {n} onderbroken schoonmaakbeurten. Rij af en toe twintig minuten door op een vaste snelheid.", n=int(n)))


def filled(now: dict) -> float | None:
    """How full of soot, in percent: as the car says it, or from the mass and the limit."""
    mass, limit = now.get("soot_mass", now.get("soot_calc")), now.get("soot_limit")
    return now["soot_pct"] if now.get("soot_pct") is not None else round(100 * max(0.0, mass) / limit, 1) if mass is not None and limit else None


def judge(now: dict, log_: dict | None = None) -> dict:
    """{verdict, parts, missing} from one reading and what the watch saw while driving ({km, burns: [{t, km, done}]})."""
    parts: list[dict] = []
    missing: list[str] = []

    def add(pid: str, verdict: str | None, text: str) -> None:
        parts.append({"id": pid, "verdict": verdict, "text": text})
    soot, mass = filled(now), now.get("soot_mass", now.get("soot_calc"))
    if soot is not None:
        v = "slecht" if soot >= 120 else "let op" if soot >= 90 else "goed"
        add("soot", v, _t("Het filter zit voor {v} vol met roet.", v=nl(soot, 0, "%")) + " " +
            (_t("Dat is te vol: laat het nakijken voor het verstopt raakt.") if v == "slecht" else _t("Tijd voor een langere rit, zodat de auto het kan schoonbranden.") if v == "let op" else _t("Dat is gewoon.")))
    elif mass is not None:
        add("soot", None, _t("De auto geeft een roetwaarde van {v}, maar niet hoeveel er in het filter past. Vergelijk ze met een volgende meting.", v=nl(mass, 1)))
    else:
        missing.append(_t("De auto geeft niet door hoe vol het roetfilter zit."))
    if (ash := now.get("ash_pct")) is not None:
        v = "slecht" if ash >= 100 else "let op" if ash >= 80 else "goed"
        add("ash", v, _t("As neemt {v} van de ruimte in.", v=nl(ash, 0, "%")) + " " + (_t("As brandt niet weg: het filter moet gereinigd of vervangen worden.") if v != "goed" else _t("As brandt niet weg en groeit langzaam.")))
    if (avg := now.get("avg_km")):
        v = "let op" if avg < TOO_OFTEN_KM else "goed"
        add("often", v, _t("De auto brandt het filter gemiddeld om de {km} schoon ({n} keer per 100 km).", km=nl(avg, 0, "km"), n=nl(100 / avg, 1)) +
            (" " + _t("Dat is vaak: veel korte ritten, of de motor maakt te veel roet.") if v == "let op" else ""))
    if (since := now.get("since_km")) is not None:
        add("since", None, _t("Laatste schoonmaakbeurt: {km} geleden.", km=nl(since, 0, "km")))
    _regen_part(now, add)
    w = log_ or {}
    burns, km = w.get("burns") or [], float(w.get("km") or 0)
    if km >= MIN_WATCHED_KM:
        per = 100 * len(burns) / km
        add("watched", "let op" if len(burns) >= 2 and km / len(burns) < TOO_OFTEN_KM else "goed",
            _t("Tijdens {km} meerijden zag AutoCAN {n} schoonmaakbeurten: {p} per 100 km.", km=nl(km, 0, "km"), n=len(burns), p=nl(per, 1)))
    cut = [b for b in burns[-5:] if b.get("done") is False]
    if len(cut) >= 2:
        add("cut", "let op", _t("Bij {n} van de laatste {m} beurten ging de motor te vroeg uit. Zo raakt het filter steeds voller.", n=len(cut), m=len(burns[-5:])))
    ad = now.get("adblue_pct")
    if ad is not None:
        v = "slecht" if ad < 5 else "let op" if ad < 15 else "goed"
        add("adblue", v, _t("AdBlue: nog {v}.", v=nl(ad, 0, "%")) + (" " + _t("Vul bij. Met een lege tank start de auto niet meer opnieuw.") if v != "goed" else ""))
    if (left := now.get("adblue_km")) is not None:
        add("adblue_km", "slecht" if left < 300 else "let op" if left < 1000 else "goed", _t("Met deze AdBlue kan je nog {km} rijden.", km=nl(left, 0, "km")))
    nox = [now.get(f"nox_{i}") for i in (1, 2)]
    if None not in nox:
        add("nox", None, _t("NOx voor de katalysator {a} ppm, erna {b} ppm.", a=nl(nox[0], 0), b=nl(nox[1], 0)))
    ranks = [RANK[p["verdict"]] for p in parts if p["verdict"]]
    about = {"soot", "ash", "often", "watched", "cut", "interrupted", "active"}
    filt = [p for p in parts if p["id"] in about and p["verdict"]]
    return {"verdict": ("goed", "let op", "slecht")[max(ranks)] if filt else "onbekend", "parts": parts, "missing": missing}


async def measure(session: Any, job: Any, gas: bool) -> dict:
    todo = read.wanted(session.vehicles.profile(), "dpf", gas, (session.vehicles.probe_result() or {}).get("commands"))
    std = await read.standard(session, PIDS)
    for k in ("def_level", "nox_reagent_level"):
        if k in std:
            std.setdefault("adblue_pct", std[k])
    rd = read.Reader(session, lambda p, text: job.update(p, text))
    got = summary(await rd.ask(todo), std)
    return {"t": time.time(), "values": got, "answered": rd.answered, "truncated": rd.truncated}


class Watch:
    """Runs only after the person switched it on. Every 20 seconds it asks the few values this car answered before, and keeps count of the burns."""

    def __init__(self, session: Any, keep: Callable[[dict], None], clock: Callable[[], float] = time.time):
        self.s, self.keep, self.clock = session, keep, clock
        self.task: asyncio.Task | None = None
        self.state = {"km": 0.0, "burns": []}
        self.todo: list = []
        self.standard = False
        self.burn: dict | None = None
        self.last: dict = {}
        self.still = 0.0
        self.t = 0.0
        self.misses = 0
        self.saved_km = 0.0

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, answered: list, standard: bool, state: dict) -> None:
        self.todo = [x for x in answered if any(f.role in ("active", "since_km", "soot_mass", "soot_calc", "soot_pct") for _, f in x[1])]
        self.standard, self.state = standard, {"km": float(state.get("km") or 0), "burns": list(state.get("burns") or [])}
        self.last, self.burn, self.t, self.still, self.misses = {}, None, 0.0, 0.0, 0
        if not self.running:
            self.task = asyncio.create_task(self._run(), name="roetfilter-wacht")

    async def stop(self) -> None:
        task, self.task = self.task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._close(False)

    async def _run(self) -> None:
        while True:
            try:
                if not self.s.jobs.running() and not self.s._writing_to_car():
                    std = await read.standard(self.s, (0x8B,)) if self.standard else {}
                    self.seen(summary(await read.Reader(self.s).ask(self.todo), std))
            except AdapterError as e:
                log.debug("roetfilter-wacht: %s", e)
                self.seen({})
            except Exception:  # noqa: BLE001 - the watch may fail, the app may not
                log.exception("roetfilter-wacht")
            await asyncio.sleep(TICK_S)

    def _speed(self) -> float | None:
        v = self.s.bus.fresh("speed", TICK_S)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def seen(self, now: dict) -> None:
        """One look at the values: counts kilometres and burns, and says when driving on matters."""
        t, v = self.clock(), self._speed()
        dt = min(t - self.t, GAP_S) if self.t else 0.0
        self.t = t
        if v is not None:
            self.state["km"] += v * dt / 3600
        self.misses = 0 if now else self.misses + 1
        fell = "since_km" in now and "since_km" in self.last and now["since_km"] < self.last["since_km"] - 1
        busy = bool(now.get("active"))
        if busy and self.burn is None:
            self.burn = {"t": t, "since": self.last.get("since_km", now.get("since_km"))}
            self.still = 0.0
            self.s.toast("info", _t("Het roetfilter brandt zich nu schoon. Rij rustig door en zet de motor niet af, meestal tien tot twintig minuten."))
        elif busy and v is not None and v < MOVING_KMH:
            before, self.still = self.still, self.still + dt
            if before < 60 <= self.still:
                self.s.toast("warn", _t("Het roetfilter is nog niet klaar met schoonbranden. Rij nog even door als dat veilig kan."))
        elif self.burn is not None and (not busy and now or self.misses >= 3):
            since, before = now.get("since_km"), self.burn["since"]
            self._close(bool(now) and (since is None or since < 30 or before is not None and since < before))
        elif fell:                                          # a car that only tells the distance: the burn was over before we saw it
            self.state["burns"].append({"t": t, "done": True})
            self._save()
        if now:
            self.last = {**self.last, **now}
        if self.state["km"] - self.saved_km >= 5:
            self._save()

    def _close(self, done: bool) -> None:
        if self.burn is not None:
            self.state["burns"].append({"t": self.burn["t"], "done": done})
            self.burn = None
            if not done:
                self.s.toast("warn", _t("Het schoonbranden van het roetfilter werd onderbroken. Maak binnenkort een rit van twintig minuten op een vaste snelheid."))
        self._save()

    def _save(self) -> None:
        self.state["burns"], self.saved_km = self.state["burns"][-100:], self.state["km"]
        self.keep(dict(self.state))
