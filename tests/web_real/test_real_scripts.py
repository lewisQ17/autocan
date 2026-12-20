"""Scripts for anyone, in the REAL app by clicking, at phone width: one-tap packs that show what fits before loading, .script download and
upload, and the guided "Leer deze knop" path from a script to Ontdekken and back to "Klaar". Simulator only; nothing touched a real car.
The press of a button is only simulated for the Alfa Romeo (the other simulated cars have no switch frames): see docs/SCRIPTS.md.
Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import pytest

from real_helpers import NODE, real_app, run_node

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


@pytest.mark.parametrize("car", ["giulia", "golf"])
def test_packs_upload_and_download_in_a_real_browser(tmp_path, car):
    args = ["--sim", *(["--sim-auto", car] if car != "giulia" else [])]
    with real_app(tmp_path, *args, wait_connected=True) as (base, home):
        res = run_node("ui_scripts.mjs", base, str(tmp_path / "shots"), "packs", timeout=600)
        print(res.stdout[-1500:])
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()


def test_learn_this_button_from_a_script_to_ready(tmp_path):
    with real_app(tmp_path, "--sim", "--sim-parked", wait_connected=True) as (base, home):
        res = run_node("ui_scripts.mjs", base, str(tmp_path / "shots"), "learn", timeout=600)
        print(res.stdout[-1500:])
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()
