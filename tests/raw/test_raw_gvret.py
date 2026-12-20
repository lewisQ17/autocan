import asyncio

import pytest

from autocan.adapters import gvret
from autocan.adapters.gvret import GvretAdapter, GvretParser, Reply, RxFrame, TimestampMapper
from autocan.core.model import AdapterError, CanFrame, Capability, DiagRequest, NotConnected
from autocan.core.transport_base import Transport


class FakeGvretDevice(Transport):
    """Byte-level GVRET device (ESP32RET gvret_comm.cpp behaviour) with an OBD ECU on bus 0."""
    kind = "serial"

    def __init__(self, nbuses=3, silent=False, fd_capable=True):
        super().__init__("/dev/cu.fake", {})
        self._open = False
        self._rx = asyncio.Queue()
        self.nbuses = nbuses
        self.silent = silent
        self.fd_capable = fd_capable
        self.written = bytearray()
        self.config_writes: list[bytes] = []
        self.sent_frames: list[tuple[int, bool, int, bytes]] = []
        self.micros = 4_000_000_000          # close to the 32-bit wrap
        self.keepalive_answers = True
        self.bus_params = [(0x01, 500000), (0x11, 125000)]       # (flags: bit0-3 enabled, bit4 listen-only; bitrate)
        self.binary = False
        self._buf = bytearray()

    async def open(self):
        self._open = True

    async def close(self):
        self._open = False

    @property
    def is_open(self):
        return self._open

    def flush_input(self):
        while not self._rx.empty():
            self._rx.get_nowait()

    async def read(self, max_bytes=4096, timeout=None):
        if not self._open:
            raise NotConnected("dicht")
        try:
            return await asyncio.wait_for(self._rx.get(), timeout)
        except asyncio.TimeoutError:
            return b""

    def push(self, data: bytes):
        # deliver in awkward fragments to exercise the parser
        for i in range(0, len(data), 5):
            self._rx.put_nowait(bytes(data[i:i + 5]))

    def device_frame(self, arb_id, data, bus=0, ext=False):
        self.micros = (self.micros + 1000) & 0xFFFFFFFF
        ident = arb_id | (0x80000000 if ext else 0)
        self.push(bytes([0xF1, 0]) + self.micros.to_bytes(4, "little") + ident.to_bytes(4, "little")
                  + bytes([len(data) | (bus << 4)]) + data + b"\x00")

    async def write(self, data: bytes):
        if not self._open:
            raise NotConnected("dicht")
        self.written += data
        if self.silent:
            return
        self._buf += data
        b = self._buf
        while b:
            if b[0] == 0xE7:
                self.binary = True
                del b[0]
                continue
            if b[0] != 0xF1:
                del b[0]
                continue
            if len(b) < 2:
                return
            cmd = b[1]
            if cmd == 0x00:
                if len(b) < 8 or len(b) < 8 + b[7] + 1:
                    return
                ident = int.from_bytes(b[2:6], "little")
                n = b[7]
                frame = (ident & 0x1FFFFFFF, bool(ident >> 31), b[6], bytes(b[8:8 + n]))
                del b[:9 + n]
                self.sent_frames.append(frame)
                self._ecu(*frame)
            elif cmd == 0x14:
                if len(b) < 8 or len(b) < 8 + (b[7] & 0x7F) + 1:
                    return
                n = b[7] & 0x7F
                ident = int.from_bytes(b[2:6], "little")
                self.sent_frames.append((ident & 0x1FFFFFFF, bool(ident >> 31), b[6], bytes(b[8:8 + n])))
                del b[:9 + n]
            elif cmd in (0x05, 0x0E):
                need = 11 if cmd == 0x05 else 15
                if len(b) < need:
                    return
                self.config_writes.append(bytes(b[:need]))
                del b[:need]
            elif cmd == 0x15:
                if len(b) < 8:
                    return
                self.config_writes.append(bytes(b[:8]))
                del b[:8]
            else:
                del b[:2]
                self._reply(cmd)

    def _reply(self, cmd):
        if cmd == 0x09 and self.keepalive_answers:
            self.push(b"\xf1\x09\xde\xad")
        elif cmd == 0x0C:
            self.push(bytes([0xF1, 0x0C, self.nbuses]))
        elif cmd == 0x06:
            (f0, r0), (f1, r1) = self.bus_params
            self.push(bytes([0xF1, 0x06, f0]) + r0.to_bytes(4, "little") + bytes([f1]) + r1.to_bytes(4, "little"))
        elif cmd == 0x07:
            self.push(bytes([0xF1, 0x07, 0x5A, 0x02, 0x20, 0, 0, 0]))
        elif cmd == 0x01:
            self.push(bytes([0xF1, 0x01]) + self.micros.to_bytes(4, "little"))
        elif cmd == 0x0D:
            self.push(bytes([0xF1, 0x0D, 0x01]) + (500000).to_bytes(4, "little") + bytes(10))
        elif cmd == 0x16 and self.fd_capable:
            self.push(bytes([0xF1, 0x16, self.nbuses]) + (bytes([0x01]) + (2000000).to_bytes(4, "little")) *
                      self.nbuses)

    def _ecu(self, arb_id, ext, bus, data):
        if bus == 0 and not ext and arb_id in (0x7DF, 0x7E0) and data[:3] == b"\x02\x01\x0d":
            self.device_frame(0x7E8, bytes.fromhex("03410d3255555555"))


