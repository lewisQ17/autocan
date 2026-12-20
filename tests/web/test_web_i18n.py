"""English UI in the browser (mock backend): every NAV_GROUPS route, both modes, 1440 and 360 px, no Dutch words, no overflow, switch back to nl."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
WEB = HERE.parents[1] / "autocan" / "web"
NODE = shutil.which("node")
sys.path.insert(0, str(HERE))
from test_web import free_port, wait_http  # noqa: E402


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_english_ui_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_i18n.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=1800, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
