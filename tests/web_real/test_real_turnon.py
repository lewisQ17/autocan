"""Turning a function on in the REAL app, by clicking, at phone width: read the car, choose the model, search, confirm, on, verified, back.
Simulator only (`--sim --sim-sgw bypass --sim-parked`); nothing here touched a real car.
mode "parked": the whole flow incl. the diff before writing, the backup in Coderen (Download = valid JSON) and the refusal with a Security Gateway
that is 'aanwezig'. mode "afstemmen": filepiloot on, then the other modules aligned. mode "driving" (the simulated car drives, engine running): AutoCAN refuses in plain words and offers no plan. Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

import pytest

from test_real_app import NODE, ROOT, HERE, _free_port, _get
from autocan.sim.car import VirtualCar

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


@pytest.mark.parametrize("mode", ["parked", "driving", "afstemmen"])
def test_turn_a_function_on_and_back_by_clicking(tmp_path, mode):
    home = tmp_path / "home"
    home.mkdir()
    port = _free_port()
    env = {**os.environ, "AUTOCAN_HOME": str(home), "PYTHONPATH": str(ROOT)}
    with open(home / "server.log", "w") as log:
        proc = subprocess.Popen([sys.executable, "-m", "autocan", "--sim", "--sim-sgw", "bypass", *(["--sim-parked"] if mode != "driving" else []), "--no-browser", "--port", str(port)],
                                cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                if (_get(base, "/api/state").get("conn") or {}).get("state") == "connected":
                    break
            except (urllib.error.URLError, OSError, ValueError):
                pass
            if proc.poll() is not None:
                pytest.fail("AutoCAN startte niet: " + (home / "server.log").read_text()[-2000:])
            time.sleep(0.5)
        else:
            pytest.fail("AutoCAN verbond niet met de simulator")
        did = VirtualCar(proxi=True).proxi_did
        res = subprocess.run([NODE, str(HERE / "ui_turnon.mjs"), base, str(tmp_path / "shots"), f"{did:x}", mode], capture_output=True, text=True, timeout=420)
        if res.returncode == 77:
            pytest.skip("playwright-core niet gevonden")
        print(res.stdout[-2500:])
        assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-1500:]
        log_text = (home / "server.log").read_text()
        assert "Traceback" not in log_text, log_text[-3000:]
    finally:
        proc.terminate()
        proc.wait(timeout=15)
