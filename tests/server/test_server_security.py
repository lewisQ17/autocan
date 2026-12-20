"""Regression tests (review round): local-only guard, safety allowlist, NaN-safe JSON, live race, ECU names."""
from __future__ import annotations

import asyncio
import json

import aiohttp
import pytest
from srv_helpers import connect_sim, parked, sess, ui_headers, wait_job

from autocan.core.model import CanFrame
from autocan.server.hub import safe_dumps
from autocan.session import scan
from autocan.session.core import is_diag_id, isotp_service, needs_write
from autocan.session.dbcman import _fmt_value


async def _err(r, status: int, code: str = "blocked") -> dict:
    assert r.status == status, f"{r.status} != {status}: {await r.text()}"
    body = await r.json()
    assert body["code"] == code
    return body


# ---- Host / Origin / Sec-Fetch-Site / Content-Type ---------------------------------------------
async def test_host_header_must_match_loopback_name_and_our_port(client):
    port = client.server.port
    for host in (f"127.0.0.1:{port}", f"localhost:{port}"):
        r = await client.get("/api/state", headers={"Host": host})
        assert r.status == 200, host
    for bad in ("evil.example", f"evil.example:{port}", "127.0.0.1:1", f"localhost:{port + 1}", "127.0.0.1",
                f"127.0.0.1.evil.example:{port}"):
        await _err(await client.get("/api/state", headers={"Host": bad}), 403)
    # static files too (a rebinding page could otherwise read the UI)
    await _err(await client.get("/", headers={"Host": "evil.example"}), 403)


async def test_state_changing_requests_with_foreign_origin_are_refused(client):
    port = client.server.port
    own = f"http://127.0.0.1:{port}"
    for origin in ("http://evil.example", "null", f"http://127.0.0.1:{port + 1}", f"https://127.0.0.1:{port}",
                   f"http://localhost:{port}"):
        for method in ("POST", "PUT", "DELETE"):
            r = await client.request(method, "/api/settings" if method == "PUT" else "/api/disconnect",
                                     json={}, headers={"Origin": origin})
            await _err(r, 403)
    r = await client.post("/api/disconnect", json={}, headers={"Origin": own})
    assert r.status == 200                                     # the real UI is same-origin


async def test_websocket_upgrade_with_foreign_origin_is_refused(client):
    with pytest.raises(aiohttp.WSServerHandshakeError) as ei:
        await client.ws_connect("/api/ws", headers={"Origin": "http://evil.example"})
    assert ei.value.status == 403
    ws = await client.ws_connect("/api/ws", headers={"Origin": f"http://127.0.0.1:{client.server.port}"})
    msg = await ws.receive_json(timeout=5)
    assert msg["type"] == "state"
    await ws.close()
    ws = await client.ws_connect("/api/ws")                    # no Origin (non-browser client) is fine
    await ws.close()


async def test_cross_site_fetch_metadata_is_refused_even_without_origin(client):
    for site in ("cross-site", "same-site"):
        await _err(await client.get("/api/discover?ble=0", headers={"Sec-Fetch-Site": site}), 403)
    for site in ("same-origin", "none"):
        r = await client.get("/api/state", headers={"Sec-Fetch-Site": site})
        assert r.status == 200


async def test_json_endpoints_require_json_content_type(client):
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"):
        r = await client.post("/api/connect", data='{"kind":"simulator"}', headers={"Content-Type": ctype})
        await _err(r, 415, "bad_request")
    r = await client.post("/api/connect", data=b'{"kind":"simulator"}')          # no Content-Type at all
    await _err(r, 415, "bad_request")
    assert sess(client).conn.state.value == "disconnected"
    r = await client.put("/api/settings", data='{"theme":"light"}', headers={"Content-Type": "text/plain"})
    await _err(r, 415, "bad_request")
    # JSON works, and so does an empty body without any content type (the UI sends that for POST /api/disconnect)
    assert (await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual",
                                                    "address": "g"})).status == 200
    assert (await client.post("/api/disconnect")).status == 200


