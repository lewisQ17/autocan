"""The 'Eigen waarden' card in a real browser against the demo backend (export buttons, WiCAN import, shared answers).
Static checks always run; the browser run needs node, playwright-core and Chrome and is skipped without them."""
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
WEB = HERE.parent.parent / "autocan" / "web"


def test_custom_values_ui_is_static_clean_and_wired():
    live = (WEB / "js" / "screens" / "live.js").read_text()
    assert "/api/custom-pids/export?format=" in live and "Torque-CSV" in live and "AutoCAN-bestand" in live
    assert "Antwoord-adres" in live and "Start-instelling" in live and "Nog een waarde uit dit antwoord" in live
    mock = (WEB / "mock.js").read_text()
    assert re.search(r"\['t'(, '[a-z]')*, 'v'", mock) and (WEB / "mock_v32_v.js").exists()
    demo = (WEB / "mock_v32_v.js").read_text()
    assert re.search(r"export function install\(", demo) and "Demo" in demo
    assert not re.search(r"https?://", demo)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ui_against_mock_backend(tmp_path):
    node = shutil.which("node")
    if not node or not Path("/Applications/Google Chrome.app").exists():
        pytest.skip("node of Chrome niet beschikbaar")
    port = _free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        r = subprocess.run([node, str(HERE / "ui_custom_values.mjs"), f"http://127.0.0.1:{port}", str(tmp_path)],
                           capture_output=True, text=True, timeout=240)
    finally:
        srv.terminate()
    if r.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    assert r.returncode == 0, r.stdout[-3500:] + r.stderr[-1000:]