def test_encode_matches_savvycan_layout():
    assert gvret.encode_frame(0x7DF, bytes.fromhex("02010d"), bus=1) == bytes.fromhex("f100df07000001" "03" "02010d00")
    ext = gvret.encode_frame(0x18DB33F1, b"\x01", bus=0, extended=True)
    assert ext[2:6] == (0x18DB33F1 | 0x80000000).to_bytes(4, "little")
    fd = gvret.encode_fd_frame(0x123, bytes(12), bus=2, brs=True)
    assert fd[:2] == b"\xf1\x14" and fd[6] == 2 and fd[7] == 0x80 | 12 and len(fd) == 8 + 12 + 1
    w = gvret.bus_word(500000, True, True)
    assert w == 0x80000000 | 0x40000000 | 0x20000000 | 500000
    assert gvret.encode_setup_canbus(w, 0)[:2] == b"\xf1\x05" and len(gvret.encode_setup_canbus(w, 0)) == 11


def test_parser_frames_replies_resync_and_fragments():
    p = GvretParser()
    stream = (b"GVRET text banner\r\n"
              + bytes([0xF1, 0x00]) + (123).to_bytes(4, "little") + (0x7E8).to_bytes(4, "little")
              + bytes([0x13]) + b"\x41\x0d\x32" + b"\x00"
              + b"\xf1\x09\xde\xad"
              + b"\xf1\x7a"                                                # unknown opcode
              + bytes([0xF1, 0x14]) + (5).to_bytes(4, "little") + (0x18DAF110 | 1 << 31).to_bytes(4, "little")
              + bytes([12, 2]) + bytes(range(12)) + b"\x00"
              + b"\xf1\x0c\x03")
    items = []
    for i in range(0, len(stream), 3):
        items += p.feed(stream[i:i + 3])
    frames = [x for x in items if isinstance(x, RxFrame)]
    replies = [x for x in items if isinstance(x, Reply)]
    assert frames[0] == RxFrame(123, 0x7E8, False, 1, b"\x41\x0d\x32")
    assert frames[1].fd and frames[1].extended and frames[1].bus == 2 and frames[1].arb_id == 0x18DAF110
    assert frames[1].data == bytes(range(12))
    assert [(r.cmd, r.data) for r in replies] == [(0x09, b"\xde\xad"), (0x0C, b"\x03")]


def test_parser_rejects_bad_length_and_recovers():
    p = GvretParser()
    bad = bytes([0xF1, 0x00]) + bytes(8) + bytes([0x0F])        # dlc 15 on classic frame -> invalid
    good = b"\xf1\x09\xde\xad"
    assert [(r.cmd) for r in p.feed(bad + good)] == [0x09]


