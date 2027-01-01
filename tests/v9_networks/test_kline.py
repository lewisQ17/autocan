"""A plain K-line cable, byte for byte: 5-baud and fast wake-up, ISO 9141-2, KWP2000 and KW1281."""
import asyncio
import functools
import time

import pytest

from autocan.adapters import kline
from autocan.adapters.kline import KlineAdapter
from autocan.core.model import AdapterError, DiagRequest, NoData, Unsupported
from autocan.protocols import vagblocks
from autocan.protocols.kwp import Kwp
from autocan.protocols.obd import Obd
from autocan.v9.networks.sim import KkLine


@pytest.fixture
async def cable(monkeypatch):
    made = []
    monkeypatch.setattr(kline, "BIT_S", 0.03)               # one test below keeps the real 200 ms

    async def start(**kw):
        lines = []

        def factory(address, **serial_args):
            lines.append(KkLine(address, **serial_args, **kw))
            return lines[-1]
        ad = KlineAdapter("sim")
        ad._factory = factory
        await ad.connect()
        made.append(ad)
        return ad, lines[0]
    yield start
    for ad in made:
        await ad.close()


async def test_kwp_car_wakes_fast_and_answers_obd(cable):
    ad, line = await cable()
    assert ad.info.protocol.startswith("ISO 14230") and line.inits == [] and ad.kline
    obd = Obd(ad)
    assert await obd.read_pid(0x0C) == {0x10: b"\x0b\xb8"}
    assert await obd.vin() == "WVWZZZ1KZ6W000001"                       # five numbered messages put together
    assert await obd.read_dtcs(0x03) == {0x10: ["P0420"]}
    assert await Kwp(ad, 0x10).dtcs() == [{"code": "1234", "status": "60"}]


async def test_iso9141_car_needs_five_baud(cable):
    ad, line = await cable(obd="iso9141")
    assert ad.info.protocol.startswith("ISO 9141-2") and line.inits == [0x33]
    assert await Obd(ad).read_pid(0x05) == {0x10: b"\x7b"}
    with pytest.raises(Unsupported):
        await ad.request(DiagRequest(b"\x1a\x91", tx_id=0x33))


async def test_damaged_and_slow_answers(cable):
    ad, line = await cable()
    line.faults.add("bad_checksum")
    with pytest.raises(NoData):                                          # never repaired, never shown
        await ad.request(DiagRequest(b"\x01\x0c", timeout=0.3))
    assert await Obd(ad).read_pid(0x0C) == {0x10: b"\x0b\xb8"}           # wakes up again by itself
    line.faults.add("slow")
    assert await Obd(ad).read_pid(0x0C) == {0x10: b"\x0b\xb8"}           # 78: asked for patience, then answered


async def test_kept_awake_and_cable_pulled(cable, monkeypatch):
    monkeypatch.setattr(kline, "KEEP_ALIVE_S", 0.3)
    ad, line = await cable()
    heard = line.heard
    await asyncio.sleep(1.2)
    assert line.heard > heard and ad._link.target == 0x33
    lost = []
    ad.on_lost = lost.append

    def gone(*_a):
        raise OSError("device disconnected")
    line.write = gone
    with pytest.raises(AdapterError):
        await ad.request(DiagRequest(b"\x01\x0c"))
    assert len(lost) == 1 and not ad.connected


async def test_cable_without_echo_and_cable_in_the_air(cable):
    ad, _ = await cable(echo=False)
    assert await Obd(ad).read_pid(0x0C) == {0x10: b"\x0b\xb8"}
    ad, _ = await cable(echo=False, obd=None, kw=())
    assert ad.connected and ad.info.protocol is None and len(ad.info.extra["notes"]) == 2


async def test_kw1281_identity_codes_blocks(cable):
    ad, line = await cable(obd=None)
    got = await ad.kw1281(0x01, lambda m: (m.texts, m.dtcs(), m.block(2), m.block(9)))
    assert got[0] == ["030906032E", "ME7.5.10"]
    # the page's own example: 46 5A = 18010, 40 71 = 16497; five codes come in two blocks
    assert got[1] == [{"code": "18010", "status": "A3"}, {"code": "16497", "status": "23"}, {"code": "17950", "status": "23"},
                      {"code": "17952", "status": "23"}, {"code": "16896", "status": "1D"}]
    assert [(v["name_nl"], v["value"], v["unit"]) for v in got[2]["values"]] == [
        ("Toerental", 0.0, "rpm"), ("Stand", 100.0, "%"), (None, None, None), (None, None, None)]
    assert got[3] is None                                                # a group this module does not have
    assert line.inits[-3:] == [0x33, 0x01, 0x01] or line.inits[-1] == 0x01      # 10400 is tried first, this module talks 9600
    assert line.talk is None                                             # said goodbye


