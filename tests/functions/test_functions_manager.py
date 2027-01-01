import pytest

from autocan.core.model import Blocked
from autocan.functions.manager import FunctionsManager
from autocan.session.errors import BadRequest, NotFound

from func_fixtures import as_text, fabricated_proxi

GIULIA = {"make": "Alfa Romeo", "model": "Giulia Veloce", "year": 2018, "engine": None}


def mgr(profile=GIULIA, **kw):
    return FunctionsManager(profile=(lambda: profile), **kw)


def by_id(res):
    return {i["id"]: i for i in res["items"]}


class FakeCoding:
    def __init__(self):
        self.calls = []

    async def plan(self, ecu, did, changes, index_base=None):
        self.calls.append((ecu, did, changes, index_base))
        return {"plan_id": "p1", "diff": [{"byte": changes[0]["byte"]}], "warnings": ["w"], "after_steps": ["na"]}


# ---- per-car listing ---------------------------------------------------------------------------------------------------
def test_list_for_giulia_without_any_block_is_unknown_not_guessed():
    res = mgr().list_functions(human=True)
    items = by_id(res)
    assert res["car"]["make"] == "Alfa Romeo" and res["car"]["known"] is True
    assert "alfa_comfort_windows" in items and "vag_mirror_dip_reverse" not in items
    assert all(i["state"] == "onbekend" for i in items.values())
    assert "nog niet uitgelezen" in items["alfa_comfort_windows"]["how_known"]
    assert res["counts"]["aan"] == 0 and res["counts"]["uit"] == 0
    assert "Niets hiervan is door AutoCAN op een echte auto uitgeprobeerd" in res["disclaimer_nl"]


def test_every_listed_item_has_the_contract_fields():
    res = mgr().list_functions(human=True)
    need = {"id", "name_nl", "what_nl", "category", "state", "how_known", "can_apply", "tool", "hardware_needed", "risk",
            "safety_relevant", "confidence", "sources", "steps_nl", "recipe"}
    for i in res["items"]:
        assert need <= set(i), i["id"]
        assert i["state"] in ("aan", "uit", "onbekend") and i["can_apply"] in ("ja", "via_tool", "nee")
        assert i["confidence_nl"] and i["reported_for"]


@pytest.mark.parametrize("profile,must,must_not", [
    ({"make": "Volkswagen", "model": "Golf 7"}, "vag_mirror_dip_reverse", "alfa_comfort_windows"),
    ({"make": "BMW", "model": "G20 320d"}, "bmw_sport_expert", "vag_mirror_dip_reverse"),
    ({"make": "Ford", "model": "Fiesta ST"}, "ford_asbuilt_method", "bmw_sport_expert"),
    ({"make": "Tesla", "model": "Model 3"}, "tesla_read_only", "ford_asbuilt_method"),
    ({"make": "Ram", "model": "1500"}, "fca_ram_tilt_reverse", "alfa_comfort_windows"),
])
def test_list_follows_make(profile, must, must_not):
    items = by_id(mgr(profile).list_functions(human=True))
    assert must in items and must_not not in items


def test_other_model_of_the_make_is_flagged_and_never_applicable():
    items = by_id(mgr({"make": "Alfa Romeo", "model": "Tonale"}).list_functions(human=True))
    it = items["alfa_comfort_windows"]
    assert it["applies"] == "ander_model" and it["can_apply"] == "nee" and it["state"] == "onbekend"
    assert "ander model" in it["how_known"]


def test_unknown_model_is_not_judged():
    m = mgr({"make": "Alfa Romeo", "model": None})
    m.import_proxi(as_text(fabricated_proxi(0)))
    it = by_id(m.list_functions(human=True))["alfa_comfort_windows"]
    assert it["applies"] == "model_onbekend" and it["state"] == "onbekend"


def test_unknown_make_and_no_profile():
    res = mgr(None).list_functions()
    assert res["items"] == [] and res["car"]["known"] is False and res["makes_available"]
    assert "chassisnummer" in res["summary_nl"]
    res = mgr({"make": "Lada"}).list_functions()
    assert res["items"] == [] and res["car"]["source"] == "onbekend"


