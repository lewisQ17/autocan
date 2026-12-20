"""G3, B3 and 2.4/3.1 (1) in the REAL app (real browser, 390 px): the simulated Giulia as a diesel shows the roetfilter card with DPF values
and honest verdicts; as a petrol car the card and the DPF values are absent. The DPF values are invented by the simulation (labelled so
in autocan/sim); nothing here says anything about a real diesel. Skipped without node/playwright-core/Chrome."""
from __future__ import annotations

import json

import pytest

from real_helpers import NODE, real_app, run_node

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


def _live_pids() -> list[int]:
    from autocan.sim.car import VirtualCar
    from autocan.sim.ecus import build_specs
    ecm = next(s for s in build_specs(VirtualCar(diesel=True)) if s.key == "ECM")
    return sorted(p for p in ecm.mode01 if p not in (0x00, 0x01, 0x03, 0x1C, 0x1F, 0x20, 0x40, 0x41, 0x60))


@pytest.mark.parametrize("fuel", ["diesel", "benzine"])
def test_dpf_card_and_verdicts_only_for_a_diesel(tmp_path, fuel):
    with real_app(tmp_path) as (base, home):
        res = run_node("ui_diesel.mjs", base, str(tmp_path / "shots"), fuel, json.dumps(_live_pids()), timeout=900)
        print(res.stdout[-1500:])
        assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1500:]
        assert "Traceback" not in (home / "server.log").read_text()
