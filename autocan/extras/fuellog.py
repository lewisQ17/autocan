"""Fuel log per car of the garage: real consumption by the full-tank method and a correction factor.

Real consumption = litres put in between two full tanks / kilometres driven in between. The factor compares that with what
AutoCAN's own trips (or the figure typed in from the dashboard) say over the same stretch: real / shown. Nothing is estimated:
without two full tanks, or without a figure to compare with, the field stays empty."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from ..i18n import t as _t
from ..session.errors import BadRequest
from .common import JsonStore, check_id, find, iso_date, new_id, num

MAX_ENTRIES = 5000


class FuelLog:
    def __init__(self, home: Path, trips: Callable[[], list] | None = None, clock: Callable[[], float] = time.time):
        self._store = JsonStore(Path(home) / "tankbeurten.json", lambda: {"entries": []})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("entries"), list):
            self._store.data = {"entries": []}
        self._trips = trips
        self._clock = clock

    @property
    def _e(self) -> list[dict]:
        return self._store.data["entries"]

    def add(self, car: str | None, body: dict) -> dict:
        if len(self._e) >= MAX_ENTRIES:
            raise BadRequest(_t("Het tankboek is vol."))
        entry = {"id": new_id(), "car": car or "", "t": self._clock(),
                 "date": iso_date(body.get("date"), "De datum") or time.strftime("%Y-%m-%d", time.localtime(self._clock())),
                 "km": num(body.get("km"), "De kilometerstand", 0, 5_000_000, required=True),
                 "liters": num(body.get("liters"), "Het aantal liter", 0.5, 2000, required=True),
                 "price": num(body.get("price"), "De prijs per liter", 0.01, 19.99),
                 "shown": num(body.get("shown"), "Het verbruik op het dashboard", 0.5, 200),
                 "full": body.get("full") is not False}
        self._e.append(entry)
        self._store.save()
        return dict(entry)

    def delete(self, ident: str) -> None:
        self._e.remove(find(self._e, check_id(ident, "tankbeurt-id"), "Deze tankbeurt"))
        self._store.save()

    def _trip_l100(self, t0: float, t1: float, km: float) -> float | None:
        """Consumption according to the trips between two fills; only when they cover at least half of the distance."""
        dist = litres = 0.0
        for trip in (self._trips() if self._trips else []) or []:
            start = trip.get("started")
            sm = trip.get("summary") or {}
            fuel = (sm.get("fuel") or {}).get("liters")
            d = sm.get("distance_km")
            if isinstance(start, (int, float)) and t0 <= start <= t1 and isinstance(fuel, (int, float)) and isinstance(d, (int, float)):
                dist, litres = dist + d, litres + fuel
        return 100.0 * litres / dist if dist > 0 and dist >= 0.5 * km else None

    def view(self, car: str | None) -> dict:
        entries = sorted((dict(e) for e in self._e if e.get("car") == (car or "")), key=lambda e: (e["km"], e["t"]))
        prev = None            # last full tank
        litres = 0.0
        tot_l = tot_km = 0.0
        factors: list[float] = []
        for e in entries:
            e.update(l100=None, factor=None, compare=None)
            if prev is not None:
                litres += e["liters"]
            if not e["full"]:
                continue
            if prev is not None and e["km"] > prev["km"]:
                km = e["km"] - prev["km"]
                e["l100"] = round(100.0 * litres / km, 2)
                tot_l, tot_km = tot_l + litres, tot_km + km
                shown = e.get("shown") or self._trip_l100(prev["t"], e["t"], km)
                if shown:
                    e["compare"] = round(shown, 2)
                    e["factor"] = round(e["l100"] / shown, 3)
                    factors.append(e["factor"])
            prev, litres = e, 0.0
        return {"entries": entries[::-1], "l100": round(100.0 * tot_l / tot_km, 2) if tot_km else None,
                "factor": round(sum(factors) / len(factors), 3) if factors else None}
