"""Routes of 'Schrijven met een extern toestel' over the simulator: who() fails closed, human-only parts, read-only check."""
from __future__ import annotations

import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.session import Session
from autocan.tune.manager import TuneManager
from autocan.tune.pro.extwrite_routes import add_routes
from tests.tune.pro.extwrite.test_extwrite import DEF, KEY, SIZE, edited, stock_bytes  # noqa: F401

P = "/api/tune/pro/extwrite"


@pytest.fixture
async def client(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    s = Session()
    await s.start()
    await s.connect({"kind": "simulator", "transport": "virtual", "address": "giulia"})
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    mgr = TuneManager(s, home=home)
    d = mgr.defs.import_def(json.dumps(DEF).encode(), "xw.json")["id"]
    stock = mgr.store.import_image(stock_bytes(), None, "import", "stock")
    mgr.store.mark_stock(stock.id, human=True, ecu_key=KEY)
    xw = add_routes(app, s, mgr)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.mgr, c.xw, c.d, c.stock = mgr, xw, d, stock.id
        c.new = edited(mgr, d, stock.id)
        yield c
    await s.shutdown()


def ui(c):
    return {"X-AutoCAN-UI": "tok", "Origin": str(c.make_url("/")).rstrip("/")}


async def make_job(c):
    r = await c.post(f"{P}/jobs", json={"image": c.new, "def": c.d}, headers=ui(c))
    assert r.status == 200, await r.text()
    return await r.json()


async def test_status_is_open_and_honest(client):
    st = await (await client.get(f"{P}/status")).json()
    assert st["unknown_nl"] and st["after_advice_nl"] and "alleen-lezen" in st["read_only_nl"].lower()


async def test_without_ui_token_the_package_becomes_an_export_request_only(client):
    r = await client.post(f"{P}/request", json={"image": client.new, "def": client.d, "reason": "klaarzetten voor de Autotuner"})
    assert r.status == 200
    body = await r.json()
    assert body["request"]["kind"] == "export" and body["request"]["state"] == "wacht"
    assert (await (await client.get(f"{P}/jobs")).json())["items"] == []


async def test_without_ui_token_jobs_post_is_refused_not_turned_into_a_request(client):
    r = await client.post(f"{P}/jobs", json={"image": client.new, "def": client.d, "reason": "klaarzetten voor de Autotuner"})
    assert r.status in (400, 403)
    assert (await (await client.get(f"{P}/jobs")).json())["items"] == []


async def test_human_flow_package_files_checklist_finish(client):
    c = client
    job = await make_job(c)
    jid = job["id"]
    f = await c.get(f"{P}/jobs/{jid}/files/bin", headers=ui(c))
    assert f.status == 200 and len(await f.read()) == SIZE
    assert (await c.get(f"{P}/jobs/{jid}/files/bin")).status in (400, 403)          # no token: refused
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "Autotuner", "mode": "bench"}
    assert (await c.post(f"{P}/jobs/{jid}/checklist", json=full)).status in (400, 403)
    done = await (await c.post(f"{P}/jobs/{jid}/checklist", json=full, headers=ui(c))).json()
    assert done["checklist_done"] is True
    assert (await c.post(f"{P}/jobs/{jid}/finish", json={})).status in (400, 403)
    fin = await (await c.post(f"{P}/jobs/{jid}/finish", json={}, headers=ui(c))).json()
    assert fin["state"] == "afgerond" and fin["history"]["recorded"] is False and "voertuig" in fin["history"]["reason_nl"]


async def test_finish_refuses_with_an_incomplete_checklist(client):
    jid = (await make_job(client))["id"]
    r = await client.post(f"{P}/jobs/{jid}/finish", json={}, headers=ui(client))
    assert r.status == 400


async def test_agent_view_is_anonymised(client):
    jid = (await make_job(client))["id"]
    v = await (await client.get(f"{P}/jobs/{jid}")).json()
    assert "manifest" not in v and "SER12345" not in json.dumps(v)


async def test_before_after_check_over_the_simulator_is_read_only(client):
    c = client
    jid = (await make_job(c))["id"]
    b = await (await c.post(f"{P}/jobs/{jid}/snapshot/before", json={}, headers=ui(c))).json()
    assert b["before_taken"] is True and b["before"]["simulator"] is True
    sent = set(b["before"]["sent_services_hex"])
    assert sent <= {"01", "02", "03", "07", "09", "0A", "22"} and sent
    a = await (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={}, headers=ui(c))).json()
    states = {r["state"] for r in a["comparison"]["rows"]}
    assert states <= {"gelijk", "veranderd", "niet_uitgelezen"} and "gelijk" in states
    # same car, nothing written: nothing may show up as 'veranderd'
    assert "veranderd" not in states, [r for r in a["comparison"]["rows"] if r["state"] == "veranderd"]


async def test_agent_may_run_the_read_only_check_but_sees_no_serial(client):
    c = client
    jid = (await make_job(c))["id"]
    r = await c.post(f"{P}/jobs/{jid}/snapshot/before", json={})
    assert r.status == 200
    body = await r.json()
    assert body["before_taken"] is True and "before" not in body and "SER12345" not in json.dumps(body)


