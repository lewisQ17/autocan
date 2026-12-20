"""Guard.check_service_run: the one new door to drive-critical modules (docs/V6.md §2-3). Every condition refuses alone,
and the old doors (console, raw frames, coding) stay shut for critical modules."""
import dataclasses

import pytest

from autocan.core.model import Blocked
from autocan.service.preconditions import ServiceCtx, evaluate
from tests.v6_engine.v6e_fakes import make, recipe


def ctx(**over):
    base = dict(human=True, wired=True, battery_v=12.6, sgw_effective="afwezig", sgw_setting="afwezig", simulation=False,
                run_token_ok=True, onbevestigd_ok=False, key_file_ok=False)
    base.update(over)
    return ServiceCtx(**base)


@pytest.fixture
def env(tmp_path):
    s, abs_ecu, bcm = make(tmp_path / "h")
    return s, s.vehicle["ecus"][0], s.vehicle["ecus"][1]


def test_all_ok(env):
    s, abs_e, _ = env
    assert s.guard.service_run_problems(abs_e, recipe(), ctx()) == []
    s.guard.check_service_run(abs_e, recipe(), recipe()["steps"][1], ctx())


@pytest.mark.parametrize("over", [
    {"human": False}, {"run_token_ok": False}, {"wired": False}, {"wired": None}, {"battery_v": None}, {"battery_v": 11.9},
    {"sgw_effective": "aanwezig"}, {"sgw_effective": "waarschijnlijk"},
])
def test_each_ctx_condition_refuses_alone(env, over):
    s, abs_e, _ = env
    probs = s.guard.service_run_problems(abs_e, recipe(), ctx(**over))
    assert len(probs) == 1, probs
    with pytest.raises(Blocked) as ei:
        s.guard.check_service_run(abs_e, recipe(), recipe()["steps"][1], ctx(**over))
    assert ei.value.problems == probs


def test_recipe_min_battery_is_stricter(env):
    s, abs_e, _ = env
    r = recipe(preconditions={**recipe()["preconditions"], "battery_min_v": 12.8})
    assert s.guard.service_run_problems(abs_e, r, ctx(battery_v=12.6))


def test_estop_allow_write_speed_rpm_each_alone(env):
    s, abs_e, _ = env
    s.guard.trip_estop("test")
    assert len(s.guard.service_run_problems(abs_e, recipe(), ctx())) == 1
    s.guard.release_estop()
    s.settings.update({"allow_write": False})
    assert len(s.guard.service_run_problems(abs_e, recipe(), ctx())) == 1
    s.settings.update({"allow_write": True})
    s.facts(speed=3)
    assert len(s.guard.service_run_problems(abs_e, recipe(), ctx())) == 1
    s.bus.unpublish("speed")
    assert len(s.guard.service_run_problems(abs_e, recipe(), ctx())) == 1     # unknown speed
    s.facts(speed=0, rpm=800)
    assert len(s.guard.service_run_problems(abs_e, recipe(), ctx())) == 1     # engine must be off
    r = recipe(preconditions={**recipe()["preconditions"], "engine": "draait"})
    assert s.guard.service_run_problems(abs_e, r, ctx()) == []
    s.facts(speed=0, rpm=0)
    assert len(s.guard.service_run_problems(abs_e, r, ctx())) == 1
    s.bus.unpublish("rpm")
    assert len(s.guard.service_run_problems(abs_e, recipe(), ctx())) == 1     # unknown rpm


def test_onbevestigd_and_key_file(env):
    s, abs_e, _ = env
    r = recipe(confidence="onbevestigd")
    assert len(s.guard.service_run_problems(abs_e, r, ctx())) == 1
    assert s.guard.service_run_problems(abs_e, r, ctx(onbevestigd_ok=True)) == []
    own = recipe(source="eigen", confidence="eigen", tested_by_owner=False)
    assert len(s.guard.service_run_problems(abs_e, own, ctx())) == 1
    assert s.guard.service_run_problems(abs_e, {**own, "tested_by_owner": True}, ctx()) == []
    sec = recipe(security={"level": 1, "needs_key_file": True},
                 steps=[{"id": "s0", "type": "security", "level": 1}, *recipe()["steps"]])
    assert len(s.guard.service_run_problems(abs_e, sec, ctx())) == 1
    assert s.guard.service_run_problems(abs_e, sec, ctx(key_file_ok=True)) == []


def test_source_status_sim_and_time_limits(env):
    s, abs_e, _ = env
    assert s.guard.service_run_problems(abs_e, recipe(source="vrij"), ctx())
    assert s.guard.service_run_problems(abs_e, recipe(status="leren_nodig"), ctx())
    assert s.guard.service_run_problems(abs_e, recipe(sim_only=True), ctx())
    assert s.guard.service_run_problems(abs_e, recipe(sim_only=True), ctx(simulation=True)) == []
    assert s.guard.service_run_problems(abs_e, recipe(max_seconds=61), ctx())
    assert s.guard.service_run_problems(abs_e, recipe(kind="service", max_seconds=1801), ctx())


def test_wrong_module_refused(env):
    s, _, bcm = env
    assert s.guard.service_run_problems(bcm, recipe(), ctx())          # ABS recipe on the body computer
    func = {**bcm, "tx_id": 0x18DB33F1}
    assert s.guard.service_run_problems(func, recipe(), ctx())


def test_forbidden_step_refused_even_when_everything_else_is_fine(env):
    s, abs_e, _ = env
    with pytest.raises(Blocked):
        s.guard.check_service_run(abs_e, recipe(), {"id": "x", "type": "raw", "sid": 0x34}, ctx())
    with pytest.raises(Blocked):
        s.guard.check_service_run(abs_e, recipe(), {"id": "x", "type": "session", "session": 2}, ctx())


def test_old_doors_unchanged_for_critical_modules(env):
    s, abs_e, _ = env
    with pytest.raises(Blocked):
        s.guard.check_module_allowed(abs_e)
    with pytest.raises(Blocked):
        s.guard.check_coding(abs_e, 12.6, False)


def test_ctx_is_a_dataclass_with_contract_fields():
    assert [f.name for f in dataclasses.fields(ServiceCtx)] == [
        "human", "wired", "battery_v", "sgw_effective", "sgw_setting", "simulation", "run_token_ok", "onbevestigd_ok",
        "key_file_ok", "critical_ok"]      # v7: critical_ok (docs/V7.md §3)


def test_evaluate_checks_plain_dutch(env):
    s, abs_e, _ = env
    checks = evaluate(recipe(), abs_e, s)
    ids = {c["id"] for c in checks}
    assert {"stilstand", "motor", "accu", "kabel", "noodstop", "schrijven", "sgw"} <= ids
    assert all(c["state"] == "ok" for c in checks if c["id"] != "onbevestigd"), checks
    assert all(set(c) == {"id", "label_nl", "state", "detail_nl"} for c in checks)
    s.bus.unpublish("speed")
    s.facts(speed=None, rpm=900, volt=11.5)
    by = {c["id"]: c for c in evaluate(recipe(), abs_e, s)}
    assert by["stilstand"]["state"] == "onbekend" and by["motor"]["state"] == "fout" and by["accu"]["state"] == "fout"
