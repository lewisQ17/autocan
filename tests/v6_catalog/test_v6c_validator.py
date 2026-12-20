"""validate_recipe refuses every bad shape (docs/V6.md section 5)."""
from __future__ import annotations

import copy

import pytest

from autocan.service import catalog
from autocan.service.catalog import RecipeV2Error, validate_recipe


def good() -> dict:
    return {
        "id": "test_epb_open", "kind": "service", "category": "remmen", "name_nl": "Rem openen", "what_nl": "Opent de rem.",
        "explain_nl": "Zet de rem in servicestand.", "makes": ["alfa_romeo"], "models": ["giulia"], "platform": "giorgio",
        "sim_only": False, "module": {"role": "epb", "names": ["EPB"], "tx_id": None, "rx_id": None, "extended": True, "bus": 0},
        "critical": True, "confidence": "onbevestigd", "sources": ["repo:docs/research/features.md"],
        "security": {"level": None, "needs_key_file": False}, "session": 3,
        "preconditions": {"speed_zero": True, "engine": "uit", "battery_min_v": 12.0, "wired": True, "estop_off": True, "extra_nl": []},
        "max_seconds": 120, "params": [],
        "steps": [{"id": "s1", "type": "ask", "text_nl": "Zet de auto in P."}, {"id": "s2", "type": "session", "session": 3},
                  {"id": "s3", "type": "routine", "op": "start", "rid": "0x0F11", "data": "", "expect": None, "timeout_s": 5},
                  {"id": "s4", "type": "poll", "routine": "result", "rid": "0x0F11", "until_hex": "00", "every_s": 1, "max_s": 30}],
        "verify": [{"type": "routine_result", "rid": "0x0F11", "expect": "00", "text_nl": "Klaar."}],
        "on_stop": [{"type": "routine", "op": "stop", "rid": "0x0F11"}], "target_board_nl": [], "learn_hint_nl": None,
        "status": "klaar", "risk": "hoog", "warnings_nl": [],
    }


def bad(mutate, match=None):
    item = good()
    mutate(item)
    with pytest.raises(RecipeV2Error, match=match):
        validate_recipe(item, source="bundled")


def test_a_good_recipe_is_normalized_with_int_ids():
    r = validate_recipe(good(), source="bundled")
    assert r["source"] == "bundled" and r["steps"][2]["rid"] == "0x0F11" and r["steps"][2]["_rid"] == 0x0F11
    assert r["on_stop"][0]["_rid"] == 0x0F11 and r["verify"][0]["_rid"] == 0x0F11
    assert good()["steps"][2].get("_rid") is None            # the input is not touched


@pytest.mark.parametrize("field", list(good()))
def test_every_missing_field_is_refused(field):
    bad(lambda r: r.pop(field), field)


def test_bad_id():
    bad(lambda r: r.update(id="Bad Id"), "id")
    bad(lambda r: r.update(id="ab"), "id")


def test_bad_hex_id_shapes():
    bad(lambda r: r["steps"][2].update(rid="0F11"), "0x")
    bad(lambda r: r["steps"][2].update(rid=0x0F11), "0x")
    bad(lambda r: r["steps"][2].update(rid="0xZZZZ"), "0x")


def test_unknown_step_type_and_bad_ops():
    bad(lambda r: r["steps"].append({"id": "s9", "type": "flash"}), "staptype")
    bad(lambda r: r["steps"][2].update(op="restart"), "op")
    bad(lambda r: r["steps"][3].update(routine="start"), "result")
    bad(lambda r: r["steps"].append({"id": "s1", "type": "wait", "seconds": 1}), "dubbel")


def test_io_control_values():
    def act(r):
        r.update(kind="actuator", max_seconds=30)
        r["steps"] = [{"id": "s1", "type": "session", "session": 3},
                      {"id": "s2", "type": "io", "did": "0xB401", "control": "short_term_adjust", "state": "01", "hold_s": 3}]
    item = good()
    act(item)
    assert validate_recipe(item, source="bundled")
    for ctl in ("fire", "write"):
        item["steps"][1]["control"] = ctl
        with pytest.raises(RecipeV2Error, match="control"):
            validate_recipe(item, source="bundled")
    item["steps"][1].update(control="short_term_adjust", hold_s=11)
    with pytest.raises(RecipeV2Error, match="hold_s"):
        validate_recipe(item, source="bundled")


