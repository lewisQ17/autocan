"""The live door, tested with AutoCAN's own GVRET adapter as the other program."""
from __future__ import annotations

import asyncio
import socket

import pytest

from autocan.adapters.gvret import GvretAdapter, encode_fd_frame, encode_frame
from autocan.can.door import BUFFER_MAX, Door
from autocan.core.model import CanFrame
from can_helpers import area, call, connect, sent, sess, until


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def open_door(c) -> int:
    port = free_port()
    st = await call(c, "PUT", "/door", {"enabled": True, "port": port})
    assert st["running"] and st["port"] == port and st["host"] == "127.0.0.1"
    return port


async def test_off_by_default_and_only_on_this_computer(client):
    st = await call(client, "GET", "/door")
    assert not st["enabled"] and not st["running"] and area(client).door._server is None
    await open_door(client)
    assert {s.getsockname()[0] for s in area(client).door._server.sockets} == {"127.0.0.1"}


async def test_own_gvret_adapter_sees_the_same_traffic(client):
    await connect(client, send=False)
    port = await open_door(client)
    ad = GvretAdapter(f"127.0.0.1:{port}", {"transport": "tcp"})
    info = await ad.connect()
    try:
        assert [b.bitrate for b in info.buses] == [500_000, 125_000, 500_000]
        got: list[CanFrame] = []
        await ad.start_monitor(got.append)
        start = area(client).buffer.head
        await until(lambda: len(got) > 300)
        mine = [(f.bus, f.arb_id, f.extended, f.data) for f in area(client).buffer.select(lo=start - 500)]
        theirs = [(f.bus, f.arb_id, f.extended, f.data) for f in got[:300]]
        at = next(i for i in range(len(mine)) if mine[i:i + 20] == theirs[:20])
        assert mine[at:at + 300] == theirs                                  # every message, in order, none twice
        st = await call(client, "GET", "/door")
        assert st["clients"][0]["dropped"] == 0 and st["clients"][0]["sent"] > 300
    finally:
        await ad.close()
    await until(lambda: not area(client).door.clients)


async def test_receive_only(client):
    """With sending allowed and the simulator connected, a frame of the other program still goes nowhere."""
    await connect(client)
    port = await open_door(client)
    car = sess(client).conn.adapter.car
    r, w = await asyncio.open_connection("127.0.0.1", port)
    before = car.frames_in
    w.write(b"\xe7\xe7" + encode_frame(0x3C0, b"\x05\x00\x00\x00", 1) * 3 + encode_fd_frame(0x3C0, bytes(12), 1) + b"\xf1\x09")
    buf = b""
    while b"\xf1\x09\xde\xad" not in buf:                                   # the parser is still in step after the frames
        buf += await asyncio.wait_for(r.read(4096), 2)
    await asyncio.sleep(0.05)
    st = await call(client, "GET", "/door")
    assert st["ignored"] == 4 and not sent(client) and car.frames_in - before < 3       # (AutoCAN's own read questions)
    w.close()


async def test_a_slow_program_never_slows_the_monitor(client, monkeypatch):
    monkeypatch.setattr("autocan.can.door.BUFFER_MAX", BUFFER_MAX // 16)     # the system may swallow megabytes by itself (Linux)
    port = await open_door(client)
    door, agg = area(client).door, sess(client).agg
    r, w = await asyncio.open_connection("127.0.0.1", port)                 # connects and never reads
    w.write(b"\xe7\xe7")
    await until(lambda: door.clients and door.clients[0].binary)
    loop = asyncio.get_running_loop()
    f = CanFrame(0x100, bytes(8), bus=0)
    t0, worst = loop.time(), 0.0
    for _ in range(100):
        t1 = loop.time()
        for _ in range(1500):
            agg.on_frame(f)
        worst = max(worst, loop.time() - t1)
        agg.flush()
        await asyncio.sleep(0)
    c = door.clients[0]
    assert agg.total == 150_000 and agg.dropped == 0                        # the monitor missed nothing
    assert c.dropped > 0 and len(c._out) <= BUFFER_MAX // 16 + 100                # the program did, and memory stays bounded
    assert loop.time() - t0 < 20
    w.close()


async def test_port_in_use_and_bad_ports(client, home):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        out = await call(client, "PUT", "/door", {"enabled": True, "port": s.getsockname()[1]}, status=400)
    assert "ander programma" in out["error"] and not (await call(client, "GET", "/door"))["enabled"]
    for bad in (0, 80, 70000, "23", True):
        await call(client, "PUT", "/door", {"port": bad}, status=400)


async def test_port_23_without_rights_says_so(client, monkeypatch):
    async def no(*a, **k):
        raise PermissionError(13, "nee")
    monkeypatch.setattr(asyncio, "start_server", no)
    out = await call(client, "PUT", "/door", {"enabled": True, "port": 23}, status=400)
    assert "beheerdersrechten" in out["error"] and "2323" in out["error"]


async def test_setting_is_kept_and_the_door_closes_with_the_app(home):
    from aiohttp.test_utils import TestClient, TestServer

    from autocan.server.app import make_app
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        port = await open_door(c)
        r, w = await asyncio.open_connection("127.0.0.1", port)
        await until(lambda: area(c).door.clients)
        door = area(c).door
    assert not door.running and not door.clients
    assert await asyncio.wait_for(_ended(r), 2)
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:   # next start: open again, as chosen
        assert (await call(c, "GET", "/door"))["running"]
        assert not (await call(c, "PUT", "/door", {"enabled": False}))["running"]
        assert area(c).door.on_frame not in sess(c).agg.observers


async def _ended(r) -> bool:
    try:
        return await r.read() == b""
    except ConnectionError:
        return True


def test_a_damaged_setting_means_off(tmp_path):
    p = tmp_path / "door.json"
    p.write_text('{"enabled": "ja", "port": 7}')
    d = Door(None, p)
    assert not d.enabled and d.port == 2323
