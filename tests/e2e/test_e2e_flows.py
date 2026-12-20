"""End-to-end proof that the modules fit: UI-facing HTTP/WS API -> session -> adapter -> transport -> emulator
-> virtual car, for the ELM327 (TCP) path, the GVRET (TCP) path, the in-process simulator, replay and
auto-reconnect after the adapter link dies.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from autocan.server.app import SESSION_KEY
from autocan.sim.elm_emulator import ElmEmulator
from autocan.sim.gvret_emulator import GvretEmulator


async def wait_job(client, job_id: str, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = await (await client.get(f"/api/jobs/{job_id}")).json()
        if job["state"] != "running":
            return job
        await asyncio.sleep(0.1)
    raise AssertionError("job did not finish in time")


async def wait_state(client, cond, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    st = None
    while time.monotonic() < deadline:
        st = await (await client.get("/api/state")).json()
        if cond(st):
            return st
        await asyncio.sleep(0.1)
    raise AssertionError(f"state condition not reached; last state: {st and st['conn']}")


async def ws_messages(ws, typ: str, n: int, timeout: float = 10.0) -> list[dict]:
    out = []
    deadline = time.monotonic() + timeout
    while len(out) < n and time.monotonic() < deadline:
        try:
            msg = await ws.receive(timeout=max(0.05, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            break
        o = json.loads(msg.data)
        if o["type"] == typ:
            out.append(o["data"])
    return out


DUTCH = re.compile(r"[a-z]")


async def _full_scan_checks(client, deep: bool) -> dict:
    job = await (await client.post("/api/scan", json={"deep": deep})).json()
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    v = await (await client.get("/api/vehicle")).json()
    assert v["vin"] == "ZARPAEBN0R7952024"
    assert v["vin_info"]["manufacturer"] and "Alfa" in v["vin_info"]["manufacturer"]
    dtcs = (await (await client.get("/api/dtc")).json())["dtcs"]
    codes = {(d["code"], d["kind"]) for d in dtcs}
    assert ("P0420", "stored") in codes and ("P0300", "pending") in codes and ("P0420", "permanent") in codes
    p0420 = next(d for d in dtcs if d["code"] == "P0420")
    assert "atalysator" in p0420["title_nl"], p0420["title_nl"]       # Dutch title from the KB
    assert p0420["explain_nl"] and p0420["causes_nl"] and p0420["ecu"] == "Motor (ECM)"
    assert v["summary"]["level"] in ("let op", "ernstig") and v["summary"]["title"]
    assert v["mil"] is True and v["readiness"]
    return v


async def _live_checks(client) -> None:
    async with client.ws_connect("/api/ws") as ws:
        r = await client.post("/api/live", json={"pids": [0x0C, 0x0D], "interval_ms": 150})
        assert r.status == 200
        msgs = await ws_messages(ws, "live", 3, 15)
        assert len(msgs) >= 3
        vals = {v["key"]: v for v in msgs[-1]["values"]}
        assert vals["rpm"]["ok"] and vals["rpm"]["unit"] == "tpm" and vals["rpm"]["value"] >= 0
        assert vals["speed"]["ok"] and vals["speed"]["unit"] == "km/u"
    await client.delete("/api/live")


async def _monitor_checks(client, min_rows: int, want_dbc: bool) -> list[dict]:
    async with client.ws_connect("/api/ws") as ws:
        assert (await client.post("/api/monitor/start", json={"bus": 0})).status == 200
        batches = await ws_messages(ws, "monitor", 6, 15)
    rows = (await (await client.get("/api/monitor/table")).json())["rows"]
    await client.post("/api/monitor/stop")
    assert batches and any(b["raw"] for b in batches)
    assert len(rows) >= min_rows, rows
    if want_dbc:
        dec = [r for r in rows if r["msg"] and r["signals"]]
        assert dec, "DBC-decoded rows expected"
    return rows


# ---- ELM327 over TCP (WiFi dongle path) --------------------------------------------------------
async def test_e2e_elm327_tcp(client, emu):
    r = await client.post("/api/connect", json={"kind": "elm327", "transport": "tcp",
                                                "address": f"127.0.0.1:{emu.elm_port}"})
    st = await r.json()
    assert r.status == 200, st
    ad = st["conn"]["adapter"]
    assert ad["kind"] == "elm327" and "exclusive_monitor" in ad["capabilities"] and ad["protocol"]
    await _full_scan_checks(client, deep=False)
    await _live_checks(client)
    await _monitor_checks(client, min_rows=5, want_dbc=False)
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "22f190"})
    assert (await r.json())["decoded"].endswith("ZARPAEBN0R7952024")
    st = await (await client.post("/api/disconnect")).json()
    assert st["conn"]["state"] == "disconnected"


async def test_e2e_auto_detects_elm_and_gvret(client, emu):
    for port, kind in ((emu.elm_port, "elm327"), (emu.gvret_port, "gvret")):
        r = await client.post("/api/connect", json={"kind": "auto", "transport": "tcp", "address": f"127.0.0.1:{port}"})
        st = await r.json()
        assert r.status == 200, st
        assert st["conn"]["adapter"]["kind"] == kind


# ---- GVRET over TCP (Flipper CAN3 / ESP32RET path) ---------------------------------------------
async def test_e2e_gvret_tcp_deep_scan(client, emu):
    r = await client.post("/api/connect", json={"kind": "gvret", "transport": "tcp",
                                                "address": f"127.0.0.1:{emu.gvret_port}"})
    st = await r.json()
    assert r.status == 200, st
    assert st["conn"]["adapter"]["kind"] == "gvret" and "sniff" in st["conn"]["adapter"]["capabilities"]
    v = await _full_scan_checks(client, deep=True)
    uds_only = {e["key"] for e in v["ecus"] if e["source"] == "uds"}
    assert {"18da28f1", "18da30f1", "18da40f1", "18da60f1", "18daa5f1", "18daa6f1"} <= uds_only
    abs_ecu = next(e for e in v["ecus"] if e["key"] == "18da28f1")
    assert abs_ecu["identification"] and abs_ecu["dtcs"]["uds"]
    assert abs_ecu["dtcs"]["uds"][0]["status"] and abs_ecu["dtcs"]["uds"][0]["title_nl"]
    await _live_checks(client)
    await client.post("/api/dbc/load", json={"name": "fca_giorgio"})
    await _monitor_checks(client, min_rows=20, want_dbc=True)


# ---- in-process simulator adapter --------------------------------------------------------------
async def test_e2e_simulator_29bit(client):
    r = await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                                "options": {"extended": True}})
    assert r.status == 200
    v = await _full_scan_checks(client, deep=False)
    assert "29" in (v["protocol"] or "")
    assert any(e["key"] == "18da10f1" and e["name"] == "Motor (ECM)" for e in v["ecus"])


# ---- record on the simulator, replay it ----------------------------------------------------------
async def test_e2e_record_then_replay(client):
    await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia"})
    name = (await (await client.post("/api/record/start", json={"format": "asc"})).json())["name"]
    await asyncio.sleep(1.0)
    stop = await (await client.post("/api/record/stop")).json()
    assert stop["frames"] > 300
    r = await client.post("/api/connect", json={"kind": "replay", "transport": "virtual", "address": name,
                                                "options": {"speed": 1.0, "loop": False}})
    assert r.status == 200, await r.text()
    async with client.ws_connect("/api/ws") as ws:
        batches = await ws_messages(ws, "monitor", 4, 10)
    assert any(b["rows"] for b in batches)
    rows = (await (await client.get("/api/monitor/table")).json())["rows"]
    assert len(rows) >= 20 and {r["bus"] for r in rows} >= {0, 1}
    assert any(r["msg"] for r in rows)


# ---- auto-reconnect ------------------------------------------------------------------------------
async def test_e2e_auto_reconnect_elm(client, emu):
    port = emu.elm_port
    r = await client.post("/api/connect", json={"kind": "elm327", "transport": "tcp", "address": f"127.0.0.1:{port}"})
    assert r.status == 200
    await client.post("/api/live", json={"pids": [0x0C], "interval_ms": 200})
    await emu.elm.stop()                                  # the dongle disappears (TCP reset)
    await wait_state(client, lambda s: s["conn"]["state"] == "reconnecting", 10)
    st = await (await client.get("/api/state")).json()
    assert "Opnieuw" in st["conn"]["detail"] or "Poging" in st["conn"]["detail"]
    await _err_not_connected(client)
    emu.elm = ElmEmulator(emu.bus, port=port)             # the dongle comes back on the same address
    await emu.elm.start()
    st = await wait_state(client, lambda s: s["conn"]["state"] == "connected", 30)
    assert st["live"]["running"]
    async with client.ws_connect("/api/ws") as ws:
        msgs = await ws_messages(ws, "live", 2, 15)
    assert msgs and any(v["ok"] for v in msgs[-1]["values"]), "live polling resumes after the reconnect"


async def _err_not_connected(client) -> None:
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "3e00"})
    body = await r.json()
    assert r.status == 409 and body["code"] == "not_connected"


async def test_e2e_auto_reconnect_gvret_resumes_monitor(client, emu):
    port = emu.gvret_port
    r = await client.post("/api/connect", json={"kind": "gvret", "transport": "tcp", "address": f"127.0.0.1:{port}"})
    assert r.status == 200
    await client.post("/api/monitor/start", json={})
    await emu.gvret.stop()
    await wait_state(client, lambda s: s["conn"]["state"] == "reconnecting", 15)
    emu.gvret = GvretEmulator(emu.bus, port=port)
    await emu.gvret.start()
    st = await wait_state(client, lambda s: s["conn"]["state"] == "connected", 30)
    assert st["monitor"]["running"]
    await client.post("/api/monitor/clear")
    await asyncio.sleep(1.0)
    rows = (await (await client.get("/api/monitor/table")).json())["rows"]
    assert len(rows) > 10, "monitor frames flow again after the reconnect"


async def test_e2e_auto_reconnect_off_goes_to_error(client, emu):
    await client.put("/api/settings", json={"auto_reconnect": False})
    r = await client.post("/api/connect", json={"kind": "elm327", "transport": "tcp",
                                                "address": f"127.0.0.1:{emu.elm_port}"})
    assert r.status == 200
    await emu.elm.stop()
    st = await wait_state(client, lambda s: s["conn"]["state"] == "error", 10)
    assert st["conn"]["detail"]


async def test_e2e_shutdown_is_clean(client, emu):
    """Session.shutdown closes the adapter and leaves no running tasks of ours behind."""
    await client.post("/api/connect", json={"kind": "gvret", "transport": "tcp",
                                            "address": f"127.0.0.1:{emu.gvret_port}"})
    await client.post("/api/monitor/start", json={})
    await client.post("/api/live", json={"pids": [12]})
    await client.post("/api/record/start", json={})
    s = client.server.app[SESSION_KEY]
    await s.shutdown()
    await asyncio.sleep(0.2)
    names = {t.get_name() for t in asyncio.all_tasks() if not t.done()}
    ours = {n for n in names if n.startswith(("live-poll", "monitor-batch", "recorder-flush", "reconnect",
                                              "gvret-", "session-tick", "job-"))}
    assert not ours, ours
    assert s.conn.adapter is None and s.conn.state.value == "disconnected"
