"""The digital car on Thuis and Rijden > Cockpit against the mock backend (ui_car_home.mjs), plus static checks: the demo data gives the
mixed picture, the panel and the car are wired in, nothing offers coding for a view-only part."""
from __future__ import annotations

import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

JS = WEB / "js"


def test_car_is_wired_into_thuis_and_cockpit():
    home = (JS / "screens" / "home.js").read_text(encoding="utf-8")
    drive = (JS / "screens" / "drive.js").read_text(encoding="utf-8")
    panel = (JS / "screens" / "zonepanel.js").read_text(encoding="utf-8")
    assert "CarAuto" in home and "ZonePanel" in home and "useZoneStates" in home
    assert "CarAuto" in drive and "ZonePanel" in drive and 'size="compact"' in drive
    auto = (JS / "carauto.js").read_text(encoding="utf-8")      # the 3D car is loaded on demand, the 2D drawing is the fallback and the placeholder
    assert "import('./car3d.js')" in auto and "CarView" in auto and "webglAvailable" in auto and "export const car3dPref" in auto
    assert "from './car3d.js'" not in home and "from './car3d.js'" not in drive and "from './car3d.js'" not in auto, "car3d.js must stay a dynamic import"
    settings = (JS / "screens" / "settings.js").read_text(encoding="utf-8")
    assert "Auto in 3D" in settings and "batterij" in settings
    assert "export function ZonePanel" in panel and "Escape" in panel and "linksFor" in panel
    assert "tab=coderen" not in panel and "Alfa" not in panel and "imulator" not in panel


def test_demo_data_is_a_mixed_picture():
    mock = (WEB / "mock.js").read_text(encoding="utf-8")
    v2 = (WEB / "mock_v2.js").read_text(encoding="utf-8")
    for code in ("P0301", "P0420", "C0040", "U0101"):
        assert f"dtc('{code}'" in mock, code
    assert "DOOR_FR" in v2 and "LOW_BEAM" in v2


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_car_on_thuis_and_cockpit_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_car_home.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=600, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


def test_three_js_is_credited_in_the_app_and_ships_in_the_wheel():
    from autocan.vehicles.attribution import SOURCES
    three = next(x for x in SOURCES if x["id"] == "threejs")
    assert three["license"] == "MIT" and "0.160.0" in three["what_nl"] and three["license_url"].startswith("https://github.com/mrdoob/three.js")
    assert "three.js" in (WEB.parent.parent / "README.md").read_text(encoding="utf-8")
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "'js/carauto.js'" in sw and "'js/webgl.js'" in sw
    assert (WEB / "vendor" / "three" / "LICENSE").is_file()       # package-data in pyproject.toml takes every file below autocan/ into the wheel