async def test_kw1281_address_has_odd_parity_at_the_real_five_baud(cable, monkeypatch):
    monkeypatch.setattr(kline, "BIT_S", 0.2)
    ad, line = await cable(obd=None)
    await ad.kw1281(0x17, lambda m: m.texts)
    assert line.inits[-1] == 0x97                                        # 17 has four ones: the parity bit makes it five


async def test_kw1281_clear_needs_speed_zero_from_the_module(cable):
    ad, line = await cable(obd=None, speed=0)

    def work(m):
        before, speed = m.dtcs(), m.speed()
        m.clear()
        return before, speed, m.dtcs()
    before, speed, after = await ad.kw1281(0x01, work)
    assert len(before) == 5 and speed == 0 and after == []


@pytest.mark.parametrize("fault", ["bad_complement", "hang_up"])
async def test_kw1281_faults_end_the_talk_cleanly(cable, fault):
    ad, line = await cable(obd=None)
    line.faults.add(fault)
    with pytest.raises(AdapterError):
        await ad.kw1281(0x01, lambda m: m.dtcs())
    line.faults.clear()
    assert ad.connected and len(await ad.kw1281(0x01, lambda m: m.dtcs())) == 5


async def test_kw1281_wrong_address_is_silence(cable):
    ad, _ = await cable(obd=None)
    t = time.monotonic()
    with pytest.raises(NoData):
        await ad.kw1281(0x02, lambda m: m.texts)
    assert time.monotonic() - t < 6


async def test_kwp_card_goes_over_the_cable_with_the_guard(cable, tmp_path):
    from types import SimpleNamespace as N

    from autocan.obdx import workshop
    from autocan.session.signals import SignalBus
    ad, line = await cable(obd=None, speed=0)
    bus = SignalBus()

    class Guard:
        estop = False

        def known_speed(self):
            s = bus.get("speed")
            return s.value if s and time.time() - s.t < 2 else None
    s = N(_diag=lambda: ad, _refuse_while_writing=lambda: None, coding=N(write_lock=asyncio.Lock()), home=tmp_path, guard=Guard(), bus=bus,
          settings={"allow_write": True}, sgw=None, vehicle=None, _is_simulation=lambda: False)
    workshop.pc.sgw_state, old = (lambda _s: ("afwezig", None)), workshop.pc.sgw_state
    try:
        run = functools.partial(workshop.kwp, s)
        assert (await run({"link": "kw1281", "tx": 1, "what": "ident"}))["ident"][0]["text"] == "030906032E"
        assert (await run({"link": "kw1281", "tx": 1, "what": "block", "local_id": 2}))["block"]["values"][0]["unit"] == "rpm"
        line.speed = 30
        with pytest.raises(AdapterError, match="30 km/u"):
            await run({"link": "kw1281", "tx": 1, "what": "clear", "confirm": True})
        assert len(line.codes) == 5
        line.speed = 0
        out = await run({"link": "kw1281", "tx": 1, "what": "clear", "confirm": True})
        assert len(out["before"]) == 5 and out["dtcs"] == [] and (tmp_path / "gewist" / out["saved"]).exists()
        s.guard.estop = True
        with pytest.raises(AdapterError, match="noodstop"):
            await run({"link": "kw1281", "tx": 1, "what": "clear", "confirm": True})
    finally:
        workshop.pc.sgw_state = old


def test_only_confirmed_kinds_are_calculated():
    got = vagblocks.decode(bytes([6, 100, 138, 44, 12, 5, 49, 1, 2]))
    assert [g["value"] for g in got] == [13.8, "12:05", None] and got[2]["raw"] == "31 01 02"


def test_through_a_real_serial_port():
    """The same framing over a pseudo-terminal with pyserial: what the operating system makes of 10400 baud and single bytes."""
    import os
    import pty
    import threading
    import tty
    master, slave = pty.openpty()
    tty.setraw(master)
    stop = threading.Event()

    def car():
        buf = b""
        while not stop.is_set():
            buf += os.read(master, 64)
            if buf.endswith(bytes.fromhex("c233f1010cf3")):
                os.write(master, buf[-6:] + bytes.fromhex("84f110410c0bb895"))
                return
    th = threading.Thread(target=car, daemon=True)
    th.start()
    port = kline.KlinePort(os.ttyname(slave))
    try:
        link = kline.Link(port)
        link.kind, link.target = "kwp", 0x33
        assert link.request(b"\x01\x0c", 1.0, True) == [(0x10, b"\x41\x0c\x0b\xb8")]
    finally:
        stop.set()
        port.close()
