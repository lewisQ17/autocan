"""Regression tests for the safety findings of the v2 review (raw UDS/send paths, UI token, recorder limits)."""
from __future__ import annotations

import asyncio

import pytest

from autocan.server.app import UI_TOKEN_KEY
from autocan.session import recorder as rec_mod
from autocan.session.core import isotp_service_strict
from autocan.core.model import CanFrame
from srv_helpers import connect_sim, sess, ui_headers


async def _blocked(r, status=403):
    body = await r.json()
    assert r.status == status, body
    assert body["code"] == "blocked", body
    return body


# ---- rule 1: /api/uds never transmits on a drive-critical DBC id -------------------------------------
@pytest.mark.parametrize("tx", [502, 238])         # LKA_COMMAND (CAMERA), ABS_1
async def test_uds_never_sends_on_dbc_critical_ids_even_with_allow_send(client, tx):
    await connect_sim(client)
    s = sess(client)
    assert s.guard.is_dbc_critical_id(tx)
    await client.put("/api/settings", json={"allow_send": True, "allow_write": True})
    r = await client.post("/api/uds", json={"tx_id": tx, "data": "22aabbccddee", "timeout": 0.05})
    await _blocked(r)


async def test_uds_custom_ids_still_work_with_allow_send(client):
    await connect_sim(client)
    await client.put("/api/settings", json={"allow_send": True})
    r = await client.post("/api/uds", json={"tx_id": 0x6F0, "data": "3e00", "timeout": 0.1})
    assert r.status in (200, 504)                                   # designed: an owner with custom diagnostic ids


# ---- rule 8 + settings: the UI header is a per-process secret, not a constant -------------------------
async def test_forged_constant_ui_header_does_not_pass(client):
    origin = str(client.make_url("/")).rstrip("/")
    forged = {"X-AutoCAN-UI": "1", "Origin": origin}
    for path, body in (("/api/scripts/estop/release", {"confirm": True}),
                       ("/api/coding/apply", {"plan_id": "x", "confirm": True}),
                       ("/api/coding/probe", {"ecu": "740", "did": "2023", "confirm": True}),
                       ("/api/agent/proposals/abc/approve", {"confirm": True}),
                       ("/api/learned/abc/test", {"confirm": True})):
        await _blocked(await client.post(path, json=body, headers=forged))
    r = await client.put("/api/settings", json={"allow_write": True, "allow_send": True}, headers={"X-AutoCAN-UI": "1"})
    await _blocked(r)
    r = await client.session.put(client.make_url("/api/settings"), json={"allow_write": True})
    await _blocked(r)                                              # no header at all (client.put adds one for UI calls)
    st = await (await client.get("/api/settings")).json()
    assert not st.get("allow_write") and not st.get("allow_send")


async def test_real_token_passes_and_is_embedded_in_index(client):
    token = client.server.app[UI_TOKEN_KEY]
    assert len(token) >= 24 and token != "1"
    html = await (await client.get("/")).text()
    assert f'name="autocan-ui-token" content="{token}"' in html
    assert token in await (await client.get("/index.html")).text()
    r = await client.put("/api/settings", json={"theme": "light"}, headers={"X-AutoCAN-UI": token})
    assert r.status == 200
    r = await client.post("/api/scripts/estop/release", json={"confirm": True},
                          headers={"X-AutoCAN-UI": token, "Origin": str(client.make_url("/")).rstrip("/")})
    assert r.status == 200


async def test_two_apps_have_different_tokens(home):
    from autocan.server.app import make_app
    assert make_app()[UI_TOKEN_KEY] != make_app()[UI_TOKEN_KEY]


