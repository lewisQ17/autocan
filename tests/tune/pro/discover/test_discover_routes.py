"""HTTP surface of signal discovery on a small app with a fake session: human-only confirm, agent requests, bounded probe."""
from __future__ import annotations

import asyncio
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.session.signals import SignalBus
from autocan.tune.pro import discover as dc
from autocan.tune.pro.discover_routes import DISCOVER_KEY, add_routes
from autocan.vehicles.custom_pids import CustomPidStore

from discover_helpers import make_trace


class Job:
    def __init__(self, fn):
        self.id = "job1"
        self.result = None
        self.task = asyncio.create_task(fn(self))

    def update(self, *a, **k): pass
    def note(self, *a): pass
    def to_json(self): return {"id": self.id, "state": "running"}


class Jobs:
    def start(self, kind, fn):
        return Job(fn)


class Guard:
    estop = False

    def is_critical_module(self, ecu):
        return ecu.get("key") == "ecm"


class Veh:
    def __init__(self, p):
        self.customs = CustomPidStore(p)


class Sess:
    def __init__(self, tmp):
        self.bus = SignalBus()
        self.guard = Guard()
        self.jobs = Jobs()
        self.vehicles = Veh(tmp / "c.json")

    def _ecu(self, key):
        if key not in ("ecm", "bcm"):
            from autocan.session.errors import NotFound
            raise NotFound("Deze module is niet gevonden. Doe eerst een scan.")
        return {"key": key, "tx_id": 0x7E0, "rx_id": 0x7E8, "name": "ECM"}

    def _diag(self):
        return object()

    async def _didscan_safety(self):
        return None


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    add_routes(app, Sess(tmp_path), None)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c


HUMAN = {"X-AutoCAN-UI": "tok", "Origin": "http://127.0.0.1"}
AGENT = {"Authorization": "Bearer a", "X-AutoCAN-UI": "tok", "Origin": "http://127.0.0.1"}


async def jj(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:400])
    return json.loads(body)


async def seed(client):
    dm = client.server.app[DISCOVER_KEY]
    tr = make_trace()
    dm.store.save_trace(tr)
    res = await jj(await client.post("/api/tune/pro/discover/analyse", json={"trace": tr["id"], "refs": ["boost", "rpm", "load"]},
                                     headers=AGENT))
    return next(p for p in res["proposals"] if p["did"] == "1A2B")


async def test_status_lists_limits_and_honesty_notes(client):
    st = await jj(await client.get("/api/tune/pro/discover/status"))
    assert st["limits"]["max_window"] == 64 and st["limits"]["max_candidates"] == 8
    assert any("echte auto" in n for n in st["notes"])
    assert st["modules"] == []                                   # no scan yet: the picker says so


async def test_confirm_refused_for_agent_even_with_ui_token(client):
    p = await seed(client)
    r = await client.post(f"/api/tune/pro/discover/proposals/{p['id']}/confirm", json={"confirm": True, "name": "boost_ecm"}, headers=AGENT)
    assert r.status in (400, 403)
    assert (await jj(await client.get("/api/tune/pro/discover/confirmed")))["items"] == []
    r = await client.post(f"/api/tune/pro/discover/proposals/{p['id']}/confirm", json={"confirm": True, "name": "boost_ecm"}, headers=HUMAN)
    out = await jj(r)
    assert out["confirmed"]["did"] == "1A2B"
    ready = await jj(await client.get("/api/tune/pro/discover/confirmed"))
    assert ready["log_dids"][0]["name"] == "boost_ecm"


async def test_agent_requests_human_approves(client):
    p = await seed(client)
    rq = await jj(await client.post(f"/api/tune/pro/discover/proposals/{p['id']}/request",
                                    json={"name": "boost_ecm", "reason": "voor koppelanalyse"}, headers=AGENT))
    assert rq["status"] == "wacht" and rq["by"] == "agent:onbekend"
    r = await client.post(f"/api/tune/pro/discover/requests/{rq['id']}/approve", json={}, headers=AGENT)
    assert r.status in (400, 403)
    out = await jj(await client.post(f"/api/tune/pro/discover/requests/{rq['id']}/approve", json={}, headers=HUMAN))
    assert out["request"]["status"] == "goedgekeurd"


async def test_probe_window_is_capped_and_unknown_module_refused(client):
    r = await client.post("/api/tune/pro/discover/probe", json={"ecu": "ecm", "dids": {"from": "0000", "to": "FFFF"}}, headers=AGENT)
    assert r.status == 400
    r = await client.post("/api/tune/pro/discover/probe", json={"ecu": "nope", "dids": ["1A2B"]}, headers=AGENT)
    assert r.status == 404


async def test_record_start_rejects_bad_input(client):
    for body in ({"ecu": "ecm", "dids": []}, {"ecu": "ecm", "dids": [f"{i:04X}" for i in range(9)]}):
        r = await client.post("/api/tune/pro/discover/record/start", json=body, headers=AGENT)
        assert r.status == 400, body
    # an agent may not record on a critical module at all (v4.2 fixer: safety finding 1)
    r = await client.post("/api/tune/pro/discover/record/start", json={"ecu": "ecm", "dids": ["1A2B"], "per_did_hz": 9},
                          headers=AGENT)
    assert r.status == 403
    assert (await jj(await client.get("/api/tune/pro/discover/record/status")))["active"] is False


async def test_caller_without_any_header_counts_as_agent(client):
    """Security follow-up: who() fails closed: no Authorization header and no UI token is not a human."""
    r = await client.post("/api/tune/pro/discover/record/start", json={"ecu": "ecm", "dids": ["1A2B"]})
    assert r.status == 403


async def test_status_lists_the_modules_of_the_last_scan_for_the_picker(tmp_path, monkeypatch):
    """Audit 2026-12-16 (UI3): the module key comes from a picker fed by the scan, not free text. Critical modules are marked."""
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    s = Sess(tmp_path)
    s.vehicle = {"ecus": [{"key": "ecm", "name": "Motor", "tx_id": 0x7E0}, {"key": "bcm", "name": "Carrosserie", "tx_id": 0x726}]}
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    add_routes(app, s, None)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        st = await jj(await c.get("/api/tune/pro/discover/status"))
    assert st["modules"] == [{"key": "ecm", "name": "Motor", "critical": True}, {"key": "bcm", "name": "Carrosserie", "critical": False}]
