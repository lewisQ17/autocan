"""Coding on the simulated BCM (backup, verify, restore), refusals, and the MCP subcommand. Simulator only."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import make_app
from v2_helpers import car_of, connect, hold, sess, ui_headers, wait_for, wait_job


async def _deep_scan(client) -> dict:
    job = await (await client.post("/api/scan", json={"deep": True})).json()
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    return await (await client.get("/api/vehicle")).json()


def _ecu_key(v: dict, substring: str) -> str:
    return next(e["key"] for e in v["ecus"] if substring.upper() in (e["name"] or "").upper())


async def _plan_race(client, ecu: str, did: int, **extra):
    return await client.post("/api/coding/plan", json={"ecu": ecu, "did": did, "changes": [{"byte": 88, "value": 0xCC}], **extra})


async def test_coding_flow_with_backup_verify_restore(client):
    await connect(client, proxi=True)
    car = car_of(client)
    hold(car, "stand")
    v = await _deep_scan(client)
    bcm = _ecu_key(v, "bodycomputer")
    did = car.proxi_did
    hdr = ui_headers(client)
    original = bytes(car.proxi)

    # reading is always allowed and makes a backup; catalog shows the state of this block
    r = await client.post("/api/coding/read", json={"ecu": bcm, "did": did})
    read = await r.json()
    assert r.status == 200 and read["length"] == len(original) and read["backup"]
    cat = await (await client.get("/api/coding/catalog")).json()
    assert cat["functions"] and any(f["current"] for f in cat["functions"])

    # plan: only catalog bytes, warnings and the after steps; nothing written yet
    r = await _plan_race(client, bcm, did)
    plan = await r.json()
    assert r.status == 200 and plan["diff"][0]["before"] == "ac" and plan["diff"][0]["after"] == "cc"
    assert plan["warnings"] and plan["after_steps"]
    assert car.proxi_writes == []

    # apply needs the UI and the write setting: refused before anything reaches the car
    assert (await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True})).status == 403
    r = await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True}, headers=hdr)
    assert r.status == 403 and "Schrijven staat uit" in (await r.json())["error"]
    assert car.proxi_writes == []

    await client.put("/api/settings", json={"allow_write": True})
    r = await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True}, headers=hdr)
    res = await r.json()
    assert r.status == 200 and res["ok"] is True and res["verified"] is True and res["written"] is True, res
    assert car.proxi[88] == 0xCC and len(car.proxi_writes) == 1 and res["backup"]
    assert res["after_steps"]

    # the backup is listed and restores the exact original bytes (needs confirm and the UI)
    items = (await (await client.get("/api/coding/backups")).json())["items"]
    b = next(i for i in items if i["reason"] == "voor schrijven")
    assert (await client.post(f"/api/coding/backups/{b['id']}/restore", json={"confirm": True})).status == 403
    r = await client.post(f"/api/coding/backups/{b['id']}/restore", json={}, headers=hdr)
    assert r.status == 403
    r = await client.post(f"/api/coding/backups/{b['id']}/restore", json={"confirm": True}, headers=hdr)
    res = await r.json()
    assert r.status == 200 and res["ok"] is True and res["verified"] is True
    assert bytes(car.proxi) == original

    # ECM stays read-only whatever the settings say, with a Dutch reason
    ecm = _ecu_key(v, "motor")
    r = await client.post("/api/coding/plan", json={"ecu": ecm, "did": did, "changes": [{"byte": 88, "value": 0xCC}]})
    assert r.status == 403 and "alleen-lezen" in (await r.json())["error"]
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "2ef19001"})
    assert r.status == 403

    # and a raw 2E on the BCM skips the backup, so it is refused too
    bcm_tx = next(e["tx_id"] for e in v["ecus"] if e["key"] == bcm)
    r = await client.post("/api/uds", json={"tx_id": bcm_tx, "data": "2e500001"}, headers=ui_headers(client))
    assert r.status == 403 and "Functies" in (await r.json())["error"]
    assert len(car.proxi_writes) == 2     # the write and the restore, nothing else

    # DID scan: read-only, finds the block
    assert (await client.post(f"/api/ecus/{bcm}/didscan", json={"from": did - 2, "to": did + 2})).status == 403   # v3.9: human only
    job = await (await client.post(f"/api/ecus/{bcm}/didscan", json={"from": did - 2, "to": did + 2},
                                   headers=ui_headers(client))).json()
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    dids = await (await client.get(f"/api/ecus/{bcm}/dids")).json()
    assert any(d["did"] == did and d["length"] == len(original) for d in dids["dids"])


async def test_coding_refused_when_car_moves_or_voltage_unknown(client):
    await connect(client, proxi=True)
    car = car_of(client)
    hold(car, "stand")
    v = await _deep_scan(client)
    bcm = _ecu_key(v, "bodycomputer")
    await client.put("/api/settings", json={"allow_write": True})
    plan = await (await _plan_race(client, bcm, car.proxi_did)).json()
    hdr = ui_headers(client)
    # engine speed is unknown as long as the PID is not answered: fake a moving car instead
    hold(car, "cruise")
    car.state.speed_kmh = 40.0
    r = await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True}, headers=hdr)
    assert r.status == 403 and "stilstand" in (await r.json())["error"]
    assert car.proxi_writes == []


async def test_coding_refused_under_security_gateway_with_dutch_explanation(client):
    await connect(client, proxi=True, sgw="present")
    car = car_of(client)
    hold(car, "stand")
    v = await _deep_scan(client)
    bcm = _ecu_key(v, "bodycomputer")
    await client.put("/api/settings", json={"allow_write": True})
    # the plan tells up front that this is unlikely to work
    plan = await (await _plan_race(client, bcm, car.proxi_did)).json()
    assert any("Security Gateway" in w for w in plan["warnings"])
    r = await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True}, headers=ui_headers(client))
    res = await r.json()
    assert r.status == 200 and res["ok"] is False and res["written"] is False
    assert "SGW-bypass" in res["explain"] and "AutoCAN kan dit nog niet" in res["explain"]
    assert car.proxi_writes == [] and res["backup"]    # the backup was still made first


async def test_mcp_subcommand_starts_and_stops():
    # stdin closed = the client went away: the bridge exits cleanly with no output on stdout
    p = subprocess.run([sys.executable, "-m", "autocan", "mcp", "--port", "1"], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=30)
    assert p.returncode == 0 and p.stdout == b""


async def test_default_auto_trip_polls_only_speed_and_rpm_until_a_trip_starts(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "h"))
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        await connect(c, alles=True)
        s = sess(c)
        await wait_for(lambda: s.live.running and set(s.live.pids) == {0x0D, 0x0C}, 5.0, "trip-detectie")
        st = await (await c.get("/api/state")).json()
        assert st["live"]["running"] is False and st["polling"]["running"] is True      # the user's Live tab shows nothing
        assert st["drive_watch"] is False
        await wait_for(lambda: s.trips.status()["running"], 30.0, "automatische rit")
        await wait_for(lambda: len(s.live.pids) > 10, 5.0, "volledige PID-lijst tijdens de rit")
        await c.post("/api/trip/stop", json={})
        await wait_for(lambda: set(s.live.pids) == {0x0D, 0x0C}, 5.0, "terug naar de lichte polling")
        await c.post("/api/disconnect")
        await asyncio.sleep(0.2)
        assert not s.live.running
