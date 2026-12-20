"""The HTTP door end to end on a real aiohttp server (with the app's own guard middleware)."""
import json

import pytest

from autocan.agent.tooldefs import TOOLS

from .conftest import UI_TOKEN
from .fakes import VIN


async def test_status_log_tools_are_readable_without_secrets(door):
    st = await (await door.c.get("/api/agent/status")).json()
    assert st["level"] == 1 and st["tokens"][0]["name"] == "Test-agent"
    assert door.token not in json.dumps(st) and "hash" not in json.dumps(st)
    assert str(door.c.server.port) in st["mcp"]["command"]
    tools = await (await door.c.get("/api/agent/tools")).json()
    assert len(tools["tools"]) == len(TOOLS) and tools["level"] == 1
    await door.call("get_estop")
    log = await (await door.c.get("/api/agent/log?n=5")).json()
    assert log["items"][0]["tool"] == "get_estop"
    assert (await door.c.get("/api/agent/log?n=x")).status == 400


async def test_guide_is_markdown_generated_from_the_tools(door):
    r = await door.c.get("/api/agent/guide")
    assert r.status == 200 and r.content_type == "text/markdown"
    text = await r.text()
    for t in TOOLS:
        assert f"`{t.name}`" in text, t.name
    for word in ("niveau", "voorstel", "veiligheidscontrole", "nog op geen enkele echte auto", "autocan_data"):
        assert word.lower() in text.lower(), word
    assert "| 1 (nu) |" in text


async def test_call_returns_the_documented_shape(door):
    status, body = await door.call("get_vehicle")
    assert status == 200
    assert set(body) >= {"tool", "ok", "status", "level", "data", "content", "proposal", "is_error", "untrusted"}
    assert VIN not in json.dumps(body)
    assert body["content"].startswith("<autocan_data ")


async def test_status_codes_follow_the_outcome(door, session):
    assert (await door.call("get_state"))[0] == 200
    assert (await door.call("start_scan"))[0] == 202                    # above level
    assert (await door.call("nope"))[0] == 400
    assert (await door.call("read_uds", {"tx_id": "7E0", "data": "2EF19001"}))[0] == 403
    async def down(*a):
        from autocan.core.model import NotConnected
        raise NotConnected("Geen adapter.")
    session.dtc_read = down
    status, body = await door.call("get_dtcs", {"refresh": True})
    assert status == 422 and body["data"]["fout"] == "Geen adapter."
    door.svc.set_level(0)
    assert (await door.call("get_state"))[0] == 403


async def test_rate_limit_is_429_with_retry_after(door):
    from autocan.agent import service as sv
    for _ in range(sv.RATE_MAX):
        await door.call("get_estop")
    r = await door.agent("POST", "/api/agent/call", json={"tool": "get_estop", "args": {}})
    assert r.status == 429 and r.headers["Retry-After"]


async def test_module_tools_go_through_their_endpoints(door):
    s, b = await door.call("get_vehicle_profile")
    assert s == 200 and b["data"]["model"] == "Giulia"
    s, b = await door.call("get_dtc_advice", {"code": "P0420"})
    assert s == 200 and b["data"] == {"drive": "voorzichtig", "why": "P0420"}
    s, b = await door.call("decode_export_dbc")
    assert s == 200 and b["data"]["text"].startswith("VERSION") and b["data"]["afgekapt"] is False
    s, b = await door.call("list_custom_pids")
    assert s == 200 and b["data"] == {"items": []}


async def test_module_write_tool_is_a_proposal_at_level_1_and_runs_at_level_2(door):
    s, b = await door.call("add_custom_pid", {"naam": "test", "expressie": "A*2"})
    assert s == 202
    door.svc.set_level(2)
    s, b = await door.call("add_custom_pid", {"naam": "test", "expressie": "A*2"})
    assert s == 200 and b["data"] == {"got": {"naam": "test", "expressie": "A*2"}}


async def test_a_missing_module_says_so_in_dutch(door, svc):
    s, b = await door.call("get_mode06")                               # the fake app has no such route
    assert s == 422 and "niet" in b["data"]["fout"].lower()


async def test_openapi_is_generated_from_real_routes_and_tool_schemas(door):
    doc = await (await door.c.get("/api/openapi.json")).json()
    assert doc["openapi"].startswith("3.1")
    paths = doc["paths"]
    assert "/api/agent/call" in paths and "/api/agent/status" in paths and "/api/openapi.json" in paths
    for t in TOOLS:
        op = paths[f"/api/agent/tools/{t.name}"]["post"]
        assert op["operationId"] == t.name and op["x-min-level"] == t.level
        assert op["requestBody"]["content"]["application/json"]["schema"] == t.schema
        assert op["security"] == [{"bearerAuth": []}]
    level = paths["/api/agent/level"]["put"]
    assert level["x-ui-only"] is True and "security" not in level
    assert doc["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    assert doc["x-tool-count"] == len(TOOLS)


def test_openapi_leaves_out_routes_that_are_not_registered():
    from aiohttp import web

    from autocan.agent.openapi import build_openapi
    app = web.Application()

    async def h(_r):
        return web.Response()
    app.router.add_get("/api/agent/status", h)
    doc = build_openapi(app)
    assert list(doc["paths"]) == ["/api/agent/status"]                  # no call route, no per-tool paths


async def test_approve_flow_over_http_runs_the_stored_call_as_the_human(door, session):
    s, b = await door.call("clear_dtcs", {"confirm": True})
    assert s == 202
    pid = b["proposal"]["id"]
    items = (await (await door.c.get("/api/agent/proposals")).json())["items"]
    assert items[0]["id"] == pid and items[0]["state"] == "wacht"
    r = await door.ui("POST", f"/api/agent/proposals/{pid}/approve", json={})
    assert r.status == 400                                              # confirm missing
    r = await door.ui("POST", f"/api/agent/proposals/{pid}/approve", json={"confirm": True})
    out = await r.json()
    assert r.status == 200 and out["state"] == "goedgekeurd"
    assert session.calls[-1] == ("dtc_clear", ({"confirm": True},), {})
    r = await door.ui("POST", f"/api/agent/proposals/{pid}/reject")
    assert r.status == 403                                              # already handled


async def test_reject_over_http(door, session):
    _, b = await door.call("clear_dtcs", {"confirm": True})
    r = await door.ui("POST", f"/api/agent/proposals/{b['proposal']['id']}/reject")
    assert (await r.json())["state"] == "afgewezen" and session.calls == []


async def test_token_creation_shows_the_secret_once(door):
    r = await door.ui("POST", "/api/agent/tokens", json={"name": "Mijn agent"})
    made = await r.json()
    assert made["token"].startswith("acan_")
    st = await (await door.c.get("/api/agent/status")).json()
    assert made["token"] not in json.dumps(st) and any(t["name"] == "Mijn agent" for t in st["tokens"])
    assert (await door.agent("POST", "/api/agent/call", token=made["token"], json={"tool": "get_estop"})).status == 200
    assert (await door.ui("POST", "/api/agent/tokens", json={})).status == 400


async def test_level_put_validates(door):
    for bad in ({"level": 9}, {"level": "2"}, {"level": True}, {}, {"level": 2, "share_vin": "ja"}):
        r = await door.ui("PUT", "/api/agent/level", json=bad)
        assert r.status == 400, bad
    assert door.svc.store.level == 1


@pytest.mark.parametrize("tool", ["get_estop", "list_scripts"])
async def test_concurrent_calls_over_http(door, tool):
    import asyncio
    res = await asyncio.gather(*(door.call(tool) for _ in range(10)))
    assert [s for s, _ in res] == [200] * 10
