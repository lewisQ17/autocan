"""E4 in the real app and a real browser: conditions and two outcomes in the 'Eigen waarden' card. Static checks always run; the
browser run needs node, playwright-core and Chrome (skipped without). The real app is started WITHOUT the simulator."""
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
WEB = ROOT / "autocan" / "web"


def test_condition_ui_is_wired_and_in_plain_dutch():
    live = (WEB / "js" / "screens" / "live.js").read_text()
    for needle in ("Alleen lezen als", "Altijd lezen", "Kies tussen twee uitkomsten", "Voorwaarde bewaard.", "condition", "if(${f.t.trim()}"):
        assert needle in live, needle
    for op in ("boven", "onder", "minstens", "hoogstens", "precies"):
        assert f"'{op}'" in live
    assert not re.search(r"https?://", live.split("function CustomPids")[0].split("const EMPTY_PID")[1] if "const EMPTY_PID" in live else "")
    for js in (WEB / "js").rglob("*.js"):
        assert not re.search(r"""(?:src|href|import|from|fetch\()\s*=?\s*['"]https?://""", js.read_text()), js


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_condition_card_in_the_real_app(tmp_path):
    node = shutil.which("node")
    if not node or not Path("/Applications/Google Chrome.app").exists():
        pytest.skip("node of Chrome niet beschikbaar")
    home = tmp_path / "home"
    home.mkdir()
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if k != "AUTOCAN_DEV"}
    env.update(AUTOCAN_HOME=str(home), PYTHONPATH=str(ROOT))
    log = open(home / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "autocan", "--no-browser", "--port", str(port)], cwd=str(ROOT), env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{base}/api/state", timeout=1)
                break
            except OSError:
                if proc.poll() is not None:
                    pytest.fail("AutoCAN startte niet: " + (home / "server.log").read_text()[-1500:])
                time.sleep(0.3)
        r = subprocess.run([node, str(HERE / "ui_custom_conditions.mjs"), base, str(tmp_path / "shots")], capture_output=True, text=True,
                           timeout=300)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
    if r.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    assert r.returncode == 0, r.stdout[-3500:] + r.stderr[-1000:]
    assert "Traceback" not in (home / "server.log").read_text()
