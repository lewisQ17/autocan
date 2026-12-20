"""Logging and track in the REAL app (`python -m autocan --sim`, own AUTOCAN_HOME) driven by a real browser at phone width.

GPS is fed through POST /api/gps with a simulated oval in real time (about 70 s): line set, session, laps counted, route drawn for the
lap session and for the trip, GPX and MoTeC files downloaded and read back. One turn of the oval is 1 s slower in its middle part and the
lap comparison (both routes on one drawing, gap per part of the lap, gap along the lap) must find that second in part 2, at 390 and
1366 px. The dyno (live and from a trip) and 0-100 run on the simulator's
"optrek" style (single-gear pulls); the measured samples per second show in Eenvoudig mode. Slow (several minutes): it waits for the
simulated car to drive. Skipped without node/playwright-core/Chrome. Nothing here was tried on a real car or in MoTeC i2."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.loads(r.read().decode())


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    home = tmp_path_factory.mktemp("autocan_home_track")
    port = _free_port()
    env = {**os.environ, "AUTOCAN_HOME": str(home), "PYTHONPATH": str(ROOT)}
    log = open(home / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "autocan", "--sim", "--no-browser", "--port", str(port)], cwd=str(ROOT), env=env,
                            stdout=log, stderr=subprocess.STDOUT)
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
        yield base, home
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def test_track_and_logging_in_a_real_browser(app, tmp_path):
    base, home = app
    res = subprocess.run([NODE, str(HERE / "ui_track.mjs"), base, str(tmp_path / "shots")], capture_output=True, text=True, timeout=1500)
    if res.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    print(res.stdout[-8000:])
    assert res.returncode == 0, res.stdout[-5000:] + res.stderr[-1500:]
    out = tmp_path / "shots"
    assert (out / "laps-motec.csv").read_text().startswith('"Format","MoTeC CSV File"')
    assert (out / "t2b-vergelijken-390.png").exists() and (out / "t2b-vergelijken-1366.png").exists()
    log = (home / "server.log").read_text()
    assert "Traceback" not in log, log[-3000:]
