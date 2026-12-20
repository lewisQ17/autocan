"""HTTP layer of the script library with the real engine, real error middleware, multipart and raw uploads."""
import io
import zipfile
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from autocan.script import packs
from autocan.script.routes import LIBRARY_KEY, add_routes
from autocan.server.app import error_mw
from lib_helpers import SIMPLE, make_engine, zip_bytes
from autocan.session.signals import SignalBus


class _Learned:
    def list(self):
        return [{"kind": "actie", "slug": "spiegels_omlaag", "tested": True}, {"kind": "actie", "slug": "spiegels_terug", "tested": True}]


async def make_client(connected=True):
    engine = make_engine()
    bus = engine.bus
    if connected:
        for key, v in (("speed", 0), ("rpm", 800), ("coolant_temp", 85), ("ecu_voltage", 14.0)):
            bus.publish(key, v)
    import time
    session = SimpleNamespace(scripts=engine, bus=bus, learned=_Learned(),
                              vehicle={"ecus": [{"supported_pids": [0x05, 0x0C, 0x0D, 0x42]}]} if connected else None,
                              vehicle_profile=lambda: {"make": "Alfa Romeo", "model": "Giulia", "year": 2018, "engine": "2.0 turbo benzine"} if connected else None,
                              conn=SimpleNamespace(connected_adapter=lambda: object() if connected else None))
    app = web.Application(middlewares=[error_mw])
    mgr = add_routes(app, session)
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, engine, mgr


@pytest.fixture
async def client():
    c, engine, mgr = await make_client()
    yield c, engine
    await c.close()


async def test_library_list_filters_and_verdicts(client):
    c, _ = client
    r = await c.get("/api/scripts/library")
    assert r.status == 200
    data = await r.json()
    assert len(data["items"]) >= 40 and data["car"]["make"] == "Alfa Romeo" and data["evidence"]["supported_list_known"]
    by = {i["id"]: i for i in data["items"]}
    assert by["motor-te-warm"]["compatible"] == "ja"
    assert by["olietemperatuur-bewaken"]["compatible"] == "nee"               # the car's PID list lacks the oil temperature
    assert by["spiegels-omlaag-bij-achteruit"]["compatible"] == "deels"       # actions are learned, but `achteruit` is not seen
    assert "geleerd.achteruit" in by["spiegels-omlaag-bij-achteruit"]["why"]
    r2 = await c.get("/api/scripts/library?category=accu&compatible=ja")
    assert {i["category"] for i in (await r2.json())["items"]} == {"accu"}
    assert (await c.get("/api/scripts/library?compatible=misschien")).status == 400


async def test_library_item_install_and_installed_flag(client):
    c, engine = client
    r = await c.get("/api/scripts/library/lang-stationair")
    assert r.status == 200 and (await r.json())["installed"] is False
    r = await c.post("/api/scripts/library/lang-stationair/install")
    body = await r.json()
    assert r.status == 200 and body["ok"] and body["enabled"] is False
    assert (await (await c.get("/api/scripts/library/lang-stationair")).json())["installed"] is True
    assert len(engine.store.ids()) == 1
    assert (await c.get("/api/scripts/library/bestaat-niet")).status == 404
    assert (await c.post("/api/scripts/library/bestaat-niet/install")).status == 404


async def test_check_endpoint(client):
    c, _ = client
    r = await c.post("/api/scripts/check", json={"text": SIMPLE.format(name="x")})
    body = await r.json()
    assert r.status == 200 and body["valid"] and body["compatible"] == "ja"
    r = await c.post("/api/scripts/check", json={"text": "als x >"})
    assert (await r.json())["valid"] is False
    assert (await c.post("/api/scripts/check", json={})).status == 400


def multipart(name, data, field="file"):
    form = FormData()
    form.add_field(field, data, filename=name, content_type="application/octet-stream")
    return form


