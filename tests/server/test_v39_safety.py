"""v3.9 safety: changing services and raw frames need the human in the app; the console never carries brick-able
services; DTC clear and DID scans are guarded; send/write switch off on disconnect (docs/ARCHITECTURE.md)."""
from __future__ import annotations

import pytest

from autocan.server.app import UI_TOKEN_KEY
from srv_helpers import connect_sim, sess


def ui(client) -> dict:
    origin = str(client.make_url("/")).rstrip("/")
    return {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": origin}


async def _blocked(r, status=403, match: str | None = None):
    body = await r.json()
    assert r.status == status, body
    assert body["code"] == "blocked", body
    if match:
        assert match in (body.get("message") or body.get("error") or str(body)), body
    return body


async def _on(client):
    r = await client.put("/api/settings", json={"allow_send": True, "allow_write": True})
    assert r.status == 200


async def test_uds_read_works_without_ui_token(client):
    await connect_sim(client)
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "22f190", "timeout": 0.5})
    assert r.status in (200, 504), await r.text()


async def test_uds_write_service_needs_ui_token_even_with_allow_write(client):
    await connect_sim(client)
    await _on(client)
    r = await client.post("/api/uds", json={"tx_id": 0x740, "data": "1401ffff", "timeout": 0.2})
    await _blocked(r, match="mens")


@pytest.mark.parametrize("data", ["1002", "1004", "2701", "280101", "8502", "2f550103", "1101", "3101ff00", "3d14", "3b0101"])
async def test_console_never_carries_brickable_services(client, data):
    await connect_sim(client)
    await _on(client)
    r = await client.post("/api/uds", json={"tx_id": 0x740, "data": data, "timeout": 0.2}, headers=ui(client))
    await _blocked(r)


async def test_raw_send_is_ui_only(client):
    await connect_sim(client)
    await _on(client)
    r = await client.post("/api/send", json={"bus": 1, "id": 0x3C0, "extended": False, "data": "01"})
    await _blocked(r)


async def test_raw_send_respects_comfort_bus_and_speed(client):
    await connect_sim(client)
    await _on(client)
    s = sess(client)
    s.bus.publish("speed", 0.0, "km/u", "obd", "Snelheid")
    r = await client.post("/api/send", json={"bus": 0, "id": 0x3C0, "extended": False, "data": "01"}, headers=ui(client))
    body = await _blocked(r)
    assert "comfortbus" in str(body) or "snelheid" in str(body).lower()


async def test_dtc_clear_is_ui_only_over_http(client):
    await connect_sim(client)
    r = await client.post("/api/dtc/clear", json={"confirm": True})
    await _blocked(r)


async def test_dtc_clear_refused_while_moving(client):
    await connect_sim(client)
    s = sess(client)

    async def no_refresh():
        return None
    s._refresh_safety_signals = no_refresh
    s.bus.publish("speed", 42.0, "km/u", "obd", "Snelheid")
    r = await client.post("/api/dtc/clear", json={"confirm": True}, headers=ui(client))
    await _blocked(r, match="stilstand")


async def test_dtc_clear_refused_during_estop(client):
    await connect_sim(client)
    sess(client).guard.trip_estop("test")
    r = await client.post("/api/dtc/clear", json={"confirm": True}, headers=ui(client))
    await _blocked(r, match="noodstop")


async def test_dtc_clear_keeps_codes_first(client):
    await connect_sim(client)
    s = sess(client)
    s.bus.publish("speed", 0.0, "km/u", "obd", "Snelheid")
    r = await client.post("/api/dtc/clear", json={"confirm": True}, headers=ui(client))
    body = await r.json()
    if r.status == 403 and "snelheid" in body.get("message", "").lower():
        pytest.skip("simulator gives no speed here")
    assert r.status == 200, body
    assert "dtcs_before" in body
    assert "dtcs_before_clear" in s.vehicle


async def test_didscan_refused_on_engine_ecu(client):
    await connect_sim(client)
    s = sess(client)
    s.vehicle = s._ensure_vehicle(s._diag())
    s.vehicle["ecus"].append({"key": "7e0", "tx_id": 0x7E0, "rx_id": 0x7E8, "extended": False, "bus": 0, "name": "ECM"})
    r = await client.post("/api/ecus/7e0/didscan", json={}, headers=ui(client))
    await _blocked(r, match="rij- of veiligheidssysteem")


async def test_send_write_switch_off_on_disconnect(client):
    await connect_sim(client)
    await _on(client)
    r = await client.post("/api/disconnect", json={})
    assert r.status == 200
    st = await (await client.get("/api/settings")).json()
    assert st["allow_send"] is False and st["allow_write"] is False


async def test_a_new_connection_starts_with_send_and_write_off(client):
    await connect_sim(client)
    await _on(client)
    await connect_sim(client)                       # connect again (another car?) without disconnecting first
    st = await (await client.get("/api/settings")).json()
    assert st["allow_send"] is False and st["allow_write"] is False
