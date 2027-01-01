"""What a car costs: charging sessions and other expenses next to the fuel log, per year, with CO2 from stated factors.

Fuel entries stay in the fuel log (extras/fuellog.py) and are read from there. Nothing is estimated without saying so: an entry without a
price has no price, CO2 of electricity exists only after the user typed the figure of his own supplier or country.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from ...extras.common import JsonStore, find, iso_date, new_id, num
from ...extras.fuellog import FuelLog
from ...i18n import t as _t
from ...session.errors import BadRequest
from .documents import csv_text
from .money import euro, half_up, whole, words

KINDS = ("laden", "onderhoud", "banden", "verzekering", "belasting", "keuring", "parkeren", "andere")
TRIP_KINDS = ("zakelijk", "prive", "woonwerk")
MAX = 20_000
# kg CO2 per litre burned: US EPA, "Greenhouse Gas Emissions from a Typical Passenger Vehicle" (8,887 g per US gallon of petrol, 10,180 g diesel),
# divided by 3.785412 litres. Only what leaves the exhaust; making and transporting the fuel is not in it.
CO2_PER_L = {"benzine": 2.348, "hybride": 2.348, "diesel": 2.689}
TRIP_ID = re.compile(r"^\d{8}-\d{6}(-\d{1,2})?$")


def kind_name(k: str) -> str:
    return {"tanken": _t("Tanken"), "laden": _t("Laden"), "onderhoud": _t("Onderhoud"), "banden": _t("Banden"), "verzekering": _t("Verzekering"),
            "belasting": _t("Wegenbelasting"), "keuring": _t("Keuring"), "parkeren": _t("Parkeren en tol"), "andere": _t("Andere kosten")}[k]


def trip_name(k: str) -> str:
    return {"zakelijk": _t("Zakelijk"), "prive": _t("Privé"), "woonwerk": _t("Woon-werk")}.get(k, _t("Niet ingedeeld"))


def kwh_per_100(rows: list[dict]) -> float | None:
    """Real use of an electric car: what went in between two sessions that ended at (almost) the same charge level, over the kilometres.

    Like full tank to full tank. Everything charged in between counts; without kilometres or an end level there is no answer.
    """
    rows = sorted((r for r in rows if r["kind"] == "laden" and r.get("kwh")), key=lambda r: (r["date"], r.get("km") or 0))
    kwh = km = 0.0
    start: dict | None = None
    between = 0.0
    for r in rows:
        if start is not None:
            between += r["kwh"]
        if r.get("km") is None or r.get("soc_to") is None:
            continue
        if start is None:
            start, between = r, 0.0
        elif abs(r["soc_to"] - start["soc_to"]) <= 3 and r["km"] > start["km"]:
            kwh, km = kwh + between, km + r["km"] - start["km"]
            start, between = r, 0.0
    return round(100 * kwh / km, 1) if km else None


class Costs:
    def __init__(self, home: Path, garage: Callable[[], dict], trips: Callable[[], list], clock: Callable[[], float] = time.time):
        self.home = Path(home)
        self._garage, self._trips, self._clock = garage, trips, clock
        self._store = JsonStore(self.home / "kosten.json", lambda: {"entries": [], "g_kwh": None, "trips": {}})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("entries"), list):
            self._store.data = {"entries": [], "g_kwh": None, "trips": {}}

    @property
    def d(self) -> dict:
        return self._store.data

    def add(self, car: str, b: dict) -> dict:
        if len(self.d["entries"]) >= MAX:
            raise BadRequest(_t("De lijst is vol."))
        kind = b.get("kind")
        if kind not in KINDS:
            raise BadRequest(_t("Kies een soort kost."))
        e: dict[str, Any] = {"id": new_id(), "car": car, "kind": kind, "date": iso_date(b.get("date"), _t("De datum")) or date.fromtimestamp(self._clock()).isoformat(),
                             "km": num(b.get("km"), _t("De kilometerstand"), 0, 5_000_000), "note": words(b.get("note"), _t("De notitie"), 200),
                             "cents": None if b.get("cents") is None else whole(b["cents"], _t("Het bedrag"), 0, 100_000_000)}
        if kind == "laden":
            e["kwh"] = num(b.get("kwh"), _t("Het aantal kWh"), 0.1, 1000, required=True)
            e["soc_from"] = num(b.get("soc_from"), _t("De lading bij het begin"), 0, 100)
            e["soc_to"] = num(b.get("soc_to"), _t("De lading op het einde"), 0, 100)
            if None not in (e["soc_from"], e["soc_to"]) and e["soc_to"] <= e["soc_from"]:
                raise BadRequest(_t("De lading op het einde moet hoger zijn dan bij het begin."))
        elif e["cents"] is None:
            raise BadRequest(_t("Vul het bedrag in."))
        self.d["entries"].append(e)
        self._store.save()
        return dict(e)

    def delete(self, ident: str) -> None:
        self.d["entries"].remove(find(self.d["entries"], ident, "Deze kost"))
        self._store.save()

    def drop_car(self, car: str) -> None:
        self.d["entries"] = [e for e in self.d["entries"] if e["car"] != car]
        self._store.save()

    def set_factor(self, v: Any) -> None:
        self.d["g_kwh"] = num(v, _t("De uitstoot per kWh"), 0, 2000)
        self._store.save()

    def rows(self, car: str, filled: dict | None = None) -> list[dict]:
        """Own entries and the fuel log of this car in one list, newest first. Fuel entries keep their own place (`ref` tanken)."""
        fills = (filled or FuelLog(self.home).view(car))["entries"]           # read fresh: the fuel log route writes through its own copy
        out = [dict(e) for e in self.d["entries"] if e["car"] == car]
        for f in fills:
            out.append({"id": f["id"], "kind": "tanken", "date": f["date"], "km": f["km"], "liters": f["liters"], "l100": f["l100"], "note": "",
                        "cents": half_up(round(f["liters"] * f["price"] * 1000), 10) if f.get("price") else None})
        return sorted(out, key=lambda e: (e["date"], e.get("km") or 0), reverse=True)

    def view(self, car: dict, fuel_log: FuelLog | None = None) -> dict:
        filled = (fuel_log or FuelLog(self.home)).view(car["id"])
        rows = self.rows(car["id"], filled)
        factor, g_kwh = CO2_PER_L.get(car.get("fuel_type") or ""), self.d["g_kwh"]
        years: dict[str, dict] = {}
        for e in rows:
            y = years.setdefault(e["date"][:4], {"year": e["date"][:4], "cents": 0, "no_price": 0, "liters": 0.0, "kwh": 0.0, "kinds": {}, "kms": []})
            if e["cents"] is None:
                y["no_price"] += 1
            else:
                y["cents"] += e["cents"]
                y["kinds"][e["kind"]] = y["kinds"].get(e["kind"], 0) + e["cents"]
            y["liters"] += e.get("liters") or 0
            y["kwh"] += e.get("kwh") or 0
            if e.get("km") is not None:
                y["kms"].append(e["km"])
        for y in years.values():
            kms = y.pop("kms")
            y["km"] = max(kms) - min(kms) if len(kms) > 1 and max(kms) > min(kms) else None
            fuel = y["liters"] * factor if y["liters"] and factor else None if y["liters"] else 0.0
            power = y["kwh"] * g_kwh / 1000 if y["kwh"] and g_kwh is not None else None if y["kwh"] else 0.0
            y["co2_kg"] = round(fuel + power) if None not in (fuel, power) and (y["liters"] or y["kwh"]) else None
            y["liters"], y["kwh"] = round(y["liters"], 1), round(y["kwh"], 1)
        kms = [e["km"] for e in rows if e.get("km") is not None]
        dist = max(kms) - min(kms) if kms else 0
        first = min((e["date"] for e in rows if e.get("km") is not None), default="")
        # what was paid up to the first known kilometre reading belongs to the kilometres before it
        paid = sum(e["cents"] for e in rows if e["cents"] is not None and e["date"] > first)
        return {"car": car["id"], "entries": rows, "years": sorted(years.values(), key=lambda y: y["year"], reverse=True),
                "kwh100": kwh_per_100(rows), "l100": filled["l100"], "factor": filled["factor"], "per_km_cents": round(paid / dist, 1) if dist >= 100 and paid else None, "g_kwh": g_kwh,
                "electric": car.get("fuel_type") == "elektrisch", "co2_note": self.co2_note(car)}

    def co2_note(self, car: dict) -> str:
        ft = car.get("fuel_type")
        if ft == "elektrisch":
            return _t("CO2 van stroom hangt af van je leverancier of land. Vul dat getal in, dan rekent AutoCAN ermee.")
        if ft == "hybride":
            return _t("Gerekend met {f} kg CO2 per liter benzine (cijfer van de Amerikaanse milieudienst EPA), alleen wat uit de uitlaat komt.", f="2,35")
        if ft in CO2_PER_L:
            return _t("Gerekend met {f} kg CO2 per liter (cijfer van de Amerikaanse milieudienst EPA), alleen wat uit de uitlaat komt.",
                      f=f"{CO2_PER_L[ft]:.2f}".replace(".", ","))
        if ft:
            return _t("Voor deze brandstof heeft AutoCAN geen CO2-cijfer.")
        return _t("Kies bij de auto welke brandstof hij gebruikt, dan rekent AutoCAN ook de CO2 uit.")

    # ---- trips: business or private ----------------------------------------------------------------------------
    def tag_trip(self, trip: str, b: dict) -> dict:
        if not TRIP_ID.match(trip):
            raise BadRequest(_t("Ongeldige rit-id."))
        kind = b.get("kind") or None
        if kind is not None and kind not in TRIP_KINDS:
            raise BadRequest(_t("Kies zakelijk, privé of woon-werk."))
        tag = {"kind": kind, "note": words(b.get("note"), _t("De notitie"), 200)}
        if kind is None and not tag["note"]:
            self.d["trips"].pop(trip, None)
        else:
            self.d["trips"][trip] = tag
        self._store.save()
        return tag

    def trip_tags(self) -> dict:
        return dict(self.d["trips"])

    def trips_csv(self, year: int) -> str:
        rows, sums = [], {}
        cars = {c["vin"]: c["name"] for c in self._garage()["cars"] if c.get("vin")}
        for tr in sorted(self._trips(), key=lambda x: x.get("started") or 0):
            t0 = tr.get("started")
            if not t0 or datetime.fromtimestamp(t0).year != year:
                continue
            tag = self.d["trips"].get(tr["id"], {})
            km = (tr.get("summary") or {}).get("distance_km") or 0
            end = tr.get("ended")
            sums[tag.get("kind") or ""] = sums.get(tag.get("kind") or "", 0) + km
            rows.append([datetime.fromtimestamp(t0).strftime("%Y-%m-%d"), datetime.fromtimestamp(t0).strftime("%H:%M"),
                         datetime.fromtimestamp(end).strftime("%H:%M") if end else "", cars.get(tr.get("vin"), ""), f"{km:.1f}".replace(".", ","),
                         trip_name(tag.get("kind") or ""), tag.get("note", "")])
        for k, km in sorted(sums.items()):
            rows.append(["", "", "", _t("Samen"), f"{km:.1f}".replace(".", ","), trip_name(k), ""])
        return csv_text([_t("Datum"), _t("Begin"), _t("Einde"), _t("Auto"), "km", _t("Soort rit"), _t("Notitie")], rows)

    def csv(self, year: int | None) -> str:
        """Every expense of every car, then one total per car, year and kind."""
        rows, totals = [], {}
        for car in self._garage()["cars"]:
            for e in reversed(self.rows(car["id"])):
                if year and not e["date"].startswith(str(year)):
                    continue
                rows.append([car["name"], e["date"], kind_name(e["kind"]), _n(e.get("km")), _n(e.get("liters")), _n(e.get("kwh")),
                             "" if e["cents"] is None else euro(e["cents"]), e["note"]])
                if e["cents"] is not None:
                    key = (car["name"], e["date"][:4], kind_name(e["kind"]))
                    totals[key] = totals.get(key, 0) + e["cents"]
        for (name, y, k), c in sorted(totals.items()):
            rows.append([name, y, _t("Totaal {kind}", kind=k), "", "", "", euro(c), ""])
        return csv_text([_t("Auto"), _t("Datum"), _t("Soort"), "km", _t("Liter"), "kWh", _t("Bedrag"), _t("Notitie")], rows)


def _n(v: Any) -> str:
    return "" if v is None else f"{v:g}".replace(".", ",") if v < 1e5 else str(round(v))