async def test_upload_multipart_script_and_zip(client):
    c, engine = client
    r = await c.post("/api/scripts/upload", data=multipart("a.script", SIMPLE.format(name="Via upload").encode()))
    body = await r.json()
    assert r.status == 200 and body["installed"] == 1 and body["results"][0]["status"] == "geinstalleerd"
    z = zip_bytes({"x.script": SIMPLE.format(name="Eerste"), "y.script": SIMPLE.format(name="Tweede")})
    body = await (await c.post("/api/scripts/upload", data=multipart("pack.zip", z))).json()
    assert body["installed"] == 2 and body["kind"] == "zip" and len(engine.store.ids()) == 3


async def test_upload_raw_body(client):
    c, engine = client
    r = await c.post("/api/scripts/upload?filename=raw.script", data=SIMPLE.format(name="Raw").encode(),
                     headers={"Content-Type": "application/octet-stream"})
    assert r.status == 200 and (await r.json())["installed"] == 1


async def test_upload_refusals_are_400_in_dutch(client):
    c, engine = client
    r = await c.post("/api/scripts/upload", data=multipart("evil.zip", zip_bytes({"../x.script": SIMPLE.format(name="K")})))
    assert r.status == 400 and "niet veilig" in (await r.json())["error"] and engine.store.ids() == []
    r = await c.post("/api/scripts/upload", data=multipart("foto.png", b"\x89PNG"))
    assert r.status == 400 and ".script" in (await r.json())["error"]
    r = await c.post("/api/scripts/upload", data=multipart("leeg.script", b""))
    assert r.status == 400
    with aiohttp.MultipartWriter("form-data") as mp:                  # multipart without any file part
        part = mp.append("geen bestand")
        part.set_content_disposition("form-data", name="note")
        r = await c.post("/api/scripts/upload", data=mp)
    assert r.status == 400 and "veld 'file'" in (await r.json())["error"]
    r = await c.post("/api/scripts/upload", data={"note": "geen bestand"})        # a plain form post is read as script text
    body = await r.json()
    assert r.status == 200 and body["installed"] == 0 and body["results"][0]["status"] == "ongeldig" and engine.store.ids() == []
    r = await c.post("/api/scripts/upload", data=multipart("groot.script", b"#" * (packs.MAX_UPLOAD_BYTES + 10)))
    assert r.status == 400 and "te groot" in (await r.json())["error"]


async def test_export_zip_download(client):
    c, engine = client
    await c.post("/api/scripts/library/ijsgevaar/install")
    await c.post("/api/scripts/library/accu-logboek/install")
    r = await c.get("/api/scripts/export.zip")
    assert r.status == 200 and r.headers["Content-Type"] == "application/zip"
    assert "autocan-scripts.zip" in r.headers["Content-Disposition"] and r.headers["Cache-Control"] == "no-store"
    with zipfile.ZipFile(io.BytesIO(await r.read())) as zf:
        assert len([n for n in zf.namelist() if n.endswith(".script")]) == 2


async def test_routes_work_without_a_connection():
    c, _, _ = await make_client(connected=False)
    try:
        data = await (await c.get("/api/scripts/library")).json()
        assert data["counts"]["ja"] == 0 and data["car"] is None and "geen auto verbonden" in data["evidence"]["note_nl"]
        assert (await c.get("/api/scripts/export.zip")).status == 200
    finally:
        await c.close()


async def test_library_routes_win_over_a_script_id_route_registered_earlier():
    """INTEGRATOR registers these routes before `GET /api/scripts/{id}`. This proves it works in that order (aiohttp also
    prefers plain paths over `{id}` patterns, but the order is the safe contract)."""
    engine = make_engine()
    session = SimpleNamespace(scripts=engine, bus=engine.bus)

    async def h_script(r):
        return web.json_response({"id": r.match_info["id"]})

    app = web.Application(middlewares=[error_mw])
    add_routes(app, session)
    app.router.add_get("/api/scripts/{id}", h_script)
    c = TestClient(TestServer(app))
    await c.start_server()
    try:
        assert "items" in (await (await c.get("/api/scripts/library")).json())
        assert (await c.get("/api/scripts/export.zip")).status == 200
        assert (await (await c.get("/api/scripts/abc")).json()) == {"id": "abc"}
    finally:
        await c.close()
