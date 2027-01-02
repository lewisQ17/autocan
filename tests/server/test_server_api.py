"""Every endpoint of docs/API.md through the real aiohttp app (simulator adapter, no hardware)."""
from __future__ import annotations

import asyncio

import aiohttp
from srv_helpers import connect_sim, parked, sess, ui_headers, wait_job, ws_collect

from autocan.server.app import SESSION_KEY

STATE_KEYS = {"conn", "vehicle", "jobs", "live", "monitor", "recording", "settings", "version", "sgw", "trip", "scripts", "agent", "lan", "polling", "drive_watch", "set_aside", "unread", "demo", "dev_tools", "car"}


async def _err(r, status: int, code: str) -> dict:
    assert r.status == status, f"{r.status} != {status}: {await r.text()}"
    body = await r.json()
    assert body["code"] == code and isinstance(body["error"], str) and body["error"]
    return body


# ---- static / basics ---------------------------------------------------------------------------
async def test_static_ui_and_404(client):
    r = await client.get("/")
    assert r.status == 200 and "no-cache" in r.headers.get("Cache-Control", "")
    assert "<html" in (await r.text()).lower()
    r = await client.get("/js/api.js")
    assert r.status == 200
    await _err(await client.get("/api/bestaat-niet"), 404, "bad_request")
    await _err(await client.post("/api/state"), 404, "bad_request")


async def test_state_shape_and_version(client):
    st = await (await client.get("/api/state")).json()
    assert set(st) == STATE_KEYS
    assert st["conn"]["state"] == "disconnected" and st["conn"]["adapter"] is None
    assert st["live"] == {"running": False, "pids": [], "interval_ms": 250}
    assert set(st["monitor"]) == {"running", "bus", "fps", "dropped"}
    assert set(st["recording"]) == {"running", "name", "frames", "bytes", "started"}
    assert st["recording"]["started"] is None
    assert st["settings"]["allow_write"] is False and st["version"]


async def test_cross_site_requests_refused(client):
    r = await client.post("/api/connect", json={"kind": "simulator"}, headers={"Origin": "http://evil.example"})
    await _err(r, 403, "blocked")
    r = await client.get("/api/state", headers={"Host": "evil.example"})
    await _err(r, 403, "blocked")
    assert sess(client).conn.state.value == "disconnected"


async def test_not_connected_errors(client):
    for method, path, body in (("POST", "/api/scan", {}), ("POST", "/api/dtc/read", {}),
                               ("POST", "/api/live", {"pids": [12]}), ("POST", "/api/ecus/scan", {}),
                               ("POST", "/api/uds", {"tx_id": 0x7E0, "data": "3e00"}),
                               ("POST", "/api/monitor/start", {}), ("POST", "/api/record/start", {})):
        r = await client.request(method, path, json=body)
        await _err(r, 409, "not_connected")


async def test_bad_requests(client):
    await _err(await client.post("/api/connect", json={"kind": "toaster"}), 400, "bad_request")
    await _err(await client.post("/api/connect", data="{kapot", headers={"Content-Type": "application/json"}),
               400, "bad_request")
    await _err(await client.post("/api/connect", json={"kind": "elm327", "transport": "tcp", "address": ""}),
               400, "bad_request")
    await _err(await client.get("/api/jobs/nope"), 404, "bad_request")
    await _err(await client.post("/api/jobs/nope/cancel"), 404, "bad_request")


async def test_connect_failure_sets_error_state(client):
    r = await client.post("/api/connect", json={"kind": "elm327", "transport": "tcp", "address": "127.0.0.1:1"})
    body = await r.json()
    assert r.status >= 400 and body["code"] in ("not_connected", "timeout", "internal", "no_data")
    st = await (await client.get("/api/state")).json()
    assert st["conn"]["state"] == "error" and st["conn"]["detail"]


# ---- settings & log ----------------------------------------------------------------------------
async def test_settings_get_put(client, home):
    s = await (await client.get("/api/settings")).json()
    assert s["live_interval_ms"] == 250
    r = await client.put("/api/settings", json={"live_interval_ms": 500, "theme": "dark"})
    assert r.status == 200 and (await r.json())["theme"] == "dark"
    assert '"theme": "dark"' in (home / "settings.json").read_text()
    await _err(await client.put("/api/settings", json={"allow_send": "ja"}), 400, "bad_request")
    await _err(await client.put("/api/settings", json={"onbekend": 1}), 400, "bad_request")


