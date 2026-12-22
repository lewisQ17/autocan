import asyncio
import json
from types import SimpleNamespace

import pytest

from autocan.core.model import Blocked
from autocan.service import engine as eng_mod
from autocan.service.engine import ServiceEngine
from autocan.service.udslog import UdsLog
from tests.v6_engine.v6e_fakes import ABS_TX, BCM_TX, make, recipe

KEY = f"{ABS_TX:X}"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(eng_mod, "WATCHDOG_S", 0.02)
    monkeypatch.setattr(eng_mod, "TESTER_PRESENT_S", 0.05)


class Owner:
    def __init__(self, items):
        self.items = items
        self.tested = []

    def list_valid(self):
        return list(self.items)

    def get(self, rid):
        return next((r for r in self.items if r["id"] == rid), None)

    def mark_tested(self, rid, run_id):
        self.tested.append((rid, run_id))


def build(tmp_path, recipes, *, owner=None, key_loader=None, clock=None, sim=False):
    s, abs_ecu, bcm = make(tmp_path / "h", sim=sim)
    s.v6 = SimpleNamespace(udslog=UdsLog(s.emit))
    kw = {"owner_store": owner, "catalog_source": lambda: list(recipes), "key_loader": key_loader}
    if clock:
        kw["clock"] = clock
    e = ServiceEngine(s, **kw)
    s.v6.engine = e
    return s, abs_ecu, bcm, e


async def run_to_end(e, job, timeout=5.0):
    for _ in range(int(timeout / 0.01)):
        j = e.job(job["id"])
        if j["state"] not in ("loopt", "wacht_op_mens"):
            return j
        await asyncio.sleep(0.01)
    raise AssertionError(f"run did not end: {e.job(job['id'])}")


async def start(e, rid=None, params=None, confirm=None, key=KEY):
    rid = rid or "test_abs_pump"
    pf = e.preflight(rid, key, params or {}, human=True)
    assert pf["ok"], pf
    return await e.start(rid, key, params or {}, pf["run_token"], confirm or {"approve": True, "onbevestigd_ok": False},
                         human=True)


def sent_to(ad, tx):
    return [p.hex() for t, p in ad.sent if t == tx]


@pytest.mark.parametrize("sim", [True, False])
async def test_a_run_says_whether_the_car_was_simulated(tmp_path, sim):
    """Help mee (service/contribute.py) shares only runs on a real car."""
    _s, _abs, _bcm, e = build(tmp_path, [recipe()], sim=sim)
    assert (await run_to_end(e, await start(e)))["demo"] is sim


async def test_happy_path_actuator_on_critical_module(tmp_path):
    s, abs_ecu, _, e = build(tmp_path, [recipe()])
    job = await start(e)
    j = await run_to_end(e, job)
    assert j["state"] == "gelukt", j
    assert j["by"] == "mens" and j["cleanup"]["done"] is True and j["verify"][0]["result"] == "ok"
    sent = sent_to(s.adapter, ABS_TX)
    assert "2f4a100301" in sent and "2f4a1000" in sent and "2f4a1100" in sent and sent[-1] == "1001" or "1001" in sent
    assert sent.index("2f4a1000") > sent.index("2f4a100301")
    assert not (s.home / "service" / "inflight.json").exists()
    assert any(t == "service_run" for t, _ in s.events)
    hist = (s.home / "service" / "runs.jsonl").read_text().strip().splitlines()
    assert json.loads(hist[-1])["state"] == "gelukt"
    assert e.history()[0]["id"] == j["id"]


def _waiting(**over):
    steps = [{"id": "s1", "type": "session", "session": 3},
             {"id": "s2", "type": "io", "did": "0x4A10", "_did": 0x4A10, "control": "short_term_adjust", "state": "01", "hold_s": 0},
             {"id": "s3", "type": "wait", "seconds": 5, "text_nl": "Even wachten."}]
    return recipe(steps=steps, **over)


async def _cleanup_seen(s):
    sent = sent_to(s.adapter, ABS_TX)
    return "2f4a1000" in sent and "1001" in sent and sent.index("1001") > sent.index("2f4a1000")


async def test_stop_runs_cleanup(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting()])
    job = await start(e)
    await asyncio.sleep(0.1)
    j = await e.stop(job["id"], "Gestopt door jou")
    assert j["state"] == "gestopt" and j["stop_reason_nl"] == "Gestopt door jou"
    assert await _cleanup_seen(s) and j["cleanup"]["done"]


