"""v7 (docs/V7.md §3): an owner-learned recipe may send 0x2E and 0x27 to a drive-critical module, but only for a human, with
the per-run approval, a second confirmation that names the module as rijkritisch, and for 0x27 the owner's own sha256-pinned
key file. RF hub (keys), immobilizer/keyless/gateway and the instrument cluster (odometer) stay refused."""
import json

import pytest

from autocan.core.model import Blocked
from autocan.service import forbidden as fb
from autocan.service import preconditions as pc
from tests.v6_engine.test_v6e_engine import KEY, build, run_to_end
from tests.v6_engine.test_v6e_guard import ctx
from tests.v6_engine.v6e_fakes import make, recipe

CRITICAL = ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera")
WRITE = {"id": "s2", "type": "write", "did": "0x0100", "_did": 0x0100, "data": "ABCD", "backup": True}
SEC = {"id": "s2", "type": "security", "level": 1}
SESSION = {"id": "s1", "type": "session", "session": 3}


def learned(role="abs", steps=None, **over):
    mod = {"role": role, "names": ["ABS"], "tx_id": None, "rx_id": None, "extended": True, "bus": 0}
    r = recipe(id="eigen_abs_write", module=mod, kind="service", source="eigen", confidence="eigen", tested_by_owner=True,
               max_seconds=60, steps=steps or [SESSION, WRITE], verify=[])
    r.update(over)
    return r


# ---- forbidden list ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("role", CRITICAL)
def test_learned_write_and_security_pass_the_list_on_critical_roles(role):
    assert fb.recipe_problems(learned(role, [SESSION, WRITE]), learned=True) == []
    after_sec = WRITE if role == "ecm" else {"id": "s3", "type": "routine", "op": "start", "rid": "0x0101", "_rid": 0x0101}
    assert fb.recipe_problems(learned(role, [SESSION, SEC, after_sec]), learned=True) == []   # ECM: no 31 after 27 (immo)


@pytest.mark.parametrize("role", CRITICAL)
def test_critical_learned_write_needs_the_extra_confirmation(role):
    assert fb.needs_critical_confirm(learned(role, [SESSION, WRITE])) is True
    assert fb.needs_critical_confirm(learned(role, [SESSION, SEC])) is True
    io = {"id": "s2", "type": "io", "did": "0x4A10", "_did": 0x4A10, "control": "short_term_adjust", "state": "01"}
    assert fb.needs_critical_confirm(learned(role, [SESSION, io])) is False
    assert fb.needs_critical_confirm(recipe(kind="service", steps=[SESSION, WRITE])) is False   # vetted bundled recipe


def test_still_refused_rfhub_ipc_bcm_security_never_roles_vin():
    assert fb.recipe_problems(learned("rfhub", [SESSION, WRITE]), learned=True)              # keys: never
    assert fb.recipe_problems(learned("ipc", [SESSION, WRITE]), learned=True)                # odometer lives here
    assert fb.recipe_problems(learned("ipc", [SESSION, SEC]), learned=True)
    assert fb.recipe_problems(learned("bcm", [SESSION, SEC]), learned=True)
    for role in ("immo", "keyless", "wcm", "peps", "sgw"):
        assert fb.recipe_problems(learned(role, [SESSION, WRITE]), learned=True)
    vin = dict(WRITE, did="0xF190", _did=0xF190)
    assert fb.recipe_problems(learned("ecm", [SESSION, vin]), learned=True)
    assert fb.recipe_problems(learned("ecm", [SESSION, WRITE], name_nl="Kilometerstand aanpassen"), learned=True)
    assert fb.recipe_problems(learned("ecm", [SESSION, WRITE], name_nl="EGR uit"), learned=True)
    assert fb.LEARNED_NO_WRITE_ROLES >= {"ipc"} and "rfhub" in fb.LEARNED_NO_SECURITY_ROLES


def test_battery_floor_is_higher_for_a_critical_learned_write():
    assert pc.battery_min(learned("ecm", [SESSION, WRITE])) >= 12.2
    assert pc.battery_min(recipe()) == 12.0


# ---- guard ------------------------------------------------------------------------------------------------------------
@pytest.fixture
def env(tmp_path):
    s, _, _ = make(tmp_path / "h")
    return s, s.vehicle["ecus"][0]


def test_guard_allows_a_human_with_both_confirmations(env):
    s, abs_e = env
    r = learned()
    assert s.guard.service_run_problems(abs_e, r, ctx(critical_ok=True)) == []
    s.guard.check_service_run(abs_e, r, WRITE, ctx(critical_ok=True))


