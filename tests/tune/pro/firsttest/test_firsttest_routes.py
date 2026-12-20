"""First-test HTTP routes over the simulator: human-only parts, agents never get GPS or the raw VIN."""
from __future__ import annotations

import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.session import Session
from autocan.tune.manager import TuneManager
from autocan.tune.pro.firsttest_routes import FIRSTTEST_KEY, add_routes

P = "/api/tune/pro/firsttest"
VIN = "ZARPAEBN0R7952024"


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
    ft = add_routes(app, s, mgr)
    ft.limits["idle_s"] = (1, 600, 2)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.ft = ft
        yield c
    await s.shutdown()


def ui(c):
    return {"X-AutoCAN-UI": "tok", "Origin": str(c.make_url("/")).rstrip("/")}


async def run_step(c, rid, step, body=None, headers=None):
    r = await c.post(f"{P}/runs/{rid}/steps/{step}", json=body or {}, headers=headers)
    assert r.status == 200, await r.text()
    await c.ft.wait()


async def test_status_and_full_flow_over_http(client):
    c = client
    st = await (await c.get(f"{P}/status")).json()
    assert [s["id"] for s in st["steps"]][0] == "adapter" and st["connected"] is True and "niet" in " ".join(st["notes_nl"]).lower()
    rid = (await (await c.post(f"{P}/runs", json={"label": "x"})).json())["id"]
    await run_step(c, rid, "ecus")
    await run_step(c, rid, "idle_log", {"seconds": 2})
    run = await (await c.get(f"{P}/runs/{rid}")).json()
    assert run["results"]["ecus"]["status"] == "geslaagd" and run["results"]["idle_log"]["status"] == "geslaagd"
    assert VIN not in str(run)
    rep = await (await c.get(f"{P}/runs/{rid}/report")).json()
    assert VIN not in str(rep) and rep["json"]["simulator"] is True
    md = await c.get(f"{P}/runs/{rid}/report?format=markdown")
    assert md.status == 200 and "text/markdown" in md.headers["Content-Type"] and VIN not in await md.text()
    assert (await c.get(f"{P}/runs")).status == 200
    assert (await c.post(f"{P}/runs/{rid}/steps/nope", json={})).status == 404
    assert (await c.get(f"{P}/runs/ft_000000000000")).status == 404
    assert (await c.post(f"{P}/runs/{rid}/steps/idle_log", json={"seconds": 99999})).status == 400


async def test_save_is_human_only(client):
    c = client
    rid = (await (await c.post(f"{P}/runs", json={})).json())["id"]
    r = await c.post(f"{P}/runs/{rid}/save", json={})
    assert r.status in (400, 403) and "jijzelf" in await r.text()
    r = await c.post(f"{P}/runs/{rid}/save", json={}, headers={**ui(c), "Authorization": "Bearer x"})
    assert r.status in (400, 403)
    r = await c.post(f"{P}/runs/{rid}/save", json={}, headers=ui(c))
    assert r.status == 200 and (await r.json())["redacted"] is True
    assert (await (await c.get(f"{P}/reports")).json())["items"][0]["id"] == rid
    got = await (await c.get(f"{P}/reports/{rid}")).json()
    assert got["json"]["run"] == rid


async def test_gps_only_by_human(client):
    c = client
    r = await (await c.post(f"{P}/runs", json={"include_gps": True}, headers={"Authorization": "Bearer x"})).json()
    assert r["location_opt_in"] is False
    r = await (await c.post(f"{P}/runs", json={"include_gps": True}, headers=ui(c))).json()
    assert r["location_opt_in"] is True
    rep = await (await c.get(f"{P}/runs/{r['id']}/report?gps=1", headers=ui(c))).json()
    assert rep["json"]["location_included"] is True
    rep = await (await c.get(f"{P}/runs/{r['id']}/report?gps=1", headers={"Authorization": "Bearer x"})).json()
    assert rep["json"]["location_included"] is False


async def test_second_step_while_busy_is_refused(client):
    c = client
    rid = (await (await c.post(f"{P}/runs", json={})).json())["id"]
    r = await c.post(f"{P}/runs/{rid}/steps/idle_log", json={"seconds": 2})
    assert r.status == 200
    r2 = await c.post(f"{P}/runs/{rid}/steps/adapter", json={})
    assert r2.status in (409, 400) and "al een stap" in await r2.text()
    await c.post(f"{P}/runs/{rid}/cancel", json={})
    await c.ft.wait()


async def test_mfr_dids_on_critical_module_refused_for_non_human(client):
    """Security follow-up: a caller that is not a verified human (no UI token, no header at all) may not read
    manufacturer DIDs on the engine computer; the same step by the human runs."""
    c = client
    rid = (await (await c.post(f"{P}/runs", json={})).json())["id"]
    await run_step(c, rid, "ecus")
    await run_step(c, rid, "mfr_dids", {"dids": ["F190"]})
    res = (await (await c.get(f"{P}/runs/{rid}")).json())["results"]["mfr_dids"]
    assert res["status"] == "onbekend" and "agent" in " ".join(res.get("evidence", [])).lower() + res.get("summary", "").lower()
    await run_step(c, rid, "mfr_dids", {"dids": ["F190"]}, headers=ui(c))
    res = (await (await c.get(f"{P}/runs/{rid}")).json())["results"]["mfr_dids"]
    assert res["by"] == "mens" and "agent mag geen" not in str(res).lower()
