"""VirtualCar driven directly with raw CAN frames: ISO-TP both ways, OBD, UDS, multi-ECU functional."""
from __future__ import annotations

import asyncio
import time

import pytest

from autocan.sim import VirtualCar
from autocan.sim.ecus import VIN, dtc_obd_bytes
from sim_helpers import Tester, vin_check


@pytest.fixture
async def car():
    c = VirtualCar(seed=1, extended=False, buses=3, broadcast=False)
    await c.start()
    yield c
    await c.stop()


@pytest.fixture
async def car29():
    c = VirtualCar(seed=1, extended=True, buses=3, broadcast=False)
    await c.start()
    yield c
    await c.stop()


async def test_functional_0100_two_ecus(car):
    t = Tester(car)
    out = await t.request(0x7DF, b"\x01\x00")
    assert set(out) == {0x7E8, 0x7E9}
    ecm = out[0x7E8][0]
    assert ecm[:2] == b"\x41\x00" and len(ecm) == 6
    bits = int.from_bytes(ecm[2:], "big")
    supported = {i for i in range(1, 33) if bits & (1 << (32 - i))}
    assert {0x01, 0x03, 0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10, 0x11, 0x1C, 0x1F, 0x20} <= supported
    assert out[0x7E9][0] == bytes.fromhex("4100") + bytes.fromhex("80080010")


async def test_frames_are_padded_with_aa(car):
    t = Tester(car)
    t.send(0x7E0, b"\x02\x01\x0d")
    f = await t.frame()
    assert f is not None and f.arb_id == 0x7E8 and len(f.data) == 8
    assert f.data[:3] == b"\x03\x41\x0d" and f.data[4:] == b"\xaa" * 4


async def test_vin_multiframe_flow_control(car):
    t = Tester(car)
    out = await t.request(0x7E0, b"\x09\x02")
    vin = out[0x7E8][0][3:].decode()
    assert out[0x7E8][0][:3] == b"\x49\x02\x01"
    assert vin == VIN and vin.startswith("ZAR") and len(vin) == 17 and vin_check(vin)


async def test_ecu_waits_for_flow_control_and_honours_bs_stmin(car):
    t = Tester(car)
    t.send(0x7E0, b"\x02\x09\x02")
    ff = await t.frame()
    assert ff is not None and ff.data[:2] == b"\x10\x14"
    assert await t.frame(0.25) is None, "ECU must not send CFs before the flow control"
    # block size 1, STmin 30 ms: one CF per FC
    t.send(0x7E0, b"\x30\x01\x1e")
    cf1 = await t.frame()
    assert cf1 is not None and cf1.data[0] == 0x21
    assert await t.frame(0.15) is None, "ECU must wait for the next FC after BS frames"
    t.send(0x7E0, b"\x31\x00\x00")          # FC.WAIT
    assert await t.frame(0.1) is None
    t.send(0x7E0, b"\x30\x00\x1e")          # CTS, BS 0, STmin 30 ms
    t0 = time.monotonic()
    cf2 = await t.frame()
    assert cf2 is not None and cf2.data[0] == 0x22
    assert time.monotonic() - t0 < 0.1


async def test_stmin_spacing(car):
    t = Tester(car)
    out = await t.request(0x7E0, b"\x09\x04", fc=(0, 25))
    assert out[0x7E8][0][:3] == b"\x49\x04\x02"
    cf_times = [ts for ts, f in t.log if f.arb_id == 0x7E8 and f.data[0] >> 4 == 2]
    assert len(cf_times) >= 4
    gaps = [b - a for a, b in zip(cf_times, cf_times[1:])]
    assert min(gaps) >= 0.020


async def test_no_flow_control_aborts_cleanly(car):
    t = Tester(car)
    t.send(0x7E0, b"\x02\x09\x02")
    assert (await t.frame()).data[0] == 0x10
    await asyncio.sleep(1.2)                 # N_Bs expires; the ECU gives up
    out = await t.request(0x7E0, b"\x01\x0d")
    assert out[0x7E8][0][:2] == b"\x41\x0d"


async def test_multiframe_request_to_car_with_ecu_flow_control():
    c = VirtualCar(seed=2, extended=False, broadcast=False)
    await c.start()
    try:
        t = Tester(c)
        req = b"\x22\xf1\x90\xf1\x87\xf1\x8c\xf1\x91\xf1\x95\xf1\x97"   # 13 bytes -> FF + CF from tester
        out = await t.request(0x18DA28F1, req, ext=True)
        assert t.fc_seen == (8, 5)                                       # ABS: BS 8, STmin 5 ms
        resp = out[0x18DAF128][0]
        assert resp[0] == 0x62 and resp[1:3] == b"\xf1\x90" and VIN.encode() in resp
        assert b"\xf1\x87" in resp and b"SIMHW-ESC-9" in resp
    finally:
        await c.stop()


