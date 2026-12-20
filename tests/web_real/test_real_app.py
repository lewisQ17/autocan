"""The REAL app (`python -m autocan --sim`, own AUTOCAN_HOME) driven by a real browser at phone width. No mock: this is what a user
sees. Covers the findings that the demo backend could not show (Koppelingen shape, learned actions, brand picker, probe -> mfr values,
CAN heatmap and find-signal, attribution) and doubles as the --sim smoke test. Skipped without node/playwright-core/Chrome."""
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
    home = tmp_path_factory.mktemp("autocan_home")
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
                st = _get(base, "/api/state")
                if (st.get("conn") or {}).get("state") == "connected":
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


def test_real_app_in_a_real_browser(app, tmp_path):
    base, home = app
    res = subprocess.run([NODE, str(HERE / "ui_real.mjs"), base, str(tmp_path / "shots")], capture_output=True, text=True, timeout=600)
    if res.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    print(res.stdout[-6000:])
    assert res.returncode == 0, res.stdout[-4000:] + res.stderr[-1500:]
    log = (home / "server.log").read_text()
    assert "Traceback" not in log, log[-3000:]