async def test_stop_while_waiting_for_the_write_lock_frees_the_engine(tmp_path):
    s, _, _, e = build(tmp_path, [recipe()])
    refresh = s._refresh_safety_signals
    job = await start(e)
    run = e._runs[job["id"]]
    run.task.cancel()                       # stopped before the first step
    await e._stop_run(run, "Stop.") if not run.task.done() else None
    assert e.active() is None and e.job(job["id"])["state"] == "gestopt"
    assert sent_to(s.adapter, ABS_TX).count("2f4a100301") == 0 and refresh is not None
    assert (await run_to_end(e, await start(e)))["state"] == "gelukt"


async def test_error_runs_cleanup(tmp_path):
    steps = [{"id": "s1", "type": "session", "session": 3},
             {"id": "s2", "type": "io", "did": "0x4A10", "_did": 0x4A10, "control": "short_term_adjust", "state": "01", "hold_s": 0},
             {"id": "s3", "type": "routine", "op": "start", "rid": "0x0203", "_rid": 0x0203}]
    s, abs_ecu, _, e = build(tmp_path, [recipe(steps=steps)])
    abs_ecu.nrc_for[0x31] = 0x22
    j = await run_to_end(e, await start(e))
    assert j["state"] == "fout" and any(st["state"] == "fout" for st in j["steps"])
    assert await _cleanup_seen(s)


async def test_deadline_stops(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting(max_seconds=1)])
    j = await run_to_end(e, await start(e), timeout=4)
    assert j["state"] == "gestopt" and "tijd" in j["stop_reason_nl"].lower()
    assert await _cleanup_seen(s)


async def test_estop_stops(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting()])
    job = await start(e)
    await asyncio.sleep(0.1)
    s.guard.trip_estop("test")
    j = await run_to_end(e, job)
    assert j["state"] == "gestopt" and "noodstop" in j["stop_reason_nl"].lower()
    assert await _cleanup_seen(s)


async def test_moving_stops(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting()])
    job = await start(e)
    await asyncio.sleep(0.1)
    s.facts(speed=5)
    j = await run_to_end(e, job)
    assert j["state"] == "gestopt"


async def test_disconnect_keeps_journal_and_replays(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting()])
    job = await start(e)
    await asyncio.sleep(0.1)
    s.adapter.connected = False
    await e.stop_all("De verbinding met de adapter is weg.")
    j = e.job(job["id"])
    assert j["state"] == "gestopt" and j["cleanup"]["done"] is False
    jf = s.home / "service" / "inflight.json"
    assert jf.exists() and json.loads(jf.read_text())["io_dids"] == [0x4A10]
    s.adapter.sent.clear()
    s.adapter.connected = True
    e2 = ServiceEngine(s, catalog_source=lambda: [])
    done = await e2.replay_journal()
    assert done is True and not jf.exists()
    assert sent_to(s.adapter, ABS_TX)[:2] == ["2f4a1000", "1001"]
    assert s.toasts and "onderbroken" in s.toasts[-1][1].lower()


async def test_tester_present_outside_default_session(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting()])
    job = await start(e)
    await asyncio.sleep(0.3)
    await e.stop(job["id"], "klaar")
    assert "3e80" in sent_to(s.adapter, ABS_TX)


async def test_ask_and_answer(tmp_path):
    steps = [{"id": "s1", "type": "ask", "text_nl": "Druk het rempedaal in."},
             {"id": "s2", "type": "session", "session": 3}]
    s, _, _, e = build(tmp_path, [recipe(steps=steps, kind="service", max_seconds=120)])
    job = await start(e)
    await asyncio.sleep(0.05)
    j = e.job(job["id"])
    assert j["state"] == "wacht_op_mens" and j["ask"] == {"step_id": "s1", "text_nl": "Druk het rempedaal in.", "choices": ["ok", "nee"]}
    with pytest.raises(Blocked):
        await e.answer(job["id"], "s1", "ok", human=False)
    await e.answer(job["id"], "s1", "ok", human=True)
    j = await run_to_end(e, job)
    assert j["state"] == "gelukt"


async def test_answer_nee_stops(tmp_path):
    steps = [{"id": "s1", "type": "ask", "text_nl": "Klaar?"}]
    s, _, _, e = build(tmp_path, [recipe(steps=steps, kind="service", max_seconds=120)])
    job = await start(e)
    await asyncio.sleep(0.05)
    await e.answer(job["id"], "s1", "nee", human=True)
    j = await run_to_end(e, job)
    assert j["state"] == "gestopt"


