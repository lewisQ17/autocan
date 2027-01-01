"""The health page seen from the rest of the program: the purchase check, the small battery, the search and the misfire search. Each waits for its line in a
file of another part, and says so."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

PKG = Path(__file__).resolve().parents[2] / "autocan"


def needs(path, text):
    return pytest.mark.skipif(text not in (PKG / path).read_text("utf-8"), reason=f"wacht op de aanpassing in {path}")


@needs("extras/purchase.py", '"cells"')
@pytest.mark.parametrize("cells,state", [({"verdict": "slecht", "text": "Nummer 37 blijft achter."}, "slecht"), ({"verdict": "let op", "text": "Nummer 37 blijft achter."}, "let_op"),
                                         ({"verdict": "goed", "text": "x"}, "goed"), (None, "goed")])
def test_a_weak_cell_weighs_in_the_purchase_check(cells, state):
    from autocan.extras.purchase import PurchaseCheck
    f = next(x for x in PurchaseCheck(lambda: {"scanned_at": 1.0, "traction_battery": {"soh": 95.0, "values": [95.0], "basis": "merk", "cells": cells}}).run()["findings"] if x["id"] == "traction_battery")
    assert f["state"] == state and ("Nummer 37" in json.dumps(f, ensure_ascii=False)) == (state != "goed")


@needs("vehicles/traction.py", "AUX")
@pytest.mark.parametrize("name,ok", [("Traction battery state of health", True), ("HV battery health", True), ("Aux battery state of health", False), ("Auxiliary battery SOH", False), ("12V battery state of health", False)])
def test_the_small_battery_is_not_the_drive_battery(name, ok):
    from autocan.vehicles import traction
    assert traction._wanted(SimpleNamespace(suggested=traction.METRIC, hidden=False, name=name)) is ok


@needs("web/js/search.js", "aandrijfaccu")
def test_the_search_finds_it():
    line = next(x for x in (PKG / "web/js/search.js").read_text("utf-8").splitlines() if "'Details van de scan'" in x)
    assert all(w in line for w in ("aandrijfaccu", "roetfilter", "adblue", "cilinder", "compressie"))


@needs("kb/flows/misfire.json", "Vergelijk de cilinders")
def test_the_misfire_search_sends_you_to_the_comparison_in_both_languages():
    steps = json.loads((PKG / "kb/flows/misfire.json").read_text("utf-8"))["steps"]
    said = [x for s in steps.values() for x in s.get("next", []) if "Details van de scan" in x]
    english = json.loads((PKG / "web/i18n/en/v9_health.json").read_text("utf-8"))
    assert len(said) == 2 and all(re.search("Home", english[x]) for x in said)


@needs("__main__.py", "SPECIAL")
def test_the_electric_car_with_cells_can_be_started_by_name():
    from autocan.__main__ import parse_args
    assert parse_args(["--sim-auto", "kona"]).sim_auto == "kona"
