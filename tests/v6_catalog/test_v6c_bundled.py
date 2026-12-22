"""The bundled recipe files load completely and keep the data-honesty rule."""
from __future__ import annotations

import json
from pathlib import Path

from autocan.service import catalog

DIR = catalog.RECIPE_DIR


def test_both_files_load_with_zero_dropped_items():
    items, errors = catalog.load_bundled_report()
    assert errors == []
    assert {"sim_virtualcar", "fca_giorgio_service"} <= {i["group"] for i in items}   # + brand_* groups (v7)
    base = [i for i in items if i["group"] in ("sim_virtualcar", "fca_giorgio_service")]
    assert len(items) == len(catalog.load_bundled())
    assert len(base) == 46 and len({i["id"] for i in items}) == len(items)


def _raw(name):
    doc = json.loads((DIR / name).read_text(encoding="utf-8"))
    assert doc["schema"] == catalog.SCHEMA
    return doc["items"]


def test_sim_recipes_are_sim_only_confirmed_and_ready():
    items = _raw("sim_virtualcar.json")
    assert len(items) == 23
    for r in items:
        assert r["sim_only"] is True and r["confidence"] == "bevestigd" and r["status"] == "klaar"
        assert r["sources"] == ["repo:autocan/sim/service_sim.py"]
        assert r["makes"] == ["alfa_romeo"] and r["models"] == ["giulia"]
        assert r["explain_nl"].strip() and r["on_stop"] is not None and r["verify"] and r["preconditions"]["speed_zero"]


def test_every_function_of_the_catalogue_is_in_both_files():
    sim = {i["id"] for i in _raw("sim_virtualcar.json")}
    real = {i["id"] for i in _raw("fca_giorgio_service.json")}
    assert {i.removeprefix("sim_") for i in sim} == {i.removeprefix("giorgio_") for i in real}
    names = " ".join(sim)
    for needle in ("lampen", "meternaald", "ventilator", "abs_pomp", "epb_motor", "injector_uit", "service_reset",
                   "epb_service_open", "epb_service_dicht", "stuurhoek", "gasklep", "accu", "roetfilter", "injectorcodes",
                   "abs_ontluchten", "abs_versnellingssensoren", "abs_druksensor", "banden", "camera", "radar", "tcm_adaptaties", "proxi", "testroutine_toegang"):
        assert needle in names, needle


def test_sim_covers_the_special_cases():
    by = {i["id"]: i for i in _raw("sim_virtualcar.json")}
    assert by["sim_ecm_roetfilter_regeneratie"]["diesel_only"] and by["sim_ecm_injectorcodes"]["diesel_only"]
    assert by["sim_rfhub_banden_aanleren"]["category"] == "banden" and by["sim_rfhub_banden_aanleren"]["module"]["role"] == "rfhub"
    sec = by["sim_ipc_testroutine_toegang"]["security"]
    assert sec == {"level": 1, "needs_key_file": True}
    for k in ("sim_camera_kalibratie_statisch", "sim_radar_uitlijnen"):
        assert by[k]["target_board_nl"]
    assert by["sim_ecm_injectorcodes"]["params"][0]["pattern"] == "^[0-9A-F]{14}$"
    assert by["sim_bcm_accu_registreren"]["params"]
    assert by["sim_ecm_injector_uit"]["preconditions"]["engine"] == "draait"
    assert all(r["max_seconds"] <= 60 for r in by.values() if r["kind"] == "actuator")


def _ids(item):
    """Every id-like value of a recipe that has to come from a source."""
    out = []
    for s in item["steps"]:
        out += [s.get(k) for k in ("rid", "did") if s.get(k)]
        if s.get("until_hex") or (s.get("state") and not str(s["state"]).startswith("param:")):
            out.append(s.get("until_hex") or s["state"])
    for v in item["verify"]:
        out += [v.get(k) for k in ("rid", "did", "expect") if v.get(k) and not str(v[k]).startswith("param:")]
    out += [o.get("rid") for o in item["on_stop"] if o.get("rid")]
    return out


def test_no_fca_recipe_has_an_id_without_a_repo_source_that_names_it():
    for item in _raw("fca_giorgio_service.json"):
        assert item["sim_only"] is False and item["platform"] == "giorgio"
        assert item["models"] == ["giulia", "stelvio"]
        if _ids(item):                                  # an id is only allowed with confidence 'bevestigd' + its own repo source
            assert item["confidence"] == "bevestigd" and any(s.startswith("repo:") for s in item["sources"]), item["id"]
            for s in item["sources"]:
                if s.startswith("repo:"):
                    text = (catalog.REPO_ROOT / s[5:].split("#")[0]).read_text(encoding="utf-8", errors="ignore")
                    assert any(str(i).removeprefix("0x").lower() in text.lower() for i in _ids(item)), item["id"]
        else:
            assert item["status"] == "leren_nodig" and item["learn_hint_nl"] and item["confidence"] == "onbevestigd"
        assert item["module"]["tx_id"] is None and item["module"]["rx_id"] is None


def test_fca_recipes_are_honest_in_the_public_shape():
    for item in catalog.load_bundled():
        if item["group"] != "fca_giorgio_service":
            continue
        pub = catalog.recipe_public(item)
        assert pub["runnable"] is False and pub["why_not_nl"] and pub["learn_hint_nl"]
        assert "niet bewezen" in " ".join(pub["warnings_nl"])


def test_brake_module_calibrations_are_listed_as_to_learn():
    """Acceleration and pressure sensor live next to the steering angle one, with no invented numbers."""
    real = {i["id"]: i for i in _raw("fca_giorgio_service.json")}
    for rid in ("giorgio_abs_versnellingssensoren_kalibreren", "giorgio_abs_druksensor_kalibreren"):
        item = real[rid]
        assert item["module"]["role"] == "abs" and item["status"] == "leren_nodig" and item["critical"] is True
        assert not _ids(item) and item["security"]["level"] is None
    assert "remmodule" in " ".join(real["giorgio_eps_stuurhoek_kalibreren"]["warnings_nl"])


def test_real_modules_use_public_names_only():
    allowed = {"BCM", "BODY", "IPC", "CLUSTER", "ECM", "ENGINE", "TCM", "TRANSMISSION", "ABS", "ESC", "EPS", "STEERING", "EPB",
               "PARK BRAKE", "RFHUB", "TPMS", "RADAR", "ACC", "CAMERA", "LDW"}
    for item in catalog.load_bundled():
        assert set(item["module"]["names"]) <= allowed, item["id"]


def test_texts_are_plain_dutch_without_retired_words():
    for item in catalog.load_bundled():
        blob = json.dumps(item, ensure_ascii=False).lower()
        for retired in ("regeleenheid", "dongle", "accuspanning"):
            assert retired not in blob
        assert len(item["explain_nl"]) > 60


def test_bundled_catalog_never_contains_a_seed_key_algorithm():
    blob = "".join(p.read_text(encoding="utf-8") for p in DIR.glob("*.json")).lower()
    for word in ("seed", "xor", "algoritme"):
        assert word not in blob
    assert Path(catalog.__file__).parent.joinpath("keys").exists() is False