def test_io_only_in_actuators():
    bad(lambda r: r["steps"].append({"id": "s9", "type": "io", "did": "0xB401", "control": "freeze", "state": "01"}), "IO")


def test_critical_must_match_the_role():
    bad(lambda r: r.update(critical=False), "critical")
    bad(lambda r: r["module"].update(role="bcm"), "critical")
    bad(lambda r: r["module"].update(role="warpdrive"), "onbekend")


def test_klaar_with_a_null_id_is_refused_but_leren_nodig_is_fine():
    bad(lambda r: r["steps"][2].update(rid=None), "klaar")
    item = good()
    item["steps"][2]["rid"] = None
    item.update(status="leren_nodig", learn_hint_nl="Neem dit op via Leren.")
    assert validate_recipe(item, source="bundled")["_null_ids"] == ["s3.rid"]
    item["learn_hint_nl"] = None
    with pytest.raises(RecipeV2Error, match="learn_hint_nl"):
        validate_recipe(item, source="bundled")


def test_bevestigd_needs_an_existing_repo_source():
    bad(lambda r: r.update(confidence="bevestigd", sources=["https://example.org/x"]), "repo")
    bad(lambda r: r.update(confidence="bevestigd", sources=["repo:docs/niet-bestaand.md"]), "bestaat niet")
    item = good()
    item.update(confidence="bevestigd", sources=["repo:docs/research/features.md#epb"])
    assert validate_recipe(item, source="bundled")["confidence"] == "bevestigd"


def test_repo_source_must_exist_and_stay_inside_the_repo():
    bad(lambda r: r.update(sources=["repo:docs/nope.md"]), "bestaat niet")
    bad(lambda r: r.update(sources=["repo:../../etc/hosts"]), "bestaat niet")
    bad(lambda r: r.update(sources=["ftp://x"]), "beginnen")
    bad(lambda r: r.update(sources=[]), "sources")


def test_onbevestigd_may_cite_https():
    item = good()
    item["sources"] = ["https://static.nhtsa.gov/odi/tsbs/2020/MC-10175111-9999.pdf"]
    assert validate_recipe(item, source="bundled")


def test_eigen_only_from_the_owner_store():
    bad(lambda r: r.update(confidence="eigen"), "eigen")
    item = good()
    with pytest.raises(RecipeV2Error, match="eigen"):
        validate_recipe(item, source="eigen")
    item.update(confidence="eigen", sources=["eigen:trace-1"])
    assert validate_recipe(item, source="eigen")["source"] == "eigen"


def test_forbidden_words_and_services_are_refused():
    bad(lambda r: r.update(name_nl="Startonderbreker uitlezen"))
    bad(lambda r: r.update(what_nl="Zet de kilometerstand terug"))
    bad(lambda r: r.update(explain_nl="Schakel het roetfilter uit en verwijder het"))
    bad(lambda r: r["steps"].append({"id": "s9", "type": "write", "did": "0xF190", "data": "00", "backup": True}))
    bad(lambda r: r["module"].update(role="immo"))
    bad(lambda r: r["module"].update(role="sgw"))


def test_dpf_regeneration_text_is_allowed():
    item = good()
    item.update(category="uitlaat", name_nl="Roetfilter regeneratie starten", what_nl="Het roetfilter wordt geregenereerd.")
    assert validate_recipe(item, source="bundled")


def test_learned_recipe_on_rfhub_is_refused():
    item = good()
    item["module"].update(role="rfhub", names=["RFHUB"])
    item.update(critical=False, category="banden", confidence="eigen", sources=["eigen:t"])
    with pytest.raises(RecipeV2Error):
        validate_recipe(item, source="eigen")


def test_write_needs_backup_and_service_kind():
    def add(r, **k):
        r["steps"].append({"id": "s9", "type": "write", "did": "0xB002", "data": "004601", **k})
    bad(lambda r: add(r), "backup")
    bad(lambda r: add(r, backup=False), "backup")
    item = good()
    add(item, backup=True)
    assert validate_recipe(item, source="bundled")
    item.update(kind="actuator", max_seconds=30)
    with pytest.raises(RecipeV2Error, match="servicerecept"):
        validate_recipe(item, source="bundled")


