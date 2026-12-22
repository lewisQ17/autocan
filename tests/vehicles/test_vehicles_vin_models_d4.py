"""D4 for makes other than Alfa: the model from the VIN, offline, only where a source backs it. Every rule carries its source, its
confidence and the real VINs it was held against; a code two models share names no model; a human choice always wins."""
import re

import pytest

from autocan.kb import vin as kb_vin
from autocan.kb import vin_models
from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore
from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle

# VINs from sales listings / datacards (URLs in kb/vin_models.py) with the model the listing names: the rule must give exactly this.
CHECKED = [
    ("WVWZZZAUZFP000001", "Volkswagen", "Golf"), ("WVWZZZCDZNW000001", "Volkswagen", "Golf"), ("WVWZZZ6RZCY000001", "Volkswagen", "Polo"),
    ("WVWZZZAWZLY000001", "Volkswagen", "Polo"), ("WVWZZZAAZGD000001", "Volkswagen", "Up"),
    ("WAUZZZ8V7FA000001", "Audi", "A3"),
    ("TMBJJ7NE4K0000001", "Skoda", "Octavia"), ("TMBJT6NJ9HZ000001", "Skoda", "Fabia"), ("TMBEM6NJXGZ000001", "Skoda", "Fabia"),
    ("VSSZZZ5FZFR000001", "SEAT", "Leon"),
    ("WDD2043771G000001", "Mercedes-Benz", "C-Class"), ("WDD2050471F000001", "Mercedes-Benz", "C-Class"),
    ("WDD2120341A000001", "Mercedes-Benz", "E-Class"), ("WDD1760521J000001", "Mercedes-Benz", "A-Class"),
    ("WF0DXXGAKDE000001", "Ford", "Fiesta"), ("WF0LXXGCBLC000001", "Ford", "Focus"), ("W0LPD6EJXCG000001", "Opel", "Astra"),
    ("VF15R4M0E48000001", "Renault", "Clio"), ("VF3CC8HR0FT000001", "Peugeot", "208"), ("VF3CAHNZ6FT000001", "Peugeot", "208"),
]


@pytest.mark.parametrize("vin,make,model", CHECKED)
def test_real_vins_give_the_model_their_listing_names(vin, make, model):
    r = vin_models.model_from_vin(vin)
    assert r and r["make"] == make and r["model"] == model and r["source"] == "chassisnummer"
    assert kb_vin.decode(vin)["model"] == model
    assert r["checked"]                                      # a rule in this table was held against at least one real VIN


def test_every_rule_is_sourced_graded_and_checked_against_a_real_vin_or_says_so():
    seen = set()
    for r in vin_models.RULES:
        assert r.confidence in ("likely", "uncertain") and r.basis in ("nhtsa", "documentatie", "lijsten")
        assert r.sources and all(s.startswith("https://") for s in r.sources), r
        assert r.where_nl and (r.model or len(r.candidates) >= 2), r
        assert not (r.model and r.candidates), r
        if r.basis == "lijsten":
            assert r.confidence == "uncertain", f"alleen uit lijsten mag nooit 'likely' zijn: {r.make} {r.model}"
        for v in r.checked:                                     # a checked VIN must hit its own rule first
            assert vin_models.normalize_vin(v) == v and r.pattern.match(v), (r.make, r.model, v)
            first = next(x for x in vin_models.RULES if x.pattern.match(v))
            assert first is r, f"{v} wordt door een andere regel opgepikt"
        key = (r.make, r.pattern.pattern)
        assert key not in seen
        seen.add(key)


def test_listing_only_rules_say_so_in_the_note():
    r = vin_models.model_from_vin("WF0DXXGAKDE000001")
    assert r["basis"] == "lijsten" and r["confidence"] == "uncertain" and "geen officiële bron" in r["note_nl"]
    d = vin_models.model_from_vin("WVWZZZAUZFP000001")
    assert d["basis"] == "documentatie" and d["confidence"] == "likely" and "gepubliceerde lijst" in d["note_nl"]
    assert d["checked"] == ["WVWZZZAUZFP000001"]


@pytest.mark.parametrize("vin,cands", [
    ("WVWZZZ1KZ8W000001", ["Golf", "Jetta"]), ("WVWZZZ5KZAW000001", ["Golf", "Jetta"]),
    ("TMBZZZ5JZ5A000001", ["Fabia", "Roomster"]), ("WAUZZZ4G1CN000001", ["A6", "A7"]),
])
def test_a_shared_code_names_no_model_but_lists_the_candidates(vin, cands):
    r = vin_models.model_from_vin(vin)
    assert r and r["model"] is None and r["candidates"] == cands and "kies je model zelf" in r["note_nl"]
    d = kb_vin.decode(vin)
    assert d["model"] is None and d["model_candidates"] == cands


