import pytest

from autocan.extras.garage import Garage
from autocan.extras.maintenance import Maintenance, add_months, evaluate
from datetime import date
from autocan.session.errors import BadRequest, NotFound

VIN = "ZARFAEBN7J7000000"


class Clock:
    t = 1_760_000_000.0           # 2025-10-09

    def __call__(self):
        return self.t


def test_garage_create_activate_and_vin_rules(tmp_path):
    seen = []
    g = Garage(tmp_path, Clock(), on_activate=lambda car, prev: seen.append(car))
    a = g.create({"name": "Giulia", "vin": VIN.lower(), "km": 41000, "fuel_price_eur_l": 1.85, "make": "Alfa Romeo"})
    assert a["vin"] == VIN and g.list()["active"] == a["id"] and seen[-1]["id"] == a["id"]
    b = g.create({"name": "Fiets-auto"})
    assert g.list()["active"] == a["id"]                      # the second car does not steal the active place
    with pytest.raises(BadRequest, match="staat al"):
        g.create({"name": "Dubbel", "vin": VIN})
    for bad in ({"name": ""}, {"name": "x", "vin": "ABC"}, {"name": "x", "vin": "I" * 17}, {"name": "x", "year": 1800},
                {"name": "x", "fuel_type": "stroom"}, {"name": "x", "fuel_price_eur_l": 50}, {"name": "x", "km": -5}, "nee"):
        with pytest.raises(BadRequest):
            g.create(bad)
    g.activate(b["id"])
    assert g.active()["name"] == "Fiets-auto" and g.fuel_price() is None        # not the other car's price
    g2 = Garage(tmp_path, Clock())
    assert len(g2.list()["cars"]) == 2 and g2.list()["active"] == b["id"]        # persisted


def test_garage_update_delete_and_unknown(tmp_path):
    g = Garage(tmp_path, Clock())
    a = g.create({"name": "A", "km": 100})
    out = g.update(a["id"], {"name": "A2", "km": 150})
    assert out["name"] == "A2" and out["km"] == 150 and out["km_source"] == "handmatig"
    assert g.update(a["id"], {"notes": "x"})["km"] == 150                         # untouched fields stay
    with pytest.raises(NotFound):
        g.get("nietbestaand1")
    with pytest.raises(BadRequest):
        g.get("../etc")
    g.delete(a["id"])
    assert g.list() == {**g.list(), "cars": [], "active": None}
    with pytest.raises(NotFound):
        g.delete(a["id"])


def test_vin_scan_switches_or_suggests_never_creates(tmp_path):
    g = Garage(tmp_path, Clock())
    a = g.create({"name": "Giulia", "vin": VIN})
    b = g.create({"name": "Andere", "activate": True})
    assert g.active()["id"] == b["id"]
    assert g.observe_vehicle({"vin": VIN})["id"] == a["id"] and g.active()["id"] == a["id"]
    assert g.observe_vehicle({"vin": "WVWZZZ1JZXW000001", "vin_info": {"manufacturer": "Volkswagen", "model_year": 1999}}) is None
    assert g.suggestion["vin"] == "WVWZZZ1JZXW000001" and len(g.list()["cars"]) == 2
    assert g.observe_vehicle({"vin": None}) is None and g.observe_vehicle(None) is None
    g.create({"name": "VW", "vin": "WVWZZZ1JZXW000001"})
    assert g.suggestion is None


def test_odometer_goes_forward_only(tmp_path):
    clk = Clock()
    g = Garage(tmp_path, clk)
    assert g.record_odometer(100)["updated"] is False                             # no car
    g.create({"name": "A", "km": 1000})
    assert g.record_odometer(1500.4)["updated"] and g.active()["km"] == 1500.4 and g.active()["km_source"] == "obd"
    r = g.record_odometer(900)
    assert r["updated"] is False and "terug" in r["reason"] and g.active()["km"] == 1500.4
    for bad in (True, "12", float("nan"), -1, 9e9):
        assert g.record_odometer(bad)["updated"] is False


