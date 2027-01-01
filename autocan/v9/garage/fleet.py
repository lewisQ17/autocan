"""All cars in one table, what is due, a calendar file (RFC 5545) and a list of cars from a spreadsheet."""
from __future__ import annotations

import csv
import io
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ...extras.fuellog import FuelLog
from ...i18n import t as _t
from ...session.errors import AdapterError, BadRequest

MAX_IMPORT = 500
REMIND_DAYS = 14


def overview(session: Any, costs: Any, tests: Any) -> dict:
    """One row per car. Every figure is looked up where it is kept; what is not known stays empty."""
    ex = session.extras
    hist = {v["vin"]: v["scans"][0] for v in session.insights.history()["vins"] if v.get("vin") and v.get("scans")}
    fuel = FuelLog(session.home)
    rows = []
    g = ex.garage.list()
    for car in g["cars"]:
        due = ex.maintenance.list(car["id"])["due"]
        scan = hist.get(car.get("vin"))
        cost = costs.view(car, fuel)
        last = tests.last(car["id"])
        rows.append({"id": car["id"], "name": car["name"], "plate": car.get("plate"), "km": car.get("km"), "active": car["id"] == g["active"],
                     "due": [{"title": d["title"], "status": d["status"], "text": d["text_nl"], "date": d["next_date"], "km": d["next_km"]} for d in due],
                     "codes": scan["alle_codes"] if scan else None, "scanned": scan["t"] if scan else None,
                     "battery": last and last["verdict"], "l100": cost["l100"], "kwh100": cost["kwh100"], "per_km_cents": cost["per_km_cents"]})
    rank = {"te_laat": 0, "binnenkort": 1}
    rows.sort(key=lambda r: (min((rank[d["status"]] for d in r["due"]), default=2), r["name"].lower()))
    return {"cars": rows, "due": sum(len(r["due"]) for r in rows)}


def due(session: Any, work: Any) -> dict:
    """For the start screen: only what is late or near."""
    ex = session.extras
    names = {c["id"]: c["name"] for c in ex.garage.list()["cars"]}
    items = [{"car": names[i["car_id"]], "title": i["title"], "status": i["status"], "text": i["text_nl"]}
             for i in ex.maintenance.all_items() if i["status"] in ("te_laat", "binnenkort") and i.get("car_id") in names]
    items.sort(key=lambda i: i["status"] != "te_laat")
    today = work.today().isoformat()
    jobs = [j for j in work.d["jobs"] if j.get("planned") and j["planned"] <= today and j["status"] in ("open", "bezig")] if work.d["enabled"] else []
    return {"items": items[:20], "count": len(items), "jobs": len(jobs)}


