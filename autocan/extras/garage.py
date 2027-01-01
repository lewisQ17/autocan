"""Garage: more than one car, one of them active. Everything per car (kilometres, fuel price, maintenance, dyno results) hangs on
the car id; the VIN of a scan switches to the right car or offers to create one.

Stored in <home>/garage.json. Nothing here talks to the car and nothing leaves the computer. The kilometre reading is only
ever updated from the odometer PID (A6) or by hand; an odometer that goes backwards is not believed (it is shown as a note).
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest
from .common import JsonStore, check_id, find, iso_date, new_id, num, text

log = logging.getLogger("autocan.extras.garage")

VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
FUELS = ("benzine", "diesel", "lpg", "cng", "hybride", "elektrisch", "andere")
MAX_CARS = 500                 # a fleet; customers of a garage have their own private list (v9/garage/books.py)


class Garage:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time,
                 on_activate: Callable[[dict | None, str | None], None] | None = None):
        self._clock = clock
        self._on_activate = on_activate
        self.on_delete: list[Callable[[str], None]] = []     # other parts that keep something per car clean up after themselves
        self._store = JsonStore(Path(home) / "garage.json", lambda: {"version": 1, "active": None, "cars": []})
        d = self._store.data
        if not isinstance(d, dict) or not isinstance(d.get("cars"), list):
            self._store.data = {"version": 1, "active": None, "cars": []}
        self.suggestion: dict | None = None      # set by observe_vehicle: a scanned VIN that is not in the garage yet

    # ---- reading -----------------------------------------------------------------------------------------------
    @property
    def _d(self) -> dict:
        return self._store.data

    def list(self) -> dict:
        return {"cars": [dict(c) for c in self._d["cars"]], "active": self._d.get("active"), "suggestion": self.suggestion,
                "note_nl": ("Elke auto heeft zijn eigen kilometerstand, onderhoud en brandstofprijs. Alles blijft op deze "
                            "computer; er wordt niets verstuurd."), "load_error": self._store.load_error}

    def get(self, car_id: str) -> dict:
        return dict(find(self._d["cars"], check_id(car_id, "auto-id"), "Deze auto"))

    def active(self) -> dict | None:
        aid = self._d.get("active")
        for c in self._d["cars"]:
            if c["id"] == aid:
                return dict(c)
        return None

    def fuel_price(self) -> float | None:
        c = self.active()
        return c.get("fuel_price_eur_l") if c else None

    # ---- validation --------------------------------------------------------------------------------------------
    def _clean(self, body: dict, base: dict | None) -> dict:
        if not isinstance(body, dict):
            raise BadRequest("Verwacht een JSON-object.")
        out: dict[str, Any] = dict(base or {})
        if "name" in body or base is None:
            out["name"] = text(body.get("name"), "De naam", 60, required=True)
        if "vin" in body:
            v = body.get("vin")
            v = re.sub(r"[\s\-]", "", v).upper() if isinstance(v, str) else v
            if v in (None, ""):
                out["vin"] = None
            elif not isinstance(v, str) or not VIN_RE.match(v):
                raise BadRequest("Een chassisnummer (VIN) heeft 17 tekens; de letters I, O en Q komen niet voor.")
            else:
                for c in self._d["cars"]:
                    if c.get("vin") == v and c["id"] != out.get("id"):
                        raise BadRequest(f"Dit chassisnummer staat al bij '{c['name']}'.")
                out["vin"] = v
        for k, label, n in (("make", "Het merk", 40), ("model", "Het model", 60), ("engine", "De motor", 60),
                            ("plate", "De nummerplaat", 16), ("notes", "De notitie", 500)):
            if k in body:
                out[k] = text(body.get(k), label, n)
        if "year" in body:
            out["year"] = num(body.get("year"), "Het bouwjaar", 1950, 2100, integer=True)
        if "fuel_type" in body:
            ft = body.get("fuel_type")
            if ft not in (None, "") and ft not in FUELS:
                raise BadRequest("Brandstof is een van: " + ", ".join(FUELS) + ".")
            out["fuel_type"] = ft or None
        if "fuel_price_eur_l" in body:
            p = num(body.get("fuel_price_eur_l"), "De brandstofprijs", 0.01, 19.99)
            out["fuel_price_eur_l"] = p
        if "km" in body:
            km = num(body.get("km"), "De kilometerstand", 0, 5_000_000)
            out["km"] = km
            out["km_t"] = self._clock() if km is not None else None
            out["km_source"] = "handmatig" if km is not None else None
        if "bought" in body:
            out["bought"] = iso_date(body.get("bought"), "De aankoopdatum")
        for k in ("make", "model", "engine", "plate", "notes", "vin", "year", "fuel_type", "fuel_price_eur_l", "km", "km_t",
                  "km_source", "bought"):
            out.setdefault(k, None)
        return out

    # ---- writing -----------------------------------------------------------------------------------------------
    def create(self, body: dict) -> dict:
        if len(self._d["cars"]) >= MAX_CARS:
            raise BadRequest(f"Meer dan {MAX_CARS} auto's kan niet.")
        car = self._clean(body, None)
        car["id"] = new_id()
        car["created"] = self._clock()
        self._d["cars"].append(car)
        became_active = False
        prev = self._d.get("active")
        if prev is None or body.get("activate") is True:
            self._d["active"] = car["id"]
            became_active = True
        if self.suggestion and car.get("vin") and car["vin"] == self.suggestion.get("vin"):
            self.suggestion = None
        self._store.save()
        if became_active:
            self._notify(car, prev)
        return dict(car)

    def update(self, car_id: str, body: dict) -> dict:
        cars = self._d["cars"]
        cur = find(cars, check_id(car_id, "auto-id"), "Deze auto")
        new = self._clean(body, cur)
        new["id"], new["created"] = cur["id"], cur.get("created")
        cars[cars.index(cur)] = new
        self._store.save()
        if body.get("activate") is True:
            return self.activate(new["id"])
        if self._d.get("active") == new["id"]:
            self._notify(new, new["id"])
        return dict(new)

    def activate(self, car_id: str) -> dict:
        car = find(self._d["cars"], check_id(car_id, "auto-id"), "Deze auto")
        prev = self._d.get("active")
        self._d["active"] = car["id"]
        self._store.save()
        self._notify(car, prev)
        return dict(car)

    def delete(self, car_id: str) -> dict:
        car = find(self._d["cars"], check_id(car_id, "auto-id"), "Deze auto")
        self._d["cars"].remove(car)
        was_active = self._d.get("active") == car["id"]
        if was_active:
            self._d["active"] = self._d["cars"][0]["id"] if self._d["cars"] else None
        self._store.save()
        for fn in self.on_delete:
            try:
                fn(car["id"])
            except Exception:  # noqa: BLE001 - the car is gone either way
                log.exception("opruimen na verwijderen van een auto faalde")
        if was_active:
            self._notify(self.active(), car["id"])
        return {"ok": True, "deleted": car["id"], "active": self._d.get("active")}

    def _notify(self, car: dict | None, prev: str | None = None) -> None:
        if self._on_activate is not None:
            try:
                self._on_activate(dict(car) if car else None, prev)
            except Exception:  # noqa: BLE001 - a broken listener must not break the garage
                log.exception("auto-wissel melden faalde")

    # ---- from the car ------------------------------------------------------------------------------------------
    def observe_vehicle(self, vehicle: dict | None) -> dict | None:
        """After a scan: a known VIN activates that car; an unknown VIN becomes a suggestion (never created unasked)."""
        vin = (vehicle or {}).get("vin")
        if not isinstance(vin, str) or not VIN_RE.match(vin):
            return None
        for c in self._d["cars"]:
            if c.get("vin") == vin:
                self.suggestion = None
                if self._d.get("active") != c["id"]:
                    self.activate(c["id"])
                return dict(c)
        info = (vehicle or {}).get("vin_info") or {}
        self.suggestion = {"vin": vin, "make": info.get("manufacturer"), "year": info.get("model_year"),
                           "text_nl": "Deze auto staat nog niet in je garage. Wil je hem toevoegen?"}
        return None

    def record_odometer(self, km: Any, source: str = "obd") -> dict:
        """The active car's kilometre reading from the odometer PID. Implausible values are refused, not stored."""
        car = next((c for c in self._d["cars"] if c["id"] == self._d.get("active")), None)
        if car is None:
            return {"updated": False, "reason": "Geen actieve auto."}
        if isinstance(km, bool) or not isinstance(km, (int, float)) or not 0 <= km <= 5_000_000 or km != km:
            return {"updated": False, "reason": "Onbruikbare kilometerstand."}
        cur = car.get("km")
        if cur is not None and km < cur - 1:
            return {"updated": False, "reason": (f"De auto meldt {km:.0f} km, minder dan de bewaarde {cur:.0f} km. "
                                                 "Een teller loopt niet terug: we laten de bewaarde stand staan.")}
        if cur is None or abs(km - cur) >= 1:
            car["km"], car["km_t"], car["km_source"] = round(float(km), 1), self._clock(), source
            self._store.save()
        return {"updated": True, "km": car["km"]}
