"""v6 shell fixes (2026-12-19): closable Uitleg pane (both modes, remembered), Coderen schrijfrecht-proef UI, the service recipes after
coding, the AI-request count on Tunen in the tree. Browser e2e against the demo backend (ui_v6_fixes.mjs) + a few static contracts."""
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


def _src(*p: str) -> str:
    return WEB.joinpath(*p).read_text(encoding="utf-8")


def test_probe_ui_uses_the_human_route_and_the_mock_answers_it():
    coding = _src("js", "screens", "coding.js")
    assert "post('/api/coding/probe', { ecu, did: parseInt(did, 16), confirm: true, charger_connected: charger }" in coding
    assert "Schrijfrecht testen" in coding and "er verandert niets" in coding
    for v in ("mag:", "beveiliging:", "geen_antwoord:", "sessie:", "geweigerd:"):
        assert v in coding, v
    mock = _src("mock_v2.js")
    assert "p === '/coding/probe'" in mock and "probe: true" in mock


def test_after_recipes_are_shown_where_after_steps_are():
    for f in ("coding.js", "functions.js"):
        assert "<${AfterRecipes} ids=" in _src("js", "screens", f), f
    ar = _src("js", "afterrecipes.js")
    assert "`service?recipe=${encodeURIComponent(id)}" in ar and "recipeBadge(r)" in ar
    for m in ("mock_v2.js", "mock_v31_a.js"):
        assert "after_recipes: AFTER_RECIPES" in _src(m), m


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_v6_fixes_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_v6_fixes.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=600, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
