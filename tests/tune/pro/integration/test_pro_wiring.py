"""v5 integration (docs/V5.md): every pro area is wired into the real app, the server's second fence keeps human-only pro
routes for the UI, and the two new v4.2 request kinds (mapfind_save, checksum_fix) go through request -> human approval.
Synthetic images only; nothing touches a real car."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, make_app
from autocan.tune.pro.wiring import AREAS
from autocan.tune.routes import TUNE_KEY

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mapfind"))
from mapfind_fixture import MAP_U16, build  # noqa: E402

AGENT = {"Authorization": "Bearer agent-token"}


@pytest.fixture
async def client(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(h))
    (h / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    from autocan.tune import checksum as ck
    from autocan.tune.pro import checksums
    before = {p.name for p in checksums.PLUGINS if ck.get(p.name) is p}
    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c
    for p in checksums.PLUGINS:                  # keep the global registry as other test folders expect it
        if p.name not in before and ck.get(p.name) is p:
            ck.unregister(p.name)


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


async def j(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:600])
    return json.loads(body) if body and resp.content_type == "application/json" else body


async def test_every_pro_area_is_wired_and_answers(client):
    c = client
    mgr = c.server.app[TUNE_KEY]
    assert set(mgr.pro) == {k for k, _ in AREAS} and all(v is not None for v in mgr.pro.values()), mgr.pro
    for path in ("/api/tune/pro/firsttest/status", "/api/tune/checksums", "/api/tune/formats", "/api/tune/pro/sensors",
                 "/api/tune/pro/dyno/runs", "/api/tune/pro/dyno/sheets", "/api/tune/pro/discover/status",
                 "/api/tune/pro/discover/proposals"):
        await j(await c.get(path, headers=AGENT))
    # unknown paths under the pro prefix still end in the JSON 404 catch-all (registered after the pro routes)
    await j(await c.get("/api/tune/pro/nope", headers=AGENT), 404)


async def test_workshop_is_the_humans_and_the_history_is_not(client):
    c = client
    await j(await c.get("/api/tune/workshop/customers", headers=AGENT), 403)
    await j(await c.get("/api/tune/workshop/customers", headers=ui(c)))
    cust = await j(await c.post("/api/tune/workshop/customers", json={"name": "Test Klant"}, headers=ui(c)))
    veh = await j(await c.post("/api/tune/workshop/vehicles", json={"customer_id": cust["id"], "make": "Demo"}, headers=ui(c)))
    hist = await j(await c.get(f"/api/tune/workshop/vehicles/{veh['id']}/history", headers=AGENT))
    assert "Test Klant" not in json.dumps(hist)


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/tune/checksums/fix"), ("POST", "/api/tune/pro/mapfind/save"), ("POST", "/api/tune/formats/merge"),
    ("PUT", "/api/tune/pro/sensors"), ("POST", "/api/tune/pro/sensors/start"),
    ("DELETE", "/api/tune/pro/dyno/runs/0000000000"),
    ("POST", "/api/tune/pro/discover/proposals/pr_000000000000/confirm"),
    ("POST", "/api/tune/pro/discover/requests/rq_000000000000/approve"),
    ("POST", "/api/tune/pro/firsttest/runs/ft_000000000000/save"),
])
async def test_server_fence_refuses_agents_on_human_only_pro_routes(client, method, path):
    r = await client.request(method, path, json={}, headers=AGENT)
    body = await j(r, 403)
    assert body["code"] == "blocked" and "mens" in body["error"]


def _found_map(items) -> str:
    return next(i["id"] for i in items if i.get("x_axis") and i["x_axis"]["address"] == MAP_U16)


async def test_mapfind_save_is_requested_by_the_agent_and_done_by_the_human(client):
    c = client
    mgr = c.server.app[TUNE_KEY]
    img = mgr.import_image(build(), "origineel")["id"]
    scan = await j(await c.post("/api/tune/pro/mapfind/scan", json={"image": img}, headers=AGENT))
    mid = _found_map(scan["items"])
    defs_before = len(mgr.list_defs()["items"] if isinstance(mgr.list_defs(), dict) else mgr.list_defs())
    req = await j(await c.post("/api/tune/requests", json={
        "kind": "mapfind_save", "reason": "Gevonden koppelkaart bewaren om te bekijken.",
        "params": {"image": img, "name": "Gevonden", "maps": [{"id": mid, "name": "Kaart A", "role": "torque_limit"}]}},
        headers=AGENT))
    rec = req["request"]
    assert rec["state"] == "wacht" and rec["kind"] == "mapfind_save"
    assert "role" not in json.dumps(rec["params"]), "an agent never sets a role through mapfind_save"
    assert rec["check"]["tables"] == ["Kaart A"]
    # the agent cannot approve its own request; the human can
    await j(await c.post(f"/api/tune/requests/{rec['id']}/approve", json={"confirm": True}, headers=AGENT), 403)
    done = await j(await c.post(f"/api/tune/requests/{rec['id']}/approve", json={"confirm": True}, headers=ui(c)))
    assert done["state"] == "uitgevoerd" and done["result"]["def"]["id"]
    defs = mgr.list_defs()
    items = defs["items"] if isinstance(defs, dict) else defs
    assert len(items) == defs_before + 1


async def test_mapfind_save_refuses_a_forbidden_name(client):
    c = client
    mgr = c.server.app[TUNE_KEY]
    img = mgr.import_image(build(), "origineel")["id"]
    scan = await j(await c.post("/api/tune/pro/mapfind/scan", json={"image": img}, headers=AGENT))
    r = await c.post("/api/tune/requests", json={
        "kind": "mapfind_save", "reason": "Dit mag nooit bewaard worden als tabel.",
        "params": {"image": img, "maps": [{"id": _found_map(scan["items"]), "name": "Kilometerstand"}]}}, headers=AGENT)
    assert r.status in (400, 403), await r.text()


async def test_checksum_fix_request_needs_a_plugin_that_can_fix(client):
    c = client
    mgr = c.server.app[TUNE_KEY]
    img = mgr.import_image(build(), "zonder familie")["id"]
    body = await j(await c.post("/api/tune/requests", json={
        "kind": "checksum_fix", "reason": "Checksums corrigeren na de wijziging.", "params": {"image": img}}, headers=AGENT), 400)
    assert "niet corrigeren" in body["error"]
    await j(await c.post("/api/tune/requests", json={
        "kind": "checksum_fix", "reason": "Checksums corrigeren na de wijziging.", "params": {"image": img, "serial": "x"}},
        headers=AGENT), 400)


async def test_agent_tools_reach_pro_reads_over_the_loopback_routes(client):
    """The tool table points at routes that exist: every pro tool's GET path answers (not the 404 catch-all)."""
    from autocan.agent.tooldefs import TOOLS
    c = client
    for t in TOOLS:
        if t.route is None or t.route.method != "GET" or not t.route.path.startswith("/api/tune/pro/") or t.route.path_args:
            continue
        r = await c.get(t.route.path, headers=AGENT)
        assert (await r.json()).get("error") != "Niet gevonden.", t.name          # h_api_404: the catch-all
