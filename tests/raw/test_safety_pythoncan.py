"""python-can: activation needs heard traffic (finding A); a channel we made active goes back to listen-only on close
(finding B)."""
import uuid

import can
import pytest

from autocan.adapters import pythoncan
from autocan.adapters.pythoncan import PythonCanAdapter
from autocan.core.model import Blocked, CanFrame


@pytest.fixture
def channel():
    return f"autocan-safety-{uuid.uuid4().hex[:8]}"


async def test_silent_virtual_bus_refuses_to_go_active(channel):
    a = PythonCanAdapter("x", {"interface": "virtual", "channel": channel, "activity_wait": 0.05})
    try:
        await a.connect()
        with pytest.raises(Blocked) as ei:
            await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
        assert "verkeer" in str(ei.value)
        assert a.info.buses[0].listen_only and 0 in a._auto_passive
    finally:
        await a.close()


async def test_virtual_bus_with_traffic_goes_active_and_close_marks_it_passive_again(channel):
    other = can.Bus(interface="virtual", channel=channel)
    a = PythonCanAdapter("x", {"interface": "virtual", "channel": channel, "activity_wait": 2.0})
    try:
        await a.connect()
        other.send(can.Message(arbitration_id=0x3C0, data=b"\x00", is_extended_id=False))
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
        assert not a.info.buses[0].listen_only
    finally:
        await a.close()                                # a backend without listen-only mode: must not raise
        other.shutdown()
    assert a.info is not None and a.info.buses[0].listen_only


async def test_close_reopens_a_hardware_listen_only_channel_passively(channel, monkeypatch):
    monkeypatch.setattr(pythoncan, "_listen_only_kwargs", lambda iface: {"autocan_silent": True})
    other = can.Bus(interface="virtual", channel=channel)
    a = PythonCanAdapter("x", {"interface": "virtual", "channel": channel, "activity_wait": 2.0})
    opens: list[bool] = []
    real = a._open_bus

    def spy(ch):
        opens.append(ch.listen_only)
        return real(ch)

    a._open_bus = spy
    try:
        await a.connect()
        assert opens == [True]
        other.send(can.Message(arbitration_id=0x3C0, data=b"\x00", is_extended_id=False))
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
        assert opens == [True, False]                  # left listen-only by reopening
    finally:
        await a.close()
        other.shutdown()
    assert opens == [True, False, True]                # and was put back before the final shutdown
    assert a.info.buses[0].listen_only


async def test_close_survives_a_failing_restore(channel, monkeypatch):
    monkeypatch.setattr(pythoncan, "_listen_only_kwargs", lambda iface: {"autocan_silent": True})
    other = can.Bus(interface="virtual", channel=channel)
    a = PythonCanAdapter("x", {"interface": "virtual", "channel": channel, "activity_wait": 2.0})
    try:
        await a.connect()
        other.send(can.Message(arbitration_id=0x3C0, data=b"\x00", is_extended_id=False))
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
        monkeypatch.setattr(a, "_open_bus", lambda ch: (_ for _ in ()).throw(OSError("weg")))
    finally:
        await a.close()                                # must not raise
        other.shutdown()
