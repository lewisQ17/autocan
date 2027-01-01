from datetime import date, datetime, timedelta

import pytest

from autocan.session.errors import BadRequest
from autocan.v9.garage import costs, fleet


def soon(days):
    return (date.today() + timedelta(days=days)).isoformat()


async def test_fleet_shows_every_car_and_what_is_due(app):
    a = await app("POST", "/api/garage", {"name": "Bus 1", "km": 1000, "vin": "ZARFAEBN7J7000001"})
    b = await app("POST", "/api/garage", {"name": "Auto 2", "km": 2000})
    await app("POST", "/api/maintenance", {"car_id": b["id"], "preset": "keuring", "due_date": soon(5)})
    await app("POST", "/api/maintenance", {"car_id": a["id"], "title": "Olie", "due_km": 900})
    await app("POST", "/api/maintenance", {"car_id": a["id"], "title": "Later", "due_date": soon(300)})
    out = await app("GET", "fleet")
    assert [c["name"] for c in out["cars"]] == ["Bus 1", "Auto 2"] and out["due"] == 2
    assert out["cars"][0]["due"][0]["status"] == "te_laat" and out["cars"][0]["codes"] is None and out["cars"][0]["l100"] is None
    due = await app("GET", "due")
    assert due["count"] == 2 and due["items"][0]["car"] == "Bus 1" and due["jobs"] == 0
    ics = await app("GET", "calendar.ics", raw=True)
    text = ics.decode()
    assert text.count("BEGIN:VEVENT") == 2 and "\r\n" in text and f"DTSTART;VALUE=DATE:{soon(5).replace('-', '')}" in text     # the km-only item has no date
    assert all(len(ln.encode()) <= 75 for ln in text.split("\r\n"))


async def test_scan_and_removal_of_a_car(app):
    await app.s.connect({"kind": "simulator", "options": {"parked": True}})
    await app.scan()
    car = await app("POST", "/api/garage", {"name": "Sim", "vin": app.s.vehicle["vin"]})
    row = (await app("GET", "fleet"))["cars"][0]
    assert row["codes"] and row["scanned"]
    await app("POST", "costs", {"car": car["id"], "kind": "parkeren", "cents": 500})
    await app("POST", "tyres", {"car": car["id"], "season": "winter"})
    await app("DELETE", f"/api/garage/{car['id']}?confirm=1")
    assert app.s.home.joinpath("kosten.json").read_text().count("parkeren") == 0 and '"winter"' not in app.s.home.joinpath("banden.json").read_text()


def test_calendar_folds_and_escapes():
    text = fleet.ics([{"id": "a b", "day": "2027-02-28", "title": "Één; twee, " + "é" * 60, "text": "regel1\nregel2"}], now=0)
    lines = text.split("\r\n")
    assert all(len(x.encode()) <= 75 for x in lines) and "DTEND;VALUE=DATE:20270301" in lines
    whole = text.replace("\r\n ", "")
    assert "SUMMARY:Één\\; twee\\, " + "é" * 60 in whole and "regel1\\nregel2" in whole and "TRIGGER:-P14D" in whole and "UID:ab@autocan" in whole


async def test_cars_from_a_spreadsheet_are_shown_first_and_bad_rows_named(app):
    text = "Naam;Merk;Kenteken;Chassisnummer;KM-stand;Keuring;Kleur\nBus;Fiat;1-AAA-111;ZARFAEBN7J7000001;12.345;31/12/2027;rood\n;Opel;2-BBB-222;;abc;;\nSlecht;;;TEKORT;;;\n"
    plan = await app("POST", "cars/import", {"text": text})
    assert len(plan["rows"]) == 3 and plan["ignored"] == ["Kleur"] and plan["rows"][0]["car"]["km"] == 12345 and plan["rows"][1]["error"]
    assert (await app("GET", "/api/garage"))["cars"] == []
    done = await app("POST", "cars/import", {"text": text, "save": True})
    assert done["added"] == 1 and [r["line"] for r in done["refused"]] == [3, 4]
    car = (await app("GET", "/api/garage"))["cars"][0]
    m = await app("GET", f"/api/maintenance?car={car['id']}")
    assert m["items"][0]["next_date"] == "2027-12-31"
    await app("POST", "cars/import", {"text": "a,b\n1,2"}, status=400)
    assert fleet.read_cars("merk,model,km\nFiat,Punto,1000 km")["rows"][0]["car"]["name"] == "Fiat Punto"


