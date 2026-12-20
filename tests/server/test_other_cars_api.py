"""The app is not Alfa-centred (v3.2): per simulated car the server says what kind of car it is and what it knows for that make,
the Giulia-only parts (gear ratios, coding catalogue, Security Gateway wording, consumption reference) stay with the Giulia, and the
bundled opendbc files are found by the fingerprint. Simulation only: nothing here says anything about a real car."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from autocan.decode.fingerprint import DbcCatalog
from autocan.session import carinfo
from autocan.session.coding import CodingManager
from autocan.core.model import Blocked
from srv_helpers import connect_sim, sess, wait_job

ALFA_WORDS = ("giulia", "alfa", "stelvio")


async def _scanned(client, car: str | None):
    await connect_sim(client, **({"car": car} if car else {}), alles=True)
    r = await client.post("/api/scan", json={})
    job = await wait_job(client, (await r.json())["id"], timeout=120)
    assert job["state"] == "done", job
    return await (await client.get("/api/state")).json()


# ---- what kind of car it is (from the car's own answers) --------------------------------------------------------------
def test_powertrain_comes_from_the_cars_own_fuel_type_answer():
    assert carinfo.powertrain_of("Benzine") == ("ice", "benzine")
    assert carinfo.powertrain_of("Diesel") == ("ice", "diesel")
    assert carinfo.powertrain_of("Hybride benzine") == ("hybrid", "benzine")
    assert carinfo.powertrain_of("Elektrisch") == ("ev", "elektrisch")
    assert carinfo.powertrain_of("Niet beschikbaar") == (None, None)
    assert carinfo.powertrain_of(None) == (None, None)


def test_unknown_stays_unknown_before_a_scan():
    t = carinfo.traits(None)
    assert t["scanned"] is False and t["powertrain"] is None and t["make"] is None
    assert all(v is None for v in t["has"].values()), "nothing is claimed about a car that was not read"


def test_electric_car_has_no_engine_values_whatever_the_scan_says():
    t = carinfo.traits({"vin_info": {"manufacturer": "BYD"}, "values": [{"key": "fuel_type", "text": "Elektrisch"}, {"key": "speed", "text": "0 km/u"}]})
    assert t["powertrain"] == "ev"
    for name in ("rpm", "coolant", "oil", "intake", "fuel_level", "map", "timing"):
        assert t["has"][name] is False, name
    assert t["has"]["speed"] is True


# oude: a 2006-style engine computer answers twelve values and no fuel type: the kind of engine stays unknown (None), never guessed
@pytest.mark.parametrize("car,powertrain,fuel", [("golf", "ice", "diesel"), ("corolla", "hybrid", "benzine"), ("focus", "ice", "benzine"),
                                                  ("ev", None, None), ("oude", None, None), ("x29", "ice", "benzine")])
async def test_each_simulated_car_is_recognised_by_what_it_answers_and_nothing_says_alfa(client, car, powertrain, fuel):
    st = await _scanned(client, car)
    c = st["car"]
    if car == "ev":      # the simulated electric car answers no fuel type, as many real ones do: it is recognised as a likelihood only
        assert c["scanned"] and c["powertrain"] is None and c["likely_ev"] is True, c
    else:
        assert c["scanned"] and c["powertrain"] == powertrain and c["fuel"] == fuel and c["likely_ev"] is False, c
    assert c["gear_estimate"] is False, "the gear estimate uses one car's ratios; it stays off for every other car"
    if car == "ev":
        assert c["has"]["rpm"] is False and c["has"]["coolant"] is False
    else:
        assert c["has"]["rpm"] is True
    r = await client.get("/api/car")
    assert r.status == 200
    j = await r.json()
    assert [x["key"] for x in j["rows"]] == ["standaard", "waarden", "can", "codes", "functies"]
    assert j["rows"][0]["state"] == "ja"
    assert all(x["state"] in ("ja", "beperkt", "nee", "onbekend") and x["text_nl"] for x in j["rows"]), "every row says something"
    dumped = json.dumps(j, ensure_ascii=False).lower()
    if car == "x29":      # a Chrysler is in the FCA group: the tool that reads FCA cars is called AlfaOBD, that name is the only Alfa word allowed
        dumped = dumped.replace("alfaobd", "")
    assert not any(w in dumped for w in ALFA_WORDS), "the knowledge summary of another make never names the Alfa/Giulia"
    assert j["make"] and j["make"] in j["summary_nl"] or "alleen de standaardwaarden" in j["summary_nl"]
    if car == "ev":
        assert any("past bij een elektrische auto" in n and "Zeker weten we het niet" in n for n in j["notes_nl"])
    if car == "corolla":
        assert any("Hybride" in n for n in j["notes_nl"])


async def test_the_giulia_keeps_its_gear_estimate_and_other_cars_get_none(client):
    st = await _scanned(client, None)
    assert st["car"]["make"] == "Alfa Romeo" and st["car"]["gear_estimate"] is True


async def test_the_catalogue_consumption_and_the_car_kind_belong_to_the_scanned_car(client):
    await _scanned(client, None)
    assert sess(client)._reference_l100() == 8.0 and sess(client)._car_kind() == "benzine"       # the one car the reference was written for
    await client.post("/api/disconnect", json={})
    await _scanned(client, "golf")
    assert sess(client)._reference_l100() is None and sess(client)._car_kind() == "diesel"
    await client.post("/api/disconnect", json={})
    await _scanned(client, "corolla")
    assert sess(client)._reference_l100() is None and sess(client)._car_kind() == "hybride"
    assert sess(client).gateway_make() is False


async def test_api_car_before_any_scan_says_how_to_start(client):
    j = await (await client.get("/api/car")).json()
    assert j["make"] is None and j["traits"]["scanned"] is False
    assert "Lees eerst je auto" in j["summary_nl"]
    assert all(x["text_nl"] for x in j["rows"])


# ---- CAN files are picked per make --------------------------------------------------------------------------------------
def test_bundled_opendbc_files_are_found_by_the_fingerprint_not_only_plain_dbc():
    cat = DbcCatalog()
    names = {e.name for e in cat.entries()}
    assert {"vw_mqb", "toyota_prius_2010_pt", "ford_cgea1_2_ptcan_2011", "fca_giorgio"} <= names
    vw = next(e for e in cat.entries() if e.name == "vw_mqb")
    best = cat.best({(0, i, ext): dlc for (i, ext), dlc in vw.ids.items()})
    # vw_mqb and vw_mqbevo describe almost the same bus: the fingerprint says so (not certain) instead of claiming a single file
    assert best[0].name == "vw_mqb" and best[0].hits == len(vw.ids) and best[0].certain is False and best[0].runner_up == "vw_mqbevo", best


def test_the_simulator_only_dbc_is_not_offered_to_a_normal_user():
    sim = next(e for e in DbcCatalog().entries() if e.name == "autocan_giulia_body_sim")
    seen = {(0, i, ext): dlc for (i, ext), dlc in sim.ids.items()}
    assert DbcCatalog().best(seen)[0].name == "autocan_giulia_body_sim"                       # a developer / test run sees it
    hidden = DbcCatalog(hide_sim=lambda: True).best(seen)
    assert not hidden or hidden[0].name != "autocan_giulia_body_sim"


def test_dbc_files_per_make_use_the_name_of_the_make():
    assert "vw_mqb" in carinfo.dbc_files_for("Volkswagen")
    assert all(n.startswith("toyota") for n in carinfo.dbc_files_for("Toyota"))
    assert carinfo.dbc_files_for("Alfa Romeo") == ["fca_giorgio"]
    assert carinfo.dbc_files_for("Opel") == ["opel_omega_2001"], "an Opel gets no GM file only because the group once shared a name"
    assert carinfo.dbc_files_for(None) == []


# ---- the Giulia coding catalogue is not applied to another make -------------------------------------------------------
def _coding(make, model=None, strict=False):
    guard = SimpleNamespace(check_module_allowed=lambda ecu: None)
    return CodingManager(guard, lambda: None, __import__("pathlib").Path("/nonexistent"), lambda key: {"key": key, "tx_id": 0x7E0},
                         make=lambda: make, model=lambda: model, require_known_car=strict)


def test_coding_catalogue_applies_to_an_alfa_giulia_only():
    assert _coding("Alfa Romeo", "Giulia").catalog_applies() is True
    assert _coding("Volkswagen").catalog_applies() is False
    assert _coding("Alfa Romeo", "Stelvio").catalog_applies() is False
    assert _coding("Alfa Romeo", "Giulietta").catalog_applies() is False, "Giulietta starts with the letters Giuli but is another car"
    assert _coding("Alfa Romeo").catalog_applies() is None, "an Alfa whose model is not known is not assumed to be a Giulia"
    assert _coding(None).catalog_applies() is None
    cat = _coding("Volkswagen").catalog()
    assert cat["applies"] is False and cat["for_nl"] == "Alfa Romeo Giulia"


async def test_coding_plan_for_another_make_is_refused_before_anything_is_read():
    with pytest.raises(Blocked) as e:
        await _coding("Volkswagen").plan("bcm", 0xF1A5, [{"byte": 88, "bits": 1}])
    assert "Alfa Romeo Giulia" in str(e.value) and "Volkswagen" in str(e.value) and "Functies" in str(e.value)


@pytest.mark.parametrize("make,model", [(None, None), ("", None), ("Alfa Romeo", None), ("Alfa Romeo", "Giulietta"), ("Alfa Romeo", "MiTo"), ("Abarth", None)])
async def test_coding_plan_is_refused_in_the_app_when_the_car_is_not_known_to_be_a_giulia(make, model):
    with pytest.raises(Blocked) as e:
        await _coding(make, model, strict=True).plan("bcm", 0xF1A5, [{"byte": 88, "bits": 1}])
    assert "Giulia" in str(e.value)


# ---- gateway wording and trip rules respect the make / kind of car ------------------------------------------------------
def test_gateway_wording_is_silent_for_a_make_without_one():
    from autocan.decode import texts
    other = texts.gateway_note(0, 30.0, "onbekend", True, False)
    assert "Security Gateway" not in other and "Alfa" not in other and "Foutcodes en standaardwaarden blijven gewoon werken" in other
    unknown = texts.gateway_note(0, 30.0, "onbekend", True, None)
    assert "Security Gateway" in unknown and "Alfa" not in unknown


def test_trip_rules_for_petrol_stay_silent_on_diesel_hybrid_and_electric():
    from autocan.session import drive
    petrol_only = {r.name for r in drive.RULES if r.only}
    assert {"lugging", "overtoeren", "weinig_turbo", "klop"} <= petrol_only
    for kind in ("diesel", "hybride", "elektrisch"):
        left = {r.name for r in drive.RULES if r.only is None or kind in r.only}
        assert not (petrol_only & left), kind


def test_ranges_say_why_a_petrol_rule_does_not_apply_to_other_kinds_of_car():
    from autocan.kb import ranges
    entry = next(e for e in ranges.all_ranges() if e.get("petrol_only") and e.get("rules"))
    for fuel, word in (("diesel", "diesel"), ("hybride", "hybride"), ("elektrisch", "elektrische")):
        out = ranges.assess(entry["key"], 50, {"rpm": 800, "speed": 0, "coolant": 90}, fuel=fuel)
        assert out["verdict"] == "onbekend" and word in out["why_nl"], (fuel, out)


# ---- one count for the extra values, and the Thuis card follows the research -------------------------------------------------
def _knowledge(vals, make="Volkswagen"):
    sess_ = SimpleNamespace(
        vehicle={"vin_info": {"manufacturer": make}, "values": [{"key": "speed", "text": "0"}]},
        vehicles=SimpleNamespace(profile_json=lambda: {"source_chain": [{"kind": "obdb_make", "commands": 1976}]}, values=lambda **k: vals),
        decode=SimpleNamespace(status=lambda: {}))
    return {r["key"]: r for r in carinfo.knowledge(sess_)["rows"]}


def test_the_home_card_says_what_the_research_found_not_what_exists():
    before = _knowledge({"extra_total": 500, "extra_answered": 0, "probed": False})["waarden"]
    assert before["state"] == "beperkt" and "500 extra waarden" in before["text_nl"] and "Onderzoek mijn auto" in before["text_nl"]
    none = _knowledge({"extra_total": 500, "extra_answered": 0, "probed": True})["waarden"]
    assert none["state"] == "nee" and none["count"] == 0 and "geen door" in none["text_nl"] and "Onderzoek mijn auto" not in none["text_nl"]
    some = _knowledge({"extra_total": 500, "extra_answered": 7, "probed": True})["waarden"]
    assert some["state"] == "ja" and some["count"] == 7 and "7 extra waarden" in some["text_nl"] and "van de 500" in some["text_nl"]


