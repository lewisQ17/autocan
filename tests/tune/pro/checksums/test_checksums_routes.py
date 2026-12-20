"""HTTP routes of the checksums area on a minimal app (the integrator wires them into the real one)."""
from __future__ import annotations

import json
import zlib

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.tune.manager import TuneManager
from autocan.tune.pro.checksums_routes import add_routes
from tests.tune.pro.checksums import vectors as v

AGENT = {"Authorization": "Bearer x"}


@pytest.fixture
async def ctx(tmp_path):
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    mgr = TuneManager(None, home=tmp_path)
    add_routes(app, None, mgr)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c, mgr


def ui(c):
    return {"X-AutoCAN-UI": "tok", "Origin": str(c.make_url("/")).rstrip("/")}


async def data(r, status=200):
    t = await r.text()
    assert r.status == status, (r.status, t[:400])
    return json.loads(t)


async def test_listing_and_coverage(ctx):
    c, _m = ctx
    j = await data(await c.get("/api/tune/checksums", headers=AGENT))
    names = {p["name"] for p in j["plugins"]}
    assert {"vwflash_simos18_1", "vwflash_dq250_mqb", "motronic_bmw_173", "medc17_rapport"} <= names
    assert any(r["family"] == "mm10ja" and r["checksum"] == "nee" for r in j["coverage"])
    algos = await data(await c.get("/api/tune/checksums/algorithms", headers=AGENT))
    assert any(a["id"] == "crc32_msb" for a in algos["items"])


async def test_report_calc_and_human_only_fix(ctx):
    c, mgr = ctx
    cal = bytearray(v.simos_cal())
    cal[0x1000] ^= 0x5A                                   # edited without fixing the checksum
    img = mgr.import_image(bytes(cal), "s18 cal")
    rep = await data(await c.post("/api/tune/checksums/report", json={"image": img["id"], "plugin": "vwflash_simos18_1"},
                                  headers=AGENT))
    assert rep["ok"] is False and rep["checks"][0]["ok"] is False and rep["image_family"] is None
    calc = await data(await c.post("/api/tune/checksums/calc", json={"image": img["id"], "algorithm": "crc32_ieee",
                                                                       "start": 0, "end": 256}, headers=AGENT))
    assert calc["value"] == zlib.crc32(bytes(cal[:256]))
    r = await c.post("/api/tune/checksums/fix", json={"image": img["id"], "plugin": "vwflash_simos18_1"}, headers=AGENT)
    assert r.status in (400, 403, 409)
    fixed = await data(await c.post("/api/tune/checksums/fix", json={"image": img["id"], "plugin": "vwflash_simos18_1"},
                                    headers=ui(c)))
    assert fixed["report"]["ok"] is True and fixed["image"]["parent"] == img["id"] and fixed["changed_bytes"] > 0
    again = await data(await c.post("/api/tune/checksums/fix", json={"image": fixed["image"]["id"],
                                                                      "plugin": "vwflash_simos18_1"}, headers=ui(c)))
    assert again["unchanged"] is True


async def test_errors_are_dutch_and_report_only_cannot_fix(ctx):
    c, mgr = ctx
    img = mgr.import_image(bytes(v.medc17_image()), "med17")
    rep = await data(await c.post("/api/tune/checksums/report", json={"image": img["id"], "family": "bosch_med17"},
                                  headers=AGENT))
    assert rep["ok"] is True and rep["can_fix"] is False
    r = await c.post("/api/tune/checksums/fix", json={"image": img["id"], "plugin": "medc17_rapport"}, headers=ui(c))
    assert r.status == 400 and "corrige" in (await r.text())
    r = await c.post("/api/tune/checksums/calc", json={"image": img["id"], "algorithm": "x", "start": 0, "end": 4},
                     headers=AGENT)
    assert r.status == 400 and "Onbekend algoritme" in await r.text()
    r = await c.post("/api/tune/checksums/report", json={"image": "nope"}, headers=AGENT)
    assert r.status == 400
    none = await data(await c.post("/api/tune/checksums/report", json={"image": img["id"]}, headers=AGENT))
    assert none["plugin"] == "none" and none["ok"] is False