def test_make_override_for_browsing():
    res = mgr(None).list_functions(make="Volkswagen", model="Golf")
    assert res["car"]["source"] == "handmatig" and any(i["id"] == "vag_needle_sweep" for i in res["items"])


def test_broken_profile_does_not_break_the_list():
    def boom():
        raise RuntimeError("kapot")
    res = FunctionsManager(profile=boom).list_functions()
    assert res["items"] == []


def test_get_unknown_function():
    with pytest.raises(NotFound):
        mgr().get("bestaat_niet")
    assert mgr().get("alfa_comfort_windows", human=True)["id"] == "alfa_comfort_windows"


# ---- state from a pasted dump (fabricated) --------------------------------------------------------------------------
@pytest.mark.parametrize("base", [0, 1])
def test_states_from_fabricated_dump_with_output_sit(base):
    m = mgr()
    view = m.import_proxi(as_text(fabricated_proxi(base), "addr"))
    assert view["index_base"]["base"] == base
    items = by_id(m.list_functions(human=True))
    assert items["alfa_comfort_windows"]["state"] == "aan"
    assert items["alfa_comfort_windows"]["current"] == [{"byte": 58, "value": "12"}]
    assert f"vanaf {base}" in items["alfa_comfort_windows"]["how_known"]
    assert items["alfa_after_wipe"]["state"] == "uit"                     # bit 5 = 1 means uit (inverted, as the source says)
    assert items["alfa_mirror_autofold"]["state"] == "uit"
    assert items["alfa_front_parking"]["state"] == "uit"
    assert items["alfa_race_stand"]["state"] == "uit" and items["alfa_race_stand"]["reading_nl"] == "fabriek"
    # the battery type is explained in the view of the block (byte_readings); the recipe itself stays an explanation
    assert items["alfa_battery_type"]["reading_nl"] is None and items["alfa_battery_type"]["state"] == "onbekend"
    assert items["alfa_paddle_logic"]["state"] == "aan"                  # byte 156 bit 4 = 0: European
    # nothing about a byte that is not in the dump or not described: still unknown
    assert items["alfa_mirror_tilt_reverse"]["state"] == "onbekend"
    assert items["alfa_needle_sweep"]["state"] == "onbekend"
    assert items["alfa_start_stop_off"]["state"] == "onbekend"


def test_mixed_bits_are_reported_as_unknown_with_reason():
    m = mgr()
    m.import_proxi(as_text(fabricated_proxi(0, overrides={166: 0x04})))
    it = by_id(m.list_functions(human=True))["alfa_filepiloot"]
    assert it["state"] == "onbekend" and "bits" in (it["state_detail_nl"] or "")


def test_unknown_numbering_gives_state_only_when_both_agree():
    data = fabricated_proxi(0, output_sit=False, overrides={88: 0x00, 58: 0x00, 59: 0x00})
    m = mgr()
    view = m.import_proxi(as_text(data))
    assert view["index_base"]["base"] is None
    it = by_id(m.list_functions(human=True))
    # byte 58 / 57 both 0x00 in the data: same result under both numberings -> stated, with the reason
    assert it["alfa_comfort_windows"]["state"] == "uit" and "beide nummeringen" in it["alfa_comfort_windows"]["how_known"]
    # byte 126 is 0x20 (index 126) and index 125 is 0x00: the numberings disagree -> unknown, both answers shown
    wipe = it["alfa_after_wipe"]
    assert wipe["state"] == "onbekend" and wipe["state_by_base"] == {"0": "uit", "1": "aan"}
    assert "niet te bepalen" in wipe["how_known"]


def test_user_chosen_numbering_is_used_and_labelled():
    data = fabricated_proxi(1, output_sit=False, overrides={88: 0x00})
    m = mgr()
    view = m.import_proxi(as_text(data), index_base=1)
    assert view["index_base"]["base"] == 1 and view["index_base"]["method"] == "gekozen door gebruiker"
    assert by_id(m.list_functions(human=True))["alfa_comfort_windows"]["state"] == "aan"
    with pytest.raises(BadRequest):
        m.import_proxi(as_text(data), index_base=7)


def test_short_block_does_not_crash_and_stays_unknown():
    m = mgr()
    m.import_proxi("00 11 22 33")
    it = by_id(m.list_functions(human=True))["alfa_comfort_windows"]
    assert it["state"] == "onbekend"


