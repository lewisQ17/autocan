"""Maintenance reminders per car, on kilometres and/or date. Nothing is assumed about the car: the user types the interval from
the service booklet; AutoCAN only does the counting. Presets give titles only, never invented intervals.

Stored in <home>/maintenance.json. Status per item: ok | binnenkort | te_laat | onbekend | klaar.
"""
from __future__ import annotations

import calendar
import logging
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest
from .common import JsonStore, check_id, find, iso_date, new_id, nl, num, text

log = logging.getLogger("autocan.extras.maintenance")

SOON_KM_MIN = 500          # "binnenkort" = within 10 % of the interval, but at least this many km ...
SOON_KM_SHARE = 0.10
SOON_DAYS = 30             # ... or within this many days
MAX_ITEMS = 500
PRESETS = [
    {"id": "olie", "title": "Motorolie en oliefilter"}, {"id": "luchtfilter", "title": "Luchtfilter"},
    {"id": "interieurfilter", "title": "Interieurfilter (pollenfilter)"}, {"id": "remvloeistof", "title": "Remvloeistof"},
    {"id": "remmen", "title": "Remblokken en remschijven nakijken"}, {"id": "banden_wissel", "title": "Banden wisselen (zomer/winter)"},
    {"id": "banden_druk", "title": "Bandenspanning controleren"}, {"id": "distributie", "title": "Distributie (riem of ketting)"},
    {"id": "bougies", "title": "Bougies"}, {"id": "koelvloeistof", "title": "Koelvloeistof"},
    {"id": "accu", "title": "Accu controleren"}, {"id": "keuring", "title": "Keuring (technische controle)"},
    {"id": "verzekering", "title": "Verzekering of wegenbelasting"}, {"id": "garantie", "title": "Einde van de garantie"},
    {"id": "lease", "title": "Einde van het leasecontract"},
]
PRESET_HINT_NL = "Vul het interval in uit het onderhoudsboekje van je eigen auto; AutoCAN verzint geen intervallen."


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _d(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


def evaluate(item: dict, km_now: float | None, today: date) -> dict:
    """Status and Dutch text of one item. Unknown stays unknown: no kilometre reading means no kilometre verdict."""
    parts: list[tuple[int, str]] = []       # (rank 0 ok / 1 soon / 2 late, text)
    next_km = item.get("due_km")
    if item.get("interval_km") and item.get("last_km") is not None:
        next_km = item["last_km"] + item["interval_km"]
    next_date = _d(item.get("due_date"))
    if item.get("interval_months") and _d(item.get("last_date")):
        next_date = add_months(_d(item["last_date"]), int(item["interval_months"]))
    rem_km = rem_days = None
    unknown: list[str] = []
    if next_km is not None:
        if km_now is None:
            unknown.append("de kilometerstand is niet bekend")
        else:
            rem_km = next_km - km_now
            soon = max(SOON_KM_MIN, SOON_KM_SHARE * (item.get("interval_km") or 0))
            if rem_km < 0:
                parts.append((2, f"{nl(-rem_km, 0, 'km')} over de tijd"))
            else:
                parts.append((1 if rem_km <= soon else 0, f"over {nl(rem_km, 0, 'km')}"))
    elif item.get("interval_km"):
        unknown.append("de kilometerstand van de vorige beurt is niet ingevuld")
    if next_date is not None:
        rem_days = (next_date - today).days
        if rem_days < 0:
            parts.append((2, f"{-rem_days} dagen te laat"))
        else:
            parts.append((1 if rem_days <= SOON_DAYS else 0, f"over {rem_days} dagen ({next_date.isoformat()})"))
    elif item.get("interval_months"):
        unknown.append("de datum van de vorige beurt is niet ingevuld")
    if item.get("done") and not item.get("interval_km") and not item.get("interval_months"):
        status, msg = "klaar", "Afgevinkt."
    elif not parts:
        status = "onbekend"
        msg = ("Nog niet te berekenen: " + " en ".join(unknown) + ".") if unknown else "Geen interval of vervaldatum ingevuld."
    else:
        rank = max(r for r, _ in parts)
        status = ("ok", "binnenkort", "te_laat")[rank]
        msg = {0: "Nog tijd. ", 1: "Binnenkort aan de beurt: ", 2: "Aan de beurt, al over de tijd: "}[rank]
        msg += " en ".join(t for _, t in parts) + "."
        if unknown:
            msg += " (" + " en ".join(unknown) + ", dat deel is onbekend.)"
    return {"status": status, "text_nl": msg, "next_km": next_km, "next_date": next_date.isoformat() if next_date else None,
            "remaining_km": rem_km, "remaining_days": rem_days}


class Maintenance:
    def __init__(self, home: Path, car_km: Callable[[str | None], float | None] | None = None,
                 active_car: Callable[[], str | None] | None = None, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._car_km = car_km or (lambda _c: None)
        self._active = active_car or (lambda: None)
        self._store = JsonStore(Path(home) / "maintenance.json", lambda: {"version": 1, "items": []})
        if not isinstance(self._store.data, dict) or not isinstance(self._store.data.get("items"), list):
            self._store.data = {"version": 1, "items": []}

    @property
    def _items(self) -> list[dict]:
        return self._store.data["items"]

    def _today(self) -> date:
        return date.fromtimestamp(self._clock())

    def _view(self, it: dict) -> dict:
        km = self._car_km(it.get("car_id"))
        return {**it, **evaluate(it, km, self._today()), "km_now": km}

    def list(self, car_id: str | None = None) -> dict:
        car = car_id if car_id else self._active()
        items = [self._view(i) for i in self._items if i.get("car_id") == car]
        rank = {"te_laat": 0, "binnenkort": 1, "onbekend": 2, "ok": 3, "klaar": 4}
        items.sort(key=lambda i: (rank.get(i["status"], 9), i.get("remaining_days") if i.get("remaining_days") is not None else 10**6))
        due = [i for i in items if i["status"] in ("te_laat", "binnenkort")]
        return {"car_id": car, "items": items, "due": due, "due_count": len(due), "presets": PRESETS,
                "preset_hint_nl": PRESET_HINT_NL,
                "summary_nl": (f"{len(due)} onderhoudsbeurt(en) aan de beurt of bijna." if due else "Geen onderhoud dat nu aan de beurt is.")}

    def all_items(self) -> list[dict]:
        return [self._view(i) for i in self._items]

    def create(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise BadRequest("Verwacht een JSON-object.")
        if len(self._items) >= MAX_ITEMS:
            raise BadRequest(f"Meer dan {MAX_ITEMS} onderhoudsitems kan niet.")
        title = text(body.get("title"), "De titel", 80)
        preset = body.get("preset")
        if not title and preset:
            title = next((p["title"] for p in PRESETS if p["id"] == preset), None)
        if not title:
            raise BadRequest("Geef het onderhoud een naam (bv. 'Motorolie en oliefilter').")
        it: dict[str, Any] = {
            "id": new_id(), "car_id": body.get("car_id") or self._active(), "title": title, "preset": preset or None,
            "interval_km": num(body.get("interval_km"), "Het interval in km", 100, 1_000_000, integer=True),
            "interval_months": num(body.get("interval_months"), "Het interval in maanden", 1, 240, integer=True),
            "last_km": num(body.get("last_km"), "De kilometerstand van de vorige beurt", 0, 5_000_000),
            "last_date": iso_date(body.get("last_date"), "De datum van de vorige beurt"),
            "due_km": num(body.get("due_km"), "De vervalkilometerstand", 0, 5_000_000),
            "due_date": iso_date(body.get("due_date"), "De vervaldatum"),
            "notes": text(body.get("notes"), "De notitie", 500), "history": [], "created": self._clock(), "done": False}
        if it["car_id"] is not None:
            check_id(it["car_id"], "auto-id")
        if not any(it[k] for k in ("interval_km", "interval_months", "due_km", "due_date")):
            raise BadRequest("Vul een interval (km of maanden) of een vervaldatum/-kilometerstand in.")
        self._items.append(it)
        self._store.save()
        return self._view(it)

    def done(self, item_id: str, body: dict | None = None) -> dict:
        body = body or {}
        it = find(self._items, check_id(item_id, "onderhoud-id"), "Dit onderhoud")
        km = num(body.get("km"), "De kilometerstand", 0, 5_000_000)
        if km is None:
            km = self._car_km(it.get("car_id"))
        day = iso_date(body.get("date"), "De datum") or self._today().isoformat()
        it["history"].append({"date": day, "km": km, "note": text(body.get("note"), "De notitie", 200)})
        it["history"] = it["history"][-50:]
        it["last_km"], it["last_date"] = km, day
        if not it.get("interval_km") and not it.get("interval_months"):
            it["done"] = True
        else:
            it["due_km"] = it["due_date"] = None
        self._store.save()
        view = self._view(it)
        if km is None and it.get("interval_km"):
            view["warning_nl"] = "Geef de kilometerstand op, anders kan de volgende beurt niet berekend worden."
        return view

    def delete(self, item_id: str) -> dict:
        it = find(self._items, check_id(item_id, "onderhoud-id"), "Dit onderhoud")
        self._items.remove(it)
        self._store.save()
        return {"ok": True}

    def drop_car(self, car_id: str) -> int:
        n = len(self._items)
        self._store.data["items"] = [i for i in self._items if i.get("car_id") != car_id]
        if len(self._items) != n:
            self._store.save()
        return n - len(self._items)
