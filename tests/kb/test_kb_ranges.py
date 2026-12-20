"""Role C knowledge: documented ranges (ziet er normaal uit / afwijkend / onbekend) and 'wat dit NIET betekent'.

The rules that matter: no verdict without a documented range AND a known situation; ranges cite a source; petrol-only
ranges are not applied to a diesel or an unknown fuel; the additive fields reach the existing dicts."""
from __future__ import annotations

import json
import re

import pytest

from autocan.kb import dtc, not_meaning, pids, ranges
from autocan.kb.routes import payload

WARM_IDLE = {"rpm": 800, "speed": 0, "coolant": 90, "run_time": 1500}
WARM_DRIVE = {"rpm": 2200, "speed": 80, "coolant": 90, "run_time": 1500}
COLD_START = {"rpm": 900, "speed": 0, "coolant": 30, "run_time": 20}
ENGINE_OFF = {"rpm": 0, "speed": 0, "coolant": 60, "run_time": None}


def test_every_range_has_a_source_a_pid_and_plain_texts():
    assert ranges.RANGES
    for key, e in ranges.RANGES.items():
        assert e["source_nl"].strip(), key
        assert e["pid"] is not None and e["unit"] is not None, key
        assert e["rules"] or e["why_none_nl"], f"{key}: no rule and no reason"
        for r in e["rules"]:
            assert r["lo"] is not None or r["hi"] is not None, key
            if r["lo"] is not None and r["hi"] is not None:
                assert r["lo"] < r["hi"]
            assert all(w in ranges.STATE_NL for w in r["when"]), key
            if r["lo"] is not None and r["inside"] == "normaal":
                assert r["low_nl"], f"{key}: lower bound without an explanation"
            if r["hi"] is not None:
                assert r["high_nl"], f"{key}: upper bound without an explanation"


def test_ranges_only_use_numbers_documented_in_the_kb_texts():
    # coolant 70..108, oil 130, idle 650..900, load 50, map 60, trims +-10, voltage 13.5-14.7 / 12.4-12.8
    c = ranges.RANGES["coolant_temp"]["rules"][0]
    assert (c["lo"], c["hi"]) == (70, 108)
    assert ranges.RANGES["oil_temp"]["rules"][0]["hi"] == 130
    assert (ranges.RANGES["rpm"]["rules"][0]["lo"], ranges.RANGES["rpm"]["rules"][0]["hi"]) == (650, 900)
    v = ranges.RANGES["ecu_voltage"]["rules"]
    assert [(r["lo"], r["hi"]) for r in v] == [(13.5, 14.7), (12.4, 12.8)]
    for pid, key in ((0x42, "ecu_voltage"), (0x5C, "oil_temp"), (0x05, "coolant_temp"), (0x0C, "rpm")):
        assert pids.get(pid).key == key, "range key must be the kb key of the PID"


def test_context_states_never_invent_a_situation():
    assert ranges.context_states({}) == set()
    assert ranges.context_states({"speed": 0, "coolant": 90}) == set(), "no rpm: nothing known about the engine"
    assert ranges.context_states({"rpm": 200}) == set(), "cranking"
    assert ranges.context_states(ENGINE_OFF) == {"motor_uit"}
    assert ranges.context_states(WARM_IDLE) == {"draait", "opgewarmd", "stationair"}
    assert ranges.context_states(WARM_DRIVE) == {"draait", "opgewarmd", "rijdt"}
    assert "stationair" not in ranges.context_states({"rpm": 800, "coolant": 90}), "unknown speed is not idle"
    assert "opgewarmd" not in ranges.context_states({"rpm": 800, "speed": 0}), "unknown coolant and run time is not warm"
    assert "opgewarmd" in ranges.context_states({"rpm": 800, "speed": 0, "run_time": 901})


def test_verdicts_follow_the_situation():
    a = ranges.assess("coolant_temp", 91, WARM_IDLE)
    assert a["verdict"] == "normaal" and a["label_nl"] == "Ziet er normaal uit" and a["range_nl"] == "70 tot 108 °C"
    low = ranges.assess("coolant_temp", 40, {**WARM_IDLE, "coolant": 40, "run_time": 1800})
    assert low["verdict"] == "afwijkend" and low["direction"] == "laag"
    hot = ranges.assess("coolant_temp", 118, WARM_DRIVE)
    assert hot["verdict"] == "afwijkend" and hot["direction"] == "hoog"
    cold = ranges.assess("coolant_temp", 30, COLD_START)
    assert cold["verdict"] == "onbekend", "a cold engine in the first minutes has no lower limit: not 'normal', not 'abnormal'"
    assert ranges.assess("coolant_temp", 130, COLD_START)["verdict"] == "afwijkend", "too hot is too hot, warm or not"
    assert ranges.assess("coolant_temp", 91, {})["verdict"] == "onbekend", "unknown situation"


def test_voltage_depends_on_engine_state():
    assert ranges.assess("ecu_voltage", 14.2, WARM_IDLE)["verdict"] == "normaal"
    assert ranges.assess("ecu_voltage", 12.6, ENGINE_OFF)["verdict"] == "normaal"
    assert ranges.assess("ecu_voltage", 12.6, WARM_IDLE)["verdict"] == "afwijkend", "12.6 V is fine at rest, low while running"
    assert ranges.assess("afgeleid.accu", 14.2, WARM_IDLE)["verdict"] == "normaal", "derived battery voltage uses the same range"
    assert ranges.assess("ecu_voltage", 14.2, {})["verdict"] == "onbekend"