# ---- maintenance -------------------------------------------------------------------------------------------------------------
def test_add_months_clamps_month_end():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)


def test_evaluate_levels_and_unknowns():
    today = date(2025, 10, 9)
    item = {"interval_km": 15000, "last_km": 30000}
    assert evaluate(item, 40000, today)["status"] == "ok"
    assert evaluate(item, 44000, today)["status"] == "binnenkort"                  # 1000 km left <= 10 % of 15000
    late = evaluate(item, 46000, today)
    assert late["status"] == "te_laat" and "over de tijd" in late["text_nl"] and late["remaining_km"] == -1000
    unk = evaluate(item, None, today)
    assert unk["status"] == "onbekend" and "kilometerstand is niet bekend" in unk["text_nl"]
    both = {"interval_km": 15000, "last_km": 30000, "interval_months": 12, "last_date": "2024-01-01"}
    assert evaluate(both, 31000, today)["status"] == "te_laat"                     # the date is already past: the worst one wins
    partial = evaluate({"interval_months": 12}, 1000, today)
    assert partial["status"] == "onbekend" and "datum van de vorige beurt" in partial["text_nl"]
    once = evaluate({"due_date": "2025-10-20"}, None, today)
    assert once["status"] == "binnenkort" and once["remaining_days"] == 11


def make(tmp_path):
    clk = Clock()
    g = Garage(tmp_path, clk)
    car = g.create({"name": "A", "km": 50000})
    m = Maintenance(tmp_path, lambda cid: (g.get(cid)["km"] if cid else None), lambda: (g.active() or {}).get("id"), clk)
    return clk, g, car, m


def test_maintenance_flow_create_done_delete(tmp_path):
    clk, g, car, m = make(tmp_path)
    it = m.create({"preset": "olie", "interval_km": 15000, "last_km": 36000, "interval_months": 12, "last_date": "2025-01-10"})
    assert it["title"] == "Motorolie en oliefilter" and it["status"] == "binnenkort" and it["car_id"] == car["id"]
    lst = m.list()
    assert lst["due_count"] == 1 and "1 onderhoudsbeurt" in lst["summary_nl"] and lst["presets"] and "verzint geen" in lst["preset_hint_nl"]
    done = m.done(it["id"], {"note": "bij de garage"})                           # km defaults to the car's current reading
    assert done["last_km"] == 50000 and done["status"] == "ok" and done["history"][0]["note"] == "bij de garage"
    assert m.list()["due_count"] == 0
    m.delete(it["id"])
    with pytest.raises(NotFound):
        m.delete(it["id"])


def test_one_off_item_and_validation(tmp_path):
    clk, g, car, m = make(tmp_path)
    keuring = m.create({"title": "Keuring", "due_date": "2025-10-20"})
    assert keuring["status"] == "binnenkort"
    assert m.done(keuring["id"], {})["status"] == "klaar"
    for bad in ({}, {"title": "x"}, {"title": "x", "interval_km": 5}, {"title": "x", "due_date": "2025-13-40"},
                {"title": "x", "interval_months": 0}, {"title": "x" * 200, "interval_km": 1000}, {"title": "x", "interval_km": "veel"}, "nee"):
        with pytest.raises(BadRequest):
            m.create(bad)


def test_done_without_km_warns_and_items_are_per_car(tmp_path):
    clk, g, car, m = make(tmp_path)
    b = g.create({"name": "B"})                                                  # no km known
    it = m.create({"title": "Olie", "interval_km": 10000, "car_id": b["id"]})
    out = m.done(it["id"], {})
    assert "kilometerstand" in out["warning_nl"] and out["status"] == "onbekend"
    assert m.list()["items"] == [] and len(m.list(b["id"])["items"]) == 1       # the active car (A) has none
    assert m.drop_car(b["id"]) == 1 and m.list(b["id"])["items"] == []
    assert Maintenance(tmp_path, lambda c: None).list(b["id"])["items"] == []    # persisted state loads
