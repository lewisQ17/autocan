"""GVRET emulator over plain TCP: binary handshake (as SavvyCAN sends it), frame streaming and transmit."""
from __future__ import annotations

import asyncio
import struct

import pytest

from autocan.sim import GvretEmulator, SimBus, VirtualCar


class GvretClient:
    """Minimal host-side parser following SavvyCAN connections/gvretserial.cpp."""

    def __init__(self, reader, writer):
        self.r = reader
        self.w = writer
        self.buf = bytearray()
        self.frames: list[tuple[int, int, bool, bytes]] = []    # (bus, id, ext, data)
        self.replies: list[tuple[int, bytes]] = []

    async def send(self, data: bytes) -> None:
        self.w.write(data)
        await self.w.drain()

    def _parse(self) -> None:
        sizes = {1: 4, 6: 10, 7: 6, 9: 2, 12: 1, 13: 15, 2: 2, 3: 15}
        b = self.buf
        while len(b) >= 2:
            if b[0] != 0xF1:
                del b[0]
                continue
            cmd = b[1]
            if cmd == 0:
                if len(b) < 11:
                    return
                n = b[10] & 0x0F
                if len(b) < 11 + n + 1:
                    return
                arb, = struct.unpack_from("<I", b, 6)
                self.frames.append((b[10] >> 4, arb & 0x7FFFFFFF, bool(arb & 0x80000000), bytes(b[11:11 + n])))
                assert b[11 + n] == 0
                del b[:12 + n]
            elif cmd == 22:
                if len(b) < 3 or len(b) < 3 + 5 * b[2]:
                    return
                n = 3 + 5 * b[2]
                self.replies.append((cmd, bytes(b[2:n])))
                del b[:n]
            elif cmd in sizes:
                if len(b) < 2 + sizes[cmd]:
                    return
                self.replies.append((cmd, bytes(b[2:2 + sizes[cmd]])))
                del b[:2 + sizes[cmd]]
            else:
                raise AssertionError(f"unexpected reply {cmd}")

    async def pump(self, seconds: float) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while loop.time() < end:
            try:
                data = await asyncio.wait_for(self.r.read(65536), max(0.01, end - loop.time()))
            except asyncio.TimeoutError:
                break
            if not data:
                break
            self.buf += data
            self._parse()

    def reply(self, cmd: int) -> bytes:
        for c, data in self.replies:
            if c == cmd:
                return data
        raise AssertionError(f"no reply {cmd}: {self.replies}")


async def make(broadcast: bool = True, buses: int = 3):
    car = VirtualCar(broadcast=broadcast, buses=buses)
    bus = SimBus(car)
    await car.start()
    emu = GvretEmulator(bus, port=0)
    port = await emu.start()
    r, w = await asyncio.open_connection("127.0.0.1", port)
    return car, emu, GvretClient(r, w)


@pytest.fixture
async def gv():
    car, emu, c = await make()
    yield c
    c.w.close()
    await emu.stop()
    await car.stop()


def frame_cmd(arb: int, data: bytes, bus: int = 0, ext: bool = False) -> bytes:
    return (b"\xf1\x00" + struct.pack("<I", arb | (0x80000000 if ext else 0)) + bytes([bus, len(data)]) + data
            + b"\x00")


async def test_handshake_like_savvycan(gv):
    # SavvyCAN GVRetSerial::connectDevice: E7 E7, F1 0C, F1 06, F1 07, F1 01, F1 09
    await gv.send(b"\xe7\xe7\xf1\x0c\xf1\x06\xf1\x07\xf1\x01\xf1\x09")
    await gv.pump(0.4)
    assert gv.reply(12) == b"\x03"
    params = gv.reply(6)
    assert params[0] == 0x01 and struct.unpack_from("<I", params, 1)[0] == 500_000
    assert params[5] == 0x01 and struct.unpack_from("<I", params, 6)[0] == 500_000
    build, = struct.unpack_from("<H", gv.reply(7), 0)
    assert build > 0
    assert len(gv.reply(1)) == 4
    assert gv.reply(9) == b"\xde\xad"
    await gv.send(b"\xf1\x0d\xf1\x16")
    await gv.pump(0.2)
    ext = gv.reply(13)
    assert ext[0] == 0x01 and struct.unpack_from("<I", ext, 1)[0] == 500_000
    fd = gv.reply(22)
    assert fd[0] == 3 and fd[1] == 0
    await gv.pump(1.0)                                             # the slowest messages come once a second
    # frames from all three buses are streamed
    assert {f[0] for f in gv.frames} == {0, 1, 2}
    assert any(f[1] == 0xDE and not f[2] for f in gv.frames)
    assert any(f[1] == 0x1E36001E and f[2] for f in gv.frames)


