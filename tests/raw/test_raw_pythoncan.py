import asyncio
import threading
import uuid

import can
import pytest

from autocan.adapters.pythoncan import PythonCanAdapter, dutch_error
from autocan.core.model import AdapterError, Blocked, CanFrame, DiagRequest
from autocan.protocols.obd import Obd


class VirtualEcu(threading.Thread):
    """OBD ECU on a python-can virtual channel (real python-can bus, other end of the wire)."""

    def __init__(self, channel: str):
        super().__init__(daemon=True)
        self.bus = can.Bus(interface="virtual", channel=channel)
        self.stop = threading.Event()
        self.seen: list[can.Message] = []
        self.awaiting_fc = False

    def run(self):
        vin = b"\x49\x02\x01" + b"ZAREAEBN0K7612345"
        while not self.stop.is_set():
            m = self.bus.recv(0.05)
            if m is None:
                continue
            self.seen.append(m)
            d = bytes(m.data)
            if m.arbitration_id in (0x7DF, 0x7E0) and d[:3] == b"\x02\x01\x0c":
                self.bus.send(can.Message(arbitration_id=0x7E8, is_extended_id=False,
                                          data=bytes.fromhex("04410c1af8555555")))
            elif m.arbitration_id == 0x7DF and d[:3] == b"\x02\x09\x02":
                self.bus.send(can.Message(arbitration_id=0x7E8, is_extended_id=False,
                                          data=bytes([0x10, len(vin)]) + vin[:6]))
                self.awaiting_fc = True
            elif m.arbitration_id == 0x7E0 and d[0] == 0x30 and self.awaiting_fc:
                self.awaiting_fc = False
                rest, sn = vin[6:], 1
                while rest:
                    chunk, rest = rest[:7], rest[7:]
                    self.bus.send(can.Message(arbitration_id=0x7E8, is_extended_id=False,
                                              data=bytes([0x20 | sn]) + chunk.ljust(7, b"\x55")))
                    sn += 1

    def close(self):
        self.stop.set()
        self.join(1)
        self.bus.shutdown()


@pytest.fixture
def channel():
    return f"autocan-test-{uuid.uuid4().hex[:8]}"


async def test_virtual_bus_obd_roundtrip(channel):
    ecu = VirtualEcu(channel)
    ecu.start()
    a = PythonCanAdapter(channel, {"interface": "virtual"})
    try:
        info = await a.connect()
        assert info.kind == "pythoncan" and info.buses[0].name == channel
        ecu.bus.send(can.Message(arbitration_id=0x3C0, is_extended_id=False, data=b"\x00"))   # bus must be heard first
        res = await a.request(DiagRequest(b"\x01\x0c"))
        assert res[0].rx_id == 0x7E8 and res[0].payload == b"\x41\x0c\x1a\xf8"
        assert await Obd(a).vin() == "ZAREAEBN0K7612345"
        fc = [m for m in ecu.seen if m.arbitration_id == 0x7E0]
        assert fc and bytes(fc[0].data) == bytes.fromhex("300000aaaaaaaaaa")
    finally:
        await a.close()
        ecu.close()


async def test_monitor_and_multi_channel_listen_only(channel):
    other = can.Bus(interface="virtual", channel=channel + "b")
    a = PythonCanAdapter("x", {"buses": [{"interface": "virtual", "channel": channel, "name": "OBD 6/14"},
                                         {"interface": "virtual", "channel": channel + "b", "listen_only": True}]})
    try:
        info = await a.connect()
        assert [b.listen_only for b in info.buses] == [True, True]    # passive by default, nothing is ACKed/sent
        assert info.extra["notes"]                    # virtual cannot do hardware listen-only
        got: list[CanFrame] = []
        await a.start_monitor(got.append, bus=1)
        other.send(can.Message(arbitration_id=0x18FEF100, is_extended_id=True, data=b"\x01\x02"))
        for _ in range(50):
            if got:
                break
            await asyncio.sleep(0.01)
        assert got[0].bus == 1 and got[0].extended and got[0].data == b"\x01\x02"
        with pytest.raises(Blocked):
            await a.send_frame(CanFrame(0x100, b"\x00", bus=1))
    finally:
        await a.close()
        other.shutdown()


async def test_recv_failure_reports_lost(channel):
    a = PythonCanAdapter(channel, {"interface": "virtual"})
    await a.connect()
    lost = []
    a.on_lost = lost.append

    def boom(timeout=None):
        raise can.CanOperationError("device unplugged")

    a._channels[0].bus.recv = boom
    for _ in range(100):
        if lost:
            break
        await asyncio.sleep(0.01)
    assert lost and "viel weg" in lost[0]
    await a.close()


async def test_unknown_interface_gives_dutch_error():
    a = PythonCanAdapter("can0", {"interface": "doesnotexist"})
    with pytest.raises(AdapterError) as ei:
        await a.connect()
    assert "Stuurprogramma" in str(ei.value) or "niet openen" in str(ei.value)


def test_dutch_error_mapping():
    assert "rechten" in dutch_error(PermissionError("x"), "socketcan", "can0")
    assert "bestaat niet" in dutch_error(OSError("No such device"), "socketcan", "can9")
    assert "ontbreekt" in dutch_error(ImportError("PCANBasic.dll"), "pcan", "PCAN_USBBUS1")
    assert "in gebruik" in dutch_error(OSError("Device or resource busy"), "slcan", "/dev/ttyACM0")


async def test_default_is_passive_and_bus_goes_active_on_first_send(channel):
    other = can.Bus(interface="virtual", channel=channel)
    a = PythonCanAdapter("x", {"interface": "virtual", "channel": channel})
    try:
        info = await a.connect()
        assert info.buses[0].listen_only and 0 in a._auto_passive
        other.send(can.Message(arbitration_id=0x3C0, is_extended_id=False, data=b"\x00"))   # traffic heard first
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))           # first real transmission activates the bus
        assert not a.info.buses[0].listen_only and 0 not in a._auto_passive
        msg = other.recv(1.0)
        while msg is not None and msg.arbitration_id != 0x123:
            msg = other.recv(1.0)
        assert msg is not None and msg.arbitration_id == 0x123
    finally:
        await a.close()
        other.shutdown()


async def test_explicit_listen_only_never_goes_active(channel):
    a = PythonCanAdapter("x", {"interface": "virtual", "channel": channel, "listen_only": True})
    try:
        await a.connect()
        assert not a._auto_passive
        with pytest.raises(Blocked):
            await a.send_frame(CanFrame(0x100, b"\x00", bus=0))
        assert a.info.buses[0].listen_only
    finally:
        await a.close()