async def test_multiframe_request_block_size_4():
    c = VirtualCar(seed=3, broadcast=False)
    await c.start()
    try:
        t = Tester(c)
        dids = [0xF190, 0xF187, 0xF18C, 0xF191, 0xF195, 0xF197, 0xF19E, 0xF18A, 0x4001, 0x4002, 0x4003, 0xF186]
        req = b"\x22" + b"".join(d.to_bytes(2, "big") for d in dids)    # 25 bytes -> 4 CFs, BCM BS 4
        out = await t.request(0x18DA40F1, req, ext=True)
        assert t.fc_seen == (4, 10)
        resp = out[0x18DAF140][0]
        assert resp.startswith(b"\x62\xf1\x90") and resp.endswith(b"\xf1\x86\x01")
    finally:
        await c.stop()


async def test_29bit_functional_and_physical(car29):
    t = Tester(car29)
    out = await t.request(0x18DB33F1, b"\x01\x00", ext=True)
    assert set(out) == {0x18DAF110, 0x18DAF118}
    out = await t.request(0x18DA10F1, b"\x09\x02", ext=True)
    assert out[0x18DAF110][0][3:].decode() == VIN
    # 11-bit requests are ignored by a 29-bit car
    out = await t.request(0x7DF, b"\x01\x00")
    assert out == {}


async def test_29bit_functional_uds_reaches_body_ecus(car):
    t = Tester(car)
    out = await t.request(0x18DB33F1, b"\x22\xf1\x90", ext=True)
    assert {0x18DAF128, 0x18DAF130, 0x18DAF140, 0x18DAF160, 0x18DAF1A5, 0x18DAF1A6} <= set(out)
    for answers in out.values():
        assert answers[-1] == b"\x62\xf1\x90" + VIN.encode()


async def test_mode01_multi_pid_and_unsupported(car):
    t = Tester(car)
    out = await t.request(0x7E0, b"\x01\x0c\x0d\x05\x42\x2f\x46")
    resp = out[0x7E8][0]
    assert resp[0] == 0x41
    assert resp[1] == 0x0C and resp[4] == 0x0D and resp[6] == 0x05 and resp[8] == 0x42
    assert len(resp) == 1 + 3 + 2 + 2 + 3 + 2 + 2
    out = await t.request(0x7E0, b"\x01\x0a")
    assert out[0x7E8] == [b"\x7f\x01\x31"]
    out = await t.request(0x7DF, b"\x01\x0a")
    assert out == {}, "functional request for an unsupported PID gets no answer"


async def test_bitmaps_chain(car):
    t = Tester(car)
    supported = set()
    for base in (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0):
        resp = (await t.request(0x7E0, bytes([0x01, base])))[0x7E8][0]
        bits = int.from_bytes(resp[2:6], "big")
        supported |= {base + i for i in range(1, 33) if bits & (1 << (32 - i))}
    real = supported - {0x20, 0x40, 0x60, 0x80, 0xA0}
    assert len(real) >= 40
    for pid in (0x01, 0x03, 0x05, 0x0C, 0x21, 0x2F, 0x31, 0x33, 0x42, 0x46, 0x49, 0x4D, 0x4E, 0x51, 0x5C, 0xA6):
        assert pid in real
    out = await t.request(0x7E0, bytes([0x01, 0xC0]))
    assert out[0x7E8] == [b"\x7f\x01\x31"]


async def test_dtc_modes_and_clear(car):
    t = Tester(car)
    out = await t.request(0x7DF, b"\x03")
    assert out[0x7E8][0] == b"\x43\x01\x04\x20"                       # P0420 stored
    assert out[0x7E9][0] == b"\x43\x01" + dtc_obd_bytes("P1750")
    assert (await t.request(0x7DF, b"\x07"))[0x7E8][0] == b"\x47\x01\x03\x00"      # P0300 pending
    assert (await t.request(0x7DF, b"\x0a"))[0x7E8][0] == b"\x4a\x01\x04\x20"      # permanent
    pid01 = (await t.request(0x7E0, b"\x01\x01"))[0x7E8][0]
    assert pid01[2] == 0x81                                            # MIL on, 1 code
    ff = (await t.request(0x7E0, b"\x02\x02\x00\x0c\x00"))[0x7E8][0]
    assert ff[:5] == b"\x42\x02\x00\x04\x20" and ff[5:7] == b"\x0c\x00"
    # mode 04 (with responsePending first on the ECM)
    out = await t.request(0x7DF, b"\x04")
    assert out[0x7E8] == [b"\x7f\x04\x78", b"\x44"] and out[0x7E9] == [b"\x44"]
    assert (await t.request(0x7DF, b"\x03"))[0x7E8][0] == b"\x43\x00"
    assert (await t.request(0x7DF, b"\x0a"))[0x7E8][0] == b"\x4a\x01\x04\x20"      # permanent stays
    pid01 = (await t.request(0x7E0, b"\x01\x01"))[0x7E8][0]
    assert pid01[2] == 0x00 and pid01[3] & 0x70 and pid01[5] == pid01[4]       # MIL off, monitors incomplete
    ff = (await t.request(0x7E0, b"\x02\x02\x00"))[0x7E8][0]
    assert ff == b"\x42\x02\x00\x00\x00"