def test_max_seconds_limits():
    bad(lambda r: r.update(max_seconds=1801), "maximaal")
    bad(lambda r: r.update(max_seconds=600), "roetfilter/ADAS")           # remmen may not run long
    bad(lambda r: r.update(max_seconds=0), "max_seconds")
    item = good()
    item.update(category="uitlaat", max_seconds=1800)
    assert validate_recipe(item, source="bundled")
    item.update(kind="actuator", max_seconds=61)
    item["steps"] = [{"id": "s1", "type": "session", "session": 3}]
    with pytest.raises(RecipeV2Error, match="maximaal"):
        validate_recipe(item, source="bundled")


def test_preconditions_may_not_be_looser():
    bad(lambda r: r["preconditions"].update(speed_zero=False), "stilstand")
    bad(lambda r: r["preconditions"].update(battery_min_v=11.0), "12,0")
    bad(lambda r: r["preconditions"].update(wired=False), "kabel")
    bad(lambda r: r["preconditions"].update(engine="altijd"), "engine")


def test_security_consistency():
    def add(r):
        r["steps"].insert(1, {"id": "sx", "type": "security", "level": 1})
    bad(add, "security")
    item = good()
    add(item)
    item["security"] = {"level": 1, "needs_key_file": True}
    assert validate_recipe(item, source="bundled")
    item["security"] = {"level": 2, "needs_key_file": True}
    with pytest.raises(RecipeV2Error):
        validate_recipe(item, source="bundled")
    bad(lambda r: r.update(security={"level": 1, "needs_key_file": False}), "security")


def test_params_and_references():
    def p(r):
        r["params"] = [{"name": "code_1", "label_nl": "Code", "type": "hex", "pattern": "^[0-9A-F]{4}$"}]
        r["steps"].append({"id": "s9", "type": "write", "did": "0xB211", "data": "param:code_1", "backup": True})
        r["verify"].append({"type": "read_did", "did": "0xB211", "expect": "param:code_1", "text_nl": "Teruggelezen."})
    item = good()
    p(item)
    assert validate_recipe(item, source="bundled")
    item["steps"][-1]["data"] = "param:nope"
    with pytest.raises(RecipeV2Error, match="parameter"):
        validate_recipe(item, source="bundled")
    bad(lambda r: r["params"].append({"name": "x", "label_nl": "x", "type": "hex", "pattern": "("}), "pattern")


def test_verify_and_on_stop_rules():
    bad(lambda r: r.update(verify=[]), "verify")
    bad(lambda r: r["verify"][0].update(type="magic"), "type")
    bad(lambda r: r.update(on_stop=[{"type": "write", "did": "0xB002"}]), "on_stop")


def test_reset_only_11_01():
    bad(lambda r: r["steps"].append({"id": "s9", "type": "reset", "reset": 2}), "reset")
    item = good()
    item["steps"].append({"id": "s9", "type": "reset", "reset": 1})
    assert validate_recipe(item, source="bundled")


def test_recipe_public_shape():
    item = validate_recipe(good(), source="bundled")
    pub = catalog.recipe_public(item)
    for k in ("id", "kind", "category", "name_nl", "what_nl", "explain_nl", "module", "critical", "confidence", "confidence_nl",
              "sources", "security", "preconditions", "max_seconds", "params", "steps", "verify", "target_board_nl",
              "learn_hint_nl", "status", "risk", "warnings_nl", "source", "sim_only", "runnable", "why_not_nl"):
        assert k in pub, k
    assert pub["runnable"] is True and pub["why_not_nl"] == [] and pub["module"]["role"] == "epb"
    assert all(s["text_nl"] for s in pub["steps"]) and "_rid" not in str(pub)
    item["status"] = "leren_nodig"
    pub = catalog.recipe_public(item)
    assert pub["runnable"] is False and pub["why_not_nl"]
    assert "tested_by_owner" not in pub
    item["tested_by_owner"] = True
    assert catalog.recipe_public(item)["tested_by_owner"] is True
    assert copy.deepcopy(pub)
