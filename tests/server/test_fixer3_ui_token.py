"""Fixer round for v3: the UI token is not handed to an agent's own requests; one LAN stranger cannot lock pairing."""
from __future__ import annotations

from autocan.server.app import UI_TOKEN_KEY
from test_server_lan import Clock, LanAccess, PairDenied, access, client as client, home as home, wrong  # noqa: F401
import pytest


async def test_index_carries_no_token_for_an_agent_request(client):
    token = client.server.app[UI_TOKEN_KEY]
    for hdr in ({"Authorization": "Bearer acan_x"}, {"X-AutoCAN-Client": "mcp"}):
        for path in ("/", "/index.html"):
            html = await (await client.get(path, headers=hdr)).text()
            assert token not in html, hdr
            assert 'name="autocan-ui-token" content=""' in html
    assert token in await (await client.get("/")).text()            # the browser still gets it


async def test_a_valid_token_next_to_an_agent_header_is_not_the_human(client):
    token = client.server.app[UI_TOKEN_KEY]
    origin = str(client.make_url("/")).rstrip("/")
    for extra in ({"Authorization": "Bearer acan_x"},):
        h = {"X-AutoCAN-UI": token, "Origin": origin, **extra}
        for method, path, body in (("PUT", "/api/agent/level", {"level": 4}), ("POST", "/api/agent/tokens", {"name": "t"}),
                                   ("POST", "/api/scripts/estop/release", {"confirm": True})):
            r = await client.session.request(method, client.make_url(path), json=body, headers=h)
            assert r.status == 403, (path, await r.text())
        r = await client.session.put(client.make_url("/api/settings"), json={"allow_write": True}, headers=h)
        assert r.status == 403
    st = await (await client.get("/api/agent/status")).json()
    assert st["level"] != 4


async def test_lan_code_not_shown_to_a_request_with_an_agent_header(client):
    token = client.server.app[UI_TOKEN_KEY]
    st = await (await client.get("/api/state", headers={"X-AutoCAN-UI": token, "Authorization": "Bearer acan_x"})).json()
    assert "code" not in st["lan"]
    ws = await client.ws_connect("/api/ws", headers={"Origin": f"http://127.0.0.1:{client.port}", "Authorization": "Bearer acan_x"})
    first = await ws.receive_json(timeout=5)
    assert "code" not in first["data"]["lan"]
    await ws.close()


def test_one_stranger_cannot_trigger_the_global_pairing_lock(tmp_path):
    clock = Clock()
    a = LanAccess(tmp_path / "d.json", 8742, clock=clock)
    first = a.code_shown
    bad = wrong(a)
    for _ in range(6):                                         # 5 tries, wait, 5 tries ... from one device
        for _ in range(5):
            with pytest.raises(PairDenied) as e:
                a.pair(bad, "10.0.0.66")
            assert e.value.status == 403
        clock.t += 61
    assert a.code_shown == first                               # the code was not rotated by one device
    assert a.pair(a.code_shown, "10.0.0.2")                    # the owner can still pair


# ---- Ontdekken: "Start met meekijken" must really start the monitor ---------------------------------------------------
async def test_decode_start_also_starts_the_monitor(client):
    from srv_helpers import connect_sim, sess
    await connect_sim(client)
    s = sess(client)
    assert s.monitor_running is False
    r = await client.post("/api/decode/start", json={})
    assert r.status == 200 and (await r.json())["running"] is True
    assert s.monitor_running is True                       # no silent 'De CAN-monitor staat uit' dead end
    st = await (await client.get("/api/state")).json()
    assert st["monitor"]["running"] is True
    await client.post("/api/decode/stop", json={})


async def test_decode_start_without_a_connection_says_so_instead_of_pretending(client):
    r = await client.post("/api/decode/start", json={})
    assert r.status == 409 and (await r.json())["code"] == "not_connected"