@pytest.mark.parametrize("over,needle", [
    ({"critical_ok": False}, "rijkritisch"),
    ({"human": False}, "mens"),
    ({"run_token_ok": False}, "goedkeuring"),
    ({"battery_v": 12.1, "critical_ok": True}, "accu"),
    ({"wired": False, "critical_ok": True}, "kabel"),
])
def test_guard_refuses(env, over, needle):
    s, abs_e = env
    probs = s.guard.service_run_problems(abs_e, learned(), ctx(**over))
    assert probs and any(needle in p.lower() for p in probs), probs
    with pytest.raises(Blocked):
        s.guard.check_service_run(abs_e, learned(), WRITE, ctx(**over))


def test_guard_refuses_while_moving_or_estop(env):
    s, abs_e = env
    s.facts(speed=5)
    assert any("stilstand" in p for p in s.guard.service_run_problems(abs_e, learned(), ctx(critical_ok=True)))
    s.facts(speed=0)
    s.guard.trip_estop("test")
    assert any("noodstop" in p.lower() for p in s.guard.service_run_problems(abs_e, learned(), ctx(critical_ok=True)))


def test_security_step_needs_the_pinned_key_file(env):
    s, abs_e = env
    r = learned(steps=[SESSION, SEC, {"id": "s3", "type": "routine", "op": "start", "rid": "0x0101", "_rid": 0x0101}],
                security={"level": 1, "needs_key_file": True})
    assert any("sleutelbestand" in p for p in s.guard.service_run_problems(abs_e, r, ctx(critical_ok=True)))
    assert s.guard.service_run_problems(abs_e, r, ctx(critical_ok=True, key_file_ok=True)) == []


def test_evaluate_shows_the_rijkritisch_check(env):
    s, abs_e = env
    checks = {c["id"]: c for c in pc.evaluate(learned(), abs_e, s, ctx())}
    assert checks["rijkritisch"]["state"] == "onbekend" and "rijkritisch" in checks["rijkritisch"]["detail_nl"]
    assert "rijkritisch" not in {c["id"] for c in pc.evaluate(recipe(), abs_e, s, ctx())}


# ---- engine -----------------------------------------------------------------------------------------------------------
class Owner:
    def __init__(self, items):
        self.items, self.tested = items, []

    def list_valid(self):
        return list(self.items)

    def get(self, rid):
        return next((r for r in self.items if r["id"] == rid), None)

    def mark_tested(self, rid, run_id):
        self.tested.append((rid, run_id))


async def test_engine_human_run_writes_after_backup_with_named_module(tmp_path):
    s, abs_ecu, _, e = build(tmp_path, [], owner=Owner([learned()]))
    abs_ecu.dids[0x0100] = b"\x00\x10"
    pf = e.preflight("eigen_abs_write", KEY, {}, human=True)
    assert pf["ok"], pf
    assert pf["critical_confirm"]["needed"] is True and pf["critical_confirm"]["module_nl"]
    label = pf["critical_confirm"]["module_nl"]
    job = await e.start("eigen_abs_write", KEY, {}, pf["run_token"], {"approve": True, "critical_module": label}, human=True)
    j = await run_to_end(e, job)
    assert j["state"] in ("gelukt", "niet_te_controleren"), j
    assert abs_ecu.dids[0x0100] == b"\xab\xcd"
    backups = list((s.home / "service" / "backups").glob("*.json"))
    assert backups and json.loads(backups[0].read_text())["hex"] == "0010"


async def test_engine_refuses_without_the_named_module(tmp_path):
    s, abs_ecu, _, e = build(tmp_path, [], owner=Owner([learned()]))
    for confirm in ({"approve": True}, {"approve": True, "critical_module": "iets anders"}, {"approve": True, "critical_module": True}):
        pf = e.preflight("eigen_abs_write", KEY, {}, human=True)
        with pytest.raises(Blocked, match="rijkritisch"):
            await e.start("eigen_abs_write", KEY, {}, pf["run_token"], confirm, human=True)
    assert not any(p[0] == 0x2E for p in abs_ecu.requests)


async def test_engine_agent_never(tmp_path):
    s, abs_ecu, _, e = build(tmp_path, [], owner=Owner([learned()]))
    pf = e.preflight("eigen_abs_write", KEY, {}, human=False)
    assert pf["run_token"] is None
    with pytest.raises(Blocked):
        await e.start("eigen_abs_write", KEY, {}, "x", {"approve": True, "critical_module": "ABS"}, human=False)
    assert not any(p[0] == 0x2E for p in abs_ecu.requests)
