"""v4 screens/infotainment recipes: sourced, honest, never written by AutoCAN, video-in-motion human-only, head_unit_family field."""
import asyncio
import json
import re

import pytest

from autocan.core.model import Blocked
from autocan.functions import recipes as rc
from autocan.functions.manager import FunctionsManager

SCREEN_FILES = ("alfa_screens", "vag_screens", "bmw_screens", "mercedes_screens")
SCREEN_GROUPS = set(SCREEN_FILES)

GIULIA = {"make": "Alfa Romeo", "model": "Giulia", "year": 2023}
GOLF = {"make": "Volkswagen", "model": "Golf", "year": 2018}
BMW3 = {"make": "BMW", "model": "G20", "year": 2020}
MERC = {"make": "Mercedes", "model": "C-Klasse W205", "year": 2017}
FIAT = {"make": "Fiat", "model": "500", "year": 2015}


def _raw(name):
    return json.loads((rc.RECIPE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _mgr(car):
    return FunctionsManager(profile=lambda: car)


@pytest.fixture(scope="module")
def loaded():
    return rc.load_all()


@pytest.fixture(scope="module")
def new_items(loaded):
    ids = [i["id"] for f in SCREEN_FILES for i in _raw(f)["items"]]
    return [loaded["items"][i] for i in ids]


def _base(**kw):
    item = json.loads(json.dumps(_raw("alfa_screens")["items"][0]))
    item.update(kw)
    return item


# ---- loading ------------------------------------------------------------------------------------------------
def test_screen_files_load_cleanly_and_nothing_is_dropped(loaded, new_items):
    assert loaded["errors"] == []
    assert len(new_items) == sum(len(_raw(f)["items"]) for f in SCREEN_FILES) >= 15
    assert {i["group"] for i in new_items} == SCREEN_GROUPS
    assert len({i["id"] for i in new_items}) == len(new_items)


def test_ids_do_not_collide_with_older_recipes(loaded):
    older = {i["id"] for p in rc.RECIPE_DIR.glob("*.json") if p.stem not in SCREEN_FILES for i in json.loads(p.read_text(encoding="utf-8"))["items"]}
    new = {i["id"] for f in SCREEN_FILES for i in _raw(f)["items"]}
    assert not older & new


# ---- sourcing and honesty ---------------------------------------------------------------------------------
def test_every_item_has_https_source_confidence_reason_and_head_unit_or_cluster_note(new_items):
    for it in new_items:
        assert it["sources"] and all(u.startswith("https://") for u in it["sources"]), it["id"]
        assert len(it["confidence_nl"]) > 60 and it["reported_for"].strip(), it["id"]
        assert it["confidence"] in rc.CONFIDENCE, it["id"]


def test_head_unit_items_carry_a_family(new_items):
    cluster_only = {"alfa_hu_cluster_layouts_123", "alfa_hu_fiat500_tft_layout", "alfa_hu_extra_gauges_external"}
    for it in new_items:
        if it["id"] in cluster_only:
            continue
        assert it["head_unit_family"], it["id"]
        assert all(t in rc.HEAD_UNIT_FAMILIES for t in it["head_unit_family"])


def test_only_the_manufacturer_item_claims_manufacturer_confidence(new_items):
    manufacturer = {i["id"] for i in new_items if i["confidence"] == "fabrikant"}
    assert manufacturer == {"alfa_hu_cluster_layouts_123"}
    for it in new_items:
        if it["id"].startswith(("bmw_hu", "mb_hu", "vag_hu")):
            assert it["confidence"] == "onbevestigd", it["id"]


def test_no_claim_of_a_test_on_a_real_car(new_items):
    banned = ("getest door autocan", "werkt gegarandeerd", "100% veilig", "bewezen", "veilig voor elke auto")
    for it in new_items:
        blob = " ".join([it["what_nl"], it["confidence_nl"], *it["steps_nl"], *it["warnings_nl"]]).lower()
        assert not any(b in blob for b in banned), it["id"]


def test_names_and_descriptions_are_plain_dutch(new_items):
    jargon = re.compile(r"\b(proxi|can-?bus|uds|ecu|long coding|as-?built|ncs|e-?sys|bdc|fem)\b", re.I)
    for it in new_items:
        assert not jargon.search(it["name_nl"]), it["id"]
        assert not jargon.search(it["what_nl"]), it["id"]


def test_no_seed_key_bypass_or_forbidden_topics(new_items):
    banned = re.compile(r"seed|security.?access|sleutelalgoritme|rsa|immobili|kilometerteller|odometer|\bdpf\b|\begr\b|adblue|emissie|chiptun|"
                        r"sgw.?bypass|airbag uit|abs uit|esp uit", re.I)
    for it in new_items:
        blob = " ".join([it["id"], it["name_nl"], it["what_nl"], *it["steps_nl"], *it["warnings_nl"], it["tool"]])
        assert not banned.search(blob), (it["id"], banned.search(blob).group(0))


# ---- nothing is written by AutoCAN; Giulia values stay unknown ------------------------------------------
def test_new_items_are_never_writable(new_items):
    for it in new_items:
        assert it["apply_mode"] in ("tool", "none"), it["id"]
        assert it["fields"] == [] and it["autocan_key"] is None and it.get("catalog_key") is None, it["id"]
        assert it["requires_alignment"] is None and not it["reading_only"], it["id"]


@pytest.mark.parametrize("car", [GIULIA, GOLF, BMW3, MERC, FIAT, {"make": "Alfa Romeo", "model": "Stelvio", "year": 2019}])
def test_can_apply_is_only_via_tool_or_nee(car):
    res = _mgr(car).list_functions(human=True)
    seen = [i for i in res["items"] if i["recipe"]["group"] in SCREEN_GROUPS]
    assert seen, car
    for i in seen:
        assert i["can_apply"] in ("via_tool", "nee"), (car, i["id"])
        assert i["apply"]["button"] is False, (car, i["id"])


def test_giulia_items_contain_no_invented_bytes_or_values(new_items):
    """The Uconnect 7 / Fiat 500 byte numbers of the research are not for the Giulia: they must not appear anywhere in the items."""
    value_like = re.compile(r"\b0x[0-9a-f]{2}\b|\b[0-9A-F]{2}( [0-9A-F]{2}){2,}\b|\bbyte \d+|\bbit \d+|\b(148|157|160|65|88)\b", re.I)
    for it in new_items:
        if "alfa_romeo" in it["makes"] or "fiat" in it["makes"]:
            blob = " ".join([it["name_nl"], it["what_nl"], *it["steps_nl"], *it["warnings_nl"], it["check_nl"]])
            assert not value_like.search(blob), (it["id"], value_like.search(blob).group(0))


def test_unknown_giulia_routes_say_so_and_give_no_steps(loaded):
    it = loaded["items"]["alfa_hu_carplay_config"]
    assert it["apply_mode"] == "none" and it["risk"] == "hoog" and it["confidence"] == "onbevestigd"
    assert it["steps_nl"][0].startswith("Onbekend") and "onbekend" in it["what_nl"].lower()
    assert it["refusal_nl"]
    units = loaded["items"]["alfa_hu_units_in_radio"]
    assert units["apply_mode"] == "none" and units["steps_nl"][-1].startswith("Onbekend")
    res = _mgr(GIULIA).list_functions(human=True)
    row = {i["id"]: i for i in res["items"]}["alfa_hu_carplay_config"]
    assert row["can_apply"] == "nee" and row["apply"]["why_not_nl"]


def test_alfa_screen_facts_from_the_research(loaded):
    ids = loaded["items"]
    lay = ids["alfa_hu_cluster_layouts_123"]
    assert lay["models"] == ["giulia"] and lay["confidence"] == "fabrikant"
    assert "Evolved" in lay["what_nl"] and "Relax" in lay["what_nl"] and "Heritage" in lay["what_nl"]
    assert "onbekend" in lay["confidence_nl"].lower() and "7 inch" in lay["warnings_nl"][0]
    gauges = ids["alfa_hu_extra_gauges_external"]
    assert "GPL-3.0" in gauges["confidence_nl"] and "2025-12-24" in gauges["confidence_nl"] and "benzine" in gauges["confidence_nl"]
    adapter = ids["alfa_hu_wireless_adapter"]
    assert adapter["risk"] == "laag" and adapter["confidence"] == "onbevestigd" and any("AUX" in w for w in adapter["warnings_nl"])
    assert ids["alfa_hu_wired_carplay_update"]["confidence"] == "onbevestigd"
    assert ids["alfa_hu_fiat500_tft_layout"]["makes"] == ["fiat"] and ids["alfa_hu_fiat500_tft_layout"]["apply_mode"] == "none"


def test_other_brands_do_not_get_the_giulia_items(loaded):
    for car in (GOLF, BMW3, MERC):
        ids = {i["id"] for i in _mgr(car).list_functions(human=True)["items"]}
        assert not {i for i in ids if i.startswith("alfa_hu_")}, car
    giulia = {i["id"] for i in _mgr(GIULIA).list_functions(human=True)["items"]}
    assert "alfa_hu_fiat500_tft_layout" not in giulia and "vag_hu_mib3_video_in_motion" not in giulia
    fiat = {i["id"] for i in _mgr(FIAT).list_functions(human=True)["items"]}
    assert "alfa_hu_fiat500_tft_layout" in fiat


# ---- firmware: only read the version, never modify --------------------------------------------------------
def test_firmware_is_read_only_and_modding_is_refused(loaded):
    ver = loaded["items"]["alfa_hu_firmware_version"]
    assert ver["apply_mode"] == "tool" and "schrijft nooit software" in " ".join(ver["steps_nl"])
    assert "2020-03-06" in ver["what_nl"] and "MC-10223593" in ver["what_nl"]
    assert any("nhtsa.gov" in u for u in ver["sources"])
    mod = loaded["items"]["alfa_hu_firmware_modding_out_of_scope"]
    assert mod["apply_mode"] == "none" and mod["category"] == "methode" and "niet" in mod["refusal_nl"]
    for it in loaded["items"].values():       # nothing anywhere offers to flash a head unit
        if it["group"] in SCREEN_GROUPS:
            assert not re.search(r"flash|firmware.*(schrijf|installeer)|rooten|jailbreak", " ".join(it["steps_nl"]), re.I), it["id"]


# ---- video in motion: safety-relevant, human only, never on Alfa --------------------------------------
VIDEO = ("alfa_hu_video_in_motion", "vag_hu_mib3_video_in_motion", "vag_hu_mib2_video_in_motion", "bmw_hu_video_in_motion_esys")


def test_every_video_item_is_safety_relevant_with_a_note(loaded, new_items):
    for rid in VIDEO:
        it = loaded["items"][rid]
        assert it["safety_relevant"] is True and len(it["safety_note_nl"]) > 20 and it["risk"] == "hoog", rid
    for it in new_items:
        if re.search(r"video|beeld op het|beeld tijdens", it["name_nl"], re.I):
            assert it["safety_relevant"], it["id"]


def test_alfa_video_in_motion_is_not_offered_at_all():
    res = _mgr(GIULIA).list_functions(human=True)
    row = {i["id"]: i for i in res["items"]}["alfa_hu_video_in_motion"]
    assert row["can_apply"] == "nee" and row["steps_nl"] == [] and "niet aan" in row["apply"]["why_not_nl"]
    out = asyncio.run(_mgr(GIULIA).plan("alfa_hu_video_in_motion", {"safety_confirm": True}, human=True))
    assert out["mode"] == "geen" and out["can_apply"] == "nee" and out["steps_nl"] == []


@pytest.mark.parametrize("rid,car", [("vag_hu_mib3_video_in_motion", GOLF), ("vag_hu_mib2_video_in_motion", GOLF),
                                     ("bmw_hu_video_in_motion_esys", BMW3)])
def test_video_in_motion_steps_are_hidden_from_agents_and_plan_needs_a_human(rid, car):
    m = _mgr(car)
    agent = {i["id"]: i for i in m.list_functions(human=False)["items"]}[rid]
    assert agent["steps_nl"] == [] and agent["steps_hidden_nl"]
    human = {i["id"]: i for i in m.list_functions(human=True)["items"]}[rid]
    assert human["steps_nl"] and human["can_apply"] == "via_tool"
    with pytest.raises(Blocked):
        asyncio.run(m.plan(rid, {"safety_confirm": True}, human=False))       # agent: refused, even with the confirmation flag
    with pytest.raises(Blocked):
        asyncio.run(m.plan(rid, {}, human=True))                              # human without the extra confirmation: refused
    ok = asyncio.run(m.plan(rid, {"safety_confirm": True}, human=True))
    assert ok["mode"] == "tool" and ok["can_apply"] == "via_tool"


def test_agent_policy_has_no_profile_or_automatic_path_for_video():
    """Video in motion is not a catalog key: AutoCAN has nothing it could ever write for it."""
    from autocan.agent import policy
    allowed = getattr(policy, "AGENT_CODING_ALLOWED_KEYS", frozenset())
    assert not any("video" in str(k).lower() for k in allowed)


# ---- head_unit_family field -------------------------------------------------------------------------------------
def test_head_unit_family_is_optional_and_defaults_to_generic():
    item = _base()
    item.pop("head_unit_family", None)
    assert rc.normalize_item(item, "t")["head_unit_family"] == []
    assert rc.normalize_item(_base(head_unit_family=None), "t")["head_unit_family"] == []
    assert rc.normalize_item(_base(head_unit_family=[]), "t")["head_unit_family"] == []


def test_head_unit_family_accepts_one_token_or_a_list_and_normalizes():
    assert rc.normalize_item(_base(head_unit_family="mib3"), "t")["head_unit_family"] == ["mib3"]
    assert rc.normalize_item(_base(head_unit_family=["evo", "nbt", "evo"]), "t")["head_unit_family"] == ["evo", "nbt"]


@pytest.mark.parametrize("bad", ["mib9", ["mib2", "nope"], 3, [1], {"a": 1}, ""])
def test_head_unit_family_rejects_unknown_or_malformed_values(bad):
    with pytest.raises(rc.RecipeError):
        rc.normalize_item(_base(head_unit_family=bad), "t")


def test_every_family_token_has_a_dutch_label():
    assert set(rc.HEAD_UNIT_LABEL_NL) == set(rc.HEAD_UNIT_FAMILIES)
    for token in ("uconnect_5", "uconnect_7", "uconnect_8_4", "uconnect_8_8", "mib2", "mib3", "nbt", "evo", "mgu", "ntg5", "ntg6"):
        assert token in rc.HEAD_UNIT_FAMILIES


def test_matches_head_unit_rules():
    generic = {"head_unit_family": []}
    mib3 = {"head_unit_family": ["mib3"]}
    unknown = {"head_unit_family": ["uconnect_onbekend"]}
    two = {"head_unit_family": ["uconnect_7", "uconnect_onbekend"]}
    assert rc.matches_head_unit(generic, "mib2") and rc.matches_head_unit(generic, None)
    assert rc.matches_head_unit(mib3, "mib3") and not rc.matches_head_unit(mib3, "mib2")
    assert rc.matches_head_unit(mib3, None) and rc.matches_head_unit(mib3, "onbekend")      # unknown car never hides a recipe
    assert rc.matches_head_unit(unknown, "uconnect_8_8")                                      # recipe for an unconfirmed generation stays visible
    assert rc.matches_head_unit(two, "uconnect_8_8") and rc.matches_head_unit({}, "mib3")


def test_head_unit_families_of_the_brands(loaded):
    fam = lambda rid: loaded["items"][rid]["head_unit_family"]            # noqa: E731
    assert fam("vag_hu_mib3_video_in_motion") == ["mib3"] and fam("vag_hu_mib2_video_in_motion") == ["mib2"]
    assert fam("bmw_hu_carplay_fullscreen") == ["evo", "nbt"] and fam("mb_hu_ntg_carplay_coding") == ["ntg5", "ntg6"]
    assert "uconnect_7" in fam("alfa_hu_carplay_config") and fam("alfa_hu_wired_carplay_update") == ["uconnect_onbekend"]
    assert not any(rc.matches_head_unit(loaded["items"]["vag_hu_mib3_video_in_motion"], f) for f in ("mib2", "nbt", "ntg5"))


def test_older_recipes_are_generic_and_untouched(loaded):
    for rid in ("alfa_comfort_windows", "skoda_motion_video", "vag_golf_app_connect", "bmw_video_in_motion", "mb_app_connect"):
        assert loaded["items"][rid]["head_unit_family"] == [], rid


def test_loader_reports_a_bad_family_without_crashing(tmp_path):
    data = _raw("vag_screens")
    data["items"][0]["head_unit_family"] = "mib7"
    (tmp_path / "x.json").write_text(json.dumps(data), encoding="utf-8")
    res = rc.load_all(tmp_path)
    assert res["items"] == {} and any("mib7" in e for e in res["errors"])


# ---- tool advice stays clean ------------------------------------------------------------------------------
def test_tool_lists_are_not_duplicated_by_the_new_groups():
    vw = _mgr(GOLF).list_functions(human=True)
    names = [t["tool_nl"] for t in vw["tools"]]
    assert len(names) == len({n.lower() for n in names})
    assert sum("VCDS" in n for n in names) == 1
    assert sum("BimmerCode" in t["tool_nl"] for t in _mgr(BMW3).list_functions(human=True)["tools"]) == 1
    assert sum("MBito" in t["tool_nl"] for t in _mgr(MERC).list_functions(human=True)["tools"]) == 1
    alfa = [t["tool_nl"] for t in _mgr(GIULIA).list_functions(human=True)["tools"]]
    assert len(alfa) == len({n.lower() for n in alfa})


def test_other_makes_still_cannot_be_read_or_written_in_the_car():
    for car in (GOLF, BMW3, MERC):
        res = _mgr(car).list_functions(human=True)
        assert res["reads_in_car"] is False and res["explains_dump"] is False