async def test_costs_join_the_fuel_log_and_count_co2_with_a_stated_factor(app):
    car = await app("POST", "/api/garage", {"name": "A", "fuel_type": "diesel"})
    for km, day, price in ((1000, "2027-01-01", 1.5), (1500, "2027-01-20", None), (2000, "2027-02-10", 2.0)):
        await app("POST", "/api/v8/obdx/fuel", {"km": km, "liters": 40, "price": price, "date": day})
    v = await app("POST", "costs", {"kind": "verzekering", "cents": 20000, "date": "2027-02-01"})
    assert v["car"] == car["id"] and [e["kind"] for e in v["entries"]] == ["tanken", "verzekering", "tanken", "tanken"]
    y = v["years"][0]
    assert y["cents"] == 6000 + 8000 + 20000 and y["no_price"] == 1 and y["km"] == 1000 and y["co2_kg"] == round(120 * 2.689)
    assert v["per_km_cents"] == 28.0                                                   # 280 euro after the first reading, over 1000 km
    text = (await app("GET", "costs.csv?year=2027", raw=True)).decode()
    assert "Verzekering" in text and "200,00" in text and "Totaal Tanken" in text
    await app("POST", "costs", {"kind": "laden"}, status=400)
    await app("POST", "costs", {"kind": "parkeren"}, status=400)
    await app("DELETE", f"costs/{next(e['id'] for e in v['entries'] if e['kind'] == 'verzekering')}")


async def test_electric_car_has_kwh_per_100_and_no_guessed_co2(app):
    await app("POST", "/api/garage", {"name": "EV", "fuel_type": "elektrisch"})
    for km, day, kwh, to in ((1000, "2027-01-01", 30, 80), (1100, "2027-01-05", 10, 60), (1200, "2027-01-09", 26, 79), (1300, "2027-01-12", 5, 40)):
        v = await app("POST", "costs", {"kind": "laden", "km": km, "date": day, "kwh": kwh, "soc_to": to, "cents": 500})
    assert v["electric"] and v["kwh100"] == 18.0 and v["years"][0]["co2_kg"] is None     # (10 + 26) kWh over 200 km, both ended near 80 %
    assert (await app("PUT", "costs/factor", {"g_kwh": 150}))["years"][0]["co2_kg"] == round(71 * 0.15)
    assert costs.kwh_per_100([{"kind": "laden", "kwh": 5, "date": "2027-01-01", "km": 1, "soc_to": None}]) is None
    await app("POST", "costs", {"kind": "laden", "kwh": 5, "soc_from": 50, "soc_to": 40}, status=400)


def test_trip_kinds_and_year_list(tmp_path):
    t0 = datetime(2027, 5, 1, 8, 30).timestamp()
    trips = [{"id": "20270501-083000", "started": t0, "ended": t0 + 1800, "vin": "V", "summary": {"distance_km": 20.04}},
             {"id": "20270502-083000", "started": t0 + 86400, "summary": {"distance_km": 5}},
             {"id": "20260502-083000", "started": t0 - 365 * 86400, "summary": {"distance_km": 99}}]
    c = costs.Costs(tmp_path, lambda: {"cars": [{"vin": "V", "name": "Auto"}]}, lambda: trips)
    c.tag_trip(trips[0]["id"], {"kind": "zakelijk", "note": "=Klant"})
    with pytest.raises(BadRequest):
        c.tag_trip("../x", {"kind": "prive"})
    with pytest.raises(BadRequest):
        c.tag_trip(trips[0]["id"], {"kind": "raar"})
    lines = c.trips_csv(2027).splitlines()
    assert lines[1] == "2027-05-01;08:30;09:00;Auto;20,0;Zakelijk;'=Klant" and len(lines) == 5 and "99" not in "".join(lines)
    c.tag_trip(trips[0]["id"], {"kind": None})
    assert c.trip_tags() == {}
