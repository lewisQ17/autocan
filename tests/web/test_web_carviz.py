"""CarView (web/js/carviz.js): the digital car. Static checks on the sources and a browser run (node + playwright) against
tests/web/carviz_harness.html: 17 focusable zone buttons with aria-labels, click / Enter / Space, 44 px touch targets, no sideways scroll
at 390 px, live states (doors, lights, wheels), reduced motion."""
from __future__ import annotations

import re
import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

ROOT = WEB.parent.parent
JS = WEB / "js" / "carviz.js"
CSS = WEB / "css" / "carviz.css"


def test_carviz_files_are_wired_into_the_shell():
    assert JS.is_file() and CSS.is_file()
    assert 'href="css/carviz.css"' in (WEB / "index.html").read_text(encoding="utf-8")
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "'css/carviz.css'" in sw and "'js/carviz.js'" in sw
    assert "const CACHE = 'autocan-shell-v5'" in sw


def test_carviz_uses_tokens_only_and_respects_reduced_motion():
    css = CSS.read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css), "carviz.css must use the app.css tokens, no literal colours"
    assert "prefers-reduced-motion: reduce" in css
    src = JS.read_text(encoding="utf-8")
    assert not re.search(r"""(?:fill|stroke|stop-color)=["']#""", src.replace('stop-color="#fff"', "").replace('stop-color="#000"', "")), "no literal colours in carviz.js"
    assert "export const ZONE_IDS" in src and "export function CarView" in src


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_carviz_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(ROOT)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/tests/web/carviz_harness.html")
        r = subprocess.run([NODE, str(HERE / "ui_carviz.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=300, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