async def test_run_token_single_use_expiry_and_binding(tmp_path):
    now = [1000.0]
    prm = [{"name": "n", "label_nl": "N", "type": "hex", "pattern": "^[0-9A-F]{2}$"}]
    s, _, _, e = build(tmp_path, [recipe(), recipe(id="met_param", params=prm)], clock=lambda: now[0])
    pf = e.preflight("met_param", KEY, {"n": "01"}, human=True)
    tok = pf["run_token"]
    assert tok and pf["expires_in"] == 120
    with pytest.raises(Blocked):
        await e.start("met_param", KEY, {"n": "02"}, tok, {"approve": True}, human=True)   # other params
    with pytest.raises(Blocked):
        await e.start("met_param", KEY, {"n": "01"}, tok, {"approve": True}, human=True)   # consumed by the try above
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    now[0] += 121
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, pf["run_token"], {"approve": True}, human=True)    # expired
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    job = await e.start("test_abs_pump", KEY, {}, pf["run_token"], {"approve": True}, human=True)
    await run_to_end(e, job)
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, pf["run_token"], {"approve": True}, human=True)    # used
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, "bedacht", {"approve": True}, human=True)


async def test_agent_never_gets_a_token_and_cannot_start(tmp_path):
    s, _, _, e = build(tmp_path, [recipe()])
    pf = e.preflight("test_abs_pump", KEY, {}, human=False)
    assert pf["run_token"] is None
    good = e.preflight("test_abs_pump", KEY, {}, human=True)["run_token"]
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, good, {"approve": True}, human=False)
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, good, {"approve": False}, human=True)


async def test_onbevestigd_needs_confirm(tmp_path):
    s, _, _, e = build(tmp_path, [recipe(confidence="onbevestigd")])
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    assert pf["onbevestigd"] is True and pf["ok"]
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, pf["run_token"], {"approve": True, "onbevestigd_ok": False}, human=True)
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    job = await e.start("test_abs_pump", KEY, {}, pf["run_token"], {"approve": True, "onbevestigd_ok": True}, human=True)
    assert job["onbevestigd"] is True
    await run_to_end(e, job)


def _secure():
    return recipe(security={"level": 1, "needs_key_file": True}, kind="service", max_seconds=60,
                  steps=[{"id": "s1", "type": "session", "session": 3}, {"id": "s2", "type": "security", "level": 1},
                         {"id": "s3", "type": "routine", "op": "start", "rid": "0x0203", "_rid": 0x0203}])


async def test_key_file_missing_plain_refusal(tmp_path):
    from autocan.tune.plugins import KeyFileError

    def loader(_r):
        raise KeyFileError("Eigen plug-ins staan uit.")
    s, _, _, e = build(tmp_path, [_secure()], key_loader=loader)
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    assert not pf["ok"] and pf["needs_key_file"] and pf["run_token"] is None
    sl = next(c for c in pf["checks"] if c["id"] == "sleutel")
    assert sl["state"] == "fout" and "eigen sleutelbestand" in sl["detail_nl"]


async def test_seed_and_key_never_logged(tmp_path):
    calls = []

    def loader(_r):
        def security_key(seed, level):
            calls.append(level)
            return bytes(b ^ 0xFF for b in seed)
        return security_key
    s, abs_ecu, _, e = build(tmp_path, [_secure()], key_loader=loader)
    j = await run_to_end(e, await start(e))
    assert j["state"] in ("gelukt", "niet_te_controleren"), j
    assert calls == [1]
    dump = json.dumps([e.job(j["id"]), s.v6.udslog.since(0), [d for _, d in s.events]]) + \
        (s.home / "service" / "runs.jsonl").read_text()
    assert "1234" not in dump.replace("12345", "") and "edcb" not in dump
    assert "2702xx" in json.dumps(s.v6.udslog.since(0))