async def test_log_endpoint(client):
    await client.put("/api/settings", json={"theme": "light"})
    lines = (await (await client.get("/api/log?n=50")).json())["lines"]
    assert lines and {"t", "level", "msg"} <= set(lines[-1])
    assert any("Instellingen gewijzigd" in x["msg"] for x in lines)
    await _err(await client.get("/api/log?n=abc"), 400, "bad_request")


async def test_discover_without_ble(client):
    r = await client.get("/api/discover?ble=0")
    assert r.status == 200
    d = await r.json()
    assert {"serial", "ble", "python_can", "presets"} <= set(d)
    # A normal user is never offered a simulated car or a local emulator (they are test instruments; see Session.dev_tools).
    assert not any(p["kind"] == "simulator" or p["id"] in ("sim", "emu-elm", "emu-gvret") for p in d["presets"])
    assert any(p["kind"] == "elm327" for p in d["presets"])        # the real WiFi presets stay
    assert (await (await client.get("/api/state")).json())["dev_tools"] is False


async def test_discover_offers_the_simulator_only_with_dev_tools(client):
    client.server.app[SESSION_KEY].dev_tools = True
    d = await (await client.get("/api/discover?ble=0")).json()
    assert any(p["kind"] == "simulator" for p in d["presets"])
    assert (await (await client.get("/api/state")).json())["dev_tools"] is True


# ---- knowledge base ----------------------------------------------------------------------------
async def test_kb_endpoints(client):
    d = await (await client.get("/api/kb/dtc/p0420")).json()
    assert d["code"] == "P0420" and d["title_nl"] and d["severity"] in ("info", "let op", "ernstig")
    items = (await (await client.get("/api/kb/dtc?q=katalysator")).json())["items"]
    assert items and all("code" in x for x in items)
    assert (await (await client.get("/api/kb/dtc?q=")).json()) == {"items": []}
    await _err(await client.get("/api/kb/dtc/XYZ"), 400, "bad_request")
    p = await (await client.get("/api/kb/pid/12")).json()
    assert p["pid"] == 12 and p["key"] == "rpm" and "supported" in p
    assert (await (await client.get("/api/kb/pid/0x0d")).json())["pid"] == 13
    await _err(await client.get("/api/kb/pid/999"), 404, "bad_request")
    await _err(await client.get("/api/kb/pid/abc"), 400, "bad_request")
    v = await (await client.get("/api/kb/vin/ZARPAEBN0R7952024")).json()
    assert v["manufacturer"] and v["valid_format"] is True


# ---- full flow on the simulator ----------------------------------------------------------------
async def test_scan_vehicle_dtc_freeze_pids(client):
    assert (await (await client.get("/api/vehicle")).json()) is None
    await connect_sim(client)
    pids = (await (await client.get("/api/pids")).json())["pids"]
    assert pids and not any(p["supported"] for p in pids)
    job = await (await client.post("/api/scan", json={})).json()
    assert job["kind"] == "scan" and job["state"] == "running"
    r = await client.post("/api/scan", json={})
    await _err(r, 409, "busy")
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    assert job["log"] and job["progress"] == 1.0
    v = await (await client.get("/api/vehicle")).json()
    assert v["vin"] == "ZARPAEBN0R7952024" and v["vin_info"]["manufacturer"]
    assert v["protocol"] and v["mil"] is True and v["battery_v"] and v["dtc_count"] >= 2
    assert v["readiness"] and {"name", "available", "complete"} <= set(v["readiness"][0])
    assert v["summary"]["level"] in ("ok", "let op", "ernstig") and v["summary"]["lines"]
    ecm = next(e for e in v["ecus"] if e["key"] == "7e0")
    assert ecm["source"] == "obd" and 0x0C in ecm["supported_pids"]
    assert [d["code"] for d in ecm["dtcs"]["stored"]] == ["P0420"]
    d = ecm["dtcs"]["stored"][0]
    assert {"code", "ftb", "status", "title_nl", "title_en", "explain_nl", "causes_nl", "severity", "system",
            "generic", "ecu", "kind"} <= set(d)
    dl = await (await client.get("/api/dtc")).json()
    assert dl["read_at"] and {x["code"] for x in dl["dtcs"]} >= {"P0420", "P0300"}
    fr = (await (await client.get("/api/freeze")).json())["frames"]
    assert fr and fr[0]["dtc"] == "P0420" and fr[0]["values"]
    pids = (await (await client.get("/api/pids")).json())["pids"]
    sup = {p["pid"] for p in pids if p["supported"]}
    assert {0x0C, 0x0D, 0x05} <= sup
    dl = await (await client.post("/api/dtc/read")).json()
    assert {x["kind"] for x in dl["dtcs"]} >= {"stored", "pending", "permanent"}


