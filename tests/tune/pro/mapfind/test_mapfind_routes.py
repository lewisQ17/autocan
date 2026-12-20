"""HTTP of the map finder on a small test app (same error middleware and UI-token rule as the real server). The image is
synthetic; nothing touches a real car."""
from __future__ import annotations

import struct

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.tune.manager import TuneManager
from autocan.tune.pro.mapfind_routes import add_routes
from mapfind_fixture import MAP_U16, build, u16_map

TOKEN = "test-ui-token"
AGENT = {"Authorization": "Bearer agent"}


@pytest.fixture
async def ctx(tmp_path):
    mgr = TuneManager(None, home=tmp_path)
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    add_routes(app, None, mgr)
    img = build()
    a = mgr.import_image(img, "origineel")["id"]
    mod = bytearray(img)
    o = MAP_U16 + 28
    mod[o:o + 2] = struct.pack(">H", u16_map(0, 0) + 9)
    b = mgr.import_image(bytes(mod), "aangepast")["id"]
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c, mgr, a, b


def ui(c) -> dict:
    return {"X-AutoCAN-UI": TOKEN, "Origin": str(c.make_url("/")).rstrip("/")}


async def scan(c, image, headers=None):
    r = await c.post("/api/tune/pro/mapfind/scan", json={"image": image}, headers=headers or AGENT)
    assert r.status == 200, await r.text()
    return await r.json()


def map_id(body) -> str:
    return next(i["id"] for i in body["items"] if i["x_axis"] and i["x_axis"]["address"] == MAP_U16)


async def test_agent_can_scan_list_and_preview(ctx):
    c, _mgr, a, _b = ctx
    body = await scan(c, a)
    assert body["summary"]["count"] == body["total"] >= 5
    assert all(i["category"] == "overig" and i["role"] is None for i in body["items"])
    r = await c.get(f"/api/tune/pro/mapfind/candidates?image={a}&confidence=hoog&kind=2d", headers=AGENT)
    lst = await r.json()
    assert lst["items"] and all(i["confidence"] == "hoog" and i["kind"] == "2d" for i in lst["items"])
    r = await c.get(f"/api/tune/pro/mapfind/preview?image={a}&id={map_id(body)}", headers=AGENT)
    assert (await r.json())["raw"][0][0] == u16_map(0, 0)


async def test_candidates_need_a_scan_first(ctx):
    c, _mgr, a, _b = ctx
    r = await c.get(f"/api/tune/pro/mapfind/candidates?image={a}", headers=AGENT)
    assert r.status == 400 and "Zoek eerst" in (await r.json())["error"]


async def test_compare_points_at_the_changed_map(ctx):
    c, _mgr, a, b = ctx
    r = await c.post("/api/tune/pro/mapfind/compare", json={"a": a, "b": b}, headers=AGENT)
    out = await r.json()
    assert r.status == 200, out
    assert len(out["regions"]) == 1 and out["regions"][0]["candidates"]


async def test_agent_export_has_no_role_and_cannot_save(ctx):
    c, mgr, a, _b = ctx
    body = await scan(c, a)
    maps = [{"id": map_id(body), "name": "Kaart A", "role": "torque_limit", "scale": "X*0.1", "unit": "Nm"}]
    r = await c.post("/api/tune/pro/mapfind/export", json={"image": a, "maps": maps}, headers=AGENT)
    out = await r.json()
    assert r.status == 200 and out["definition"]["tables"][0]["role"] is None and out["warnings"]
    r = await c.post("/api/tune/pro/mapfind/save", json={"image": a, "maps": maps}, headers=AGENT)
    assert r.status == 403
    r = await c.post("/api/tune/pro/mapfind/save", json={"image": a, "maps": maps}, headers={"X-AutoCAN-UI": TOKEN})
    assert r.status == 403                     # UI token without our Origin is not enough for a POST
    assert mgr.list_defs()["items"] == []


async def test_human_saves_a_definition_that_reads_like_any_other(ctx):
    c, mgr, a, _b = ctx
    body = await scan(c, a, ui(c))
    maps = [{"id": map_id(body), "name": "Kaart A", "role": "torque_limit", "scale": "X*0.1", "unit": "Nm",
             "x_name": "Toerental", "x_unit": "rpm"}]
    r = await c.post("/api/tune/pro/mapfind/save", json={"image": a, "maps": maps, "name": "Mijn vondst"}, headers=ui(c))
    out = await r.json()
    assert r.status == 200, out
    def_id = out["def"]["id"]
    d = mgr.defs.get(def_id)
    assert d.tables[0].name == "Kaart A" and d.tables[0].role == "torque_limit"


async def test_forbidden_name_is_refused(ctx):
    c, mgr, a, _b = ctx
    body = await scan(c, a, ui(c))
    r = await c.post("/api/tune/pro/mapfind/save", json={"image": a, "maps": [{"id": map_id(body), "name": "Kilometerstand"}]},
                     headers=ui(c))
    assert r.status == 400 and "verboden" in (await r.json())["error"]
    assert mgr.list_defs()["items"] == []
