"""The simulated cars in the REAL app and a real browser (390 px): the Verbinden screen lists them with plain names, one click connects
the chosen car, the scan reads that car's own VIN. `--sim-auto` starts the app with a car already connected. Simulation only; nothing
here was tried on a real car. Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests" / "web_real"))
from real_helpers import NODE, real_app   # noqa: E402

from autocan.sim.registry import PROFILES   # noqa: E402

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")
OTHER_LABELS = [p.label for n, p in PROFILES.items() if n != "giulia"]


def _get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.loads(r.read().decode())


@pytest.mark.parametrize("name", ["corolla", "oude"])
def test_the_connect_screen_offers_the_simulated_cars_and_one_click_connects_the_chosen_one(tmp_path, monkeypatch, name):
    monkeypatch.setenv("AUTOCAN_DEV", "1")        # the simulated cars are a developer tool (state.dev_tools); a normal user never sees them
    p = PROFILES[name]
    with real_app(tmp_path) as (base, home):
        env = {**os.environ, "SIM_LABELS": json.dumps(OTHER_LABELS)}
        res = subprocess.run([NODE, str(HERE / "ui_simcars.mjs"), base, str(tmp_path / "shots"), name, p.label, p.vin, p.make],
                             capture_output=True, text=True, timeout=420, env=env)
        if res.returncode == 77:
            pytest.skip("playwright-core niet gevonden")
        print(res.stdout[-1500:])
        assert res.returncode == 0 and res.stdout.strip().endswith("OK"), res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()


@pytest.mark.parametrize("name", ["golf", "x29"])
def test_sim_auto_starts_the_app_with_that_car_connected_and_the_scan_finds_its_codes(tmp_path, name):
    p = PROFILES[name]
    with real_app(tmp_path, "--sim-auto", name, wait_connected=True) as (base, home):
        st = _get(base, "/api/state")
        assert st["conn"]["adapter"]["name"].endswith(p.label) and st["demo"] is True
        req = urllib.request.Request(base + "/api/scan", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=10).read()
        import time
        deadline = time.time() + 150
        while time.time() < deadline:
            st = _get(base, "/api/state")
            if any(j["kind"] == "scan" and j["state"] == "done" for j in st["jobs"]):
                break
            time.sleep(1)
        else:
            pytest.fail("de scan werd niet klaar")
        assert ("11 bit" in st["vehicle"]["protocol"]) is (p.addressing == "11"), st["vehicle"]["protocol"]
        assert st["vehicle"]["vin"] == p.vin and st["vehicle"]["vin_info"]["check_digit_ok"] is True
        codes = {d["code"] for d in _get(base, "/api/dtc")["dtcs"]}
        assert codes, "de scan vond geen foutcodes"
        assert "Traceback" not in (home / "server.log").read_text()