def test_timestamp_mapper_wrap_drift_and_reboot():
    m = TimestampMapper()
    t = m.map(0xFFFFF000, host_now=1000.0)
    assert t == pytest.approx(1000.0)
    t2 = m.map(0x00000F00, host_now=1000.01)              # wrapped: +0x2000 us = 8.2 ms later
    assert t2 == pytest.approx(1000.0 + 0x1F00 / 1e6, abs=1e-5)
    # a late-arriving frame (more latency) keeps the device timing, never in the future
    t3 = m.map(0x00010F00, host_now=1000.2)
    assert t3 <= 1000.2 and t3 == pytest.approx(t2 + 0x10000 / 1e6, abs=1e-3)
    # device reboot -> big jump -> re-anchored on host time
    t4 = m.map(5, host_now=1100.0)
    assert t4 == pytest.approx(1100.0)


async def connect(dev, **opts):
    a = GvretAdapter("/dev/cu.fake", {"keepalive_s": 0.05, "dead_after_s": 0.3, "handshake_timeout": 0.3, **opts},
                     transport=dev)
    info = await a.connect()
    return a, info


async def test_connect_handshake_buses_and_obd_request():
    dev = FakeGvretDevice(nbuses=3)
    a, info = await connect(dev, profile="flipper_can3", bitrate=[500000, 125000, 500000], fd=[False, False, True],
                            listen_only=False)
    assert dev.written.startswith(bytes.fromhex("e7e7f10cf106f107f101f109"))
    assert [b.name for b in info.buses] == ["OBD 6/14", "OBD 3/11", "OBD 12/13"]
    assert [b.bitrate for b in info.buses] == [500000, 125000, 500000]
    assert info.firmware == str(0x025A) and Capability.FD in info.capabilities
    assert info.buses[2].fd and not info.buses[0].fd
    assert any(w[:2] == b"\xf1\x05" for w in dev.config_writes)        # bus 1 was listen-only -> reconfigured
    cfg = next(w for w in dev.config_writes if w[:2] == b"\xf1\x05")
    assert int.from_bytes(cfg[6:10], "little") == 0x80000000 | 0x40000000 | 125000
    assert any(w[:2] == b"\xf1\x15" and w[2] == 2 for w in dev.config_writes)
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].rx_id == 0x7E8 and res[0].payload == b"\x41\x0d\x32"
    assert dev.sent_frames[0] == (0x7DF, False, 0, bytes.fromhex("02010daaaaaaaaaa"))
    assert abs(res[0].ts - asyncio.get_running_loop().time()) > 0     # mapped to epoch, not loop time
    await a.close()
    assert not dev.is_open


async def test_monitor_receives_device_frames_with_bus_and_epoch_time():
    import time
    dev = FakeGvretDevice()
    a, _ = await connect(dev)
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    dev.device_frame(0x0CF, b"\x01\x02", bus=2)
    dev.device_frame(0x18FEF100, b"\xaa", bus=1, ext=True)
    await asyncio.sleep(0.05)
    assert [(f.arb_id, f.bus, f.extended) for f in got] == [(0x0CF, 2, False), (0x18FEF100, 1, True)]
    assert all(abs(f.ts - time.time()) < 1.0 for f in got)
    assert a.info.buses[1].listen_only          # the device reported bus 1 listen-only: we keep that
    await a.send_frame(CanFrame(0x321, b"\x01", bus=2))
    await asyncio.sleep(0.01)
    assert dev.sent_frames[-1] == (0x321, False, 2, b"\x01")
    assert got[-1].arb_id == 0x321 and got[-1].rx is False
    await a.close()


async def test_listen_only_option_and_fd_send_guard():
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    a, info = await connect(dev, listen_only=[False, True])
    assert info.buses[1].listen_only
    from autocan.core.model import Blocked
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x100, b"\x00", bus=1))
    with pytest.raises(AdapterError):
        await a.send_frame(CanFrame(0x100, bytes(12), bus=0, fd=True))
    await a.close()


async def test_not_a_gvret_device_fails_fast_with_dutch_message():
    dev = FakeGvretDevice(silent=True)
    a = GvretAdapter("/dev/cu.fake", {"handshake_timeout": 0.1}, transport=dev)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    with pytest.raises(AdapterError) as ei:
        await a.connect()
    assert "GVRET" in str(ei.value)
    assert loop.time() - t0 < 2.0
    assert not dev.is_open


