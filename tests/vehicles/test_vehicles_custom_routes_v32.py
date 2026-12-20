"""C1/E4 over HTTP: the editor fields (header, reply id, init), export with a visible file name, WiCAN import with plain messages."""
import csv
import io
import json
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import AdapterError
from autocan.session.errors import BadRequest, NotFound
from autocan.session.jobs import JobRunner
from autocan.session.signals import SignalBus
from autocan.vehicles.routes import add_routes
from vehicles_fakes import FakeAdapter


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except NotFound as e:
        return web.json_response({"error": str(e), "code": "bad_request"}, status=404)
    except BadRequest as e:
        return web.json_response({"error": str(e), "code": "bad_request"}, status=400)
    except AdapterError as e:
        return web.json_response({"error": str(e), "code": "internal"}, status=409)


@pytest.fixture
async def env(tmp_path):
    ad = FakeAdapter({})
    s = SimpleNamespace(home=tmp_path, bus=SignalBus(), vehicle=None, adapter=ad, conn=SimpleNamespace(connected_adapter=lambda: ad),
                        sgw=SimpleNamespace(status=lambda: {"effective": "onbekend"}), jobs=JobRunner(lambda j: None),
                        agg=SimpleNamespace(table=lambda: []), mark_state=lambda: None)
    app = web.Application(middlewares=[errors])
    add_routes(app, s)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c


def upload(name, data):
    fd = FormData()
    fd.add_field("file", data, filename=name)
    return fd


async def test_editor_fields_header_reply_id_and_init_are_stored_and_checked(env):
    body = {"name": "Laadniveau", "header": "6B4", "rax": "694", "init": "ATSH6B4;ATCRA694;ATSP6", "command": "22A1B2",
            "expression": "[B4:B5]/512", "unit": "%"}
    r = await env.post("/api/custom-pids", json=body)
    j = await r.json()
    assert r.status == 200 and j["added"][0]["rax"] == "694" and j["added"][0]["init"].startswith("ATSH6B4")
    # a second formula on the same answer: one request, two values
    r2 = await env.post("/api/custom-pids", json={**body, "name": "Temperatuur", "expression": "B3-40", "unit": "°C"})
    assert r2.status == 200
    prof = await (await env.get("/api/vehicle/values?q=laad")).json()
    two = await (await env.get("/api/vehicle/values")).json()
    cmds = {i["command"] for i in two["items"] if i["key"].startswith("mfr.cp_")}
    assert len([i for i in two["items"] if i["key"].startswith("mfr.cp_")]) == 2 and cmds == {"6B4.694.22A1B2"}
    assert prof["total"] == 1
    for bad in ({"init": "22F190"}, {"rax": "12"}, {"header": "", "init": "ATSP6", "rax": ""}):
        r = await env.post("/api/custom-pids", json={**body, "name": "Slecht", **bad})
        assert r.status == 400 and (await r.json())["error"], bad
    # editing keeps the new fields and refuses a request in the init
    pid_id = j["added"][0]["id"]
    assert (await env.put(f"/api/custom-pids/{pid_id}", json={"rax": "695"})).status == 200
    assert (await env.put(f"/api/custom-pids/{pid_id}", json={"init": "2E0001"})).status == 400
    assert (await env.put(f"/api/custom-pids/{pid_id}", json={"id": "x", "evil": 1})).status == 200
    lst = (await (await env.get("/api/custom-pids")).json())["pids"]
    assert next(p for p in lst if p["id"] == pid_id)["rax"] == "695" and all("evil" not in p for p in lst)


async def test_wican_profile_import_over_http_with_notes_and_plain_refusals(env):
    prof = {"car_model": "Test", "init": "ATSP6;ATSH79B;", "pids": [
        {"pid": "22A1B21", "pid_init": "ATSH6B4;ATCRA694;", "parameters": {"EEN": "[B4:B5]/512", "TWEE": "B3-40"}},
        {"pid": "2E0001", "pid_init": "ATSH6B4;", "parameters": {"SCHRIJF": "A"}}]}
    r = await env.post("/api/custom-pids/import", data=upload("p.json", json.dumps(prof).encode()))
    j = await r.json()
    assert r.status == 200 and j["format"] == "wican-profiel" and j["added"] == 2
    assert j["skipped"][0]["name"] == "SCHRIJF" and "alleen met 01, 21 en 22" in j["skipped"][0]["reason"]
    assert any("niet vast" in n for n in j["notes"])
    bad = await env.post("/api/custom-pids/import", data=upload("p.json", b'{"hallo": 1}'))
    assert bad.status == 400 and "geen bekend formaat" in (await bad.json())["error"]


async def test_export_buttons_give_files_and_say_what_was_left_out(env):
    empty = await env.get("/api/custom-pids/export?format=torque")
    assert empty.status == 400 and "nog geen eigen waarden" in (await empty.json())["error"]
    for body in ({"name": "ATF", "header": "7E1", "command": "2204FE", "expression": "A-40", "unit": "C", "min": -40, "max": 215},
                 {"name": "Laadniveau", "header": "6B4", "rax": "694", "command": "22A1B2", "expression": "[B4:B5]/512", "unit": "%"}):
        assert (await env.post("/api/custom-pids", json=body)).status == 200
    t = await env.get("/api/custom-pids/export?format=torque")
    text = await t.text()
    assert t.status == 200 and t.headers["Content-Type"].startswith("text/csv")
    assert t.headers["Content-Disposition"].startswith('attachment; filename="autocan-eigen-waarden-') and ".csv" in t.headers["Content-Disposition"]
    assert t.headers["X-Exported"] == "1" and t.headers["X-Skipped"] == "1" and unquote(t.headers["X-Skipped-Names"]) == "Laadniveau"
    rows = list(csv.reader(io.StringIO(text)))
    assert len(rows) == 2 and rows[1][:4] == ["ATF", "ATF", "2204FE", "A-40"]
    a = await env.get("/api/custom-pids/export?format=autocan")
    data = json.loads(await a.text())
    assert a.status == 200 and a.headers["Content-Type"].startswith("application/json") and a.headers["X-Skipped"] == "0"
    assert data["format"] == "autocan-custom-pids" and len(data["pids"]) == 2 and data["pids"][1]["rax"] == "694"
    # what was exported can be imported again (on a clean store: same two values)
    for p in (await (await env.get("/api/custom-pids")).json())["pids"]:
        await env.delete(f"/api/custom-pids/{p['id']}")
    back = await (await env.post("/api/custom-pids/import", data=upload("e.json", json.dumps(data).encode()))).json()
    assert back["format"] == "autocan-eigen-waarden" and back["added"] == 2 and not back["skipped"]
    assert (await env.get("/api/custom-pids/export?format=pdf")).status == 400
