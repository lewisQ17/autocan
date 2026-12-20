"""v3.2 recipe library: what the car can do per make. Sourced, honest, never written by AutoCAN itself."""
from pathlib import Path
import json
import re
from collections import Counter

import pytest

from autocan.functions import recipes as rc
from autocan.functions.manager import FunctionsManager

# the files added in v3.2 (everything else was there before)
V32_FILES = ("vag_golf", "skoda", "bmw_more", "mercedes", "ford_more", "toyota", "hyundai_kia", "renault_dacia", "tesla",
             "fca_alfaobd", "alfa_named")
V32_GROUPS = {"vag_golf": "volkswagen_golf", "toyota": "toyota_more", "tesla": "tesla_more"}     # file name -> group where they differ
LEGACY_WRITERS = {"alfa_romeo"}      # the only group allowed to hold autocan_catalog / autocan_bits


V32_GROUP_SET = {V32_GROUPS.get(f, f) for f in V32_FILES}


def _raw(name):
    return json.loads((rc.RECIPE_DIR / f"{name}.json").read_text(encoding="utf-8"))["items"]


@pytest.fixture(scope="module")
def loaded():
    return rc.load_all()


@pytest.fixture(scope="module")
def new_items(loaded):
    ids = {i["id"] for f in V32_FILES for i in _raw(f)}
    return [loaded["items"][i] for i in sorted(ids)]


def test_v32_files_load_cleanly_and_add_at_least_100(loaded, new_items):
    assert loaded["errors"] == []
    assert len(new_items) >= 100
    assert len(new_items) == sum(len(_raw(f)) for f in V32_FILES)       # nothing dropped by the loader


def test_every_recipe_in_the_library_has_a_source(loaded):
    for it in loaded["items"].values():
        assert it["sources"] or it["source_note_nl"], it["id"]


def test_every_new_recipe_has_https_sources_and_a_reason_for_its_confidence(new_items):
    for it in new_items:
        assert it["sources"], it["id"]
        assert all(u.startswith("https://") for u in it["sources"]), it["id"]
        assert len(it["confidence_nl"]) > 30 and it["reported_for"].strip(), it["id"]


def test_no_new_recipe_is_writable_by_autocan(new_items):
    for it in new_items:
        assert it["apply_mode"] in ("tool", "none"), it["id"]
        assert it["fields"] == [] and it["autocan_key"] is None and it.get("catalog_key") is None, it["id"]
        assert it["requires_alignment"] is None, it["id"]


def test_only_the_alfa_group_can_hold_autocan_writers(loaded):
    for it in loaded["items"].values():
        if it["apply_mode"] in ("autocan_catalog", "autocan_bits"):
            assert it["group"] in LEGACY_WRITERS, it["id"]


def test_new_recipes_never_become_can_apply_ja():
    cars = [{"make": "Volkswagen", "model": "Golf", "year": 2018}, {"make": "Skoda", "model": "Octavia", "year": 2016},
            {"make": "BMW", "model": "G20", "year": 2020}, {"make": "Mercedes", "model": "E-Klasse W213", "year": 2018},
            {"make": "Renault", "model": "Clio", "year": 2016}, {"make": "Kia", "model": "Ceed", "year": 2010}]
    for car in cars:
        res = FunctionsManager(profile=lambda c=car: c).list_functions(human=True)
        for i in res["items"]:
            if i["recipe"]["group"] in V32_GROUP_SET:
                assert i["can_apply"] in ("via_tool", "nee"), (car, i["id"])


def test_safety_relevant_is_set_honestly(new_items):
    must_flag = re.compile(r"gordel|airbag|verkeersbord|grootlicht|dagrijlicht|richtingaanwijzer|zwaar remmen|hard remmen|"
                           r"video|parkeerhulp|achterlichten branden", re.I)
    for it in new_items:
        text = f"{it['name_nl']} {it['what_nl']}"
        if it["category"] in ("rijhulp", "veiligheid") or must_flag.search(it["name_nl"]):
            if "niet" in it["name_nl"].lower() and "opnieuw" in it["name_nl"].lower():
                continue
            assert it["safety_relevant"], it["id"]
        if it["safety_relevant"]:
            assert len(it["safety_note_nl"]) > 20, it["id"]


def test_nothing_illegal_or_drive_critical_in_new_recipes(new_items):
    banned = re.compile(r"immobili|kilometerteller|odometer|tellerstand|\bdpf\b|\begr\b|adblue|uitlaat.?emissie|emissie|"
                        r"remdruk|stuurbekrachtiging|airbag uit|abs uit|esc uit|esp uit|snelheidsbegrenzer|chiptun", re.I)
    for it in new_items:
        blob = " ".join([it["id"], it["name_nl"], it["what_nl"], *it["steps_nl"]])
        assert not banned.search(blob), (it["id"], banned.search(blob).group(0))


def test_no_claim_that_anything_was_tested_on_a_real_car_by_autocan(new_items):
    banned = ("getest door autocan", "werkt gegarandeerd", "100% veilig", "bewezen", "veilig voor elke auto")
    for it in new_items:
        blob = " ".join([it["what_nl"], it["confidence_nl"], *it["steps_nl"], *it.get("warnings_nl", [])]).lower()
        for b in banned:
            assert b not in blob, (it["id"], b)


