"""Tyre sets per car (tread, where they are, kilometres driven on them) and tyre pressures through the open signal lists of the make.

Pressures: many makes have public numbers for the four wheels (OBDb, autocan/vehicles/obdb.py). Those are asked with the same read-only
request builder as every other value of the make, one at a time, and only while no other job runs. A wheel without an answer stays empty.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Callable

from ...core.model import AdapterError, Capability, NotConnected, Unsupported
from ...extras.common import JsonStore, find, iso_date, new_id, num
from ...i18n import t as _t
from ...session.errors import BadRequest
from ...vehicles.condition import hold_reason
from ...vehicles.probe import ask_command
from .money import words

WHEELS = ("vl", "vr", "al", "ar")
SEASONS = ("zomer", "winter", "vierseizoenen")
EVENTS = ("gemonteerd", "afgehaald", "gewisseld", "gemeten")
METRIC = {f"{a}{b}Tire{what}": (w, key) for a, b, w in (("front", "Left", "vl"), ("front", "Right", "vr"), ("rear", "Left", "al"), ("rear", "Right", "ar"))
          for what, key in (("Pressure", "kpa"), ("Temperature", "temp"))}
TO_KPA = {"bar": 100.0, "bars": 100.0, "kpa": 1.0, "kilopascal": 1.0, "psi": 6.894757}
PLAUSIBLE = {"kpa": (50.0, 1200.0), "temp": (-45.0, 150.0)}     # outside: no sensor, or a wrongly described value
MAX_COMMANDS, TOTAL_S = 24, 25.0
LEGAL_MM = 1.6                  # Directive 89/459/EEC: at least 1.6 mm in the main grooves of a car tyre


class TyreSets:
    def __init__(self, home: Path, car_km: Callable[[str], float | None], clock: Callable[[], float] = time.time):
        self._km, self._clock = car_km, clock
        self._store = JsonStore(Path(home) / "banden.json", lambda: {"sets": []})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("sets"), list):
            self._store.data = {"sets": []}

    @property
    def _sets(self) -> list[dict]:
        return self._store.data["sets"]

    def save_set(self, car: str, b: dict, sid: str | None = None) -> dict:
        cur = find(self._sets, sid, "Deze bandenset") if sid else {}
        season = b.get("season", cur.get("season"))
        if season not in SEASONS:
            raise BadRequest(_t("Kies zomer, winter of vier seizoenen."))
        new = {"season": season, **{k: words(b.get(k, cur.get(k)), what, n) for k, what, n in (
            ("name", _t("De naam"), 60), ("size", _t("De maat"), 30), ("dot", _t("De productieweek"), 12), ("place", _t("De bewaarplaats"), 60))}}
        if sid:
            cur.update(new)
        else:
            if len(self._sets) >= 2000:
                raise BadRequest(_t("De lijst is vol."))
            cur = {"id": new_id(), "car": car, "events": [], **new}
            self._sets.append(cur)
        self._store.save()
        return self._view(cur)

    def event(self, sid: str, b: dict) -> dict:
        s = find(self._sets, sid, "Deze bandenset")
        what = b.get("what")
        if what not in EVENTS:
            raise BadRequest(_t("Kies wat er gebeurde."))
        km = num(b.get("km"), _t("De kilometerstand"), 0, 5_000_000)
        if km is None:
            km = self._km(s["car"])
        mm = {w: num((b.get("mm") or {}).get(w), _t("De profieldiepte"), 0, 20) for w in WHEELS} if b.get("mm") else None
        if what == "gemeten" and not any(v is not None for v in (mm or {}).values()):
            raise BadRequest(_t("Vul minstens één profieldiepte in."))
        day = iso_date(b.get("date"), _t("De datum")) or time.strftime("%Y-%m-%d", time.localtime(self._clock()))
        if what == "gemonteerd":
            for o in self._sets:                                 # one set can be on the car
                if o is not s and o["car"] == s["car"] and self._mounted(o):
                    o["events"].append({"date": day, "km": km, "what": "afgehaald", "mm": None})
        s["events"] = (s["events"] + [{"date": day, "km": km, "what": what, "mm": mm}])[-200:]
        self._store.save()
        return self._view(s)

    def delete(self, sid: str) -> None:
        self._sets.remove(find(self._sets, sid, "Deze bandenset"))
        self._store.save()

    def drop_car(self, car: str) -> None:
        self._store.data["sets"] = [s for s in self._sets if s["car"] != car]
        self._store.save()

    @staticmethod
    def _mounted(s: dict) -> bool:
        return next((e["what"] == "gemonteerd" for e in reversed(s["events"]) if e["what"] in ("gemonteerd", "afgehaald")), False)

    def _driven(self, s: dict) -> float | None:
        """Kilometres on this set; None as soon as one of the needed readings is missing."""
        total, start = 0.0, None
        for e in s["events"]:
            if e["what"] == "gemonteerd":
                if e["km"] is None:
                    return None
                start = e["km"]
            elif e["what"] == "afgehaald" and start is not None:
                if e["km"] is None:
                    return None
                total, start = total + max(0, e["km"] - start), None
        if start is not None:
            now = self._km(s["car"])
            if now is None:
                return None
            total += max(0, now - start)
        return total

    def _view(self, s: dict) -> dict:
        meas = [e for e in s["events"] if e.get("mm")]
        low = min((v for v in (meas[-1]["mm"].values() if meas else ()) if v is not None), default=None)
        return {**s, "events": list(reversed(s["events"])), "mounted": self._mounted(s), "driven": self._driven(s), "low_mm": low,
                "measured": meas[-1]["mm"] if meas else None, "worn": low is not None and low < LEGAL_MM}

    def view(self, car: str) -> list[dict]:
        return sorted((self._view(s) for s in self._sets if s["car"] == car), key=lambda s: not s["mounted"])


def commands(profile: Any) -> list[Any]:
    """The requests of this make that carry a tyre pressure or temperature; those of the model itself first."""
    out = [c for c in profile.commands if c.unsupported is None and c.address is not None and any(s.suggested in METRIC and not s.hidden for s in c.signals)]
    return sorted(out, key=lambda c: c.layer == "obdb_make")[:MAX_COMMANDS]


async def read_pressures(session: Any) -> dict:
    """{wheels: {vl: {kpa, temp}}, asked, answered}. Read only."""
    ad = session.conn.require()
    if not ad.has(Capability.DIAG):
        raise Unsupported(_t("Deze verbinding kan geen waarden vragen. Verbind met een adapter."))
    cmds = commands(session.vehicles.profile())
    if not cmds:
        return {"wheels": {}, "asked": 0, "answered": 0}
    wheels: dict[str, dict] = {}
    asked = answered = 0

    async def ask_all() -> None:
        nonlocal asked, answered
        for c in cmds:
            want = [s for s in c.signals if s.suggested in METRIC and not s.hidden and METRIC[s.suggested][1] not in wheels.get(METRIC[s.suggested][0], {})]
            if not want or hold_reason(c, session.bus):
                continue
            asked += 1
            state, payload, _nrc = await ask_command(ad, c, 1.0)
            if state == "antwoordt" and payload is not None:
                answered += 1
                data = c.response_data(payload) or b""
                for s in want:
                    d = s.decode(data, payload)
                    wheel, key = METRIC[s.suggested]
                    if d.ok and isinstance(d.value, (int, float)) and not isinstance(d.value, bool):
                        v = _metric(float(d.value), (d.unit or s.unit or "").lower(), key)
                        if v is not None and PLAUSIBLE[key][0] <= v <= PLAUSIBLE[key][1]:
                            wheels.setdefault(wheel, {})[key] = round(v, 1)
            await asyncio.sleep(0.06)
    try:
        await asyncio.wait_for(ask_all(), TOTAL_S)
    except NotConnected:
        raise
    except (asyncio.TimeoutError, AdapterError):
        pass                                                     # what was read stays valid; the rest shows as empty
    return {"wheels": wheels, "asked": asked, "answered": answered}


def _metric(v: float, unit: str, key: str) -> float | None:
    if key == "kpa":
        return v * TO_KPA[unit] if unit in TO_KPA else None
    return (v - 32) * 5 / 9 if unit in ("°f", "fahrenheit") else v if unit in ("°c", "celsius") else None