async def test_agent_after_check_only_once_the_human_is_ready_to_write(client):
    c = client
    jid = (await make_job(c))["id"]
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={})).status == 400        # no 'before' yet
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/before", json={})).status == 200
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={})).status == 400        # checklist not done: not at the write step
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "Autotuner", "mode": "bench"}
    await c.post(f"{P}/jobs/{jid}/checklist", json=full, headers=ui(c))
    a = await c.post(f"{P}/jobs/{jid}/snapshot/after", json={})
    assert a.status == 200
    human = await (await c.get(f"{P}/jobs/{jid}", headers=ui(c))).json()
    assert human["after"]["by"].startswith("agent")                                       # the human sees who measured
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={}, headers=ui(c))).status == 200   # and can re-take it
    human = await (await c.get(f"{P}/jobs/{jid}", headers=ui(c))).json()
    assert human["after"]["by"] == "mens"


async def test_agent_comparison_hides_vin_and_serial_rows(client):
    c = client
    jid = (await make_job(c))["id"]
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "Autotuner", "mode": "bench"}
    await c.post(f"{P}/jobs/{jid}/checklist", json=full, headers=ui(c))
    await c.post(f"{P}/jobs/{jid}/snapshot/before", json={}, headers=ui(c))
    await c.post(f"{P}/jobs/{jid}/snapshot/after", json={}, headers=ui(c))
    agent = await (await c.get(f"{P}/jobs/{jid}")).json()
    rows = {r["key"]: r for r in agent["comparison"]["rows"]}
    assert rows["did:F190"]["before"] is None and rows["did:F190"]["after"] is None and rows["did:F190"]["verborgen"] is True
    assert "state" in rows["did:F190"]
    human = await (await c.get(f"{P}/jobs/{jid}", headers=ui(c))).json()
    assert "verborgen" not in {k for r in human["comparison"]["rows"] for k in r}


async def test_unknown_job_and_phase(client):
    assert (await client.get(f"{P}/jobs/xw_000000000000")).status == 404
    jid = (await make_job(client))["id"]
    assert (await client.post(f"{P}/jobs/{jid}/snapshot/midden", json={}, headers=ui(client))).status == 404


async def test_workshop_history_when_a_vehicle_is_linked(client, tmp_path):
    from autocan.tune.pro.workshop import WorkshopStore
    c = client
    ws = WorkshopStore(c.mgr.home, c.mgr.store)
    cust = ws.customer_create({"name": "Test Klant"})
    veh = ws.vehicle_create({"customer_id": cust["id"], "make": "Alfa Romeo", "model": "Giulia"})
    c.xw._workshop = lambda: ws
    r = await c.post(f"{P}/jobs", json={"image": c.new, "def": c.d, "vehicle_id": veh["id"]}, headers=ui(c))
    job = await r.json()
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "KESS3", "mode": "bench"}
    await c.post(f"{P}/jobs/{job['id']}/checklist", json=full, headers=ui(c))
    fin = await (await c.post(f"{P}/jobs/{job['id']}/finish", json={}, headers=ui(c))).json()
    assert fin["history"]["recorded"] is True
    files = ws.vehicle_get(veh["id"])["files"]
    assert files[-1]["ref"] == c.new and "KESS3" in files[-1]["note"] and files[-1]["label"] == "aangepast"


# ---- review fixes
async def test_agent_status_and_jobs_list_leak_no_serial_or_label(client):
    c = client
    await make_job(c)
    for path in ("status", "jobs"):
        txt = json.dumps(await (await c.get(f"{P}/{path}")).json())
        assert "SER12345" not in txt and "ecu_key" not in txt and "vehicle_id" not in txt, path
    human = json.dumps(await (await c.get(f"{P}/jobs", headers=ui(c))).json())
    assert "SER12345" in human


async def test_snapshot_order_and_finished_guard(client):
    c = client
    jid = (await make_job(c))["id"]
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "Autotuner", "mode": "bench"}
    await c.post(f"{P}/jobs/{jid}/checklist", json=full, headers=ui(c))
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/before", json={})).status == 200
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/before", json={})).status == 400      # agent can't replace baseline
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={}, headers=ui(c))).status == 200
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/before", json={}, headers=ui(c))).status == 400   # not after 'after'
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={})).status == 400       # agent can't overwrite 'after'
    assert (await c.post(f"{P}/jobs/{jid}/finish", json={}, headers=ui(c))).status == 200
    assert (await c.post(f"{P}/jobs/{jid}/snapshot/after", json={}, headers=ui(c))).status == 400   # finished


async def test_finish_is_idempotent(client, tmp_path):
    from autocan.tune.pro.workshop import WorkshopStore
    c = client
    ws = WorkshopStore(c.mgr.home, c.mgr.store)
    veh = ws.vehicle_create({"customer_id": ws.customer_create({"name": "T"})["id"], "make": "A", "model": "G"})
    c.xw._workshop = lambda: ws
    job = await (await c.post(f"{P}/jobs", json={"image": c.new, "def": c.d, "vehicle_id": veh["id"]}, headers=ui(c))).json()
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "KESS3", "mode": "bench"}
    await c.post(f"{P}/jobs/{job['id']}/checklist", json=full, headers=ui(c))
    for _ in range(2):
        r = await c.post(f"{P}/jobs/{job['id']}/finish", json={}, headers=ui(c))
        assert r.status == 200 and (await r.json())["state"] == "afgerond"
    assert len(ws.vehicle_get(veh["id"])["files"]) == 1
