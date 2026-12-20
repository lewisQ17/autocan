import copy
import json
import shutil

import pytest

from autocan.functions import recipes as rc
from autocan.kb import coding_giulia as cat


@pytest.fixture(scope="module")
def loaded():
    return rc.load_all()


def test_all_bundled_recipes_load_without_errors(loaded):
    assert loaded["errors"] == []
    assert len(loaded["items"]) >= 40
    assert {g["group"] for g in loaded["groups"]} >= {"alfa_romeo", "volkswagen_group", "bmw", "ford", "fca_other", "others"}


def test_every_item_has_provenance_risk_and_hardware(loaded):
    for it in loaded["items"].values():
        assert it["confidence"] in rc.CONFIDENCE
        assert it["risk"] in rc.RISK
        assert it["reported_for"].strip() and it["hardware_needed"].strip() and it["tool"].strip()
        assert isinstance(it["safety_relevant"], bool)
        assert it["sources"] or it["source_note_nl"], it["id"]
        for url in it["sources"]:
            assert url.startswith("https://"), (it["id"], url)


def test_ids_are_unique_across_files():
    seen = {}
    for p in rc.RECIPE_DIR.glob("*.json"):
        for i in json.loads(p.read_text(encoding="utf-8"))["items"]:
            assert i["id"] not in seen, (i["id"], p.name, seen.get(i["id"]))
            seen[i["id"]] = p.name


def test_giulia_catalog_is_merged_with_its_own_bytes(loaded):
    for fn in cat.CATALOG:
        it = loaded["items"][f"alfa_{fn.key}"]
        assert it["fields"][0]["byte"] == fn.byte
        assert it["risk"] == fn.risk
        assert it["catalog_key"] == fn.key
        assert it["models"] == ["giulia", "stelvio"]
        if fn.mask is not None:
            assert it["fields"][0]["mask"] == fn.mask and it["fields"][0]["on"] == [fn.mask]
    race = loaded["items"]["alfa_race_stand"]["fields"][0]
    assert race["values"] == dict(cat.RACE_VALUES) and race["off"] == [0xAC] and race["on"] == [0xCC, 0xEC]
    rs = loaded["items"]["alfa_afstandsstart"]
    assert rs["apply_mode"] == "none" and rs["refusal_nl"] == cat.CATALOG[-1].refusal_nl and rs["risk"] == "hoog"


def test_adas_and_other_safety_items_are_flagged(loaded):
    it = loaded["items"]
    for key in ("alfa_filepiloot", "alfa_hand_op_stuur", "alfa_verkeersborden", "alfa_menu_intelligente_snelheid",
                "alfa_menu_bordafwijking", "alfa_adas_retrofit", "alfa_seatbelt_chime_off", "alfa_afstandsstart",
                "vag_seatbelt_warning_off", "vag_drl_menu", "bmw_video_in_motion", "alfa_tpms_thresholds"):
        assert it[key]["safety_relevant"] is True, key
    # a recipe that is only about a safety feature must say why
    for i in it.values():
        if i["safety_relevant"]:
            assert i["safety_note_nl"] or i["category"] == "rijhulp", i["id"]


def test_alfa_recipes_follow_the_research(loaded):
    it = loaded["items"]
    f = it["alfa_comfort_windows"]["fields"][0]
    assert (f["byte"], f["mask"], f["on"], f["off"]) == (58, 0x02, [0x02], [0x00])
    wipe = it["alfa_after_wipe"]["fields"][0]
    assert (wipe["byte"], wipe["mask"], wipe["on"], wipe["off"]) == (126, 0x20, [0x00], [0x20])     # polarity as the source states it
    assert "omgekeerd" in wipe["label_nl"]
    assert [x["byte"] for x in it["alfa_auto_on_comfort"]["fields"]] == [78, 148]
    assert it["alfa_mirror_autofold"]["fields"][0]["byte"] == 146
    park = it["alfa_front_parking"]["fields"][0]
    assert park["on"] == [0x90] and park["off"] == [0x80]
    # byte 156 / 63 / 149 are not in docs/research/features.md: the recipes name no byte for them (docs/V3.md: do not invent)
    assert it["alfa_paddle_logic"]["fields"] == [] and it["alfa_battery_type"]["fields"] == [] and it["alfa_battery_type"]["apply_mode"] == "none"
    assert it["alfa_cornering_lights"]["fields"] == []


def test_every_alfa_byte_number_can_be_traced_to_the_research_notes_or_the_catalog(loaded):
    import re
    from pathlib import Path
    from autocan.kb import coding_giulia as cat
    notes = (Path(__file__).resolve().parents[2] / "docs" / "research" / "features.md").read_text(encoding="utf-8")
    known = {int(n) for n in re.findall(r"\b(\d{2,3})\b", notes)} | {fn.byte for fn in cat.CATALOG}
    for item in loaded["items"].values():
        if "alfa_romeo" not in item["makes"]:
            continue
        for fld in item["fields"]:
            assert fld["byte"] in known, (item["id"], fld["byte"])


def test_mirror_tilt_on_giulia_is_stated_honestly(loaded):
    it = loaded["items"]["alfa_mirror_tilt_reverse"]
    assert it["confidence"] == "onbevestigd" and it["apply_mode"] == "none"
    text = it["confidence_nl"]
    assert "geen functie" in text and "augustus 2025" in text and "niet bevestigd" in text
    assert any("giuliaforums.com/tags/alfaobd" in s for s in it["sources"])
    assert any("ramforum.com" in s for s in it["sources"])
    assert it["fields"] == []                       # no byte is claimed for it