# ---- calendar ----------------------------------------------------------------------------------------------------
def _fold(line: str) -> str:
    """RFC 5545 3.1: at most 75 bytes per line, continued with a space; never in the middle of a character."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode())
        if size + n > (75 if not out else 74):
            out.append(cur)
            cur, size = "", 0
        cur, size = cur + ch, size + n
    return "\r\n ".join([*out, cur])


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def ics(events: list[dict], now: float | None = None) -> str:
    """events: [{id, day (ISO), title, text}] as whole-day events with a reminder two weeks before."""
    stamp = datetime.fromtimestamp(now if now is not None else time.time(), timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AutoCAN//Garage//NL", "CALSCALE:GREGORIAN"]
    for e in events:
        d = date.fromisoformat(e["day"])
        out += ["BEGIN:VEVENT", f"UID:{re.sub(r'[^A-Za-z0-9-]', '', e['id'])}@autocan", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
                f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", f"SUMMARY:{_esc(e['title'])}", *([f"DESCRIPTION:{_esc(e['text'])}"] if e.get("text") else []),
                "TRANSP:TRANSPARENT"]
        if e.get("remind", True):
            out += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(e['title'])}", f"TRIGGER:-P{REMIND_DAYS}D", "END:VALARM"]
        out.append("END:VEVENT")
    return "\r\n".join(_fold(x) for x in [*out, "END:VCALENDAR"]) + "\r\n"


def own_events(session: Any) -> tuple[list[dict], int]:
    """(events of the own cars, number of reminders that only count kilometres: those have no date and are left out)."""
    ex = session.extras
    names = {c["id"]: c["name"] for c in ex.garage.list()["cars"]}
    out, skipped = [], 0
    for i in ex.maintenance.all_items():
        if i["status"] == "klaar" or i.get("car_id") not in names:
            continue
        if i.get("next_date"):
            out.append({"id": f"o-{i['id']}", "day": i["next_date"], "title": f"{names[i['car_id']]}: {i['title']}",
                        "text": _t("Of bij {km} km, wat eerst komt.", km=round(i["next_km"])) if i.get("next_km") else ""})
        else:
            skipped += 1
    return out, skipped


def work_events(work: Any) -> list[dict]:
    cars = {c["id"]: c for c in work.d["cars"]}
    names = {c["id"]: c["name"] for c in work.d["customers"]}
    out = [{"id": f"w-{j['id']}", "day": j["planned"], "title": f"{j['no']} {names.get(j['customer'], '')}: {j['title']}", "remind": False,
            "text": " ".join(x for x in ((cars.get(j["car"]) or {}).get("name"), (cars.get(j["car"]) or {}).get("plate")) if x)}
           for j in work.d["jobs"] if j.get("planned") and j["status"] in ("open", "bezig")]
    return out + [{"id": f"k-{c['id']}", "day": c["inspection"], "title": _t("Keuring {car} van {who}", car=c["name"], who=names.get(c["customer"], "")), "text": c["plate"]}
                  for c in cars.values() if c.get("inspection")]


# ---- cars from a spreadsheet -------------------------------------------------------------------------------------
HEADS = {"name": ("naam", "name", "auto", "voertuig", "omschrijving"), "make": ("merk", "make"), "model": ("model", "type"), "year": ("bouwjaar", "jaar", "year"),
         "plate": ("nummerplaat", "kenteken", "plaat", "plate"), "vin": ("chassisnummer", "vin", "chassis"), "km": ("km", "kilometerstand", "km-stand", "kilometers", "odometer"),
         "fuel_type": ("brandstof", "fuel"), "keuring": ("keuring", "apk", "inspection"), "verzekering": ("verzekering", "insurance")}
FUEL = {"petrol": "benzine", "gasoline": "benzine", "electric": "elektrisch", "hybrid": "hybride"}


def _date(s: str) -> str | None:
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    y, mo, d = m.groups() if m else (None, None, None)
    if not m:
        m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$", s)          # day first, as in Europe
        if not m:
            raise ValueError
        d, mo, y = m.groups()
    return date(int(y), int(mo), int(d)).isoformat()


def read_cars(text: Any) -> dict:
    """{rows: [{line, car, dates, error}], ignored: [headers]}: what a file would add. Nothing is stored here."""
    if not isinstance(text, str) or not text.strip():
        raise BadRequest(_t("Het bestand is leeg."))
    if len(text) > 1_000_000:
        raise BadRequest(_t("Het bestand is te groot."))
    text = text.lstrip("\ufeff")
    sep = max(";,\t", key=text.split("\n", 1)[0].count)
    table = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=sep)]
    cols, ignored = {}, []
    for i, h in enumerate(table[0]):
        key = next((k for k, names in HEADS.items() if h.lower().strip(' "') in names), None)
        if key and key not in cols:
            cols[key] = i
        elif h:
            ignored.append(h)
    if "name" not in cols and not {"make", "plate"} & set(cols):
        raise BadRequest(_t("Op de eerste regel moeten kolomnamen staan, bijvoorbeeld naam, merk, model, nummerplaat, chassisnummer, km en keuring."))
    rows = []
    for n, r in enumerate(table[1:], 2):
        if not any(r):
            continue
        if len(rows) >= MAX_IMPORT:
            raise BadRequest(_t("Meer dan {n} auto's in één bestand kan niet.", n=MAX_IMPORT))
        v = {k: r[i] if i < len(r) else "" for k, i in cols.items()}
        car: dict[str, Any] = {k: v.get(k) or None for k in ("make", "model", "plate", "vin")}
        car["name"] = v.get("name") or " ".join(x for x in (v.get("make"), v.get("model"), v.get("plate")) if x)
        dates, error = {}, None
        try:
            if v.get("year"):
                car["year"] = int(v["year"])
            if v.get("km"):
                car["km"] = int(re.sub(r"[\s.,'](?=\d{3}\b)", "", re.sub(r"\s*km$", "", v["km"], flags=re.I)))
            if v.get("fuel_type"):
                car["fuel_type"] = FUEL.get(v["fuel_type"].lower(), v["fuel_type"].lower())
            dates = {k: _date(v[k]) for k in ("keuring", "verzekering") if v.get(k)}
        except ValueError:
            error = _t("Een getal of datum op deze regel klopt niet.")
        rows.append({"line": n, "car": car, "dates": dates, "error": error})
    return {"rows": rows, "ignored": ignored}


def import_cars(ex: Any, text: Any) -> dict:
    """Adds the good rows; every refused row comes back with its reason."""
    plan = read_cars(text)
    added = 0
    for r in plan["rows"]:
        if r["error"]:
            continue
        try:
            car = ex.garage.create(r["car"])
        except AdapterError as e:
            r["error"] = str(e)
            continue
        added += 1
        for preset, day in r["dates"].items():
            ex.maintenance.create({"car_id": car["id"], "preset": preset, "due_date": day})
    return {"added": added, "refused": [{"line": r["line"], "name": r["car"]["name"], "error": r["error"]} for r in plan["rows"] if r["error"]],
            "ignored": plan["ignored"]}
