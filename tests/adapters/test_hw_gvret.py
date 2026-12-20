"""GVRET (SavvyCAN / ESP32RET) byte streams as a real board produces them, including the ugly parts.

Frame layout: gvret.py docstring (SavvyCAN gvretserial.cpp, ESP32RET gvret_comm.cpp). The boot text is what an ESP32
prints on its UART before the firmware runs (Espressif ROM boot message format); it was not captured from a board.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "raw"))
from test_raw_gvret import FakeGvretDevice            # noqa: E402  (byte-level GVRET device, ESP32RET behaviour)

from autocan.adapters.gvret import GvretAdapter       # noqa: E402
from autocan.core.model import AdapterError, CanFrame, DiagRequest, NotConnected   # noqa: E402

ROM_BOOT = (b"ets Jun  8 2016 00:22:57\r\n\r\nrst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n"
            b"configsip: 0, SPIWP:0xee\r\nmode:DIO, clock div:2\r\nload:0x3fff0018,len:4\r\n\xf1\xf1\x00\r\n")


async def connect(dev, **opts):
    a = GvretAdapter("/dev/cu.fake", {"keepalive_s": 0.05, "dead_after_s": 0.3, "handshake_timeout": 0.3, **opts},
                     transport=dev)
    info = await a.connect()
    return a, info


async def test_boot_text_in_front_of_the_handshake_does_not_break_connect_or_invent_frames():
    dev = FakeGvretDevice()
    dev.push(ROM_BOOT)                                  # sits in the pipe before our first byte goes out
    a, info = await connect(dev)
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.1)
    assert got == []
    dev.device_frame(0x3C0, b"\x00", bus=0)             # real traffic on the bus: only then may AutoCAN transmit
    await asyncio.sleep(0.05)
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == b"\x41\x0d\x32"
    await a.close()


async def test_board_still_booting_misses_the_first_handshake_and_answers_the_second():
    dev = FakeGvretDevice()
    first = {"n": 0}
    real_write = dev.write

    async def write(data):
        first["n"] += 1
        if first["n"] == 1:                              # board is in its bootloader: eats the bytes
            dev.written += data
            return
        await real_write(data)

    dev.write = write
    a, info = await connect(dev, handshake_timeout=0.2)
    assert first["n"] >= 2 and a.connected
    await a.close()


async def test_cable_pulled_in_the_middle_of_a_frame_reports_lost_and_dispatches_no_half_frame():
    dev = FakeGvretDevice()
    a, _ = await connect(dev)
    got: list[CanFrame] = []
    lost: list[str] = []
    a.on_lost = lost.append
    await a.start_monitor(got.append)
    full = bytes([0xF1, 0]) + (1234).to_bytes(4, "little") + (0x123).to_bytes(4, "little") + bytes([8]) + b"\x01\x02\x03"
    dev._rx.put_nowait(full)                             # header + 3 of 8 data bytes, then silence
    dev._open = False                                    # the cable is gone: read() raises NotConnected
    await asyncio.sleep(0.8)
    assert got == []
    assert len(lost) == 1
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0d"))
    await a.close()


async def test_one_byte_per_read_and_back_to_back_frames():
    dev = FakeGvretDevice()
    a, _ = await connect(dev)
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    raw = bytearray()
    for i in range(20):
        raw += bytes([0xF1, 0]) + (1000 + i).to_bytes(4, "little") + (0x100 + i).to_bytes(4, "little") + bytes([2]) \
            + bytes([i, i]) + b"\x00"
    for b in raw:
        dev._rx.put_nowait(bytes([b]))
    await asyncio.sleep(0.2)
    assert [f.arb_id for f in got] == [0x100 + i for i in range(20)]
    await a.close()


async def test_esp32_reboot_in_the_middle_of_a_session_resets_the_clock_and_keeps_going():
    dev = FakeGvretDevice()
    a, _ = await connect(dev)
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    dev.micros = 5_000_000
    dev.device_frame(0x200, b"\x01")
    dev.micros = 10_000                                  # ESP32 rebooted: counter starts again
    dev.device_frame(0x201, b"\x02")
    await asyncio.sleep(0.1)
    assert [f.arb_id for f in got] == [0x200, 0x201]
    assert abs(got[1].ts - got[0].ts) < 5.0              # no jump of an hour into the future/past
    await a.close()
