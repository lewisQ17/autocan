"""An external agent and the scripts: list, write, check, dry-run, load a library script or a whole pack, switch on, each at the level the human
granted, over the real HTTP app with the simulated Volkswagen Golf (a non-Alfa car). Nothing here touched a real car."""
import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, make_app

SCRIPT = 'script "Koud"\nals koelvloeistof < 60 en toerental > 3000\n  melding "Rustig aan"\n'


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        r = await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "golf", "options": {"car": "golf"}})
        assert r.status == 200, await r.text()
        yield c


def ui(client) -> dict:
    return {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("/")).rstrip("/")}


async def token(client) -> dict:
    created = await (await client.post("/api/agent/tokens", json={"name": "scripts"}, headers=ui(client))).json()
    return {"Authorization": f"Bearer {created['token']}"}


async def level(client, n: int) -> None:
    r = await client.put("/api/agent/level", json={"level": n}, headers=ui(client))
    assert r.status == 200, await r.text()


async def call(client, bearer, tool, args=None):
    r = await client.post("/api/agent/call", json={"tool": tool, "args": args or {}}, headers=bearer)
    return r.status, await r.json()


async def test_an_agent_can_list_write_check_dry_run_load_and_switch_on_scripts_each_at_its_level(client):
    bearer = await token(client)
    car = await (await client.get("/api/vehicle/profile")).json()
    assert car.get("make") != "Alfa Romeo"                  # the car in this test is a Volkswagen, not an Alfa

    # level 1 (read): the library and the packs, with what fits this car; writing only makes a proposal
    status, lib = await call(client, bearer, "list_script_library")
    assert status == 200 and len(lib["data"]["items"]) >= 116
    status, packs = await call(client, bearer, "list_script_packs")
    assert status == 200 and {p["id"] for p in packs["data"]["items"]} >= {"dagelijks", "accu", "circuit", "diesel", "elektrisch", "opnames"}
    status, res = await call(client, bearer, "save_script", {"name": "Koud", "text": SCRIPT})
    assert status == 202 and res["status"] == "voorstel"
    status, res = await call(client, bearer, "install_script_pack", {"id": "accu"})
    assert status == 202 and res["status"] == "voorstel"
    assert (await (await client.get("/api/scripts")).json())["items"] == []

    # level 2: check, write, dry-run and load a pack; everything stays off
    await level(client, 2)
    status, chk = await call(client, bearer, "check_script", {"text": SCRIPT})
    assert status == 200 and chk["data"]["valid"] and chk["data"]["compatible"] in ("ja", "deels", "nee")
    status, bad = await call(client, bearer, "validate_script", {"text": 'script "x"\nals snelheid >\n  melding "x"\n'})
    assert status == 200 and bad["data"]["errors"]
    status, saved = await call(client, bearer, "save_script", {"name": "Koud", "text": SCRIPT})
    assert status == 200, saved
    sid = saved["data"]["id"]
    status, dry = await call(client, bearer, "dry_run_script", {"id": sid})
    assert status == 200 and "entries" in dry["data"]
    status, pack = await call(client, bearer, "install_script_pack", {"id": "accu"})
    assert status == 200, pack
    added = pack["data"]["added"]
    assert len(added) >= 5 and all(a["script_id"] for a in added)
    status, single = await call(client, bearer, "install_library_script", {"id": "motor-te-warm"})
    assert status == 200
    items = (await (await client.get("/api/scripts")).json())["items"]
    assert len(items) == 1 + len(added) + 1 and not any(i["enabled"] for i in items)
    status, listing = await call(client, bearer, "list_scripts")
    assert status == 200 and len(listing["data"]["items"]) == len(items)

    # switching a script on is level 3: at level 2 it is only a proposal
    status, res = await call(client, bearer, "enable_script", {"id": sid})
    assert status == 202 and res["status"] == "voorstel"
    await level(client, 3)
    status, res = await call(client, bearer, "enable_script", {"id": sid})
    assert status == 200, res
    assert next(i for i in (await (await client.get("/api/scripts")).json())["items"] if i["id"] == sid)["enabled"] is True


async def scan(client) -> None:
    job = await (await client.post("/api/scan", json={})).json()
    for _ in range(600):
        j = await (await client.get(f"/api/jobs/{job['id']}")).json()
        if j["state"] != "running":
            assert j["state"] == "done", j
            return
        await asyncio.sleep(0.1)
    raise AssertionError("de scan bleef lopen")


async def test_an_agent_pack_install_leaves_the_scripts_off_and_names_what_did_not_fit(client):
    await scan(client)                                       # now the car's own list of answers is known, so "past niet" is possible
    bearer = await token(client)
    await level(client, 2)
    status, res = await call(client, bearer, "install_script_pack", {"id": "elektrisch"})
    assert status == 200, res
    data = res["data"]
    assert data["skipped"] and all(x["why"] for x in data["skipped"])
    stored = (await (await client.get("/api/scripts")).json())["items"]
    assert not any(s["enabled"] for s in stored)


async def test_the_mcp_marker_cannot_reach_the_pack_routes_directly(client):
    bearer = await token(client)
    mcp = {**bearer, "X-AutoCAN-Client": "mcp"}
    for method, path in (("GET", "/api/scripts/packs"), ("POST", "/api/scripts/packs/accu/install"), ("GET", "/api/scripts/library")):
        r = await client.request(method, path, headers=mcp)
        assert r.status == 403, (method, path)
    r = await client.post("/api/scripts/packs/accu/install", headers=ui(client))      # the human's own UI can
    assert r.status == 200


async def test_a_bundled_opendbc_database_can_be_loaded_by_name_so_make_scripts_get_their_signals(client):
    """The Volkswagen scripts read dbc.* values; those only exist once vw_mqb (an opendbc file) is loaded. It used to be refused as unknown."""
    r = await client.post("/api/dbc/load", json={"name": "vw_mqb"})
    body = await r.json()
    assert r.status == 200, body
    assert any(d["name"] == "vw_mqb" and d["messages"] > 100 for d in body["loaded"])
    r = await client.post("/api/dbc/load", json={"name": "bestaat_niet"})
    assert r.status == 404
    r = await client.post("/api/dbc/load", json={"name": "../etc/passwd"})
    assert r.status in (400, 404)
