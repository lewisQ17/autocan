"""HTTP routes of the formats area on a minimal app (the integrator wires them into the real one)."""
from __future__ import annotations

import asyncio
import json

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.tune.manager import TuneManager
from autocan.tune.pro import formats as fm
from autocan.tune.pro.formats_routes import add_routes
from tests.tune.pro.formats.test_formats import BASE, CAR, IMG

MGR = web.AppKey("mgr", TuneManager)
AGENT = {"Authorization": "Bearer x"}


@pytest.fixture
async def client(tmp_path):
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    mgr = TuneManager(None, home=tmp_path)
    app[MGR] = mgr
    add_routes(app, None, mgr)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c


def ui(c):
    return {"X-AutoCAN-UI": "tok", "Origin": str(c.make_url("/")).rstrip("/")}


def form(files, **fields):
    f = aiohttp.FormData()
    for n, d in files:
        f.add_field("file", d, filename=n, content_type="application/octet-stream")
    for k, v in fields.items():
        f.add_field(k, v)
    return f


async def data(r, status=200):
    t = await r.text()
    assert r.status == status, (r.status, t[:400])
    return json.loads(t) if r.content_type == "application/json" and status == 200 else t


async def test_import_hex_export_roundtrip_and_human_only(client):
    hexb = fm.export_ihex(IMG[:5000], base=0x8000)
    j = await data(await client.post("/api/tune/formats/sniff", data=form([("a.hex", hexb)]), headers=AGENT))
    assert j["format"] == "ihex" and j["low"] == 0x8000 and j["gap_count"] == 0
    r = await client.post("/api/tune/formats/import", data=form([("a.hex", hexb)]), headers=AGENT)
    assert r.status == 403 or r.status == 400 or r.status == 409, r.status
    img = await data(await client.post("/api/tune/formats/import", data=form([("a.hex", hexb)], label="hex"), headers=ui(client)))
    assert img["size"] == 5000 and img["conversion"]["base"] == 0x8000
    assert (await client.get(f"/api/tune/formats/export/{img['id']}?fmt=ihex&base=0x8000", headers=AGENT)).status != 200
    r = await client.get(f"/api/tune/formats/export/{img['id']}?fmt=s37&base=0x8000", headers=ui(client))
    assert r.status == 200
    assert fm.to_image(fm.parse_records(await r.read()))[0] == IMG[:5000]
    assert (await client.get(f"/api/tune/formats/export/{img['id']}?fmt=exe", headers=ui(client))).status == 400


async def test_proprietary_and_bad_files_refused(client):
    r = await client.post("/api/tune/formats/import", data=form([("x.slave", b"\x00" * 64)]), headers=ui(client))
    assert r.status == 400 and "onversleuteld" in await r.text()
    r = await client.post("/api/tune/formats/import", data=form([("x.hex", b":zz\n")]), headers=ui(client))
    assert r.status == 400
    r = await client.post("/api/tune/formats/import", data=form([("a.hex", fm.export_ihex(b"abc"))], base_address="9999999999999"), headers=ui(client))
    assert r.status == 400


async def test_split_merge(client):
    raw = bytes(range(256)) * 4
    img = await data(await client.post("/api/tune/formats/import", data=form([("a.bin", raw)], label="raw"), headers=ui(client)))
    regs = [{"name": "CAL", "start": 0, "size": 256}, {"name": "ASW", "start": 512, "size": 256}]
    res = await data(await client.post("/api/tune/formats/split", json={"image": img["id"], "regions": regs}, headers=AGENT))
    assert [i["name"] for i in res["items"]] == ["CAL", "ASW"] and not res["stored"]
    r = await client.post("/api/tune/formats/split", json={"image": img["id"], "regions": regs, "store": True}, headers=AGENT)
    assert r.status != 200
    res = await data(await client.post("/api/tune/formats/split", json={"image": img["id"], "regions": regs, "store": True}, headers=ui(client)))
    a, b = (i["image"]["id"] for i in res["items"])
    merged = await data(await client.post("/api/tune/formats/merge", headers=ui(client), json={
        "parts": [{"image": a, "name": "CAL", "start": 0}, {"image": b, "name": "ASW", "start": 512}], "size": 1024, "fill": 0}))
    assert merged["size"] == 1024 and merged["regions"][1]["start"] == 512
    r = await client.post("/api/tune/formats/merge", headers=ui(client), json={
        "parts": [{"image": a, "name": "CAL", "start": 0}, {"image": b, "name": "ASW", "start": 100}]})
    assert r.status == 400


async def test_multi_file_defs(client):
    r = await client.post("/api/tune/formats/defs", data=form([("car.xml", CAR), ("base.xml", BASE)], rom_id="CAR1"), headers=AGENT)
    assert r.status != 200
    meta = await data(await client.post("/api/tune/formats/defs", data=form([("car.xml", CAR), ("base.xml", BASE)], rom_id="CAR1"), headers=ui(client)))
    assert meta["tables"] == 1 and meta["files"] == ["car.xml", "base.xml"]
    r = await client.post("/api/tune/formats/defs", data=form([("x.xml", b"<foo/>")]), headers=ui(client))
    assert r.status == 400
    assert (await data(await client.get("/api/tune/formats")))["formats"]


async def test_oversized_text_field_is_refused_while_streaming(client):
    """Security follow-up: a text field is read in chunks with a cap; a huge field is refused (413), not buffered."""
    r = await client.post("/api/tune/formats/sniff", data=form([("a.hex", fm.export_ihex(IMG[:64]))], label="x" * 100_000),
                          headers=ui(client))
    assert r.status == 413


async def test_import_without_a_filename_is_sniffed_by_content(client):
    """Audit 2026-12-16: a nameless upload (empty filename) imports, recognised by its content, not by an extension."""
    hexb = fm.export_ihex(IMG[:4096], base=0x80000000)
    img = await data(await client.post("/api/tune/formats/import", data=form([("", hexb)], label="zonder naam"),
                                       headers=ui(client)))
    assert img["size"] == 4096 and img["conversion"]["format"] == "ihex" and img["conversion"]["base"] == 0x80000000
    s19 = fm.export_srec(IMG[:4096], base=0x1000, kind="s19") if hasattr(fm, "export_srec") else None
    if s19 is not None:
        j = await data(await client.post("/api/tune/formats/sniff", data=form([("", s19)]), headers=ui(client)))
        assert j["format"].startswith("s")


async def test_a_file_that_arrives_while_a_write_started_is_not_parsed(client, monkeypatch):
    """The write may begin during a slow upload: the question is asked after the upload, right before the work."""
    from autocan.tune.pro import formats_routes as fr
    mgr, real, lock = client.app[MGR], fr._multipart, asyncio.Lock()
    monkeypatch.setattr(mgr, "_write_lock", lambda: lock)          # without a session every call gives a new lock
    held = []

    async def slow_upload(*a):
        got = await real(*a)
        await lock.acquire()                 # a write starts while the file is still coming in
        held.append(1)
        return got
    monkeypatch.setattr(fr, "_multipart", slow_upload)
    monkeypatch.setattr(fm, "sniff_image_format", lambda *a: pytest.fail("parsed during a write"))
    try:
        r = await client.post("/api/tune/formats/sniff", data=form([("a.bin", b"x" * 64)]), headers=ui(client))
        assert held and r.status == 409, await r.text()
    finally:
        lock.release()
