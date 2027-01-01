"""Accessibility of the real screens in a real browser (a11y.mjs): contrast, names, target size, 320 px, keyboard order and focus mark, reduced motion, forced
colours. Every address in both themes. Skipped without node and playwright. The simulated cars, no real one."""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "web_real"))
from real_helpers import NODE, real_app  # noqa: E402

ROOT = HERE.parents[1]
pytestmark = [pytest.mark.skipif(NODE is None, reason="node niet gevonden"),
              pytest.mark.skipif("nagekeken door tests/v9_health/a11y.mjs" not in (ROOT / "autocan/web/css/app.css").read_text("utf-8"), reason="wacht op de stijlregels voor toegankelijkheid in app.css")]

GROUPS = [("home?tab=details", "dash"), ("dash?tab=waarden", "settings"), ("dtc", "garage", "connect"), ("discover?tab=ontdekken", "discover?tab=monitor", "scripts?tab=meldingen"),
          ("drive?tab=cockpit", "drive?tab=meten", "buying"), ("tune", "functions", "ecus"), ("scripts?tab=eigen", "scripts?tab=bibliotheek", "discover?tab=opnames"),
          ("topologie", "service", "rapport"), ("banden", "displays", "export")]


def run(base, routes, *more):
    import subprocess
    res = subprocess.run([NODE, str(HERE / "a11y.mjs"), base, json.dumps(routes), *more], capture_output=True, text=True, timeout=280)
    if res.returncode == 77:
        pytest.skip("playwright niet gevonden")
    assert res.returncode == 0, res.stdout[-1500:] + res.stderr[-1500:]
    return json.loads(res.stdout.strip().splitlines()[-1])


@pytest.fixture
def app(tmp_path):
    with real_app(tmp_path, "--sim-auto", "golf", "--sim-parked", wait_connected=True) as (base, _home):
        yield base


@pytest.mark.parametrize("routes", GROUPS, ids=lambda r: r[0].split("?")[0] + "+" + str(len(r)))
def test_screens_are_accessible(app, routes):
    found = {k: v for k, v in run(app, routes).items() if v}
    assert not found, json.dumps(found, indent=1, ensure_ascii=False)


def test_the_check_sees_what_is_wrong(app):
    text = "\n".join(run(app, ["woorden"], "--proof")["woorden"])
    for want in ("contrast: p#wrong-c", "naam: button#wrong-n", "klein: button#wrong-", "volgorde: button#wrong-b", "geen focusrand", "te breed op 320 px", "beweegt ondanks minder beweging: wrong", "keuze niet te zien met vaste kleuren"):
        assert want in text, f"{want} niet gezien in:\n{text}"
