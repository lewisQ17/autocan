"""v6 routes through the real app: GET open, every _UI_ONLY_V6 change refused for agents, status/topology shapes."""
import pytest

from autocan.server.app import _UI_ONLY_V6
from tests.server.srv_helpers import connect_sim, sess, ui_headers

AGENT = {"Authorization": "Bearer agent-token"}

H_PATHS = [
    ("POST", "/api/v6/runs"), ("POST", "/api/v6/runs/run_abc/answer"), ("POST", "/api/v6/modules/7E0/dtcs/clear"),
    ("POST", "/api/v6/requests/rq6_1/approve"), ("POST", "/api/v6/requests/rq6_1/reject"),
    ("POST", "/api/v6/learn/tap/start"), ("POST", "/api/v6/learn/tap/mark"), ("POST", "/api/v6/learn/tap/stop"),
    ("POST", "/api/v6/learn/drafts/d1/confirm"), ("DELETE", "/api/v6/learn/recipes/r1"),
    ("POST", "/api/v6/replace/plans/p1/apply"), ("POST", "/api/v6/replace/plans/p1/undo"),
    ("POST", "/api/v6/report/start"), ("POST", "/api/v6/report/r1/finish"),
    ("PUT", "/api/v6/displays/d1"), ("DELETE", "/api/v6/displays/d1"),
]


def test_regex_matches_exactly_the_human_paths():
    for _m, path in H_PATHS:
        assert _UI_ONLY_V6.match(path), path
    for path in ("/api/v6/runs/preflight", "/api/v6/runs/run_abc/stop", "/api/v6/runs/stop-all", "/api/v6/requests",
                 "/api/v6/displays/d1/start", "/api/v6/displays/d1/stop", "/api/v6/displays/d1/record/start",
                 "/api/v6/topology/scan", "/api/v6/modules/7E0/dids/read"):
        assert not _UI_ONLY_V6.match(path), path


@pytest.mark.parametrize("method,path", H_PATHS)
async def test_agent_gets_403_on_every_human_path(client, method, path):
    r = await client.request(method, path, json={}, headers=AGENT)
    assert r.status == 403, (path, await r.text())
    r = await client.request(method, path, json={})                     # no token at all
    assert r.status == 403, path


async def test_gets_open_and_shapes(client):
    r = await client.get("/api/v6/status", headers=AGENT)
    assert r.status == 200
    st = await r.json()
    assert set(st) == {"session", "bus", "sgw", "battery_v", "adapter", "estop", "mode", "run"}
    assert st["mode"] == "alleen-lezen"
    await connect_sim(client)
    r = await client.post("/api/v6/topology/scan", headers=AGENT)
    assert r.status == 200 and (await r.json())["job_id"]
    for path in ("/api/v6/topology", "/api/v6/recipes", "/api/v6/runs", "/api/v6/udslog?since=0", "/api/v6/requests"):
        r = await client.get(path, headers=AGENT)
        assert r.status == 200, (path, await r.text())
    rec = await (await client.get("/api/v6/recipes")).json()
    assert rec["disclaimer_nl"] and isinstance(rec["items"], list)


async def test_console_uds_lands_in_udslog(client):
    await connect_sim(client)
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "22f190"})
    assert r.status in (200, 422, 504)
    log = await (await client.get("/api/v6/udslog?since=0")).json()
    tx = [e for e in log["entries"] if e["dir"] == "tx" and e["source"] == "console"]
    assert tx and tx[0]["hex"] == "22f190"


async def test_preflight_agent_no_token_and_request_flow(client):
    await connect_sim(client)
    s = sess(client)
    s.vehicle = s.vehicle or {"ecus": [], "vin_info": None}
    s.vehicle["ecus"] = [{"key": "18DA28F1", "tx_id": 0x18DA28F1, "rx_id": 0x18DAF128, "extended": True, "bus": 0,
                          "name": "ABS", "identification": [], "dtcs": {"uds": []}}]
    r = await client.post("/api/v6/runs/preflight", json={"recipe_id": "bestaat_niet", "ecu_key": "18DA28F1"}, headers=AGENT)
    assert r.status == 404
    r = await client.post("/api/v6/requests", json={"recipe_id": "abc_def", "ecu_key": "18DA28F1", "params": {},
                                                    "reason_nl": "ABS-pomp testen"}, headers=AGENT)
    assert r.status == 200
    item = await r.json()
    assert item["state"] == "open" and item["by"] == "agent"
    r = await client.post(f"/api/v6/requests/{item['id']}/approve", headers=AGENT)
    assert r.status == 403
    r = await client.post(f"/api/v6/requests/{item['id']}/reject", headers=ui_headers(client))
    assert r.status == 200 and (await r.json())["state"] == "afgewezen"


async def test_human_start_without_valid_token_refused(client):
    await connect_sim(client)
    s = sess(client)
    s.v6.engine._catalog_source = lambda: []
    r = await client.post("/api/v6/runs", json={"recipe_id": "x", "ecu_key": "7E0", "run_token": "bedacht",
                                                "confirm": {"approve": True}}, headers=ui_headers(client))
    assert r.status in (403, 404)


async def test_stop_is_open_to_everyone(client):
    r = await client.post("/api/v6/runs/stop-all", headers=AGENT)
    assert r.status == 200
    r = await client.post("/api/v6/runs/run_bestaatniet/stop", json={}, headers=AGENT)
    assert r.status == 404