async def test_keepalive_detects_dead_link_and_reconnects():
    dev = FakeGvretDevice()
    a, _ = await connect(dev)
    lost = []
    a.on_lost = lost.append
    dev.keepalive_answers = False
    await asyncio.sleep(0.6)
    assert lost and "keepalive" in lost[0]
    assert not a.connected
    dev.keepalive_answers = True
    await a.close()
    await a.connect()
    assert a.connected
    dev.device_frame(0x3C0, b"\x00", bus=0)          # the bus must be heard before AutoCAN may transmit
    await asyncio.sleep(0.05)
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == b"\x41\x0d\x32"
    await a.close()


async def test_transport_read_error_reports_lost():
    dev = FakeGvretDevice()
    a, _ = await connect(dev)
    lost = []
    a.on_lost = lost.append
    dev._open = False            # cable pulled: read() raises NotConnected
    await asyncio.sleep(0.7)
    assert len(lost) == 1
    await a.close()


def test_transport_selection_uses_core_transport(monkeypatch):
    from autocan.core import transport as tr
    calls = []
    monkeypatch.setattr(tr, "make_transport", lambda k, a, o: calls.append((k, a, o)) or FakeGvretDevice())
    GvretAdapter("192.168.4.1", {})._make_transport()
    GvretAdapter("/dev/cu.usbmodem1101", {})._make_transport()
    assert calls[0][:2] == ("tcp", "192.168.4.1:23")
    assert calls[1][0] == "serial" and calls[1][2]["baud"] == 1_000_000


def _bus_words(dev):
    """Decode the SETUP_CANBUS writes of the device: list of (bus0_word, bus1_word)."""
    return [(int.from_bytes(w[2:6], "little"), int.from_bytes(w[6:10], "little")) for w in dev.config_writes
            if w[:2] == b"\xf1\x05"]


async def test_default_connect_is_passive_and_bus_goes_active_on_first_request():
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    dev.bus_params = [(0x01, 500000), (0x01, 500000)]                  # device reports both buses active
    a, info = await connect(dev)
    assert [b.listen_only for b in info.buses] == [True, True]         # AutoCAN switches them to listen-only
    words = _bus_words(dev)
    assert words and all(w0 & 0x20000000 and w1 & 0x20000000 for w0, w1 in words), "listen-only bit on all buses"
    assert a._auto_passive == {0, 1}
    n = len(dev.config_writes)
    dev.device_frame(0x3C0, b"\x00", bus=0)                            # valid traffic on bus 0 first (else Blocked)
    await asyncio.sleep(0.05)
    res = await a.request(DiagRequest(b"\x01\x0d"))                    # a real request makes bus 0 active
    assert res[0].payload == b"\x41\x0d\x32"
    assert not a.info.buses[0].listen_only and a.info.buses[1].listen_only and a._auto_passive == {1}
    w0, w1 = _bus_words(dev)[-1]
    assert not w0 & 0x20000000 and w0 & 0x40000000 and w1 & 0x20000000
    assert len(dev.config_writes) > n
    await a.close()


async def test_buses_the_device_reports_disabled_are_not_enabled_and_no_bitrate_is_invented():
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    dev.bus_params = [(0x11, 500000), (0x00, 125000)]                  # bus 0 listen-only, bus 1 disabled
    a, info = await connect(dev)
    assert [b.index for b in info.buses] == [0]                        # the disabled bus is not offered
    for w0, w1 in _bus_words(dev):
        assert not w1 & 0x40000000, "bus 1 must stay disabled"
    assert a.info.buses[0].listen_only                                  # device state of bus 0 kept (listen-only; activation still needs heard traffic)
    await a.close()


async def test_nothing_enabled_gives_bus0_passive_and_leaves_the_rest_alone():
    dev = FakeGvretDevice(nbuses=2, fd_capable=False)
    dev.bus_params = [(0x00, 0), (0x00, 0)]
    a, info = await connect(dev, bitrate=500000)
    assert [b.index for b in info.buses] == [0] and info.buses[0].listen_only
    w0, w1 = _bus_words(dev)[-1]
    assert w0 & 0x40000000 and w0 & 0x20000000 and not w1 & 0x40000000
    await a.close()
