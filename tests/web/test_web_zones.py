"""The data layer of the car picture (autocan/web/js/zones.js): which part of the car a fault code belongs to, what we know per zone, where
the buttons of the side panel lead, and the deep links they use (#dtc?zone=..., ?q=... on Functies, Bibliotheek and Alle waarden).
A node unit run of the pure functions, static checks on the sources, and a browser run on the mock backend."""
from __future__ import annotations

import re
import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

JS = WEB / "js"


def _src(*parts: str) -> str:
    return JS.joinpath(*parts).read_text(encoding="utf-8")


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_zones_unit_codes_modules_links_states():
    r = subprocess.run([NODE, str(HERE / "zones_unit.mjs")], capture_output=True, text=True, timeout=120, cwd=str(HERE))
    print(r.stdout)
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    assert "PASS zones_unit" in r.stdout


def test_zones_module_is_make_neutral_and_never_offers_coding():
    src = _src("zones.js")
    assert "export const ZONES" in src and "export function zoneOfCode" in src and "export function useZoneStates" in src and "export function linksFor" in src
    # view-only: no link to the Coderen tab; the simulator and one make never show in the texts of the zones
    assert "tab=coderen" not in src and "#coding" not in src
    for needle in ("Alfa", "Giulia", "Simulator", "simulator"):
        assert needle not in src, needle
    assert "SAE J2012" in src          # the ranges cite their source


def test_deeplink_params_exist_in_the_screens():
    assert "useHashParam('zone')" in _src("screens", "dtc.js") and "setHashParam('zone', null)" in _src("screens", "dtc.js")
    assert "dtc-zone-chip" in _src("screens", "dtc.js") and "Filter:" in _src("screens", "dtc.js")
    for name in ("functions.js", "library.js", "live.js"):
        assert "useHashParam('q')" in _src("screens", name), name
    assert "export function setHashParam" in _src("nav.js")


def _serve_and_run(script: str) -> str:
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / script), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
        return r.stdout
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_deeplinks_filter_fault_codes_and_prefill_searches():
    out = _serve_and_run("ui_deeplinks.mjs")
    assert "ALL PASS" in out