@pytest.mark.parametrize("vin", [
    "WVWZZZ7XZAW000001",                 # a VW code nobody documented
    "WDDGJ7HBXEG000001",                 # a US-spec Mercedes (letter in position 4): the 3-digit rule does not apply
    "WBAFW11060C000001",                 # BMW: no public table, dropped
    "JTDKB20U793000001",                 # Toyota: dropped
    "VSSZZZ1PZ9R000001"[:17].replace("VSS", "WVW"),   # the SEAT Leon code under a VW WMI is not a Leon
    "LSVZZZAWZLN000001",                 # a Polo code at a Chinese WMI: the code is only read together with the make it belongs to
    "WVWZZZAWZLY02460",                  # 16 characters
])
def test_what_no_source_backs_gives_nothing(vin):
    assert vin_models.model_from_vin(vin) is None


def test_one_code_means_other_models_at_other_makes():
    assert vin_models.model_from_vin("WVWZZZ7MZ5V000001")["model"] == "Sharan"
    assert vin_models.model_from_vin("WAUZZZ8PZ5A000001")["model"] == "A3" and vin_models.model_from_vin("TMBZZZ1ZZ5A000001")["model"] == "Octavia"
    assert vin_models.model_from_vin("VSSZZZ1PZ5A000001")["model"] == "Leon" and vin_models.model_from_vin("WVWZZZ1PZ5A000001") is None


def test_no_engine_or_fuel_is_invented_from_the_vin():
    for vin, _make, _model in CHECKED:
        d = kb_vin.decode(vin)
        assert set(d) >= {"model", "model_candidates"} and "engine" not in d and "fuel" not in d


def test_same_make_ignores_accents_and_punctuation():
    assert vin_models.same_make("Škoda", "Skoda") and vin_models.same_make("alfa-romeo", "Alfa Romeo")
    assert not vin_models.same_make("Skoda", "Seat") and not vin_models.same_make("", "")


def vehicle(vin):
    return {"vin": vin, "vin_info": kb_vin.decode(vin), "ecus": []}


def profile(tmp_path, veh, choice=None):
    f = facts_from_vehicle(veh, choice or {})
    return f, ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p")).resolve(f)


def test_vw_vin_model_flows_into_the_profile_and_matches_the_obdb_model(tmp_path):
    f, p = profile(tmp_path, vehicle("WVWZZZAUZFP000001"))
    j = p.to_json()
    assert f.model == "Golf" and f.model_source == "chassisnummer" and j["model"] == "Golf" and j["make"].startswith("Volkswagen")
    assert j["model_basis"]["confidence"] == "likely" and j["model_basis"]["checked"] == ["WVWZZZAUZFP000001"]
    assert any("afgeleid uit" in n and "Klopt het niet" in n for n in p.notes)


def test_a_human_choice_wins_for_other_makes_too(tmp_path):
    f, p = profile(tmp_path, vehicle("WVWZZZAUZFP000001"), {"model": "Passat"})
    assert f.model == "Passat" and f.model_source == "gekozen" and f.model_basis is None and p.to_json()["model"] == "Passat"
    f2, _ = profile(tmp_path, vehicle("WVWZZZAUZFP000001"), {"make": "Audi"})
    assert f2.model is None                                          # they look at another car than the VIN says
    f3, _ = profile(tmp_path, vehicle("TMBJJ7NE4K0000001"), {"make": "skoda"})
    assert f3.model == "Octavia"


def test_a_shared_code_leaves_the_model_to_the_person_and_says_so(tmp_path):
    f, p = profile(tmp_path, vehicle("WVWZZZ1KZ8W000001"))
    j = p.to_json()
    assert f.model is None and f.model_source is None and j["model"] is None and j["model_candidates"] == ["Golf", "Jetta"]
    assert any("Golf of Jetta" in n and "kies je model zelf" in n for n in p.notes)
    f2, p2 = profile(tmp_path, vehicle("WVWZZZ1KZ8W000001"), {"model": "Jetta"})
    assert f2.model == "Jetta" and p2.to_json()["model"] == "Jetta"


def test_sources_are_remote_links_only_as_text_no_request_is_made():
    # the module is pure: importing and using it never opens a connection (no socket/urllib use in the source)
    src = open(vin_models.__file__, encoding="utf-8").read()
    assert not re.search(r"^\s*(import|from)\s+(urllib|requests|http|socket|aiohttp)", src, re.M)