async def test_dtc_clear_needs_confirm(client):
    await connect_sim(client)
    h = ui_headers(client)                                  # v3.9: clearing fault codes is human-only (UI token)
    await _err(await client.post("/api/dtc/clear", json={"confirm": True}), 403, "blocked")
    await _err(await client.post("/api/dtc/clear", json={}, headers=h), 400, "blocked")
    await _err(await client.post("/api/dtc/clear", json={"confirm": "ja"}, headers=h), 400, "blocked")
    parked(client)
    r = await client.post("/api/dtc/clear", json={"confirm": True}, headers=h)
    assert r.status == 200, await r.text()
    res = await r.json()
    assert res["ok"] is True and res["per_ecu"] and isinstance(res["dtcs_after"], list)
    assert "P0420" not in {d["code"] for d in res["dtcs_after"] if d["kind"] == "stored"}


async def test_job_cancel(client):
    await connect_sim(client)
    job = await (await client.post("/api/scan", json={"deep": True})).json()
    await asyncio.sleep(0.3)
    r = await client.post(f"/api/jobs/{job['id']}/cancel")
    assert r.status == 200
    assert (await r.json())["state"] in ("cancelled", "done")


async def test_live_and_websocket(client):
    await connect_sim(client)
    async with client.ws_connect("/api/ws") as ws:
        first = await ws.receive_json(timeout=5)
        assert first["type"] == "state" and set(first["data"]) == STATE_KEYS
        await ws.send_json({"type": "ping"})
        msgs = await ws_collect(ws, {"pong"}, lambda m: True, 5)
        assert msgs and msgs[0] == {"type": "pong"}
        await _err(await client.post("/api/live", json={"pids": []}), 400, "bad_request")
        await _err(await client.post("/api/live", json={"pids": [300]}), 400, "bad_request")
        r = await client.post("/api/live", json={"pids": [0x0C, 0x0D, 0x05], "interval_ms": 100})
        assert (await r.json()) == {"running": True, "pids": [12, 13, 5], "interval_ms": 100}
        live = await ws_collect(ws, {"live"}, lambda m: len(m) >= 3, 10)
        assert len(live) >= 3
        vals = {v["key"]: v for v in live[-1]["data"]["values"]}
        assert {"rpm", "speed", "coolant_temp"} <= set(vals) and vals["rpm"]["ok"] and vals["rpm"]["text"]
        # restart with other PIDs replaces the set
        r = await client.post("/api/live", json={"pids": [0x0C]})
        assert (await r.json())["interval_ms"] == 250
        st = await (await client.get("/api/state")).json()
        assert st["live"]["running"] and st["live"]["pids"] == [12]
        assert (await (await client.delete("/api/live")).json()) == {"running": False}
        st = await (await client.get("/api/state")).json()
        assert not st["live"]["running"]


