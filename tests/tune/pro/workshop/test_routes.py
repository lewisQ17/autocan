"""Workshop HTTP routes: human-only, anonymised agent history, exchange over multipart, report headers."""
from __future__ import annotations

import io
import json

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.tune.manager import TuneManager
from autocan.tune.pro.workshop_routes import add_routes

P = "/api/tune/workshop"
PASS = "gedeelde wachtzin 42"


@pytest.fixture
async def client(tmp_path):
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    mgr = TuneManager(None, home=tmp_path)
    add_routes(app, None, mgr)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.mgr = mgr
        yield c


def ui(c):
    return {"X-AutoCAN-UI": "tok", "Origin": str(c.make_url("/")).rstrip("/")}


async def test_human_only_and_agent_history(client):
    c = client
    r = await c.post(f"{P}/customers", json={"name": "Piet"})
    assert r.status == 400 and "alleen zelf" in (await r.text())
    r = await c.post(f"{P}/customers", json={"name": "Piet"}, headers={"X-AutoCAN-UI": "tok"})
    assert r.status == 400                                     # no Origin
    r = await c.post(f"{P}/customers", json={"name": "Piet"}, headers={**ui(c), "Authorization": "Bearer x"})
    assert r.status == 400                                     # an agent never counts as the human
    cust = await (await c.post(f"{P}/customers", json={"name": "Piet"}, headers=ui(c))).json()
    veh = await (await c.post(f"{P}/vehicles", json={"customer_id": cust["id"], "vin": "ZAR94000007123456", "make": "Alfa"},
                              headers=ui(c))).json()
    r = await c.post(f"{P}/vehicles/{veh['id']}/files", json={"kind": "image", "ref": "a" * 64, "label": "ori"}, headers=ui(c))
    assert r.status == 200
    assert (await c.get(f"{P}/vehicles/{veh['id']}")).status == 400
    r = await c.get(f"{P}/vehicles/{veh['id']}/history", headers={"Authorization": "Bearer x"})
    body = await r.text()
    assert r.status == 200 and "ZAR94" not in body and "Piet" not in body and '"label": "ori"' in body
    assert (await c.get(f"{P}/search?q=piet")).status == 400
    r = await c.get(f"{P}/search?q=piet", headers=ui(c))
    assert (await r.json())["items"][0]["type"] == "klant"


async def test_job_report_and_gdpr_delete(client):
    c, h = client, ui(client)
    cust = await (await c.post(f"{P}/customers", json={"name": "Piet"}, headers=h)).json()
    veh = await (await c.post(f"{P}/vehicles", json={"customer_id": cust["id"]}, headers=h)).json()
    job = await (await c.post(f"{P}/jobs", json={"vehicle_id": veh["id"], "title": "Stage 1"}, headers=h)).json()
    r = await c.get(f"{P}/jobs/{job['id']}/report", headers=h)
    assert r.status == 200 and r.content_type == "text/html" and "Content-Security-Policy" in r.headers
    assert "verzekeraar" in await r.text()
    r = await c.get(f"{P}/customers/{cust['id']}/export", headers=h)
    assert json.loads(await r.text())["jobs"][0]["id"] == job["id"] and "attachment" in r.headers["Content-Disposition"]
    assert (await c.delete(f"{P}/customers/{cust['id']}", json={}, headers=h)).status == 400
    r = await c.delete(f"{P}/customers/{cust['id']}", json={"confirm": True}, headers=h)
    assert (await r.json())["deleted"]["jobs"] == 1
    assert (await c.get(f"{P}/customers/{cust['id']}", headers=h)).status == 404


async def test_exchange_over_http(client):
    c, h = client, ui(client)
    img = c.mgr.store.import_image(b"\x01\x02\x03" * 1000, source="import", label="stage1 test")
    r = await c.post(f"{P}/exchange/export", json={"images": [img.id], "passphrase": PASS, "sender": "Garage Kees"}, headers=h)
    assert r.status == 200 and r.content_type == "application/zip" and ".autocan-tune" in r.headers["Content-Disposition"]
    data = await r.read()

    def form(phrase):
        f = aiohttp.FormData()
        f.add_field("file", io.BytesIO(data), filename="x.autocan-tune", content_type="application/octet-stream")
        f.add_field("passphrase", phrase)
        return f

    r = await c.post(f"{P}/exchange/verify", data=form("verkeerde wachtzin"), headers=h)
    assert r.status == 400 and "klopt niet" in await r.text()
    r = await c.post(f"{P}/exchange/verify", data=form(PASS), headers=h)
    assert (await r.json())["sender_claim"] == "Garage Kees"
    r = await c.post(f"{P}/exchange/import", data=form(PASS), headers=h)
    body = await r.json()
    assert r.status == 200 and body["applied"] is False and body["images"][0]["id"] == img.id
    r = await c.post(f"{P}/exchange/import", data=form(PASS))
    assert r.status == 400
    assert (await c.post(f"{P}/exchange/export", json={"images": ["0" * 64], "passphrase": PASS}, headers=h)).status == 400