async def test_mode06_and_mode09(car):
    t = Tester(car)
    resp = (await t.request(0x7E0, b"\x06\x00"))[0x7E8][0]
    assert resp[:2] == b"\x46\x00" and resp[2] & 0xC0 == 0xC0 and resp[5] & 0x01
    cat = (await t.request(0x7E0, b"\x06\x21"))[0x7E8][0]
    assert cat[:4] == b"\x46\x21\x80\x01"
    val, lo, hi = (int.from_bytes(cat[i:i + 2], "big") for i in (4, 6, 8))
    assert val > hi                                                    # failing catalyst -> P0420
    mis = (await t.request(0x7E0, b"\x06\xa3"))[0x7E8][0]
    assert mis[0] == 0x46 and len(mis) == 1 + 2 * 9
    name = (await t.request(0x7E0, b"\x09\x0a"))[0x7E8][0]
    assert name[:3] == b"\x49\x0a\x01" and len(name) == 23 and b"Simulatie" in name
    cvn = (await t.request(0x7DF, b"\x09\x06"))
    assert cvn[0x7E8][0][:3] == b"\x49\x06\x02" and cvn[0x7E9][0][:3] == b"\x49\x06\x01"
    ipt = (await t.request(0x7E0, b"\x09\x08"))[0x7E8][0]
    assert ipt[:3] == b"\x49\x08\x14" and len(ipt) == 3 + 40


async def test_uds_services(car):
    t = Tester(car)
    assert (await t.request(0x7E0, b"\x10\x03"))[0x7E8][0] == b"\x50\x03\x00\x32\x01\xf4"
    assert (await t.request(0x7E0, b"\x22\xf1\x86"))[0x7E8][0] == b"\x62\xf1\x86\x03"
    assert (await t.request(0x7E0, b"\x3e\x00"))[0x7E8][0] == b"\x7e\x00"
    assert await t.request(0x7E0, b"\x3e\x80") == {}
    assert (await t.request(0x7E0, b"\x10\x02"))[0x7E8][0] == b"\x7f\x10\x22"
    assert (await t.request(0x7E0, b"\x10\x05"))[0x7E8][0] == b"\x7f\x10\x12"
    assert (await t.request(0x7E0, b"\x22\x12\x34"))[0x7E8][0] == b"\x7f\x22\x31"
    assert (await t.request(0x7E0, b"\x22\xf1"))[0x7E8][0] == b"\x7f\x22\x13"
    assert (await t.request(0x7E0, b"\xba\x01"))[0x7E8][0] == b"\x7f\xba\x11"
    assert await t.request(0x7DF, b"\xba\x01") == {}, "NRC 0x11 is suppressed on functional requests"
    assert (await t.request(0x7E0, b"\x2e\xf1\x90\x00"))[0x7E8][0] == b"\x7f\x2e\x22"   # extended session
    assert (await t.request(0x7E0, b"\x10\x01"))[0x7E8][0][:2] == b"\x50\x01"
    assert (await t.request(0x7E0, b"\x2e\xf1\x90\x00"))[0x7E8][0] == b"\x7f\x2e\x7f"
    # ECU-specific DID only in the extended session
    assert (await t.request(0x7E0, b"\x22\x1e\x10"))[0x7E8][0] == b"\x7f\x22\x31"
    # OBD on a UDS-only ECU
    assert (await t.request(0x18DA28F1, b"\x01\x00", ext=True))[0x18DAF128][0] == b"\x7f\x01\x11"


