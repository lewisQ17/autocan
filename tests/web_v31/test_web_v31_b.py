"""Role B screens: static contract checks, plus the Playwright run against the mock backend when playwright-core and Chrome exist."""
import json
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
SCREENS = ["performance", "alerts", "selftests", "buying", "alerttap"]


def _shell():
    """app.js plus the hub files that mount the screens into their routes and tabs, and nav.js (tab table, redirects)."""
    parts = [(WEB / "js" / "app.js").read_text(), (WEB / "js" / "nav.js").read_text()]
    parts += [p.read_text() for p in sorted((WEB / "js" / "screens" / "hubs").glob("*.js"))]
    return "\n".join(parts)


def test_screens_exist_and_export_what_app_expects():
    app = _shell()
    for sid, exp in (("performance", "PerformanceScreen"), ("alerts", "AlertsScreen"), ("buying", "BuyingScreen")):
        assert re.search(rf"export function {exp}\b", (WEB / "js" / "screens" / f"{sid}.js").read_text())
        assert re.search(rf"import\('(\./|\.\./)(screens/)?{sid}\.js'\)", app) and f"'{exp}'" in app
    # Zelftests motor is an Expert section of Foutcodes: dtc.js loads selftests.js on demand.
    assert re.search(r"export function SelftestsPanel\b", (WEB / "js" / "screens" / "selftests.js").read_text())
    assert re.search(r"import\('\./selftests\.js'\)", (WEB / "js" / "screens" / "dtc.js").read_text())
    # Aankoopcontrole is a menu screen; Meldingen, Meten and Zelftests motor are tabs (Zelftests motor only in Expert; Meten is open, with only Optrekken in Eenvoudig).
    assert "id: 'buying'" in app
    groups = re.search(r"export const NAV_GROUPS = \[(.*?)\];", app, re.S).group(1)
    assert "'buying'" in groups and "'ecus'" in groups
    assert "{ id: 'meldingen', label: 'Meldingen' }" in app
    assert "{ id: 'meten', label: 'Meten' }" in app and "{ id: 'zelftests', label: 'Zelftests motor', expert: true }" in app
    for old, to in (("alerts", "meldingen"), ("perf", "meten"), ("selftests", "zelftests")):
        assert re.search(rf"{old}: \{{ route: '\w+', tab: '{to}' \}}", app), old


def test_mock_is_wired_and_exports_install():
    mock = (WEB / "mock.js").read_text()
    assert "mock_v31_${role}.js" in mock and "['a', 'b', 'c']" in mock
    assert re.search(r"export function install\(", (WEB / "mock_v31_b.js").read_text())


def test_user_texts_never_promise_safety_or_a_measurement():
    for name in ("buying", "performance"):
        txt = (WEB / "js" / "screens" / f"{name}.js").read_text()
        assert not re.search(r"\bveilig(e)? (auto|koop)", txt, re.I)
    assert "Schatting, geen meting" in (WEB / "mock_v31_b.js").read_text()
    assert "SCHATTING" in (WEB / "js" / "screens" / "performance.js").read_text()


def test_gps_share_uses_the_field_names_the_backend_reads():
    src = (WEB / "js" / "screens" / "trips.js").read_text()
    for k in ("accuracy_m", "speed_ms", "heading"):
        assert k in src
    from autocan.extras import gps
    fix = gps.clean_fix({"lat": 50.8, "lon": 4.7, "accuracy_m": 7, "speed_ms": 12, "heading": 90, "t": 1000.0}, 1000.0)
    assert fix["acc"] == 7 and fix["spd"] == 12 and fix["hdg"] == 90


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ui_against_mock_backend(tmp_path):
    node = shutil.which("node")
    if not node or not Path("/Applications/Google Chrome.app").exists():
        pytest.skip("node of Chrome niet beschikbaar")
    port = _free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        r = subprocess.run([node, str(HERE / "ui_b.mjs"), f"http://127.0.0.1:{port}", str(tmp_path)], capture_output=True, text=True, timeout=600)
    finally:
        srv.terminate()
    if r.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
