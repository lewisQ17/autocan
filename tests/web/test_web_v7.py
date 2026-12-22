"""v7 screens (2026-12-20): kilometerstand-check, bandenspanning, recepten delen, eigen methode en sleutel, rijkritische tweede bevestiging,
pdf-rapport, J2534, checksum zoeken. Browser e2e against the demo backend (ui_v7.mjs) + static contracts on the mock and the navigation."""
from __future__ import annotations

import re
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


NEW_ROUTES = ("kilometer", "banden", "delen", "eigen")
V7_PATHS = ("/api/v7/odocheck/run", "/api/v7/tpms/read", "/api/v6/share/export", "/api/v6/share/import", "/api/coding/critical/plan",
            "/api/coding/critical/apply", "/api/coding/critical/restore", "/api/v7/owner", "/api/v6/report/", "/api/tune/checksums/find")


def test_new_screens_are_routes_and_in_the_tree():
    app = _src("js", "app.js")
    for rid in NEW_ROUTES:
        assert f"{{ id: '{rid}'," in app, rid
        assert f"'{rid}'" in app.split("export const NAV_GROUPS")[1], rid


def test_every_new_ui_call_has_a_demo_route():
    mock = _src("mock_v7.js") + _src("mock_v6.js") + _src("mock_v2.js")  # v2 serves /coding/backups
    ui = "".join(_src("js", "screens", "v7", f) for f in ("odo.js", "tpms.js", "share.js", "owner.js", "critcoding.js"))
    for path in ("odocheck/run", "tpms/read", "share/export", "share/import", "critical/plan", "critical/apply", "critical/restore"):
        assert path.split("/")[0] in mock and path.split("/")[1] in mock, path
    for m in re.findall(r"'(/api/[^'`$]+)'", ui):
        key = m.split("/")[-1]
        assert key in mock or m in mock or key in ("last", "sources", "relearn"), m


def test_critical_writes_ask_for_the_module_name_twice_checked():
    common = _src("js", "screens", "v7", "common.js")
    assert "sameName(typed, module)" in common and "data-critical-dialog" in common
    wiz = _src("js", "screens", "v6", "wizard.js")
    assert "critical_module: critical" in wiz and "<${CriticalDialog}" in wiz
    assert "critical_confirm: name" in _src("js", "screens", "v7", "critcoding.js")
    # the mock refuses a critical run and a critical write without it
    assert "critical_module" in _src("mock_v6.js") and "critical_confirm" in _src("mock_v7.js")


def test_forbidden_things_have_no_ui():
    blob = "".join(p.read_text(encoding="utf-8") for p in (WEB / "js" / "screens" / "v7").glob("*.js"))
    for word in ("sleutel programmeren", "immobilizer", "kilometerstand aanpassen", "kilometerstand wijzigen", "EGR uit", "DPF uit", "VIN schrijven"):
        assert word.lower() not in blob.lower(), word


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_v7_screens_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_v7.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_help_mee_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_helpmee.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=300, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
