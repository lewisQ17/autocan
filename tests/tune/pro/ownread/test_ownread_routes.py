"""Routes of the eigen leesmethode over the simulator: human-only fence, preconditions, end-to-end read into the image store."""
from __future__ import annotations

import asyncio
import hashlib
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app
from autocan.sim.tune_ecu import TUNE_ECU_TX_ID
from autocan.tune.routes import TUNE_KEY
from tests.tune.pro.ownread.test_ownread import base_cfg, write_key

P = "/api/tune/pro/ownread"
AGENT = {"Authorization": "Bearer agent-token"}


@pytest.fixture
async def client(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.home = home
        yield c


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


async def j(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:600])
    return json.loads(body) if body else body


async def connect(c):
    await j(await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                               "options": {"tune_ecu": True, "parked": True}}))
    ad = c.server.app[SESSION_KEY].conn.adapter
    c.server.app[SESSION_KEY]._battery_v = lambda: 13.6
    return next(e for e in ad.car.ecus if e.key == "TUNE")


async def allow_send(c, on=True):
    await j(await c.put("/api/settings", json={"allow_send": on}, headers=ui(c)))


def approve_keys(c):
    write_key(c.home)
    c.server.app[TUNE_KEY].set_user_plugins({"enabled": True, "confirm": True}, human=True)


async def new_cfg(c, **over) -> dict:
    return await j(await c.post(f"{P}/configs", json=base_cfg(**over), headers=ui(c)))