def test_no_range_means_no_verdict():
    for key in ("fuel_level", "afgeleid.lambda", "nonsense", "afgeleid.boost_kpa"):
        a = ranges.assess(key, 5, WARM_IDLE, fuel="benzine")
        assert a["verdict"] == "onbekend" and a["range_nl"] is None and "richtwaarde" in a["why_nl"]
    dpf = ranges.assess("dpf_temp", 600, WARM_DRIVE, fuel="diesel")
    assert dpf["verdict"] == "onbekend" and "regeneratie" in dpf["why_nl"]
    assert ranges.assess("coolant_temp", None, WARM_IDLE)["verdict"] == "onbekend"
    assert ranges.assess("coolant_temp", float("nan"), WARM_IDLE)["verdict"] == "onbekend"
    assert ranges.assess("coolant_temp", True, WARM_IDLE)["verdict"] == "onbekend"


@pytest.mark.parametrize("fuel,expected", [("benzine", "afwijkend"), ("diesel", "onbekend"), (None, "onbekend")])
def test_petrol_only_ranges_need_a_known_petrol_engine(fuel, expected):
    a = ranges.assess("rpm", 1100, WARM_IDLE, fuel=fuel)
    assert a["verdict"] == expected
    if fuel != "benzine":
        assert "benzine" in a["why_nl"]


def test_idle_range_only_applies_at_idle():
    assert ranges.assess("rpm", 2200, WARM_DRIVE, fuel="benzine")["verdict"] == "onbekend"
    assert ranges.assess("rpm", 800, WARM_IDLE, fuel="benzine")["verdict"] == "normaal"
    assert ranges.assess("map", 40, WARM_IDLE, fuel="benzine")["verdict"] == "normaal"
    assert ranges.assess("map", 75, WARM_IDLE, fuel="benzine")["verdict"] == "afwijkend"


def test_abnormal_text_says_a_range_is_not_a_manufacturer_limit():
    a = ranges.assess("coolant_temp", 118, WARM_DRIVE)
    assert "geen grens van de fabrikant" in a["why_nl"]
    assert "defect" not in a["why_nl"].split(".")[0]


def test_pid_dicts_carry_their_range_additively():
    d = pids.get(0x05).as_dict()
    assert d["ranges"]["key"] == "coolant_temp" and d["ranges"]["rules"]
    assert pids.get(0x0D).as_dict()["ranges"] is None
    assert all("pid" in x and "name_nl" in x for x in (p.as_dict() for p in pids.all()))


def test_not_meaning_for_the_common_codes():
    for code in ("P0420", "P0430", "P0300", "P0171", "P0172", "P0128", "P0442", "P0455", "P0401", "P0299", "P2002", "P0562", "U0100", "C0040"):
        e = not_meaning.lookup(code)
        assert e and e["not_nl"] and e["often_nl"] and e["source_nl"], code
    p = not_meaning.lookup("p0420")
    assert "katalysator stuk" in p["not_nl"][0]
    assert not_meaning.lookup("P1234") is None and not_meaning.lookup(None) is None
    for n in range(1, 13):
        assert not_meaning.lookup(f"P03{n:02d}")
    assert set(not_meaning.all_items()) == set(not_meaning.CODES)


def test_not_meaning_never_diagnoses_or_promises_safety():
    for code, e in not_meaning.all_items().items():
        text = " ".join(e["not_nl"]) + " " + e["often_nl"]
        assert not re.search(r"\bveilig\b|geen gevaar|geen probleem|geen zorgen", text, re.I), code
        assert not re.search(r"vervang (de|het) ", text, re.I), f"{code}: names a part to replace"
        assert "Dit betekent niet" in e["not_nl"][0] or "betekent niet" in e["not_nl"][0], code


def test_dtc_json_carries_not_meaning_additively():
    j = dtc.describe("P0420").to_json()
    assert j["not_meaning"]["code"] == "P0420" and j["curated"] is True
    assert dtc.describe("P1234").to_json()["not_meaning"] is None
    assert dtc.describe("P0420").to_json()["title_nl"], "existing fields unchanged"


def test_payload_is_plain_json_and_complete():
    p = payload()
    json.dumps(p)
    assert {r["key"] for r in p["ranges"]} == set(ranges.RANGES)
    assert p["aliases"]["afgeleid.accu"] == "ecu_voltage"
    assert set(p["not_meaning"]) == set(not_meaning.CODES)
    assert p["constants"]["warm_runtime_s"] == 900 and p["verdicts"]["onbekend"] == "Onbekend"


@pytest.mark.asyncio
async def test_route_serves_the_payload():
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from autocan.kb.routes import add_routes
    app = web.Application()
    add_routes(app, None, ok=lambda d: web.json_response(d))
    async with TestClient(TestServer(app)) as c:
        r = await c.get("/api/kb/understanding")
        assert r.status == 200
        assert (await r.json())["not_meaning"]["P0420"]["not_nl"]