def test_steps_carry_no_invented_values(new_items):
    """No byte tables or hex values in the steps: facts are paraphrased, values stay in the tool."""
    for it in new_items:
        for s in it["steps_nl"]:
            assert not re.search(r"\b0x[0-9a-f]{2}\b|\b[0-9A-F]{2}( [0-9A-F]{2}){3,}\b|\bbyte \d+\b", s), (it["id"], s)


def test_confidence_matches_the_evidence(new_items):
    """A recipe that rests only on search results or a page that could not be read must not claim more than 'onbevestigd'."""
    weak = {"mb_fold_mirrors_named", "ford_global_windows", "ford_autofold_off", "ford_auto_relock", "toyota_hazard_answer_back",
            "toyota_door_warning_buzzer", "toyota_auto_lock_time", "kia_sportage_rear_wiper", "kia_telluride_service_interval",
            "tesla_sentry_mode", "tesla_dog_mode", "bmw_mirror_tilt_auto", "renault_gateway_caution"}
    by = {i["id"]: i for i in new_items}
    for rid in weak - {"renault_gateway_caution"}:
        assert by[rid]["confidence"] == "onbevestigd", rid
    for it in new_items:
        if it["group"] == "alfa_named":
            assert it["confidence"] == "onbevestigd" and it["apply_mode"] == "none" and it["steps_nl"][0].startswith("Onbekend")


def test_ui_texts_are_plain_dutch_without_jargon_in_the_names(new_items):
    jargon = re.compile(r"\b(proxi|can-?bus|uds|ecu|long coding|as-?built|ncs|e-?sys|bdc|fem)\b", re.I)
    for it in new_items:
        assert not jargon.search(it["name_nl"]), (it["id"], it["name_nl"])
        assert not jargon.search(it["what_nl"]), (it["id"], it["what_nl"])


def test_check_text_is_passed_to_the_ui(new_items):
    with_check = [i for i in new_items if i["check_nl"]]
    assert len(with_check) >= 80
    res = FunctionsManager(profile=lambda: {"make": "Volkswagen", "model": "Golf", "year": 2018}).list_functions(human=True)
    row = {i["id"]: i for i in res["items"]}["vag_golf_start_stop_memory"]
    assert row["check_nl"] and "start-stop" in row["check_nl"].lower()
    js = (Path(__file__).resolve().parents[2] / "autocan" / "web" / "js" / "screens" / "functions.js").read_text(encoding="utf-8")
    assert "fn.check_nl" in js and "Zo zie je zelf of het aan staat" in js          # the page shows it, not only the API


def test_agent_never_gets_steps_for_new_safety_items():
    res = FunctionsManager(profile=lambda: {"make": "Skoda", "model": "Octavia", "year": 2016}).list_functions(human=False)
    rows = {i["id"]: i for i in res["items"]}
    assert rows["skoda_motion_video"]["safety_relevant"] is True
    assert rows["skoda_motion_video"]["steps_nl"] == [] and rows["skoda_motion_video"]["steps_hidden_nl"]


def test_every_make_in_the_task_is_covered_and_counts_are_stable(new_items):
    per = Counter()
    for it in new_items:
        per[it["group"]] += 1
    assert per["volkswagen_golf"] >= 15 and per["skoda"] >= 20 and per["bmw_more"] >= 20 and per["mercedes"] >= 10
    assert per["renault_dacia"] >= 10 and per["ford_more"] >= 6 and per["toyota_more"] >= 6 and per["hyundai_kia"] >= 10
    assert per["tesla_more"] >= 1 and per["fca_alfaobd"] + per["alfa_named"] >= 4


def test_models_match_the_cars_they_were_reported_for():
    def ids(car):
        res = FunctionsManager(profile=lambda: car).list_functions(human=True)
        return {i["id"]: i for i in res["items"]}
    golf = ids({"make": "Volkswagen", "model": "Golf GTI", "year": 2017})
    assert golf["vag_golf_start_stop_memory"]["applies"] == "dit_model"
    assert "skoda_central_lock_ign" not in golf
    skoda = ids({"make": "Skoda", "model": "Octavia Combi", "year": 2018})
    assert skoda["skoda_central_lock_ign"]["applies"] == "dit_model"
    merc = ids({"make": "Mercedes", "model": "E-Class W213", "year": 2018})
    assert merc["mb_start_stop_memory"]["applies"] == "dit_model"
    merc2 = ids({"make": "Mercedes", "model": "A-Class", "year": 2018})
    assert merc2["mb_start_stop_memory"]["applies"] == "ander_model"


# ---- only the Alfa recipes let AutoCAN read or write in the car; for every other make the list is an explanation -------------
def test_other_makes_are_told_that_autocan_cannot_read_or_set_their_functions():
    vw = FunctionsManager(profile=lambda: {"make": "Volkswagen", "model": "Golf", "year": 2018}).list_functions(human=True)
    assert vw["items"] and vw["reads_in_car"] is False and vw["explains_dump"] is False
    assert "proxi" not in vw["summary_nl"].lower() and "voor dit merk niet uitlezen" in vw["summary_nl"]
    tools = [t["tool_nl"] for t in vw["tools"]]
    assert len(tools) == len({t.lower() for t in tools})
    assert sum("VCDS" in t for t in tools) == 1, "VCDS or OBDeleven is named once, not three times in three spellings"
    alfa = FunctionsManager(profile=lambda: {"make": "Alfa Romeo", "model": "Giulia", "year": 2018}).list_functions(human=True)
    assert alfa["reads_in_car"] is True and alfa["explains_dump"] is True and "proxi" in alfa["summary_nl"].lower()
