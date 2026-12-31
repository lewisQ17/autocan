"""Safety: a passive bus only becomes active (ACK + transmit) after valid traffic was heard on it (finding A),
and the dongle goes back to listen-only when closing (finding B)."""
import asyncio
import time

import pytest

from autocan.core.model import AdapterInfo, Blocked, BusInfo, CanFrame, DiagRequest
from autocan.adapters.raw_base import ACTIVITY_MAX_AGE

from .fakes import FakeEcu, FakeRawAdapter
from .test_raw_gvret import FakeGvretDevice, _bus_words, connect


class PassiveFake(FakeRawAdapter):
    """FakeRawAdapter whose buses start passive and may be activated on demand (like GVRET / python-can)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.configured: list[tuple[int, bool | None]] = []

    async def _open(self) -> AdapterInfo:
        info = await super()._open()
        self._auto_passive = {b.index for b in info.buses}
        return info

    async def configure_bus(self, bus, bitrate=None, listen_only=None, fd=None, data_bitrate=None):
        self.configured.append((bus, listen_only))
        if bitrate is not None:
            self._bus_info(bus).bitrate = bitrate
        if listen_only is not None:
            self._bus_info(bus).listen_only = bool(listen_only)


def echo_ecu():
    return FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x41\x0d\x32" if p == b"\x01\x0d" else None)


async def passive(**opts):
    a = PassiveFake([echo_ecu()], options={"activity_wait": 0.05, **opts}, listen_only=(0,))
    await a.connect()
    return a


def heard(a, bus=0, age=0.0):
    a._last_rx[bus] = time.time() - age


async def test_request_on_a_silent_bus_is_blocked_and_nothing_is_sent():
    a = await passive()
    with pytest.raises(Blocked) as ei:
        await a.request(DiagRequest(b"\x01\x0d"))
    assert "verkeer" in str(ei.value) and "500" in str(ei.value)
    assert a.configured == [] and a.sent == [] and a.info.buses[0].listen_only
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    assert a.configured == [] and a.info.buses[0].listen_only


async def test_bus_with_recent_valid_traffic_may_go_active():
    a = await passive()
    heard(a)
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == b"\x41\x0d\x32"
    assert a.configured == [(0, False)] and not a.info.buses[0].listen_only


async def test_stale_traffic_does_not_count():
    a = await passive()
    heard(a, age=ACTIVITY_MAX_AGE + 1)
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    assert a.configured == []


async def test_error_frames_and_own_echoes_do_not_count_as_traffic():
    a = await passive()
    a._dispatch(CanFrame(0x000, b"", bus=0, error=True))
    a._dispatch(CanFrame(0x123, b"\x01", bus=0, rx=False))
    assert a.bus_activity(0) is None
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    a._dispatch(CanFrame(0x123, b"\x01", bus=0))
    assert a.bus_activity(0) is not None


async def test_traffic_that_arrives_during_the_short_wait_is_enough():
    a = await passive(activity_wait=1.0)
    asyncio.get_running_loop().call_later(0.2, a._dispatch, CanFrame(0x3C0, b"\x00" * 8, bus=0))
    await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    assert a.configured == [(0, False)]


async def test_default_bus_when_the_adapter_reports_none_starts_passive():
    class NoBuses(FakeRawAdapter):
        async def _open(self):
            return AdapterInfo(kind="fake", name="Fake", transport="virtual", address="fake", buses=[])

    a = NoBuses()
    await a.connect()
    assert a.info.buses[0].listen_only
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))


# ---- GVRET ---------------------------------------------------------------------------------------
def active_buses(dev):
    w0, w1 = _bus_words(dev)[-1]
    return [bool(w & 0x40000000 and not w & 0x20000000) for w in (w0, w1)]


async def gvret_active_device(**kw):
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    dev.bus_params = [(0x01, 500000), (0x01, 500000)]
    a, _ = await connect(dev, activity_wait=0.05, **kw)
    return dev, a


async def test_gvret_request_without_traffic_is_blocked_and_the_device_stays_listen_only():
    dev, a = await gvret_active_device()
    n = len(dev.config_writes)
    with pytest.raises(Blocked):
        await a.request(DiagRequest(b"\x01\x0d"))
    assert len(dev.config_writes) == n and dev.sent_frames == []
    assert active_buses(dev) == [False, False] and a.info.buses[0].listen_only
    await a.close()


async def test_gvret_goes_active_after_traffic_and_back_to_listen_only_on_close():
    dev, a = await gvret_active_device()
    dev.device_frame(0x3C0, b"\x00\x01", bus=0)
    await asyncio.sleep(0.05)
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == b"\x41\x0d\x32"
    assert active_buses(dev) == [True, False]
    n = len(dev.config_writes)
    await a.close()
    assert len(dev.config_writes) > n
    assert active_buses(dev) == [False, False]
    w0, _ = _bus_words(dev)[-1]
    assert w0 & 0x40000000 and w0 & 0x20000000        # still enabled (same speed), listen-only bit set again


async def test_gvret_close_never_raises_when_the_restore_write_fails():
    dev, a = await gvret_active_device()
    dev.device_frame(0x3C0, b"\x00", bus=0)
    await asyncio.sleep(0.05)
    await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    assert active_buses(dev) == [True, False]
    orig = dev.write

    async def failing(data):
        if data[:2] == b"\xf1\x05":
            raise OSError("usb weg")
        await orig(data)

    dev.write = failing
    await a.close()                                    # must not raise
    assert not dev.is_open


@pytest.fixture
def fresh_memory(monkeypatch):
    """What this process put in listen-only is remembered per device; not from one test to the next."""
    from autocan.adapters import gvret
    monkeypatch.setattr(gvret, "_RESTORED", set())
    monkeypatch.setattr(gvret, "_DEVICE_AT", {})


async def test_gvret_a_choice_of_a_person_or_another_device_ends_what_we_remember(fresh_memory):
    async def reconnect(**opts):
        dev = FakeGvretDevice(nbuses=2, fd_capable=False)
        dev.bus_params = [(0x11, 500000), (0x11, 500000)]
        a, _ = await connect(dev, activity_wait=0.05, **opts)
        passive = set(a._auto_passive)
        return a, passive
    _dev, a = await gvret_active_device()
    await a.close()
    a, passive = await reconnect()
    assert passive == {0, 1}
    await a.configure_bus(1, listen_only=True)          # a person says: bus 1 only listens
    await a.close()
    a, passive = await reconnect()
    assert passive == {0}
    await a.close()
    from autocan.adapters import gvret
    gvret._DEVICE_AT["/dev/cu.fake"] = b"another device"
    a, passive = await reconnect()
    assert passive == set()
    await a.close()


async def test_gvret_listen_only_chosen_by_the_owner_is_never_lifted_after_a_reconnect(fresh_memory):
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    dev.bus_params = [(0x01, 500000), (0x11, 500000)]  # bus 1 was listen-only before we came
    a, _ = await connect(dev, activity_wait=0.05)
    await a.close()
    dev.bus_params = [(0x11, 500000), (0x11, 500000)]
    a2, _info = await connect(dev, activity_wait=0.05)
    assert a2._auto_passive == {0}
    await a2.close()


async def test_gvret_reconnect_after_our_own_restore_can_still_activate(fresh_memory):
    dev, a = await gvret_active_device()
    dev.device_frame(0x3C0, b"\x00", bus=0)
    await asyncio.sleep(0.05)
    await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    await a.close()
    dev.bus_params = [(0x11, 500000), (0x11, 500000)]  # what the device now reports: enabled + listen-only
    a2, info = await connect(dev, activity_wait=0.05)
    assert a2._auto_passive == {0, 1} and info.buses[0].listen_only
    await a2.close()


async def test_gvret_bitrate_change_forgets_earlier_traffic():
    dev, a = await gvret_active_device()
    dev.device_frame(0x3C0, b"\x00", bus=0)
    await asyncio.sleep(0.05)
    assert a.bus_activity(0) is not None
    await a.configure_bus(0, bitrate=250000)
    assert a.bus_activity(0) is None
    with pytest.raises(Blocked) as ei:
        await a.send_frame(CanFrame(0x123, b"\x01", bus=0))
    assert "250" in str(ei.value)
    await a.close()


async def test_gvret_guessed_500k_on_a_bus_without_known_speed_is_never_activated_blind():
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    dev.bus_params = [(0x01, 500000), (0x01, 0)]       # bus 1 enabled but the device reports no speed
    a, info = await connect(dev, activity_wait=0.05)
    assert info.buses[1].bitrate == 500_000 and info.buses[1].listen_only      # guessed, listening only
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x123, b"\x01", bus=1))
    assert info.buses[1].listen_only
    await a.close()