async def test_no_frames_before_binary_mode():
    car, emu, c = await make()
    try:
        await c.pump(0.3)
        assert c.frames == []
        await c.send(b"\xe7\xe7")
        await c.pump(0.3)
        assert len(c.frames) > 50
    finally:
        c.w.close()
        await emu.stop()
        await car.stop()


async def test_transmit_obd_request_and_flow_control():
    car, emu, c = await make(broadcast=False)
    try:
        await c.send(b"\xe7\xe7")
        await c.send(frame_cmd(0x7DF, bytes.fromhex("0201000000000000")))
        await c.pump(0.3)
        answers = {f[1]: f[3] for f in c.frames if f[1] in (0x7E8, 0x7E9)}
        assert answers[0x7E8][:3] == b"\x06\x41\x00" and answers[0x7E9][:3] == b"\x06\x41\x00"
        c.frames.clear()
        await c.send(frame_cmd(0x7E0, bytes.fromhex("0209020000000000")))
        await c.pump(0.2)
        assert [f[3][0] for f in c.frames if f[1] == 0x7E8] == [0x10]
        await c.send(frame_cmd(0x7E0, bytes.fromhex("3000000000000000")))
        await c.pump(0.2)
        assert [f[3][0] for f in c.frames if f[1] == 0x7E8] == [0x10, 0x21, 0x22]
        # 29-bit UDS to the ABS module
        c.frames.clear()
        await c.send(frame_cmd(0x18DA28F1, bytes.fromhex("023E00AAAAAAAAAA"), ext=True))
        await c.pump(0.2)
        assert any(f[1] == 0x18DAF128 and f[2] and f[3][:3] == b"\x02\x7e\x00" for f in c.frames)
    finally:
        c.w.close()
        await emu.stop()
        await car.stop()


async def test_listen_only_and_wrong_bitrate():
    car, emu, c = await make(broadcast=True)
    try:
        await c.send(b"\xe7\xe7")
        # bus 0: enabled + listen-only at 500k; bus 1: enabled at 250k (wrong bitrate)
        w0 = 0x80000000 | 0x40000000 | 0x20000000 | 500_000
        w1 = 0x80000000 | 0x40000000 | 250_000
        await c.send(b"\xf1\x05" + struct.pack("<II", w0, w1) + b"\xf1\x06")
        await c.pump(0.4)
        params = c.reply(6)
        assert params[0] == 0x11 and struct.unpack_from("<I", params, 6)[0] == 250_000
        c.frames.clear()
        await c.pump(0.3)
        buses = {f[0] for f in c.frames}
        assert 0 in buses and 1 not in buses
        # listen-only: our request is not transmitted, so no answer
        await c.send(frame_cmd(0x7DF, bytes.fromhex("0201000000000000")))
        await c.pump(0.2)
        assert not any(f[1] == 0x7E8 for f in c.frames)
        # disable bus 0 entirely
        await c.send(b"\xf1\x05" + struct.pack("<II", 0, w1))
        await c.pump(0.1)
        c.frames.clear()
        await c.pump(0.3)
        assert not any(f[0] == 0 for f in c.frames)
    finally:
        c.w.close()
        await emu.stop()
        await car.stop()


async def test_two_clients_see_each_others_frames_and_garbage_is_ignored():
    car, emu, a = await make(broadcast=False)
    try:
        r, w = await asyncio.open_connection("127.0.0.1", emu.port)
        b = GvretClient(r, w)
        await a.send(b"\xe7\xe7")
        await b.send(b"\xe7\xe7")
        await asyncio.gather(a.pump(0.1), b.pump(0.1))      # both sessions in binary mode first
        await a.send(b"hello\r\n\xf1\xfe\xf1\x63" + frame_cmd(0x123, b"\x01\x02\x03", bus=1))
        await asyncio.gather(a.pump(0.3), b.pump(0.3))
        assert (1, 0x123, False, b"\x01\x02\x03") in b.frames
        assert not any(f[1] == 0x123 for f in a.frames), "no echo to the sender"
        w.close()
    finally:
        a.w.close()
        await emu.stop()
        await car.stop()
