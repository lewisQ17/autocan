"""The agent door over the real Session and the built-in simulator (no car involved): the Guard still decides."""
import asyncio
import json

import pytest

from autocan.agent.service import AgentService
from autocan.session import Session


@pytest.fixture
async def session(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    s = Session()
    await s.start()
    await s.connect({"kind": "simulator", "transport": "virtual", "address": "giulia"})
    yield s
    await s.shutdown()


@pytest.fixture
def agent(session):
    svc = AgentService(session)
    return svc, svc.create_token("integratie")["token"]


def data(res):
    return res["data"]


async def wait_job(svc, tok, job_id):
    for _ in range(300):
        job = data(await svc.call(tok, "get_job", {"id": job_id}))
        if job["state"] != "running":
            return job
        await asyncio.sleep(0.1)
    raise AssertionError("taak bleef lopen")


async def test_scan_at_level_2_then_vehicle_masks_the_real_vin(session, agent):
    svc, tok = agent
    svc.set_level(2)
    res = await svc.call(tok, "start_scan", {})
    assert res["status"] == "uitgevoerd"
    assert (await wait_job(svc, tok, data(res)["id"]))["state"] == "done"
    vin = session.vehicle["vin"]
    assert vin and len(vin) == 17
    got = await svc.call(tok, "get_vehicle", {})
    assert data(got)["bekend"] is True and vin not in got["content"]
    raw = await svc.call(tok, "read_uds", {"tx_id": "7E0", "data": "22F190"})
    assert vin not in raw["content"] and vin.encode().hex() not in raw["content"].lower()


async def test_level_1_scan_is_only_a_proposal_until_a_human_approves(session, agent):
    svc, tok = agent
    res = await svc.call(tok, "start_scan", {})
    assert res["status"] == "voorstel" and session.vehicle is None
    done = await svc.approve(res["proposal"]["id"], {"confirm": True}, from_ui=True)
    assert done["state"] == "goedgekeurd" and done["result"]["kind"] == "scan"
    assert (await wait_job(svc, tok, done["result"]["id"]))["state"] == "done"


async def test_live_read_decodes_without_guessing(session, agent):
    svc, tok = agent
    res = await svc.call(tok, "read_live_pids", {"pids": [12, 13]})
    keys = {v["pid"] for a in data(res)["antwoorden"] for v in a["values"]}
    assert keys >= {12, 13}


async def test_write_service_blocked_even_with_allow_write(session, agent):
    svc, tok = agent
    session.settings.update({"allow_write": True})
    res = await svc.call(tok, "read_uds", {"tx_id": "7E0", "data": "2EF19001"})
    assert res["status"] == "geweigerd" and "alleen lezen" in data(res)["fout"]


async def test_not_connected_is_a_dutch_error(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "h2"))
    s = Session()
    await s.start()
    try:
        svc = AgentService(s)
        tok = svc.create_token("a")["token"]
        res = await svc.call(tok, "read_live_pids", {"pids": [12]})
        assert res["status"] == "fout" and "verbonden" in data(res)["fout"].lower()
        res = await svc.call(tok, "get_dtcs", {})
        assert res["status"] == "uitgevoerd"                                 # the stored list needs no car
    finally:
        await s.shutdown()


async def test_a_missing_collaborator_says_so(session, agent):
    svc, tok = agent
    from autocan.agent.api import SessionApi
    svc.api._c["trips_list"] = None
    svc.registry.api = SessionApi(session, {"trips_list": None}, svc.loopback)
    res = await svc.call(tok, "list_trips", {})
    assert res["status"] == "fout" and "niet beschikbaar" in data(res)["fout"]


async def test_untested_action_is_refused_by_the_guard_and_nothing_is_sent(session, agent, monkeypatch):
    svc, tok = agent
    svc.set_level(3)
    session.settings.update({"allow_send": True})
    sent = []

    async def sender(frame):
        sent.append(frame)
    session.learned.set_sender(sender)
    item = session.learned.add_action("Spiegels", [{"id": 0x3F0, "bus": 0, "x": False, "d": "0102030405060708", "delay_ms": 0}],
                                      [], 10)
    res = await svc.call(tok, "send_learned_action", {"id": item["id"]})
    assert res["status"] == "geweigerd" and "nog niet getest" in data(res)["fout"]
    assert sent == []