async def test_uds_dtcs_snapshot_and_clear(car):
    t = Tester(car)
    resp = (await t.request(0x7E0, b"\x19\x02\xff"))[0x7E8][0]
    assert resp[:3] == b"\x59\x02\xff"
    recs = {resp[i:i + 3]: resp[i + 3] for i in range(3, len(resp), 4)}
    assert recs[b"\x04\x20\x00"] & 0x88 == 0x88 and recs[b"\x03\x00\x00"] & 0x04
    assert (await t.request(0x7E0, b"\x19\x01\xff"))[0x7E8][0] == b"\x59\x01\xff\x01\x00\x02"
    snap = (await t.request(0x7E0, b"\x19\x04\x04\x20\x00\x01"))[0x7E8][0]
    assert snap[:6] == b"\x59\x04\x04\x20\x00" + bytes([recs[b"\x04\x20\x00"]]) and snap[6:8] == b"\x01\x03"
    assert b"\xf4\x0c" in snap
    assert (await t.request(0x7E0, b"\x19\x04\x01\x23\x45\x01"))[0x7E8][0] == b"\x7f\x19\x31"
    assert (await t.request(0x7E0, b"\x19\x42"))[0x7E8][0] == b"\x7f\x19\x12"
    full = await t.request(0x7E0, b"\x19\x0a")
    assert full[0x7E8][0] == b"\x7f\x19\x78" and full[0x7E8][1][:3] == b"\x59\x0a\xff"
    assert len(full[0x7E8][1]) == 3 + 4 * 4
    clear = await t.request(0x7E0, b"\x14\xff\xff\xff")
    assert clear[0x7E8] == [b"\x7f\x14\x78", b"\x54"]
    assert (await t.request(0x7E0, b"\x19\x02\x08"))[0x7E8][0] == b"\x59\x02\xff"
    abs_ = (await t.request(0x18DA28F1, b"\x19\x02\xff", ext=True))[0x18DAF128][0]
    assert abs_ == b"\x59\x02\xff" + dtc_obd_bytes("C0035") + b"\x29\x28"


async def test_new_request_aborts_multiframe_reception(car):
    t = Tester(car)
    t.send(0x7E0, b"\x10\x0a\x22\xf1\x90\xf1\x87\xf1")       # FF of a 10-byte request
    fc = await t.frame()
    assert fc is not None and fc.data[0] == 0x30
    t.send(0x7E0, b"\x02\x01\x0d")                          # new SF instead of the CF
    f = await t.frame()
    assert f is not None and f.data[1:3] == b"\x41\x0d"


async def test_garbage_frames_do_not_break_ecus(car):
    t = Tester(car)
    for data in (b"", b"\x00", b"\x08\x01\x00", b"\x25\x00", b"\x3f", b"\xff" * 8, b"\x10\x02\x01"):
        car.receive(__import__("autocan.core.model", fromlist=["CanFrame"]).CanFrame(0x7E0, data))
    await asyncio.sleep(0.05)
    out = await t.request(0x7E0, b"\x01\x0d")
    assert out[0x7E8][0][:2] == b"\x41\x0d"


async def test_receive_before_start_and_restart():
    c = VirtualCar(broadcast=False)
    t = Tester(c)
    t.send(0x7DF, b"\x02\x01\x00")                           # not started: ignored, no crash
    await asyncio.sleep(0.05)
    assert t.q.empty()
    await c.start()
    await c.start()                                          # idempotent
    assert (await t.request(0x7DF, b"\x01\x00"))[0x7E8]
    await c.stop()
    await c.stop()
    await c.start()                                          # reconnect-safe
    assert (await t.request(0x7DF, b"\x01\x00"))[0x7E8]
    await c.stop()


async def test_bus1_frames_do_not_reach_diagnostics(car):
    t = Tester(car, bus=1)
    t.send(0x7DF, b"\x02\x01\x00")
    assert await t.frame(0.1) is None


async def test_extended_session_falls_back(car, monkeypatch):
    from autocan.sim import ecus
    monkeypatch.setattr(ecus, "S3_SERVER", 0.2)
    t = Tester(car)
    await t.request(0x7E0, b"\x10\x03")
    await asyncio.sleep(0.3)
    assert (await t.request(0x7E0, b"\x22\xf1\x86"))[0x7E8][0] == b"\x62\xf1\x86\x01"


async def test_responsepending_on_slow_radar():
    c = VirtualCar(seed=5, broadcast=False)
    await c.start()
    try:
        t = Tester(c)
        pending = 0
        for _ in range(12):
            ans = (await t.request(0x18DAA5F1, b"\x22\xf1\x97", ext=True))[0x18DAF1A5]
            assert ans[-1].startswith(b"\x62\xf1\x97")
            pending += ans[0] == b"\x7f\x22\x78"
        assert 0 < pending < 12
    finally:
        await c.stop()
