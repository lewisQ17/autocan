"""D4: the model of the car from the chassis number, only where a source backs it; a human choice always wins."""
import pytest

from autocan.functions.manager import FunctionsManager
from autocan.kb import vin as kb_vin
from autocan.kb import vin_models
from autocan.sim.ecus import VIN as SIM_VIN
from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore
from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle


def vehicle(vin):
    info = kb_vin.decode(vin)
    return {"vin": vin, "vin_info": info, "ecus": []}


# VINs of the NHTSA vPIC checks (model named by vPIC) and of sales listings (EU patterns), see kb/vin_models.py
@pytest.mark.parametrize("vin,model,basis", [
    ("ZARFAEBN5K7604796", "Giulia", "nhtsa"), ("ZARFANBN0L7625299", "Giulia", "nhtsa"), ("ZARFAMBNXR7684900", "Giulia", "nhtsa"),
    ("ZAREAEPN1S7697423", "Giulia", "nhtsa"), (SIM_VIN, "Giulia", "nhtsa"),
    ("ZASFAKAN0K7000001", "Stelvio", "nhtsa"), ("ZASPAKBN4K7000001", "Stelvio", "nhtsa"), ("ZASFAJAN0K7000001", "Stelvio", "nhtsa"),
    ("ZARPAHLX1K7C49493", "Stelvio", "lijsten"),
    ("ZASPATCW0R3054010", "Tonale", "nhtsa"), ("ZARNASAA6N3035997", "Tonale", "lijsten"),
    ("ZARPAABN0K7000001", "4C", "nhtsa"), ("ZAR9600000M164938", "4C", "lijsten"),
    ("ZAR94000007427124", "Giulietta", "lijsten"), ("ZAR95500001196005", "MiTo", "lijsten"), ("ZAR93200001388953", "156", "lijsten"),
])
def test_documented_patterns_give_the_model(vin, model, basis):
    r = vin_models.model_from_vin(vin)
    assert r and r["model"] == model and r["make"] == "Alfa Romeo" and r["basis"] == basis and r["source"] == "chassisnummer"
    assert r["sources"] and all(s.startswith("https://") for s in r["sources"]) and r["note_nl"]
    assert kb_vin.decode(vin)["model"] == model


@pytest.mark.parametrize("vin", [
    "ZAR93900007285959",      # 159 and Brera share type 939: names no single model
    "ZAR95200001234567",      # a 952 in positions 4-6 is not how Giulia VINs are built (not in NHTSA data or listings)
    "ZAR94900001234567",
    "WVWZZZ7XZAW000001", "ZFA31200000166743", "1C4RJFBG0JC123456",   # other makes: only with a source, none for these
    "ZARFAEBN5K76047", "", None, "ZARFAEBN5K76IOQ96",                  # not a VIN
])
def test_unconfirmed_or_invalid_gives_nothing(vin):
    assert vin_models.model_from_vin(vin) is None


def test_spaces_and_lowercase_are_tolerated():
    assert vin_models.model_from_vin(" zarfaebn5k 7604796 ")["model"] == "Giulia"


def facts_profile(tmp_path, veh, choice=None):
    f = facts_from_vehicle(veh, choice or {})
    return f, ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p")).resolve(f)


def test_vin_model_flows_into_the_profile_with_source_chassisnummer(tmp_path):
    f, p = facts_profile(tmp_path, vehicle(SIM_VIN))
    assert f.model == "Giulia" and f.model_source == "chassisnummer"
    j = p.to_json()
    assert j["make"] == "Alfa Romeo" and j["model"] == "Giulia" and j["model_source"] == "chassisnummer"
    assert j["model_basis"]["basis"] == "nhtsa" and j["model_basis"]["sources"]
    assert any("afgeleid uit" in n and "Klopt het niet" in n for n in p.notes)
    assert not any("Het model is niet bekend" in n for n in p.notes)


def test_a_human_choice_wins_over_the_vin(tmp_path):
    f, p = facts_profile(tmp_path, vehicle(SIM_VIN), {"model": "Stelvio"})
    assert f.model == "Stelvio" and f.model_source == "gekozen" and f.model_basis is None
    assert p.to_json()["model"] == "Stelvio" and p.to_json()["model_basis"] is None


def test_another_chosen_make_switches_the_vin_model_off(tmp_path):
    f, _p = facts_profile(tmp_path, vehicle(SIM_VIN), {"make": "Fiat"})
    assert f.model is None and f.model_source is None
    f2, _ = facts_profile(tmp_path, vehicle(SIM_VIN), {"make": "alfa_romeo"})
    assert f2.model == "Giulia"


def test_unknown_vin_stays_unknown(tmp_path):
    f, p = facts_profile(tmp_path, vehicle("WVWZZZ7XZAW000001"))
    assert f.model is None and f.model_source is None and p.to_json()["model"] is None


def test_vin_model_gives_dit_model_for_a_giulia_recipe_without_the_model_card(tmp_path):
    f, p = facts_profile(tmp_path, vehicle(SIM_VIN))
    m = FunctionsManager(profile=p.to_json)
    items = {i["id"]: i for i in m.list_functions()["items"]}
    giulia_only = [i for i in items.values() if i["applies"] == "dit_model"]
    assert giulia_only, "an Alfa with a documented VIN must get recipes that apply to this model"
    # and with the model card the answer is the same; with a Stelvio choice the Giulia-only recipes no longer apply
    stelvio = FunctionsManager(profile=lambda: {**p.to_json(), "model": "Giulietta"}).list_functions()["items"]
    assert any(i["applies"] == "ander_model" for i in stelvio)


def test_without_a_documented_model_recipes_stay_model_onbekend(tmp_path):
    veh = vehicle("ZAR95200001234567")       # not documented: no model
    f, p = facts_profile(tmp_path, veh)
    items = FunctionsManager(profile=p.to_json).list_functions()["items"]
    assert f.model is None and all(i["applies"] != "dit_model" for i in items)