def test_vag_ford_bmw_recipes_follow_the_research(loaded):
    it = loaded["items"]
    dip = it["vag_mirror_dip_reverse"]
    assert dip["confidence"] == "meerdere_bronnen" and len(dip["sources"]) == 3
    assert any("byte 4, bit 2 en bit 3" in s for s in dip["steps_nl"])
    assert any("31347" in s for s in it["vag_comfort_windows"]["steps_nl"])
    assert any("20103" in s for s in it["vag_seatbelt_warning_off"]["steps_nl"])
    assert any("SportExpert" in s for s in it["bmw_sport_expert"]["steps_nl"])
    ford = it["ford_asbuilt_method"]
    assert ford["category"] == "methode" and ford["risk"] == "hoog" and any("720-01-02" in s for s in ford["steps_nl"])
    # make-named only: no steps with byte values invented
    for key in ("mercedes_named", "tesla_read_only", "psa_diagbox", "volvo_cem_pin", "renault_ddt4all", "mini_unknown"):
        assert it[key]["apply_mode"] == "none" and it[key]["fields"] == []


def test_nothing_claims_to_have_worked_on_a_real_car(loaded):
    banned = ("getest op", "werkt gegarandeerd", "100% veilig", "bewezen")
    for it in loaded["items"].values():
        blob = " ".join([it["what_nl"], it["confidence_nl"], *it["steps_nl"], *it["warnings_nl"]]).lower()
        for b in banned:
            assert b not in blob, (it["id"], b)


# ---- validation -------------------------------------------------------------------------------------------------
def _good(loaded):
    return copy.deepcopy(next(i for i in json.loads((rc.RECIPE_DIR / "ford.json").read_text(encoding="utf-8"))["items"]))


def test_normalize_rejects_unsourced_or_malformed_items(loaded):
    base = _good(loaded)
    rc.normalize_item(base, "test")
    for patch in ({"sources": []}, {"sources": ["http://x.example/a"]}, {"confidence": "zeker"}, {"risk": "geen"},
                  {"safety_relevant": "nee"}, {"makes": ["nergens"]}, {"apply_mode": "magie"}, {"category": "x"},
                  {"id": "Bad Id"}, {"reported_for": " "}):
        bad = {**base, **patch}
        with pytest.raises(rc.RecipeError):
            rc.normalize_item(bad, "test")
    missing = dict(base)
    del missing["hardware_needed"]
    with pytest.raises(rc.RecipeError):
        rc.normalize_item(missing, "test")
    # no URL is fine only with a stated reason
    ok = {**base, "sources": [], "source_note_nl": "Eigen notities"}
    rc.normalize_item(ok, "test")


def test_field_values_must_fit_their_mask(loaded):
    bad = {**_good(loaded), "fields": [{"byte": 1, "mask": "0F", "aan": "10"}]}
    with pytest.raises(rc.RecipeError):
        rc.normalize_item(bad, "test")


def test_broken_file_is_skipped_not_fatal(tmp_path):
    for p in rc.RECIPE_DIR.glob("*.json"):
        shutil.copy(p, tmp_path / p.name)
    (tmp_path / "kapot.json").write_text("{niet json", encoding="utf-8")
    res = rc.load_all(tmp_path)
    assert any("kapot.json" in e for e in res["errors"])
    assert "alfa_comfort_windows" in res["items"]


def test_catalog_item_without_meta_is_an_error(tmp_path):
    data = json.loads((rc.RECIPE_DIR / "alfa_romeo.json").read_text(encoding="utf-8"))
    data["catalog_meta"].pop("filepiloot")
    (tmp_path / "alfa.json").write_text(json.dumps(data), encoding="utf-8")
    res = rc.load_all(tmp_path)
    assert res["items"] == {} and any("filepiloot" in e for e in res["errors"])


# ---- matching ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Alfa Romeo", ["alfa_romeo"]), ("ALFA ROMEO", ["alfa_romeo"]), ("Volkswagen (VS)", ["volkswagen"]),
    ("Chrysler / Jeep / Dodge", ["chrysler", "jeep", "dodge"]), ("Mercedes-Benz", ["mercedes"]), ("Škoda", ["skoda"]),
    ("Ford (Canada)", ["ford"]), ("Ram truck", ["ram"]), ("FAW-Volkswagen", ["volkswagen"]), ("Citroën", ["citroen"]),
    ("Onbekend merk", []), (None, []), ("", []), ("Ramen", [])])
def test_normalize_makes(text, expected):
    assert rc.normalize_makes(text) == expected


def test_model_levels():
    assert rc.model_level([], "Welke") == "merk_algemeen"
    assert rc.model_level(["giulia", "stelvio"], "Giulia Veloce") == "dit_model"
    assert rc.model_level(["giulia"], None) == "model_onbekend"
    assert rc.model_level(["giulia"], "Tonale") == "ander_model"
    assert rc.model_level(["golf"], "Golf 7 GTI") == "dit_model"
    assert rc.model_level(["g20"], "G20 320d") == "dit_model"
    assert rc.model_level(["f30"], "320d") == "ander_model"
