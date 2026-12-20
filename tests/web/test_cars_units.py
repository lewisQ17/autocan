"""Browser logic of v3.2 "not Alfa-centred", run in node: values that fit a car, presets built from what it answers, the Security Gateway
make test, and the same sentences as kb/ranges.py. Skipped without node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.kb import ranges
from autocan.session.sgw import FCA_RE

HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


@pytest.fixture(scope="module")
def res() -> dict:
    r = subprocess.run([NODE, "--no-warnings", str(HERE / "units_cars.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_unknown_car_keeps_the_general_layout(res):
    assert res["fits"]["unscanned"] == [True, True, True]
    assert res["beginner"]["none"] == res["beginner"]["noCarObj"] == res["beginner"]["petrol"] == [
        "speed", "rpm", "coolant_temp", "afgeleid.accu", "fuel_level", "afgeleid.verbruik_l100"]
    assert res["has"] == {"yes": True, "no": False, "unknown": None}


def test_an_electric_car_gets_no_engine_tiles_and_its_big_battery(res):
    assert res["fits"]["ev"] == [True, False, False, False, False, False, True]
    assert res["beginner"]["ev"] == ["speed", "afgeleid.accu", "hybrid_batt_life"]
    for name in ("evTrack", "evTurbo", "evEco"):
        assert not set(res["others"][name]) & {"rpm", "coolant_temp", "oil_temp", "map", "afgeleid.boost_kpa", "afgeleid.verbruik_l100", "afgeleid.klop_indicatie"}, name
        assert res["others"][name], "a preset never ends up empty"


def test_a_diesel_gets_no_ignition_estimates_and_an_old_car_only_what_it_answers(res):
    assert res["fits"]["diesel"] == [True, True, False, False]
    assert res["fits"]["hybrid"] == [True, False]
    assert res["fits"]["old"] == [True, False, False, True]
    assert res["beginner"]["old"] == ["speed", "rpm", "coolant_temp", "afgeleid.accu", "afgeleid.verbruik_l100"]
    assert res["missing"] == ["olietemperatuur", "inlaatdruk"]
    assert "hybrid_batt_life" not in res["others"]["dieselTrack"]


def test_kinds_of_car_use_the_words_of_the_verdict_rules(res):
    assert res["kinds"] == {"petrol": "benzine", "diesel": "diesel", "hybrid": "hybride", "ev": "elektrisch", "none": None}


def test_security_gateway_wording_only_for_the_makes_that_have_one(res):
    makes = ["Volkswagen", "Toyota", "Ford", "BYD", "Opel", "Alfa Romeo", "Fiat", "Jeep", "Chrysler", "RAM", "Dodge", None, ""]
    assert res["sgw"] == [True if m and FCA_RE.search(m) else (None if not m else False) for m in makes]
    assert res["sgw"][:5] == [False] * 5 and all(res["sgw"][5:11])
    assert res["makeOf"] == [None, "Volkswagen", None]


def test_verdict_sentences_equal_the_python_ones_and_nothing_is_judged_for_another_kind_of_car(res):
    assert res["why"] == ranges.PETROL_ONLY_WHY
    assert res["verdict"] == ["onbekend", "onbekend", "onbekend", "onbekend", "normaal"]


def test_a_new_car_with_the_default_layout_gets_a_page_built_for_it(res):
    assert res["defaultLayout"] == 6
    assert res["evPage"] == ["speed", "afgeleid.accu", "hybrid_batt_life"]
    assert res["copied"] == ["oil_temp"], "a layout the person changed is copied to the next car, not replaced"