async def test_uds_endpoint_and_safety(client):
    await connect_sim(client)
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "22f190"})
    res = await r.json()
    assert r.status == 200 and res["ok"] and res["rx_id"] == 0x7E8 and res["data"].startswith("62f190")
    assert "ZARPAEBN0R7952024" in res["decoded"] and res["service"]
    r = await client.post("/api/uds", json={"tx_id": 0x18DA28F1, "extended": True, "data": "22f1 87"})
    assert (await r.json())["ok"]
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "22ffff"})
    res = await r.json()
    assert r.status == 200 and res["ok"] is False and res["nrc"] == 0x31 and res["nrc_text"]
    for write in ("2ef19001", "3101ff00", "1101", "27 01", "1002", "14ffffff", "04"):
        await _err(await client.post("/api/uds", json={"tx_id": 0x7E0, "data": write}), 403, "blocked")
    await _err(await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "zz"}), 400, "bad_request")
    await _err(await client.post("/api/uds", json={"data": "3e00"}), 400, "bad_request")
    await _err(await client.post("/api/uds", json={"tx_id": 0x6F0, "data": "3e00", "timeout": 0.2}),
               403, "blocked")                      # not a standard diagnostic address: needs allow_send
    await client.put("/api/settings", json={"allow_send": True})
    await _err(await client.post("/api/uds", json={"tx_id": 0x6F0, "data": "3e00", "timeout": 0.2}),
               504, "no_data")
    await client.put("/api/settings", json={"allow_write": True})
    # even with every setting on: the engine ECU is read-only and configuration writes only go through Functies
    await _err(await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "2ef19001"}), 403, "blocked")


async def test_ecu_scan_and_ecu_dtcs(client):
    await connect_sim(client)
    await _err(await client.post("/api/ecus/scan", json={"include_29bit": "ja"}), 400, "bad_request")
    await _err(await client.post("/api/ecus/scan", json={"buses": [7]}), 400, "bad_request")
    job = await (await client.post("/api/ecus/scan", json={"include_29bit": True, "buses": [0]})).json()
    assert job["kind"] == "ecu_scan"
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    v = await (await client.get("/api/vehicle")).json()
    keys = {e["key"] for e in v["ecus"]}
    assert {"7e0", "18da28f1", "18da40f1", "18da60f1"} <= keys
    abs_ecu = next(e for e in v["ecus"] if e["key"] == "18da28f1")
    assert abs_ecu["source"] == "uds" and abs_ecu["extended"] and abs_ecu["identification"]
    assert any(i["did"] == 0xF190 for i in abs_ecu["identification"])
    r = await client.post("/api/ecus/18da28f1/dtcs")
    dt = (await r.json())["dtcs"]
    assert r.status == 200 and dt and dt[0]["kind"] == "uds" and dt[0]["status"] and dt[0]["ftb"] is not None
    await _err(await client.post("/api/ecus/abc/dtcs"), 404, "bad_request")


async def test_monitor_endpoints_and_ws(client):
    await connect_sim(client)
    async with client.ws_connect("/api/ws") as ws:
        r = await client.post("/api/monitor/start", json={"bus": 0})
        assert (await r.json()) == {"running": True}
        await _err(await client.post("/api/monitor/start", json={"filters": [[1]]}), 400, "bad_request")
        msgs = await ws_collect(ws, {"monitor"}, lambda m: sum(len(x["data"]["rows"]) for x in m) > 20, 10)
        assert msgs
        m = msgs[-1]["data"]
        assert {"t", "fps", "dropped", "rows", "raw"} <= set(m) and len(m["raw"]) <= 200
        row = next(r for x in msgs for r in x["data"]["rows"])
        assert {"bus", "id", "x", "count", "hz", "d", "changed", "first", "last", "dlc", "msg", "signals"} <= set(row)
        assert len(row["changed"]) == len(row["d"])
    table = (await (await client.get("/api/monitor/table")).json())["rows"]
    assert table and all(r["bus"] == 0 for r in table)
    assert any(r["msg"] and r["signals"] for r in table), "simulator DBC (fca_giorgio) must decode rows"
    st = await (await client.get("/api/state")).json()
    assert st["monitor"]["running"] and st["monitor"]["bus"] == 0
    # filtered restart: only 0x7E8
    await client.post("/api/monitor/stop")
    await client.post("/api/monitor/clear")
    assert (await (await client.get("/api/monitor/table")).json())["rows"] == []
    await client.post("/api/monitor/start", json={"filters": [[0x7E8, 0x7FF]]})
    await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "3e00"})
    await asyncio.sleep(0.4)
    table = (await (await client.get("/api/monitor/table")).json())["rows"]
    assert table and {r["id"] for r in table} == {0x7E8}
    assert (await (await client.post("/api/monitor/stop")).json()) == {"running": False}


