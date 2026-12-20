import asyncio

import pytest

from autocan.core.model import (AdapterTimeout, Blocked, CanFrame, DiagRequest, NoData, NotConnected)

from .fakes import FakeEcu, FakeRawAdapter


def obd_handler(answers: dict[bytes, bytes]):
    def h(p, functional):
        return answers.get(p)
    return h


async def make(ecus, **kw):
    a = FakeRawAdapter(ecus, **kw)
    await a.connect()
    return a


async def test_functional_multi_responder_11bit():
    ecm = FakeEcu(0x7E0, 0x7E8, obd_handler({b"\x01\x0d": b"\x41\x0d\x32"}), delay=0.01)
    tcm = FakeEcu(0x7E1, 0x7E9, obd_handler({b"\x01\x0d": b"\x41\x0d\x31"}), delay=0.03)
    a = await make([ecm, tcm])
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert [(r.rx_id, r.payload) for r in res] == [(0x7E8, b"\x41\x0d\x32"), (0x7E9, b"\x41\x0d\x31")]
    assert a.sent[0].arb_id == 0x7DF and a.sent[0].data == bytes.fromhex("02010daaaaaaaaaa")
    assert a.addressing(0) is False
    assert "11 bit" in a.info.protocol


async def test_functional_multiframe_from_two_ecus_gets_flow_control_each():
    vin = b"\x49\x02\x01" + b"ZAREAEBN0K7612345"
    ecm = FakeEcu(0x7E0, 0x7E8, obd_handler({b"\x09\x02": vin}))
    bcm = FakeEcu(0x7E2, 0x7EA, obd_handler({b"\x09\x02": vin}), delay=0.004)
    a = await make([ecm, bcm])
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert {r.rx_id for r in res} == {0x7E8, 0x7EA}
    assert all(r.payload == vin for r in res)
    fcs = [(f.arb_id, f.data[:3]) for f in a.sent if f.data[0] >> 4 == 3]
    assert (0x7E0, b"\x30\x00\x00") in fcs and (0x7E2, b"\x30\x00\x00") in fcs


async def test_auto_addressing_falls_back_to_29bit_and_remembers():
    ecm = FakeEcu(0x18DA10F1, 0x18DAF110, obd_handler({b"\x01\x00": b"\x41\x00\xbe\x3e\xb8\x11"}), extended=True)
    a = await make([ecm], options={"functional_settle": 0.05})
    res = await a.request(DiagRequest(b"\x01\x00", timeout=0.2))
    assert res[0].rx_id == 0x18DAF110
    assert [f.arb_id for f in a.sent] == [0x7DF, 0x18DB33F1]
    assert a.addressing(0) is True
    a.sent.clear()
    await a.request(DiagRequest(b"\x01\x00", timeout=0.2))
    assert [f.arb_id for f in a.sent] == [0x18DB33F1]


async def test_physical_29bit_multiframe_request_and_response():
    big = bytes([0x62, 0xF1, 0x90]) + b"ZAREAEBN0K7612345"
    seen = []

    def h(p, functional):
        seen.append(p)
        if p[0] == 0x2E:
            return b"\x6e" + p[1:3]
        return big

    ecu = FakeEcu(0x18DA10F1, 0x18DAF110, h, extended=True, fc_bs=2, fc_stmin=1)
    a = await make([ecu])
    res = await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x18DA10F1))
    assert res[0].payload == big and res[0].rx_id == 0x18DAF110
    long_req = b"\x2e\xf1\x98" + bytes(range(30))
    res = await a.request(DiagRequest(long_req, tx_id=0x18DA10F1, extended=True))
    assert seen[-1] == long_req
    assert res[0].payload == b"\x6e\xf1\x98"


async def test_response_pending_0x78_is_swallowed():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x71\x01\x02\x03", pending=3, pending_gap=0.3)
    a = await make([ecu])
    res = await a.request(DiagRequest(b"\x31\x01\x02\x03", tx_id=0x7E0, timeout=0.2))
    assert res[0].payload == b"\x71\x01\x02\x03"
    assert len(res) == 1


async def test_pending_without_final_answer_times_out(monkeypatch):
    import autocan.adapters.raw_base as rb
    monkeypatch.setattr(rb, "P2_STAR", 0.2)
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: None, pending=1)

    def h(p, f):
        ecu.pending = 0
        loop = asyncio.get_running_loop()
        loop.call_soon(ecu._send, bytes([0x03, 0x7F, p[0], 0x78, 0, 0, 0, 0]))
        return None

    ecu.handler = h
    a = await make([ecu])
    with pytest.raises(AdapterTimeout):
        await a.request(DiagRequest(b"\x31\x01", tx_id=0x7E0, timeout=0.1))


async def test_no_answer_raises_nodata_quickly():
    a = await make([])
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    with pytest.raises(NoData):
        await a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E5, timeout=0.05))
    assert loop.time() - t0 < 0.5