def test_live_block_is_used_when_no_dump_and_dump_wins_when_present():
    live = fabricated_proxi(0, overrides={58: 0x00})
    m = mgr(block_source=lambda: {"data": live, "ecu": "740", "did": 0x2023})
    it = by_id(m.list_functions(human=True))["alfa_comfort_windows"]
    assert it["state"] == "uit" and "of dit echt de proxi is" in it["how_known"]
    m.import_proxi(as_text(fabricated_proxi(0)))
    assert by_id(m.list_functions(human=True))["alfa_comfort_windows"]["state"] == "aan"
    m.clear_proxi()
    assert by_id(m.list_functions(human=True))["alfa_comfort_windows"]["state"] == "uit"
    m2 = mgr(block_source=lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert m2.list_functions()["proxi"]["loaded"] is False


# ---- read-only byte view ----------------------------------------------------------------------------------------------
def test_byte_view_has_bits_meaning_and_provenance():
    m = mgr()
    view = m.import_proxi(as_text(fabricated_proxi(0), "rows"))
    assert view["loaded"] and view["read_only"] and view["zeker_proxi"] is False and view["length"] == 210
    row58 = view["rows"][58]
    assert row58["byte"] == 58 and row58["hex"] == "12" and row58["bits"] == "00010010" and row58["set_bits"] == [1, 4]
    mean = row58["meanings"][0]
    assert mean["item_id"] == "alfa_comfort_windows" and mean["state"] == "aan" and mean["bits"] == [1]
    assert mean["sources"] and mean["confidence"] == "meerdere_bronnen" and mean["applies_to"] == "Giulia/Stelvio"
    row126 = view["rows"][126]
    assert row126["meanings"][0]["state"] == "uit"
    assert view["rows"][60]["hints"][0]["topic_nl"].startswith("alarmlichten")           # topic only, no bits claimed
    assert view["rows"][60]["hints"][0]["note_nl"]
    assert [m["reading_nl"] for m in view["rows"][63]["meanings"]] == ["H8, AGM", "Nee"]
    assert view["rows"][12]["header_nl"] and view["rows"][12]["ascii"] == "O"
    assert view["rows"][100]["meanings"] == [] and view["rows"][100]["hints"] == []
    assert view["known_rows"] + view["unknown_rows"] == 210
    assert "Dit is alleen lezen" in view["summary_nl"]
    # safety byte carries the flag
    assert view["rows"][166]["meanings"][0]["safety_relevant"] is True


def test_byte_view_without_numbering_lists_both_candidates():
    data = fabricated_proxi(0, output_sit=False, overrides={88: 0x00})
    m = mgr()
    view = m.import_proxi(as_text(data))
    assert view["index_base"]["base"] is None
    row = view["rows"][58]
    assert row["byte"] is None and set(row["candidates"]) >= {"0"} and row["candidates"]["0"]["byte"] == 58
    assert row["candidates"]["1"]["byte"] == 59
    assert "niet te bepalen" in view["summary_nl"]


def test_byte_view_when_nothing_loaded_and_never_writes():
    assert mgr().proxi_view()["loaded"] is False
    assert mgr().clear_proxi() == {"loaded": False}
    for name in ("write", "apply", "send"):
        assert not hasattr(FunctionsManager, name)


# ---- plan: tool instructions ---------------------------------------------------------------------------------------------
async def test_plan_tool_gives_exact_byte_change_from_own_dump():
    m = mgr()
    m.import_proxi(as_text(fabricated_proxi(0, overrides={58: 0x10})))
    res = await m.plan("alfa_comfort_windows", {"want": "aan"}, human=True)
    assert res["mode"] == "tool" and res["can_apply"] == "via_tool"
    assert res["changes"] == [{"byte": 58, "index": 58, "before": "10", "after": "12"}]
    assert "van 10 naar 12" in res["changes_nl"][0]
    assert res["tool"].startswith("AutoCAN") and "meeluistert" in res["explain_nl"]
    assert res["index_base_warning_nl"] and res["after_steps"]
    assert any("back-up" in s for s in res["steps_nl"]) and any("modules af" in s for s in res["steps_nl"])
    off = await m.plan("alfa_comfort_windows", {"want": "uit"}, human=True)
    assert off["changes"][0]["after"] == "10"


async def test_plan_tool_inverted_polarity_item():
    m = mgr()
    m.import_proxi(as_text(fabricated_proxi(0)))          # byte 126 = 0x20 -> uit
    res = await m.plan("alfa_after_wipe", {"want": "aan"}, human=True)
    assert res["changes"] == [{"byte": 126, "index": 126, "before": "20", "after": "00"}]


async def test_plan_tool_without_a_dump_does_not_invent_a_current_value():
    res = await mgr().plan("alfa_mirror_autofold", {"want": "aan"})
    assert res["changes"] == [] and "Lees eerst je eigen waarde" in res["changes_nl"][0]


async def test_plan_non_proxi_items_give_tool_steps_only():
    m = mgr({"make": "Volkswagen", "model": "Golf"})
    res = await m.plan("vag_mirror_dip_reverse", {})
    assert res["mode"] == "tool" and res["can_apply"] == "via_tool" and "AutoCAN kan dit nog niet" in res["explain_nl"]
    assert any("byte 4" in s for s in res["steps_nl"]) and res["after_steps"] == []


async def test_plan_none_items_explain_why_and_mirror_tilt_is_honest():
    res = await mgr().plan("alfa_mirror_tilt_reverse", {})
    assert res["mode"] == "geen" and res["can_apply"] == "nee" and res["confidence"] == "onbevestigd"
    assert any("stoelgeheugen" in s for s in res["steps_nl"])
    rs = await mgr().plan("alfa_afstandsstart", {"safety_confirm": True}, human=True)
    assert rs["mode"] == "geen" and "twee eigenaars" in rs["explain_nl"]


async def test_plan_validation_errors():
    with pytest.raises(NotFound):
        await mgr().plan("nope", {})
    with pytest.raises(BadRequest):
        await mgr(None).plan("alfa_comfort_windows", {})
    with pytest.raises(Blocked):
        await mgr({"make": "Volkswagen", "model": "Golf"}).plan("alfa_comfort_windows", {})
    with pytest.raises(BadRequest):
        await mgr().plan("alfa_comfort_windows", {"want": "misschien"})
    other = await mgr({"make": "Alfa Romeo", "model": "Tonale"}).plan("alfa_comfort_windows", {})
    assert other["mode"] == "geen" and "ander model" in other["explain_nl"]


# ---- safety: extra confirmation, never for agents -----------------------------------------------------------------------------
SAFETY_IDS = ["alfa_seatbelt_chime_off", "alfa_filepiloot", "alfa_tpms_thresholds", "alfa_adas_retrofit"]


@pytest.mark.parametrize("fid", SAFETY_IDS)
async def test_agents_get_no_plan_and_no_steps_for_safety_items(fid):
    m = mgr(coding=FakeCoding())
    with pytest.raises(Blocked) as e:
        await m.plan(fid, {"safety_confirm": True, "ecu": "740", "did": 0x2023})          # human defaults to False
    assert "Alleen een mens" in str(e.value)
    listed = by_id(m.list_functions(human=False))[fid]
    assert listed["steps_nl"] == [] and listed["steps_hidden_nl"] and listed["extra_confirmation_needed"] is True
    shown = by_id(m.list_functions(human=True))[fid]
    assert shown["steps_hidden_nl"] is None and shown["steps_nl"]


@pytest.mark.parametrize("fid", SAFETY_IDS)
async def test_humans_need_the_extra_confirmation(fid):
    m = mgr(coding=FakeCoding())
    for body in ({}, {"safety_confirm": False}, {"safety_confirm": "true"}, {"safety_confirm": 1}):
        with pytest.raises(Blocked) as e:
            await m.plan(fid, {**body, "ecu": "740", "did": 0x2023}, human=True)
        assert "safety_confirm" in str(e.value)
    assert m._coding.calls == []


async def test_non_safety_items_do_not_need_the_extra_confirmation():
    res = await mgr().plan("alfa_comfort_windows", {}, human=False)
    assert res["safety_relevant"] is False


# ---- plan: AutoCAN's own writer ------------------------------------------------------------------------------------------------
async def test_autocan_plan_goes_through_the_existing_coding_flow():
    coding = FakeCoding()
    m = mgr(coding=coding)
    res = await m.plan("alfa_filepiloot", {"ecu": "740", "did": "2023", "safety_confirm": True}, human=True)
    assert res["mode"] == "autocan" and res["can_apply"] == "ja" and res["plan_id"] == "p1"
    assert coding.calls == [("740", 0x2023, [{"byte": 166, "or": 0x8C}], None)]
    assert res["apply"] == {"method": "POST", "path": "/api/coding/apply", "body": {"plan_id": "p1", "confirm": True}, "ui_only": True}
    assert res["warnings_nl"][0] == "w" and any("bevestig" in s.lower() for s in res["steps_nl"])
    # listing says "ja" only for catalog items on a Giulia with a writer
    items = by_id(m.list_functions(human=True))
    assert items["alfa_filepiloot"]["can_apply"] == "ja" and items["alfa_comfort_windows"]["can_apply"] == "via_tool"
    assert items["alfa_afstandsstart"]["can_apply"] == "nee"


async def test_autocan_plan_needs_module_and_did_and_valid_choices():
    m = mgr(coding=FakeCoding())
    with pytest.raises(BadRequest):
        await m.plan("alfa_filepiloot", {"safety_confirm": True}, human=True)
    with pytest.raises(BadRequest):
        await m.plan("alfa_filepiloot", {"safety_confirm": True, "ecu": "740", "did": "zzz"}, human=True)
    with pytest.raises(BadRequest):
        await m.plan("alfa_race_stand", {"ecu": "740", "did": 0x2023, "want": "aan"}, human=True)
    with pytest.raises(BadRequest):
        await m.plan("alfa_race_stand", {"ecu": "740", "did": 0x2023, "want": "12"}, human=True)
    ok = await m.plan("alfa_race_stand", {"ecu": "740", "did": 0x2023, "want": "CC", "index_base": 0}, human=True)
    assert m._coding.calls[-1] == ("740", 0x2023, [{"byte": 88, "value": 0xCC}], 0) and ok["mode"] == "autocan"


async def test_autocan_plan_for_off_points_to_backup_restore():
    m = mgr(coding=FakeCoding())
    res = await m.plan("alfa_filepiloot", {"want": "uit", "safety_confirm": True}, human=True)
    assert res["mode"] == "tool" and "back-up" in res["explain_nl"] and m._coding.calls == []


async def test_no_writer_means_tool_mode_even_for_catalog_items():
    res = await mgr().plan("alfa_filepiloot", {"safety_confirm": True}, human=True)
    assert res["mode"] == "tool" and res["can_apply"] == "via_tool"


async def test_blocked_by_coding_gets_numbering_hint_from_dump():
    class Refusing(FakeCoding):
        async def plan(self, ecu, did, changes, index_base=None):
            raise Blocked("AutoCAN kan niet bepalen of de bytenummers ... geef index_base mee.")
    m = mgr(coding=Refusing())
    m.import_proxi(as_text(fabricated_proxi(0)))
    with pytest.raises(Blocked) as e:
        await m.plan("alfa_filepiloot", {"ecu": "740", "did": 0x2023, "safety_confirm": True}, human=True)
    assert "index_base=0" in str(e.value) and "forumbewering" in str(e.value)


# ---- packs ---------------------------------------------------------------------------------------------------------------------------
def test_pack_recipes_are_validated_like_bundled_ones():
    good = {"id": "pack_demo_item", "name_nl": "Demo", "what_nl": "x", "category": "comfort", "makes": ["ford"], "models": [],
            "reported_for": "Ford test", "confidence": "een_bron", "confidence_nl": "pakket", "sources": ["https://example.org/a"],
            "hardware_needed": "geen", "tool": "FORScan", "risk": "laag", "safety_relevant": False, "apply_mode": "tool",
            "steps_nl": ["doe iets"]}
    bad = {**good, "id": "pack_bad", "sources": []}
    m = mgr({"make": "Ford", "model": "Focus"}, pack_items=lambda: [good, bad, "rommel"])
    ids = by_id(m.list_functions())
    assert "pack_demo_item" in ids and "pack_bad" not in ids