async def test_critical_and_diagnostic_ids_cannot_become_actions_or_be_sent(session, agent):
    svc, tok = agent
    svc.set_level(4)
    session.settings.update({"allow_send": True, "allow_write": True})
    for tx in ("7DF", "000", "100"):                                  # functional, not a diagnostic address, or an id on the fast bus
        res = await svc.call(tok, "read_uds", {"tx_id": tx, "data": "22F190"})
        assert res["status"] == "geweigerd", tx
    with pytest.raises(Exception):
        session.learned.add_action("Remmen", [{"id": 0x7E0, "bus": 0, "x": False, "d": "00", "delay_ms": 0}], [], 10)


async def test_script_is_saved_off_and_only_level_3_switches_it_on_and_noodstop_blocks(session, agent):
    svc, tok = agent
    svc.set_level(2)
    text = 'script "Agent-test"\nals snelheid > 200\n  melding "Snel"\n'
    saved = await svc.call(tok, "save_script", {"text": text})
    assert saved["status"] == "uitgevoerd" and data(saved)["enabled"] is False
    sid = data(saved)["id"]
    bad = await svc.call(tok, "save_script", {"text": "dit is geen script"})
    assert bad["status"] == "fout" and data(bad)["errors"]                      # line errors for the agent to fix
    assert (await svc.call(tok, "enable_script", {"id": sid}))["status"] == "voorstel"
    svc.set_level(3)
    assert (await svc.call(tok, "press_estop", {}))["status"] == "uitgevoerd"
    blocked = await svc.call(tok, "enable_script", {"id": sid})
    assert blocked["status"] == "geweigerd" and "noodstop" in data(blocked)["fout"].lower()
    session.guard.release_estop()                                              # a human does this
    on = await svc.call(tok, "enable_script", {"id": sid})
    assert on["status"] == "uitgevoerd" and data(on)["enabled"] is True
    running = await svc.call(tok, "update_script", {"id": sid, "text": text})
    assert running["status"] == "geweigerd" and "staat aan" in data(running)["fout"]
    off = await svc.call(tok, "disable_script", {"id": sid})
    assert data(off)["enabled"] is False


async def test_clear_dtcs_needs_level_3_and_confirm(session, agent):
    svc, tok = agent
    assert (await svc.call(tok, "clear_dtcs", {"confirm": True}))["status"] == "voorstel"
    assert (await svc.call(tok, "clear_dtcs", {"confirm": False}))["status"] == "ongeldig"
    svc.set_level(3)
    res = await svc.call(tok, "clear_dtcs", {"confirm": True})
    assert res["status"] == "uitgevoerd" and "per_ecu" in data(res)


async def test_coding_by_an_agent_never_reaches_the_ecu(session, agent, monkeypatch):
    svc, tok = agent
    svc.set_level(4)
    planned = []

    async def plan(*a, **k):
        planned.append(a)
        return {"plan_id": "x"}
    monkeypatch.setattr(session.coding, "plan", plan)
    cat = await svc.call(tok, "get_coding_catalog", {})
    assert cat["status"] == "uitgevoerd" and data(cat)["catalogus"]["functions"]
    for byte in (166, 88, 108, 12):
        res = await svc.call(tok, "plan_coding", {"ecu": "bcm", "did": "F101", "changes": [{"byte": byte, "or": 1}]})
        assert res["status"] == "geweigerd", byte
    assert planned == []
    res = await svc.call(tok, "apply_coding", {"plan_id": "abc1", "confirm": True})
    assert res["status"] == "geweigerd"


async def test_send_learned_goes_through_the_sessions_public_method(session, agent):
    """Session.learned_send refreshes speed/voltage read-only, then asks LearnedStore (-> Guard)."""
    svc, tok = agent
    assert svc.api.has("learned_send")
    svc.set_level(3)
    item = session.learned.add_action("Licht", [{"id": 0x3F1, "bus": 0, "x": False, "d": "01", "delay_ms": 0}], [], 10)
    res = await svc.call(tok, "send_learned_action", {"id": item["id"]})
    assert res["status"] == "geweigerd"                              # not allowed to send / untested: the Guard answered


async def test_activity_and_state_are_visible(session, agent):
    svc, tok = agent
    await svc.call(tok, "get_state", {})
    st = (await svc.call(tok, "get_state", {}))
    assert json.dumps(data(st)).count("allow_send") == 1 and "AA:BB" not in json.dumps(data(st))
    assert svc.activity(2)[0]["tool"] == "get_state"
