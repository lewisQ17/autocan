"""v7 fix pass: a recipe cannot lie about its module role; km DIDs (owner-learned or simulator) are never written anywhere;
a learned recipe on the engine computer never runs a routine after asking access (immobilizer pairing)."""
import json

import pytest

from autocan.core.model import Blocked
from autocan.service import forbidden as fb
from tests.v6_engine.test_v6e_guard import ctx
from tests.v6_engine.v6e_fakes import make
from tests.v7_policy.test_v7_coding_critical import Env, _plan
from tests.v7_policy.test_v7_learned import SEC, SESSION, WRITE, learned

ROUTINE = {"id": "s3", "type": "routine", "op": "start", "rid": "0x0101", "_rid": 0x0101}


# ---- F1: declared role must match the real module ----------------------------------------------------------------
@pytest.fixture
def env(tmp_path):
    s, _, _ = make(tmp_path / "h")
    return s, s.vehicle["ecus"][0], s.vehicle["ecus"][1]


def test_recipe_with_false_role_and_matching_tx_id_is_refused(env):
    s, abs_e, _ = env
    r = learned("door", [SESSION, WRITE])
    r["module"]["tx_id"] = abs_e["tx_id"]                     # pins the ABS address but claims to be a door module
    probs = s.guard.service_run_problems(abs_e, r, ctx(critical_ok=True))
    assert any("rol" in p.lower() for p in probs), probs
    with pytest.raises(Blocked):
        s.guard.check_service_run(abs_e, r, WRITE, ctx(critical_ok=True))


def test_matching_role_still_allowed(env):
    s, abs_e, _ = env
    r = learned("abs", [SESSION, WRITE])
    r["module"]["tx_id"] = abs_e["tx_id"]
    assert s.guard.service_run_problems(abs_e, r, ctx(critical_ok=True)) == []


def test_unknown_real_role_counts_as_critical():
    r = learned("door", [SESSION, WRITE])
    assert fb.needs_critical_confirm(r) is False
    assert fb.needs_critical_confirm(r, ecu={"tx_id": 0x18DA99F1, "extended": True, "name": "xyz"}) is True


# ---- F2: km DIDs ------------------------------------------------------------------------------------------------
def _learn_km(home, did="0x2002", role="bcm"):
    p = home / "service" / "odo_learned.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({role: {"did": did, "bytes": 3, "scale": 1.0}}))


def test_odometer_dids_include_learned_and_simulator(tmp_path):
    _learn_km(tmp_path)
    dids = fb.odometer_dids(tmp_path)
    assert 0x2002 in dids and 0xB901 in dids
    assert 0xB901 in fb.odometer_dids(None)


def test_learned_recipe_writing_a_km_did_is_refused(tmp_path):
    from tests.v6_engine.test_v6e_engine import KEY, build
    from tests.v7_policy.test_v7_learned import Owner
    km = dict(WRITE, did="0x2002", _did=0x2002)
    s, abs_ecu, _, e = build(tmp_path, [], owner=Owner([learned("abs", [SESSION, km])]))
    _learn_km(s.home, role="abs")
    pf = e.preflight("eigen_abs_write", KEY, {}, human=True)
    assert not pf["ok"] and any("kilometer" in p.lower() for p in pf["problems_nl"]), pf


async def test_critical_coding_refuses_a_learned_km_did(tmp_path):
    env = Env(tmp_path)
    _learn_km(tmp_path, did="0x0100", role="ecm")
    with pytest.raises(Blocked, match="ilometer"):
        await _plan(env, did=0x0100)
    assert env.writes() == []


async def test_critical_coding_refuses_the_simulator_km_did(tmp_path):
    env = Env(tmp_path)
    with pytest.raises(Blocked, match="ilometer"):
        await _plan(env, did=0xB901)


# ---- F3: immobilizer pairing in the ECM ----------------------------------------------------------------------------
def test_learned_ecm_routine_after_security_refused():
    assert fb.recipe_problems(learned("ecm", [SESSION, SEC, ROUTINE]), learned=True)
    assert fb.recipe_problems(learned("ecm", [SESSION, SEC, WRITE]), learned=True) == []
    assert fb.recipe_problems(learned("ecm", [SESSION, ROUTINE]), learned=True) == []
    assert fb.recipe_problems(learned("abs", [SESSION, SEC, ROUTINE]), learned=True) == []


async def test_critical_plan_shows_current_and_new_bytes(tmp_path):
    env = Env(tmp_path)
    p = await _plan(env)
    assert p["current_hex"] == "01 02 03 04" and p["new_hex"] == "01 22 03 04" and "nog niets geschreven" in p["summary_nl"]