async def test_owner_recipe_marked_tested(tmp_path):
    own = recipe(id="eigen_abs", source="eigen", confidence="eigen", tested_by_owner=False)
    owner = Owner([own])
    s, _, _, e = build(tmp_path, [], owner=owner)
    assert [r["id"] for r in e.recipes()] == ["eigen_abs"]
    pf = e.preflight("eigen_abs", KEY, {}, human=True)
    assert pf["onbevestigd"]
    job = await e.start("eigen_abs", KEY, {}, pf["run_token"], {"approve": True, "onbevestigd_ok": True}, human=True)
    j = await run_to_end(e, job)
    assert j["state"] == "gelukt" and owner.tested == [("eigen_abs", j["id"])]


async def test_write_step_backup_and_readback(tmp_path):
    steps = [{"id": "s1", "type": "session", "session": 3},
             {"id": "s2", "type": "write", "did": "0x0100", "_did": 0x0100, "data": "param:waarde", "backup": True}]
    r = recipe(kind="service", category="olie", max_seconds=60, steps=steps,
               params=[{"name": "waarde", "label_nl": "Waarde", "type": "hex", "pattern": "^[0-9A-F]{4}$"}],
               verify=[{"type": "read_did", "did": "0x0100", "_did": 0x0100, "expect": "param:waarde"}])
    s, abs_ecu, _, e = build(tmp_path, [r])
    abs_ecu.dids[0x0100] = b"\x00\x10"
    with pytest.raises(Exception):
        e.preflight("test_abs_pump", KEY, {"waarde": "zz"}, human=True)
    j = await run_to_end(e, await start(e, params={"waarde": "ABCD"}))
    assert j["state"] == "gelukt", j
    assert abs_ecu.dids[0x0100] == b"\xab\xcd"
    backups = list((s.home / "service" / "backups").glob("*.json"))
    assert backups and json.loads(backups[0].read_text())["hex"] == "0010"


async def test_one_run_at_a_time_and_wrong_module(tmp_path):
    s, _, _, e = build(tmp_path, [_waiting()])
    job = await start(e)
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    with pytest.raises(Blocked):
        await e.start("test_abs_pump", KEY, {}, pf["run_token"], {"approve": True}, human=True)
    await e.stop(job["id"], "klaar")
    pf = e.preflight("test_abs_pump", f"{BCM_TX:X}", {}, human=True)
    assert not pf["ok"] and pf["run_token"] is None


async def test_sim_only_hidden_on_real_car(tmp_path):
    s, _, _, e = build(tmp_path, [recipe(id="sim_x", sim_only=True), recipe()])
    assert [r["id"] for r in e.recipes()] == ["test_abs_pump"]
    s.sim = True
    assert {r["id"] for r in e.recipes()} == {"sim_x", "test_abs_pump"}


async def test_dtc_absent_and_unknown_verify(tmp_path):
    r = recipe(verify=[{"type": "dtc_absent", "codes": []}, {"type": "routine_result", "rid": "0x0203", "_rid": 0x0203,
                                                             "expect": None}])
    s, abs_ecu, _, e = build(tmp_path, [r])
    j = await run_to_end(e, await start(e))
    assert [v["result"] for v in j["verify"]] == ["ok", "onbekend"] and j["state"] == "niet_te_controleren"


async def test_diesel_only_refused_on_other_or_unknown_fuel(tmp_path):
    s, _, _, e = build(tmp_path, [recipe(diesel_only=True)])
    s._car_kind = lambda: "benzine"
    pf = e.preflight("test_abs_pump", KEY, {}, human=True)
    assert not pf["ok"] and "diesel" in pf["summary_nl"].lower()
    s._car_kind = lambda: None
    assert not e.preflight("test_abs_pump", KEY, {}, human=True)["ok"]
    s._car_kind = lambda: "diesel"
    assert e.preflight("test_abs_pump", KEY, {}, human=True)["ok"]


@pytest.mark.parametrize("old", [b"ZARFANBN0P7000001", b"\x00ZFA12345678901234\x00"])
async def test_write_refused_when_backup_holds_a_vin(tmp_path, old):
    steps = [{"id": "s1", "type": "session", "session": 3},
             {"id": "s2", "type": "write", "did": "0x0100", "_did": 0x0100, "data": "00", "backup": True}]
    r = recipe(kind="service", category="olie", max_seconds=60, steps=steps, verify=[])
    s, abs_ecu, _, e = build(tmp_path, [r])
    abs_ecu.dids[0x0100] = old
    j = await run_to_end(e, await start(e))
    assert j["state"] != "gelukt", j
    assert abs_ecu.dids[0x0100] == old
    assert not any(p.startswith("2e0100") for p in sent_to(s.adapter, abs_ecu.tx))