async def test_multipart_only_on_the_dbc_upload_route(client):
    form = aiohttp.FormData()
    form.add_field("file", b"VERSION \"\"\n", filename="x.dbc")
    r = await client.post("/api/settings", data=form)
    assert r.status in (404, 405, 415)
    r = await client.post("/api/live", data=form)
    await _err(r, 415, "bad_request")
    r = await client.post("/api/dbc/load", data=form)                    # accepted as multipart (content is junk)
    assert r.status in (200, 400)


def test_default_settings_theme_is_dark(home):
    from autocan.session.settings import DEFAULTS, Settings
    home.mkdir(parents=True, exist_ok=True)
    assert DEFAULTS["theme"] == "dark"
    assert Settings(home / "settings.json").get("theme") == "dark"


# ---- safety: allowlist ------------------------------------------------------------------------
@pytest.mark.parametrize("data", ["2ef19001", "3101ff00", "1101", "2701", "1002", "10 82", "14ffffff", "04", "08",
                                  "2f f1 90 03", "3001 07", "32", "33", "39", "3a", "2c01f200", "2a0101", "8600",
                                  "8303", "84", "20", "81", "82", "1004", "1041", "107e", "a01122", "fe", "00", "28",
                                  "3d", "34", "35", "36", "37", "38", "3b", "85", "87"])
async def test_everything_not_on_the_allowlist_needs_allow_write(client, data):
    await connect_sim(client)
    for tx in (0x7E0, 0x7DF):
        await _err(await client.post("/api/uds", json={"tx_id": tx, "data": data}), 403)


async def test_read_only_services_pass_and_write_flag_unlocks_the_rest(client):
    await connect_sim(client)
    for data in ("22f190", "1902ff", "3e00", "1001", "1003", "0100", "0902"):
        r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": data, "timeout": 0.5})
        assert r.status == 200, (data, await r.text())
    for data in ("3e80", "10 81"):                                   # allowed; suppressed positive response = no answer
        r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": data, "timeout": 0.2})
        assert r.status != 403, data
    # functional broadcast carries OBD modes only
    r = await client.post("/api/uds", json={"tx_id": 0x7DF, "data": "0100", "timeout": 0.2})
    assert r.status != 403                                           # OBD modes are fine on the broadcast address
    for data in ("22f190", "3e00", "1003"):
        await _err(await client.post("/api/uds", json={"tx_id": 0x7DF, "data": data}), 403)
    await _err(await client.post("/api/uds", json={"tx_id": 0x18DB33F1, "data": "1003"}), 403)
    # allow_write never unlocks a write to the engine ECU: it is read-only, always (docs/V2.md rule 2)
    await client.put("/api/settings", json={"allow_write": True})
    await _err(await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "3001 07", "timeout": 0.3}), 403)


async def test_uds_is_not_a_raw_can_transmitter(client):
    await connect_sim(client)
    for tx in (0x2B0, 0x123, 0x6F0, 0x7FF + 1, 0x18FEF100):
        r = await client.post("/api/uds", json={"tx_id": tx, "rx_id": tx + 1, "data": "a0112233445566",
                                                "timeout": 0.05})
        await _err(r, 403)
    s = sess(client)
    assert not any(row["id"] == 0x2B0 for row in s.agg.table())
    r = await client.post("/api/uds", json={"tx_id": 0x18DA28F1, "data": "22f187", "timeout": 0.5})
    assert r.status == 200                                                 # standard 29-bit diagnostic address
    # with allow_send the owner explicitly accepts custom ids (read-only services still pass the gate)
    await client.put("/api/settings", json={"allow_send": True})
    r = await client.post("/api/uds", json={"tx_id": 0x6F0, "data": "3e00", "timeout": 0.1})
    assert r.status in (200, 504, 422)