async def test_send_safety(client):
    await connect_sim(client)
    h = ui_headers(client)
    await _err(await client.post("/api/send", json={"bus": 0, "id": 0x123, "extended": False, "data": "0102"}, headers=h),
               403, "blocked")
    await client.put("/api/settings", json={"allow_send": True})
    await _err(await client.post("/api/send", json={"bus": 1, "id": 0x123, "extended": False, "data": "0102"}),
               403, "blocked")                                           # v3.9: raw frames only from the app itself
    await _err(await client.post("/api/send", json={"bus": 0, "id": 0x900, "extended": False, "data": "01"}, headers=h),
               400, "bad_request")
    parked(client)
    await _err(await client.post("/api/send", json={"bus": 0, "id": 0x123, "extended": False, "data": "0102"}, headers=h),
               403, "blocked")                                           # 500 kbit/s bus: engine/brakes/steering live there
    r = await client.post("/api/send", json={"bus": 1, "id": 0x123, "extended": False, "data": "0102"}, headers=h)
    assert r.status == 200 and (await r.json()) == {"ok": True}         # the slow comfort bus, standing still


async def test_dbc_endpoints(client, home):
    d = await (await client.get("/api/dbc")).json()
    assert [x["name"] for x in d["loaded"]] == ["obd2_responses"]
    assert {"fca_giorgio", "obd2_responses"} <= {x["name"] for x in d["available"]}
    r = await client.post("/api/dbc/load", json={"name": "fca_giorgio"})
    loaded = (await r.json())["loaded"]
    assert any(x["name"] == "fca_giorgio" and x["messages"] == 44 and x["source"] == "meegeleverd" for x in loaded)
    await _err(await client.post("/api/dbc/load", json={"name": "bestaat_niet"}), 404, "bad_request")
    dbc_text = ('VERSION ""\n\nBU_: X\n\nBO_ 291 TEST_MSG: 2 X\n'
                ' SG_ Speed : 0|16@1+ (0.1,0) [0|6553.5] "km/h" X\n')
    form = aiohttp.FormData()
    form.add_field("file", dbc_text.encode(), filename="mijn auto.dbc", content_type="application/octet-stream")
    r = await client.post("/api/dbc/load", data=form)
    assert r.status == 200, await r.text()
    assert any(x["name"] == "mijn_auto" and x["source"] == "upload" for x in (await r.json())["loaded"])
    assert (home / "dbc" / "mijn_auto.dbc").is_file()
    form = aiohttp.FormData()
    form.add_field("file", b"dit is geen dbc {{{", filename="kapot.dbc")
    await _err(await client.post("/api/dbc/load", data=form), 400, "bad_request")
    form = aiohttp.FormData()
    form.add_field("file", b"x", filename="iets.txt")
    await _err(await client.post("/api/dbc/load", data=form), 400, "bad_request")
    # the uploaded DBC decodes frames in the monitor
    s = sess(client)
    from autocan.core.model import CanFrame
    s.agg.on_frame(CanFrame(arb_id=291, data=bytes([0xE8, 0x03])))
    row = next(r for r in s.agg.table() if r["id"] == 291)
    assert row["msg"] == "TEST_MSG" and row["signals"][0]["value"] == 100.0 and row["signals"][0]["unit"] == "km/h"
    r = await client.delete("/api/dbc/mijn_auto")
    assert all(x["name"] != "mijn_auto" for x in (await r.json())["loaded"])
    await _err(await client.delete("/api/dbc/mijn_auto"), 404, "bad_request")
    # persisted list survives a new manager
    from autocan.session.dbcman import DbcManager
    m = DbcManager()
    await m.restore()
    assert {x["name"] for x in m.loaded()} == {"obd2_responses", "fca_giorgio"}