async def wait_job(c, timeout=30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = await j(await c.get(f"{P}/job"))
        if st["state"] != "running":
            return st
        await asyncio.sleep(0.05)
    raise AssertionError("read job did not finish")


async def test_status_is_open_and_shows_no_key_contents(client):
    approve_keys(client)
    await new_cfg(client)
    st = await j(await client.get(f"{P}/status", headers=AGENT))
    assert st["configs"][0]["name"] == "Mijn motor" and st["configs"][0]["key_file"] == "simkey.py"
    assert "security_key" not in json.dumps(st) and "SIM!" not in json.dumps(st)
    assert st["job"]["state"] == "idle" and st["notes_nl"] and st["cannot_nl"]


async def test_config_changes_are_human_only(client):
    r = await client.post(f"{P}/configs", json=base_cfg(), headers=AGENT)
    assert r.status == 403
    r = await client.post(f"{P}/configs", json=base_cfg())          # no token at all
    assert r.status == 403
    cfg = await new_cfg(client)
    assert cfg["id"].startswith("or_")
    assert (await client.delete(f"{P}/configs/{cfg['id']}", headers=AGENT)).status == 403
    await j(await client.delete(f"{P}/configs/{cfg['id']}", headers=ui(client)))
    assert (await j(await client.get(f"{P}/status")))["configs"] == []


async def test_invalid_config_is_a_400_in_dutch(client):
    r = await client.post(f"{P}/configs", json=base_cfg(name="BCM"), headers=ui(client))
    assert r.status == 400 and "startonderbreker" in (await r.json())["error"].lower()


async def test_tampered_store_is_ignored(client):
    await new_cfg(client)
    path = client.home / "tune" / "ownread.json"
    raw = json.loads(path.read_text())
    raw["configs"][0]["memory_base"] = 0
    path.write_text(json.dumps(raw))
    client.server.app[TUNE_KEY].pro["ownread"].reload()
    st = await j(await client.get(f"{P}/status"))
    assert st["configs"] == [] and st["warning_nl"]


async def test_probe_and_read_are_human_only(client):
    await connect(client)
    await allow_send(client)
    cfg = await new_cfg(client)
    for path in (f"{P}/configs/{cfg['id']}/probe", f"{P}/configs/{cfg['id']}/read", f"{P}/job/cancel"):
        assert (await client.post(path, json={}, headers=AGENT)).status == 403, path


async def test_probe_needs_allow_send(client):
    await connect(client)
    cfg = await new_cfg(client)
    r = await client.post(f"{P}/configs/{cfg['id']}/probe", json={}, headers=ui(client))
    assert r.status == 403 and "zenden" in (await r.json())["error"].lower()


async def test_probe_in_sim_reports_the_gateway_lets_it_through(client):
    ecu = await connect(client)
    await allow_send(client)
    cfg = await new_cfg(client)
    r = await j(await client.post(f"{P}/configs/{cfg['id']}/probe", json={}, headers=ui(client)))
    assert r["outcome"] == "doorgelaten" and ecu.unlocked is False and ecu.session == 1


async def test_read_refused_without_approved_key_file(client):
    await connect(client)
    await allow_send(client)
    cfg = await new_cfg(client)
    r = await client.post(f"{P}/configs/{cfg['id']}/read", json={}, headers=ui(client))
    assert r.status == 403 and "eigen plug-ins" in (await r.json())["error"].lower()


async def test_read_refused_without_allow_send(client):
    await connect(client)
    approve_keys(client)
    cfg = await new_cfg(client)
    r = await client.post(f"{P}/configs/{cfg['id']}/read", json={}, headers=ui(client))
    body = await r.json()
    assert r.status == 403 and any("zenden" in p.lower() for p in body["problems"])


@pytest.mark.parametrize("service", [0x35, 0x23])
async def test_read_end_to_end_lands_in_the_image_store(client, service):
    ecu = await connect(client)
    approve_keys(client)
    await allow_send(client)
    extra = {"max_chunk": 240} if service == 0x23 else {}
    cfg = await new_cfg(client, read_service=service, **extra)
    st = await j(await client.post(f"{P}/configs/{cfg['id']}/read", json={}, headers=ui(client)))
    assert st["state"] in ("running", "done")
    st = await wait_job(client)
    assert st["state"] == "done", st
    sha = hashlib.sha256(bytes(ecu.flash)).hexdigest()
    assert st["image"]["id"] == sha and st["image"]["source"] == "autocan_read"
    images = await j(await client.get("/api/tune/images"))
    assert any(i["id"] == sha for i in images["items"])
    assert ecu.unlocked is False


async def test_cancel_stops_a_running_read(client):
    await connect(client)
    approve_keys(client)
    await allow_send(client)
    cfg = await new_cfg(client)
    await j(await client.post(f"{P}/configs/{cfg['id']}/read", json={}, headers=ui(client)))
    await j(await client.post(f"{P}/job/cancel", json={}, headers=ui(client)))
    st = await wait_job(client)
    assert st["state"] in ("cancelled", "done")


async def test_status_target_is_shown_as_hex(client):
    await new_cfg(client)
    st = await j(await client.get(f"{P}/status"))
    assert st["configs"][0]["tx_id"] == TUNE_ECU_TX_ID


def _spy(ecu) -> list[bytes]:
    seen: list[bytes] = []
    orig = ecu.handle_uds

    async def spy(p, functional):
        seen.append(bytes(p))
        return await orig(p, functional)

    ecu.handle_uds = spy
    return seen


async def test_probe_refuses_a_body_module_before_session_or_seed(client):
    """Review 2026-12-17: the probe must identify the target first (fail closed), like the read: a BCM/immobilizer
    behind an innocent form name never gets a DiagnosticSessionControl or a requestSeed."""
    await connect(client)
    await allow_send(client)
    ad = client.server.app[SESSION_KEY].conn.adapter
    seen = _spy(next(e for e in ad.car.ecus if e.key == "BCM"))
    cfg = await new_cfg(client, tx_id=0x18DA40F1, extended=True, security_level=None, key_file=None)
    r = await client.post(f"{P}/configs/{cfg['id']}/probe", json={}, headers=ui(client))
    assert r.status == 403, await r.text()
    assert not any(p[0] in (0x10, 0x27) for p in seen), seen


async def test_probe_refuses_an_address_that_does_not_identify(client):
    await connect(client)
    await allow_send(client)
    cfg = await new_cfg(client, tx_id=0x18DA77F1, extended=True)
    r = await client.post(f"{P}/configs/{cfg['id']}/probe", json={}, headers=ui(client))
    assert r.status == 403, await r.text()


async def test_failed_read_keeps_the_dutch_reason(client):
    """A key file that returns no valid key ends the job with its Dutch reason, not a bare exception class name."""
    await connect(client)
    write_key(client.home, src="def security_key(seed, level):\n    return b''\n")
    client.server.app[TUNE_KEY].set_user_plugins({"enabled": True, "confirm": True}, human=True)
    await allow_send(client)
    cfg = await new_cfg(client)
    await j(await client.post(f"{P}/configs/{cfg['id']}/read", json={}, headers=ui(client)))
    st = await wait_job(client)
    assert st["state"] == "failed" and "geen geldige sleutel" in st["message"], st