async def test_allow_send_alone_cannot_send_write_services_to_diagnostic_ids(client):
    await connect_sim(client)
    await client.put("/api/settings", json={"allow_send": True})
    h = ui_headers(client)                                               # v3.9: raw frames only from the app itself
    for data in ("042ef19001", "0231 01", "021001"[:6], "0211 01", "0327 01 00"[:8], "032f f1 90"):
        r = await client.post("/api/send", json={"id": 0x7E0, "data": data.replace(" ", "")}, headers=h)
        if data.replace(" ", "")[2:4] == "10":
            assert r.status == 200                                       # 10 01 is on the allowlist
        else:
            await _err(r, 403)
    # a first frame of a multi-frame write is recognised too, and a plain broadcast frame is untouched
    await _err(await client.post("/api/send", json={"id": 0x7E0, "data": "1010 2e f1 90 00 00"}, headers=h), 403)
    parked(client)
    r = await client.post("/api/send", json={"id": 0x123, "bus": 1, "data": "0102"}, headers=h)
    assert r.status == 200
    await client.put("/api/settings", json={"allow_write": True})
    await _err(await client.post("/api/send", json={"id": 0x7E0, "data": "042ef19001"}, headers=h), 403)


def test_policy_helpers():
    assert not needs_write(bytes.fromhex("22f190")) and not needs_write(bytes.fromhex("1003"))
    assert needs_write(bytes.fromhex("1002")) and needs_write(bytes.fromhex("1082")) and needs_write(b"\x2e")
    assert needs_write(bytes.fromhex("22f190"), functional=True) and not needs_write(b"\x01\x00", functional=True)
    assert needs_write(b"\x04", functional=True) and needs_write(b"")
    assert is_diag_id(0x7E0, False) and not is_diag_id(0x6F0, False) and not is_diag_id(0x7E0, True)
    assert is_diag_id(0x18DA10F1, True) and is_diag_id(0x18DB33F1, True) and not is_diag_id(0x18FEF100, True)
    assert isotp_service(bytes.fromhex("042ef19001")) == b"\x2e\xf1"
    assert isotp_service(bytes.fromhex("1010 2e f1 90".replace(" ", ""))) == b"\x2e\xf1"
    assert isotp_service(bytes.fromhex("2101")) == b"" and isotp_service(b"") == b""


# ---- NaN / Infinity never reach the browser ---------------------------------------------------
DBC_FLOAT = ('VERSION ""\n\nBU_: X\n\nBO_ 256 FLOATMSG: 8 X\n SG_ Speed : 0|32@1- (1,0) [0|0] "km/h" X\n\n'
             'SIG_VALTYPE_ 256 Speed : 1;\n')


def _strict(text: str):
    def boom(c):
        raise ValueError(f"invalid JSON token {c}")
    return json.loads(text, parse_constant=boom)


def test_nan_and_inf_become_null():
    assert _fmt_value(float("nan")) == (None, "ongeldig") and _fmt_value(float("inf")) == (None, "ongeldig")
    assert _strict(safe_dumps({"a": [float("nan"), {"b": float("-inf")}, 1.5]})) == {"a": [None, {"b": None}, 1.5]}


async def test_float_dbc_signal_with_nan_gives_valid_json_everywhere(client):
    form = aiohttp.FormData()
    form.add_field("file", DBC_FLOAT.encode(), filename="floatmsg.dbc")
    r = await client.post("/api/dbc/load", data=form)
    assert r.status == 200, await r.text()
    s = sess(client)
    s.agg.on_frame(CanFrame(arb_id=256, data=bytes.fromhex("ffffffff00000000")))
    text = await (await client.get("/api/monitor/table")).text()
    row = _strict(text)["rows"][0]
    assert row["signals"][0]["value"] is None and row["signals"][0]["text"] == "ongeldig"
    s.agg.on_frame(CanFrame(arb_id=256, data=bytes.fromhex("0000204100000000")))
    row = _strict(await (await client.get("/api/monitor/table")).text())["rows"][0]
    assert row["signals"][0]["value"] == 10.0


