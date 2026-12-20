import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
from autocan.service.tools_routes import add_routes

TOKEN = "t-123"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}


@pytest.fixture
async def cl(home, session):
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    add_routes(app, session)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.sess = session
        yield c


HUMAN = [("POST", "/api/v6/learn/tap/start", {"bus": 0, "tool_nl": "x", "label_nl": "y"}), ("POST", "/api/v6/learn/tap/mark", {"label_nl": "x"}),
         ("POST", "/api/v6/learn/tap/stop", {}), ("POST", "/api/v6/learn/drafts/abc/confirm", {}), ("DELETE", "/api/v6/learn/recipes/abc", None),
         ("POST", "/api/v6/replace/plans/abc/apply", {}), ("POST", "/api/v6/replace/plans/abc/undo", {}),
         ("POST", "/api/v6/report/start", {"label": "x"}), ("POST", "/api/v6/report/abc/finish", {}),
         ("PUT", "/api/v6/displays/abc", {}), ("DELETE", "/api/v6/displays/abc", None)]


@pytest.mark.parametrize("method,path,body", HUMAN)
async def test_human_only_routes_403(cl, method, path, body):
    r = await cl.request(method, path, json=body) if body is not None else await cl.request(method, path)
    assert r.status == 403
    r = await cl.request(method, path, json=body, headers={UI_HEADER: TOKEN, "Authorization": "Bearer x"}) if body is not None else \
        await cl.request(method, path, headers={UI_HEADER: TOKEN, "Authorization": "Bearer x"})
    assert r.status == 403           # een agent met geldig token telt niet als mens


async def test_flow_over_http(cl):
    r = await cl.post("/api/v6/learn/tap/start", json={"bus": 0, "tool_nl": "AlfaOBD", "label_nl": "t"}, headers=UI)
    assert r.status == 200 and (await r.json())["active"]
    assert (await (await cl.get("/api/v6/learn/tap/status")).json())["active"]
    r = await cl.post("/api/v6/learn/tap/stop", json={}, headers=UI)
    tid = (await r.json())["trace_id"]
    assert (await (await cl.get(f"/api/v6/learn/traces/{tid}")).json())["id"] == tid
    assert (await (await cl.get("/api/v6/learn/traces")).json())["items"]
    disp = {"name": "N", "rate_hz": 2, "layout": "tabel", "channels": [{"id": "c1", "source": "signal", "signal_key": "speed", "label_nl": "v"}]}
    assert (await cl.put("/api/v6/displays/d1", json=disp, headers=UI)).status == 200
    assert (await (await cl.get("/api/v6/displays")).json())["items"][0]["id"] == "d1"
    assert (await cl.put("/api/v6/displays/d2", json={**disp, "rate_hz": 99}, headers=UI)).status == 400
    r = await cl.post("/api/v6/report/start", json={"label": "Klacht"}, headers=UI)
    rid = (await r.json())["id"]
    r = await cl.get(f"/api/v6/report/{rid}.html")
    assert r.status == 200 and r.content_type == "text/html" and "Klacht" in await r.text()
    assert (await cl.get(f"/api/v6/report/{rid}")).status == 200
    r = await cl.get("/api/v6/replace/candidates")
    assert r.status == 200
