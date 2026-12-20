"""B7 and 2.3 in the REAL app: the app (no --sim) connects over TCP to the simulated ELM327 in several clone profiles (autocan.sim
--elm-clone) and the Verbindingsdokter, clicked in a real browser at phone width, names a likely clone and says what it means for the car;
a genuine one is never called a clone. Simulator only: nothing here says anything about a real adapter. Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import pytest

from real_helpers import NODE, real_app, run_node, sim_elm

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")

CASES = [
    ("kloon_halve_set", "kloon"),
    ("kloon_bevriest", "kloon"),
    ("kloon_kapt_af", "kloon"),
    ("echt", "onzeker"),            # a genuine chip that says v2.1: honest "unsure", never "kloon"
    ("echt_v23", "geen_tekens"),    # a genuine chip that says v2.3: "no signs of a clone"
]


@pytest.mark.parametrize("profile,expect", CASES, ids=[c[0] for c in CASES])
def test_doctor_in_the_real_app_names_clones_and_spares_genuine_adapters(tmp_path, profile, expect):
    with sim_elm(tmp_path, "--v3", "--elm-clone", profile) as elm_port, real_app(tmp_path) as (base, home):
        res = run_node("ui_clone.mjs", base, str(tmp_path / "shots"), f"127.0.0.1:{elm_port}", expect, timeout=300)
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()