async def test_negative_response_is_returned():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x7f\x22\x31")
    a = await make([ecu])
    res = await a.request(DiagRequest(b"\x22\x12\x34", tx_id=0x7E0))
    assert res[0].negative and res[0].nrc == 0x31


async def test_stray_response_for_other_sid_ignored():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: [b"\x50\x01", b"\x62\xf1\x90\x41"])
    a = await make([ecu])
    res = await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0))
    assert res[0].payload == b"\x62\xf1\x90\x41"


async def test_concurrent_physical_requests_to_different_ecus():
    def h(p, f):
        return b"\x7e\x00" if p[0] == 0x3E else b"\x41\x00\x80\x00\x00\x00"

    e1 = FakeEcu(0x7E0, 0x7E8, h, delay=0.05)
    e2 = FakeEcu(0x7E1, 0x7E9, h, delay=0.05)
    a = await make([e1, e2])
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    r1, r2, r3 = await asyncio.gather(
        a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E0)),
        a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E1)),
        a.request(DiagRequest(b"\x01\x00")))
    assert r1[0].rx_id == 0x7E8 and r2[0].rx_id == 0x7E9
    assert [r.rx_id for r in r3] == [0x7E8, 0x7E9]
    assert loop.time() - t0 < 1.0


async def test_monitor_filters_bus_and_echo():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x7e\x00")
    a = await make([ecu], nbus=2)
    got: list[CanFrame] = []
    await a.start_monitor(got.append, bus=0, filters=[(0x7E0, 0x7F0)])
    a._dispatch(CanFrame(0x123, b"\x01", bus=0))
    a._dispatch(CanFrame(0x7E8, b"\x01", bus=1))
    await a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E0))
    ids = [(f.arb_id, f.rx) for f in got]
    assert (0x7E0, False) in ids and (0x7E8, True) in ids
    assert all(f.bus == 0 for f in got) and not any(f.arb_id == 0x123 for f in got)
    await a.stop_monitor()
    assert not a.monitoring


async def test_monitor_callback_exception_does_not_break_rx():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x7e\x00")
    a = await make([ecu])

    def bad(f):
        raise RuntimeError("boom")

    await a.start_monitor(bad)
    res = await a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E0))
    assert res[0].payload == b"\x7e\x00"


async def test_listen_only_blocks_send_and_request():
    a = await make([], nbus=2, listen_only=(1,))
    with pytest.raises(Blocked) as ei:
        await a.send_frame(CanFrame(0x123, b"\x00", bus=1))
    assert "luistermodus" in str(ei.value)
    with pytest.raises(Blocked):
        await a.request(DiagRequest(b"\x01\x00", bus=1))
    await a.send_frame(CanFrame(0x123, b"\x00", bus=0))
    assert a.sent[-1].arb_id == 0x123


async def test_lost_link_wakes_waiting_request_and_reconnect_cycle():
    lost = []
    a = await make([])
    a.on_lost = lost.append
    task = asyncio.create_task(a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E0, timeout=5.0)))
    await asyncio.sleep(0.02)
    a._lost("kabel los")
    a._lost("nog eens")
    with pytest.raises(NotConnected):
        await asyncio.wait_for(task, 1.0)
    assert lost == ["kabel los"]
    assert not a.connected
    await a.close()
    await a.connect()
    assert a.connected and a.opened == 2 and a.closed >= 1
    await a.close()
    await a.close()          # idempotent
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x00"))


async def test_cancel_request_releases_locks():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x7e\x00", delay=0.5)
    a = await make([ecu])
    t = asyncio.create_task(a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E0, timeout=2)))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    ecu.delay = 0.0
    res = await asyncio.wait_for(a.request(DiagRequest(b"\x3e\x00", tx_id=0x7E0)), 2)
    assert res[0].payload == b"\x7e\x00"
    res = await asyncio.wait_for(a.request(DiagRequest(b"\x3e\x00")), 2)
    assert res


async def test_repeated_functional_poll_finishes_early_but_full_window_sometimes():
    import autocan.adapters.raw_base as rb
    ecm = FakeEcu(0x7E0, 0x7E8, obd_handler({b"\x01\x0c": b"\x41\x0c\x1a\xf8"}), delay=0.001)
    a = await make([ecm], options={"functional_settle": 0.3})
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await a.request(DiagRequest(b"\x01\x0c"))
    first = loop.time() - t0
    t0 = loop.time()
    res = await a.request(DiagRequest(b"\x01\x0c"))
    second = loop.time() - t0
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    assert first >= 0.3 and second < 0.1
    for _ in range(rb.FULL_WINDOW_EVERY - 3):
        await a.request(DiagRequest(b"\x01\x0c"))
    t0 = loop.time()
    await a.request(DiagRequest(b"\x01\x0c"))          # the 20th: full window again (finds new ECUs)
    assert loop.time() - t0 >= 0.3
