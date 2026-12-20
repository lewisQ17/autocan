"""Through the real app: the console, raw frames and agents still cannot reach drive-critical modules, even with every
setting on (docs/V6.md §2)."""
from tests.server.srv_helpers import connect_sim, parked, ui_headers


async def _write_on(client):
    r = await client.put("/api/settings", json={"allow_write": True, "allow_send": True})
    assert r.status == 200, await r.text()


async def test_console_actuator_routine_write_to_ecm_and_abs_refused(client):
    await connect_sim(client)
    await _write_on(client)
    parked(client)
    h = ui_headers(client)
    for tx in (0x7E0, 0x18DA28F1):
        for data in ("2f4a100301", "310102030", "2e123401"):
            if len(data) % 2:
                data += "0"
            r = await client.post("/api/uds", json={"tx_id": tx, "data": data}, headers=h)
            assert r.status == 403, (tx, data, await r.text())


async def test_raw_send_to_critical_id_refused(client):
    await connect_sim(client)
    await _write_on(client)
    parked(client)
    r = await client.post("/api/send", json={"id": 222, "data": "0102030405060708", "bus": 0}, headers=ui_headers(client))
    assert r.status in (400, 403), await r.text()
    r = await client.post("/api/send", json={"id": 0x7E0, "data": "052f4a10030100", "bus": 0}, headers=ui_headers(client))
    assert r.status in (400, 403), await r.text()


async def test_agent_without_ui_token_cannot_write_through_console(client):
    await connect_sim(client)
    await _write_on(client)
    r = await client.post("/api/uds", json={"tx_id": 0x7E0, "data": "2f4a100301"})
    assert r.status == 403