# ---- live: two concurrent starts must not leave an orphan poll loop --------------------------------
async def test_concurrent_live_start_leaves_one_loop(client):
    await connect_sim(client)
    await asyncio.gather(*(client.post("/api/live", json={"pids": [12, 13], "interval_ms": 100}) for _ in range(4)))
    await asyncio.sleep(0.3)
    polls = [t for t in asyncio.all_tasks() if t.get_name() == "live-poll" and not t.done()]
    assert len(polls) == 1, polls
    await client.delete("/api/live")
    await asyncio.sleep(0.1)
    assert not [t for t in asyncio.all_tasks() if t.get_name() == "live-poll" and not t.done()]


# ---- ECU names -------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,want", [
    ("INSTRUMENTENPANEEL SIMULATIE", "Instrumentenpaneel (simulatie)"),
    ("ABS ESC SIMULATIE", "ABS ESC (simulatie)"),
    ("ACC RADAR SIMULATIE", "ACC radar (simulatie)"),
    ("MOTORREGELING SIMULATIE", "Motorregeling (simulatie)"),
    ("BODYCOMPUTER", "Bodycomputer"),
    ("EPS 8HP GEN2", "EPS 8HP GEN2"),
    ("Motor (ECM)", "Motor (ECM)"),
    ("Mixed Case Name", "Mixed Case Name"),
    ("  ", ""),
])
def test_friendly_name(raw, want):
    assert scan.friendly_name(raw) == want


def test_set_ecu_name_keeps_dtc_ecu_and_freeze_frames_in_sync():
    e = scan.new_ecu(0x7E1, 0x7E9, False, 0, "uds")
    e["name"] = "Module 7E1"
    e["dtcs"]["stored"] = [scan.make_dtc("P0301", "stored", e["name"])]
    renames: dict[str, str] = {}
    scan.set_ecu_name(e, "STUURBEKRACHTIGING SIMULATIE", renames)
    assert e["name"] == "Stuurbekrachtiging (simulatie)" and renames == {"Module 7E1": e["name"]}
    assert e["dtcs"]["stored"][0]["ecu"] == e["name"]
    scan.set_ecu_name(e, "ANDERE NAAM", renames)                 # a name we did not generate is never replaced
    assert e["name"] == "Stuurbekrachtiging (simulatie)"


async def test_deep_scan_names_are_friendly_and_consistent(client):
    await connect_sim(client)
    job = await (await client.post("/api/scan", json={"deep": True})).json()
    job = await wait_job(client, job["id"], timeout=120)
    assert job["state"] == "done", job
    v = await (await client.get("/api/vehicle")).json()
    names = {e["name"] for e in v["ecus"]}
    assert "Instrumentenpaneel (simulatie)" in names and "ABS ESC (simulatie)" in names
    assert not any(n != n.lower() and n == n.upper() and len(n) > 4 and " " in n for n in names), names
    by_name = set(names)
    for d in (await (await client.get("/api/dtc")).json())["dtcs"]:
        assert d["ecu"] in by_name, d["ecu"]
    for f in (await (await client.get("/api/freeze")).json())["frames"]:
        assert f["ecu"] in by_name, f["ecu"]
    for line in v["summary"]["lines"]:
        assert not any(w in line for w in ("INSTRUMENTENPANEEL", "SIMULATIE")), line


# ---- recording.started -------------------------------------------------------------------------------
async def test_recording_started_timestamp_in_state(client):
    await connect_sim(client)
    st = await (await client.get("/api/state")).json()
    assert st["recording"]["started"] is None
    await client.post("/api/record/start", json={"format": "jsonl"})
    st = await (await client.get("/api/state")).json()
    import time
    assert st["recording"]["running"] and abs(time.time() - st["recording"]["started"]) < 10
    await client.post("/api/record/stop")
    assert (await (await client.get("/api/state")).json())["recording"]["started"] is None
