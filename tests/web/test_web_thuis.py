"""M1/M8/M10/M11 of docs/research/samenvoegplan.md: Thuis + details, Foutcodes (one verdict, SgwNote, Zelftests motor), one garage-report button,
Aankoopcontrole on the shared scan buttons. Static checks on the sources, a node check of the verdict, and a browser run on the mock backend."""
from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

JS = WEB / "js"


def _src(*parts: str) -> str:
    return (JS.joinpath(*parts)).read_text(encoding="utf-8")


def test_one_scan_control_and_no_old_scan_names():
    for p in (JS / "screens").glob("*.js"):
        t = p.read_text(encoding="utf-8")
        assert "Volledige scan starten" not in t and ">Volledige scan<" not in t, p.name
    for name in ("home.js", "overview.js", "buying.js"):
        t = _src("screens", name)
        assert "api/scan" not in t, f"{name} starts a scan itself; use scanbuttons.js"
    assert "export function ScanButtons" in _src("scanbuttons.js")
    assert "ScanButtons" in _src("screens", "home.js") and "ScanButtons" in _src("screens", "buying.js")


def test_one_verdict_one_sgw_note_one_report_button():
    dtc = _src("screens", "dtc.js")
    assert "function DriveSummary" not in dtc and 'variant="volledig"' in dtc and "SgwNote" in dtc
    assert dtc.count("Security Gateway") == 1, "dtc.js only names the section; the explanation lives in sgw.js (SgwNote)"
    assert "export function SgwNote" in _src("sgw.js")
    assert "export function DriveVerdictCard" in _src("verdict.js")
    assert "/api/report" in _src("report.js")
    for name in ("checkup.js", "overview.js", "export.js", "home.js", "buying.js"):
        assert "/api/report" not in _src("screens", name), f"{name}: use GarageReportButton"
    assert "GarageReportButton" in _src("screens", "overview.js") and "GarageReportButton" in _src("screens", "export.js")


def test_car_card_moved_to_functies_and_zelftests_is_an_expert_section():
    assert "CarKnowledge" not in _src("screens", "home.js")
    assert "<${KnowledgeLine}" in _src("screens", "functions.js") and 'id="car-knowledge"' in _src("screens", "functions.js")   # one line + fold
    dtc = _src("screens", "dtc.js")
    assert "if (!expert) return null;" in dtc.split("function ZelftestsSection")[1].split("export function DtcScreen")[0]
    nav = _src("nav.js")
    assert "SECTIONS" in nav and "zelftests" in nav and "details" in nav


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_verdict_keeps_unknown_unknown_and_names_the_scan_button_scan():
    v = (JS / "verdict.js").as_uri()
    code = f"""import {{ verdictFrom }} from {v!r};
    const c = (x) => verdictFrom(x);
    console.log(JSON.stringify({{
      pending: c({{ connected: true, vehicle: {{}}, dtcs: [{{ code: 'P0420' }}], advice: {{}} }}),
      failed: c({{ connected: true, vehicle: {{}}, dtcs: [{{ code: 'P0420' }}, {{ code: 'P0300' }}], advice: {{ P0420: 'fout', P0300: {{ drive: 'ja', why: 'x', first_checks: ['a.', 'b!'] }} }} }}),
      noScan: c({{ connected: true, vehicle: null, dtcs: null }}),
    }}));"""
    r = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout)
    assert o["pending"]["pending"] == 1 and o["pending"]["drive"]["answer"] == "Nog onbekend"
    assert o["failed"]["unknownCodes"] == ["P0420"] and o["failed"]["drive"]["answer"] == "Nog onbekend", "an unjudged code keeps the answer unknown"
    assert o["failed"]["checks"] == ["a", "b"] and o["failed"]["worst"]["code"] == "P0300"
    assert o["noScan"]["next"][0]["cta"] == {"label": "Scan", "action": "scan"}


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_thuis_foutcodes_functies_exporteren_aankoop_in_both_modes():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_thuis_foutcodes.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_review_fixes_in_both_modes():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_review_fixes.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