# ---- /api/send: unparseable ISO-TP on a diagnostic id counts as a possible write ---------------------
@pytest.mark.parametrize("tx,ext", [(0x7E0, False), (0x18DA28F1, True)])
@pytest.mark.parametrize("data", ["00042ef19001",       # CAN-FD single-frame escape (SF_DL = 0)
                                  "f1042ef19001",       # extended-addressing target byte first
                                  "2e f1 90 01 02",     # bare consecutive frame
                                  "0832ef1900000000",   # SF_DL > 7
                                  "0322f1",             # SF_DL longer than the frame
                                  "",                   # empty frame
                                  "42ef1900"])
async def test_send_fails_closed_on_unreadable_isotp_for_diag_ids(client, tx, ext, data):
    await connect_sim(client)
    await client.put("/api/settings", json={"allow_send": True})
    r = await client.post("/api/send", json={"id": tx, "extended": ext, "data": data.replace(" ", "")})
    await _blocked(r)


def test_isotp_service_strict_cases():
    assert isotp_service_strict(bytes.fromhex("0322f190")) == b"\x22\xf1"
    assert isotp_service_strict(bytes.fromhex("1010 2e f1 90 00 00".replace(" ", ""))) == b"\x2e\xf1"
    assert isotp_service_strict(bytes.fromhex("300000")) == b""             # flow control
    for bad in ("", "0022f190", "2e01", "f1042ef19001", "0822f19000000000", "0222"):
        assert isotp_service_strict(bytes.fromhex(bad)) is None, bad


async def test_send_unreadable_isotp_never_reaches_the_adapter(client):
    await connect_sim(client)
    await client.put("/api/settings", json={"allow_send": True})
    ad = sess(client).conn.adapter
    sent: list = []
    orig = ad.send_frame

    async def spy(f):
        sent.append(f)
        return await orig(f)
    ad.send_frame = spy
    h = ui_headers(client)
    await _blocked(await client.post("/api/send", json={"id": 0x7E0, "data": "00042ef19001"}, headers=h))
    assert sent == []
    r = await client.post("/api/send", json={"id": 0x7E0, "data": "0322f190"}, headers=h)     # a normal read still goes
    assert r.status == 200 and len(sent) == 1


# ---- recorder: size / age / free-disk limits ----------------------------------------------------------
async def test_recorder_stops_itself_at_the_size_limit(home, monkeypatch):
    monkeypatch.setattr(rec_mod, "MAX_BYTES", 2000)
    monkeypatch.setattr(rec_mod, "FLUSH_EVERY", 0.05)
    r = rec_mod.Recorder()
    reasons: list[str] = []
    stopped = asyncio.Event()

    def on_limit(reason):
        reasons.append(reason)
        asyncio.get_running_loop().create_task(_stop())

    async def _stop():
        await r.stop()
        stopped.set()
    r.on_limit = on_limit
    await r.start("jsonl")
    for i in range(200):
        r.add(CanFrame(arb_id=0x100 + i, data=b"\x01\x02\x03\x04", bus=0, ts=1000.0 + i))
    await asyncio.wait_for(stopped.wait(), 5)
    assert reasons and "automatisch gestopt" in reasons[0]
    assert not r.running


async def test_recorder_without_callback_stops_on_age_and_on_free_disk(home, monkeypatch):
    monkeypatch.setattr(rec_mod, "FLUSH_EVERY", 0.05)
    r = rec_mod.Recorder()
    await r.start("jsonl", max_seconds=0.2)
    await asyncio.sleep(0.8)
    assert not r.running and "automatisch gestopt" in (r.limit_reason or "")
    # free disk
    monkeypatch.setattr(rec_mod.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    r2 = rec_mod.Recorder()
    await r2.start("jsonl")
    await asyncio.sleep(0.4)
    assert not r2.running and "schijf" in (r2.limit_reason or "")


async def test_script_started_recording_has_a_short_cap(client, monkeypatch):
    await connect_sim(client)
    s = sess(client)
    res = s._script_record("start", "test")
    if asyncio.iscoroutine(res):
        await res
    assert s.recorder.max_seconds == rec_mod.SCRIPT_MAX_SECONDS
    await s.record_stop()
