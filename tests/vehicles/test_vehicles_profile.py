"""Profile resolver chain, year handling, engine-variant uncertainty."""
import json

import pytest

from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore
from autocan.vehicles.profile import ProfileResolver, engine_fingerprint, facts_from_vehicle

B = ObdbBundle()
GIULIA = {"vin": "ZARFAEEN5J7612345", "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}, "ecus": []}


def resolver(tmp_path, customs=None):
    return ProfileResolver(B, PackStore(tmp_path / "packs"), customs)


def conf(profile, signal_id):
    return next(s for _c, s in profile.signals() if s.id == signal_id)


def test_chain_for_an_alfa_with_empty_model_repo(tmp_path):
    p = resolver(tmp_path).resolve(facts_from_vehicle(GIULIA, {"model": "Tonale"}))
    kinds = [c["kind"] for c in p.source_chain]
    assert kinds == ["obdb_make", "sae"]                         # the Tonale repo is empty: make fallback only
    assert p.source_chain[0]["commands"] > 1000 and p.source_chain[0]["name"].startswith("OBDb Alfa-Romeo")
    assert any("nog geen eigen waarden" in n for n in p.notes)
    j = p.to_json()
    assert set(j) >= {"make", "model", "year", "engine", "source_chain", "dbc", "notes"}
    assert j["make"] == "Alfa Romeo" and j["model"] == "Tonale" and j["year"] == 2018 and j["dbc"] is None
    assert all(set(e) == {"name", "kind", "commands"} for e in j["source_chain"])


def test_model_set_comes_before_make_set_and_wins_duplicates(tmp_path):
    f = facts_from_vehicle({"vin_info": {"manufacturer": "Jeep", "model_year": 2019}}, {"model": "Wrangler", "engine": "2.0 turbo"})
    p = resolver(tmp_path).resolve(f)
    assert [c["kind"] for c in p.source_chain][:2] == ["obdb_model", "obdb_make"]
    assert p.source_chain[0]["name"].startswith("OBDb Jeep-Wrangler")
    keys = [c.key for c in p.commands]
    assert len(keys) == len(set(keys))                            # a command defined twice appears once
    assert {s.id for _c, s in p.signals()}.__len__() == sum(len(c.signals) for c in p.commands)


def test_unknown_make_leaves_only_the_standard_pids(tmp_path):
    p = resolver(tmp_path).resolve(facts_from_vehicle({"vin_info": {"manufacturer": "Lada (AvtoVAZ)"}}))
    assert p.commands == [] and p.source_chain[-1]["kind"] == "sae"
    assert any("geen eigen set" in n for n in p.notes)
    assert not resolver(tmp_path).resolve(facts_from_vehicle(None)).commands


def test_year_unknown_marks_everything_uncertain_and_says_so(tmp_path):
    p = resolver(tmp_path).resolve(facts_from_vehicle({"vin_info": {"manufacturer": "Alfa Romeo"}}, {"engine": "2.0 turbo"}))
    assert all(s.confidence == "uncertain" for _c, s in p.signals())
    assert any("modeljaar" in n.lower() for n in p.notes)


def test_year_ranges_pick_the_right_file(tmp_path):
    for year, file in ((2010, "2005-2018"), (2022, "default")):
        p = resolver(tmp_path).resolve(facts_from_vehicle({"vin_info": {"manufacturer": "Ford", "model_year": year}}, {"model": "Ranger"}))
        assert p.attribution[0]["file"] == f"signalsets/v3/{file}.json"
        assert p.attribution[0]["license"] == "CC-BY-SA-4.0" and p.attribution[0]["url"].endswith("Ford-Ranger")


def test_engine_dependent_signals_stay_uncertain_until_the_engine_is_stated(tmp_path):
    """Wrong engine formulas give plausible wrong numbers (diesel vs petrol IAT): never 'likely' without a confirmed engine."""
    veh = {"vin_info": {"manufacturer": "Jeep", "model_year": 2019}}
    unknown = resolver(tmp_path).resolve(facts_from_vehicle(veh, {"model": "Wrangler"}))
    stated = resolver(tmp_path).resolve(facts_from_vehicle(veh, {"model": "Wrangler", "engine": "3.6 V6"}))
    model_unknown = [s for c, s in unknown.signals() if c.layer == "obdb_model" and s.path.startswith("Engine")]
    model_stated = [s for c, s in stated.signals() if c.layer == "obdb_model" and s.path.startswith("Engine")]
    assert model_unknown and all(s.confidence == "uncertain" and s.engine_dep for s in model_unknown)
    assert all("motorvariant" in s.reason for s in model_unknown)
    assert model_stated and all(s.confidence == "likely" and not s.engine_dep for s in model_stated)
    assert any("motor is niet bevestigd" in n for n in unknown.notes)


def test_non_engine_signals_of_a_model_set_are_likely_with_a_year(tmp_path):
    p = resolver(tmp_path).resolve(facts_from_vehicle({"vin_info": {"manufacturer": "Jeep", "model_year": 2019}}, {"model": "Wrangler"}))
    tires = [s for c, s in p.signals() if c.layer == "obdb_model" and s.path.startswith("Tires")]
    assert tires and all(s.confidence == "likely" for s in tires)


def test_make_fallback_is_never_better_than_uncertain(tmp_path):
    p = resolver(tmp_path).resolve(facts_from_vehicle(GIULIA, {"engine": "2.0 turbo"}))
    assert all(s.confidence == "uncertain" for c, s in p.signals() if c.layer == "obdb_make")


def test_engine_fingerprint_uses_only_the_documented_families():
    assert engine_fingerprint(["Bosch EDC17C69"])[0] == "diesel"
    assert engine_fingerprint(["Magneti Marelli IAW 10JA"])[0] == "benzine"
    assert engine_fingerprint(["MeD17.3.5"])[0] == "benzine"
    assert engine_fingerprint(["Some ECU"])[0] is None
    fuel, ev = engine_fingerprint(["Bosch EDC17C69", "IAW 10JA"])
    assert fuel is None and any("spreken elkaar tegen" in e for e in ev)
    assert engine_fingerprint([], [{"key": "fuel_type", "text": "Diesel"}])[0] == "diesel"


def test_derived_fuel_is_not_a_confirmed_engine(tmp_path):
    veh = {**GIULIA, "ecus": [{"name": "ECM", "identification": [{"did": 0xF197, "value": "Bosch EDC17C69"}]}]}
    f = facts_from_vehicle(veh, {})
    assert f.fuel == "diesel" and f.engine is None and f.engine_status == "afgeleid"
    p = resolver(tmp_path).resolve(f)
    assert p.to_json()["engine"].startswith("diesel") and "onbekend" in p.to_json()["engine"]
    assert all(s.confidence == "uncertain" for _c, s in p.signals())


def test_user_choice_overrides_the_scan_but_not_the_other_way(tmp_path):
    f = facts_from_vehicle(GIULIA, {"year": 2020, "make": "Alfa Romeo"})
    assert f.year == 2020 and f.year_source == "gekozen"
    assert facts_from_vehicle(GIULIA, {}).year == 2018 and facts_from_vehicle(GIULIA, {}).year_source == "vin"


def test_custom_commands_form_the_import_layer(tmp_path):
    from autocan.vehicles.commands import command_from_expression
    cmd = command_from_expression(header="DA10F1", command_id="221935", expr_text="A-40", name="ATF eigen", unit="°C", vmin=None,
                                  vmax=None, source="eigen")
    p = resolver(tmp_path, lambda: [cmd]).resolve(facts_from_vehicle(GIULIA, {}))
    assert [c["kind"] for c in p.source_chain] == ["obdb_model", "obdb_make", "import", "sae"]
    assert next(s for _c, s in p.signals() if s.id == "atf_eigen").confidence == "unverified"


def test_dbc_fingerprint_field_follows_seen_ids(tmp_path):
    ids = json.loads((__import__("autocan").vehicles.dbcs.DATA / "index.json").read_text())["files"]["fca_giorgio.dbc"]["ids"]
    r = ProfileResolver(B, PackStore(tmp_path / "p"), None, lambda: ids)
    d = r.resolve(facts_from_vehicle(GIULIA, {})).dbc
    non_diag = [i for i in ids if not 0x700 <= i <= 0x7FF]
    assert d["name"] == "fca_giorgio.dbc" and d["ids_matched"] == len(non_diag) and d["match"] == 1.0


def test_users_own_formula_for_a_known_command_is_one_request_with_two_readings(tmp_path):
    from autocan.vehicles.commands import command_from_expression
    dup = command_from_expression(header="7E1", command_id="2204FE", expr_text="A-41", name="ATF eigen", unit="°C", vmin=None, vmax=None,
                                  source="eigen")
    p = resolver(tmp_path, lambda: [dup]).resolve(facts_from_vehicle(GIULIA, {}))
    cmd = next(c for c in p.commands if c.key == "7E1.7E9.2204FE")
    assert [c.key for c in p.commands].count("7E1.7E9.2204FE") == 1 and cmd.layer == "obdb_model"
    assert [s.id for s in cmd.signals] == ["giulia_atf_t", "atf_eigen"]
    assert cmd.signals[0].decode(b"\x5a").value == pytest.approx(50.0) and cmd.signals[1].decode(b"\x5a").value == 49.0
    assert cmd.signals[1].confidence == "unverified"


def test_year_unknown_doubt_is_flagged_so_a_probe_cannot_lift_it(tmp_path):
    p = resolver(tmp_path).resolve(facts_from_vehicle({"vin_info": {"manufacturer": "Alfa Romeo"}}, {"engine": "2.0 turbo"}))
    assert all(s.formula_doubt for _c, s in p.signals())
