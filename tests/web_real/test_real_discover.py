"""D8 and D10 in the REAL app, real browser at 390 px (simulator only; nothing here was tried on a real car).
D8: a field of an unknown message gets a matched OBD value (speed) with unit, scale and a confidence, shown as a hint in Ontdekken.
D10: with the simulated Security Gateway (`--sim-sgw present`) no ordinary traffic arrives; Ontdekken says why in plain words and does
not claim the car is silent. Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import pytest

from real_helpers import NODE, real_app, run_node

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


def test_d8_a_field_gets_a_matched_obd_value_with_unit_scale_and_confidence(tmp_path):
    with real_app(tmp_path, "--sim", wait_connected=True) as (base, home):
        res = run_node("ui_discover.mjs", base, str(tmp_path / "shots"), "obd", timeout=420)
        print(res.stdout[-1500:])
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()


def test_d10_security_gateway_hiding_traffic_is_said_in_plain_words(tmp_path):
    with real_app(tmp_path, "--sim", "--sim-sgw", "present", wait_connected=True) as (base, home):
        res = run_node("ui_discover.mjs", base, str(tmp_path / "shots"), "sgw", timeout=420)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()
