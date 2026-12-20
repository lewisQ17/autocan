"""v3.2 "not Alfa-centred": the REAL app (`python -m autocan --sim-auto <car>`, own AUTOCAN_HOME) driven by a real browser at 390 px, once for
EVERY simulated car: scan, codes with explanation, Live, Rijden, Mijn scherm, Functies, Ontdekken, Ritten, Export and the other screens.
Asserts that Giulia/Alfa/Stelvio never appear unless the car is one, no HTTP 5xx, no console error, no horizontal scroll, no empty card
without a reason, that an electric car gets no engine-speed number and no cold-engine story, that Ontdekken picks the car's own CAN file,
and that a normal user (no --sim, no AUTOCAN_DEV) sees no simulator anywhere. Simulation only; nothing here touched a real car.
Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import json
import re

import pytest

from autocan.sim.registry import PROFILES, names
from real_helpers import NODE, real_app, run_node
from test_real_app import _get

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


def _meta(name: str) -> dict:
    p = PROFILES[name]
    return {"name": p.name, "make": p.make, "fuel": p.fuel, "powertrain": p.powertrain, "vin": p.vin, "alfa": p.name == "giulia",
            "obd_only": not p.broadcast, "dbc": p.dbc}


@pytest.mark.parametrize("car", names())
def test_journey_per_simulated_car_has_no_alfa_assumptions(tmp_path, car):
    with real_app(tmp_path, "--sim-auto", car, wait_connected=True) as (base, home):
        res = run_node("ui_other_cars.mjs", base, str(tmp_path / "shots"), json.dumps(_meta(car)), timeout=1500)
        print(res.stdout[-2500:])
        assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-1500:]
        assert re.search(r"^OK$", res.stdout, re.M), res.stdout[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()


def test_a_normal_user_sees_no_simulator_and_no_alfa_without_a_car(tmp_path):
    """No --sim, no AUTOCAN_DEV: the app offers adapters only; nothing mentions a simulator, a demo car or one make."""
    with real_app(tmp_path, dev=False) as (base, home):
        st = _get(base, "/api/state")
        assert st["dev_tools"] is False and st["car"]["scanned"] is False
        disc = _get(base, "/api/discover?ble=0")
        assert not [p for p in disc.get("presets", []) if p.get("kind") == "simulator"], disc.get("presets")
        res = run_node("ui_nocar.mjs", base, str(tmp_path / "shots"), timeout=600)
        print(res.stdout[-2000:])
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()