async def test_recordings_and_replay(client):
    await connect_sim(client)
    await _err(await client.post("/api/record/start", json={"format": "mp3"}), 400, "bad_request")
    await _err(await client.post("/api/record/mark", json={}), 400, "bad_request")
    r = await client.post("/api/record/start", json={"format": "jsonl", "note": "testrit"})
    res = await r.json()
    assert res["running"] and res["name"].endswith(".jsonl")
    name = res["name"]
    st = await (await client.get("/api/state")).json()
    assert st["monitor"]["running"], "recording starts the monitor when needed"
    await asyncio.sleep(0.6)
    assert (await (await client.post("/api/record/mark", json={"note": "hier"})).json()) == {"ok": True}
    await asyncio.sleep(0.4)
    stop = await (await client.post("/api/record/stop")).json()
    assert stop["running"] is False and stop["name"] == name and stop["frames"] > 100
    st = await (await client.get("/api/state")).json()
    assert not st["monitor"]["running"] and not st["recording"]["running"]
    items = (await (await client.get("/api/recordings")).json())["items"]
    it = next(i for i in items if i["name"] == name)
    assert it["frames"] == stop["frames"] and it["format"] == "jsonl" and it["size"] > 0 and it["duration_s"] > 0
    r = await client.get(f"/api/recordings/{name}")
    assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
    assert '"type": "header"' in (await r.text()).splitlines()[0]
    await _err(await client.get("/api/recordings/..%2Fsettings.json"), 400, "bad_request")
    await _err(await client.get("/api/recordings/niet.jsonl"), 404, "bad_request")
    # replay: replaces the current connection, monitor runs automatically
    r = await client.post("/api/connect", json={"kind": "replay", "transport": "virtual", "address": name,
                                                "options": {"speed": 2.0, "loop": True}})
    st = await r.json()
    assert r.status == 200 and st["conn"]["adapter"]["kind"] == "replay" and st["monitor"]["running"]
    await asyncio.sleep(0.8)
    rows = (await (await client.get("/api/monitor/table")).json())["rows"]
    assert rows and any(r["msg"] for r in rows)
    await _err(await client.post("/api/scan", json={}), 422, "unsupported")
    await _err(await client.delete(f"/api/recordings/{name}"), 400, "bad_request")
    await client.post("/api/disconnect")
    assert (await (await client.delete(f"/api/recordings/{name}")).json()) == {"ok": True}
    await _err(await client.delete(f"/api/recordings/{name}"), 404, "bad_request")


async def test_disconnect_stops_everything(client):
    await connect_sim(client)
    await client.post("/api/live", json={"pids": [12]})
    await client.post("/api/record/start", json={"format": "csv"})
    st = await (await client.post("/api/disconnect")).json()
    assert st["conn"]["state"] == "disconnected" and st["conn"]["adapter"] is None
    assert not st["live"]["running"] and not st["monitor"]["running"] and not st["recording"]["running"]


# ---- v3: high-rate polling hints ----------------------------------------------------------------------------------
async def test_live_fast_hint_is_validated_and_passed_to_the_poller(client):
    await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia"})
    await _err(await client.post("/api/live", json={"pids": [0x0D], "fast": [0x0C]}), 400, "bad_request")     # not one of the chosen
    await _err(await client.post("/api/live", json={"pids": [0x0D], "fast": "0D"}), 400, "bad_request")
    r = await client.post("/api/live", json={"pids": [0x0D, 0x0C, 0x05], "fast": [0x0C], "interval_ms": 100})
    assert r.status == 200
    from autocan.server.app import SESSION_KEY
    s = client.server.app[SESSION_KEY]
    assert s.live.fast == {0x0C} and set(s.live.pids) == {0x0D, 0x0C, 0x05}
    await client.delete("/api/live")


async def test_a_running_dyno_pull_gets_its_own_fast_polling_group(client):
    await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia"})
    from autocan.server.app import SESSION_KEY
    s = client.server.app[SESSION_KEY]
    gate = asyncio.Event()

    async def fake_pull(job):
        await gate.wait()
    job = s.jobs.start("dyno", fake_pull, exclusive=False)
    try:
        for _ in range(50):
            if "dyno" in s._polls:
                break
            await asyncio.sleep(0.05)
        group = s._polls["dyno"]
        assert set(group.pids) == {0x0D, 0x0C, 0x49} and set(group.fast) == set(group.pids) and group.ms == 50
        assert s.live.interval_ms == 50
    finally:
        gate.set()
    for _ in range(50):
        if job.state != "running" and "dyno" not in s._polls:
            break
        await asyncio.sleep(0.05)
    assert "dyno" not in s._polls
