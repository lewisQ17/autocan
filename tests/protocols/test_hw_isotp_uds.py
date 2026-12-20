"""ISO 15765-2 flow control and ISO 14229 timing, checked on the raw-frame path against what the documents demand.

Rules checked (ISO 15765-2:2016 9.6 / ISO 14229-2 / ISO 15765-4):
  * block size BS and STmin from the ECU's flow control are obeyed when we send a multi-frame request;
  * 29-bit normal fixed addressing: request 0x18DA<TA><SA=F1>, response 0x18DA<F1><TA>;
  * NRC 0x78 (responsePending) restarts the wait with P2* (5 s), more than once, however short P2 was;
  * an ECU that stays silent after the request is a NoData, a refused session a UdsNegative with the NRC.
"""
import asyncio
import time

import pytest

from autocan.core.model import AdapterTimeout, DiagRequest, NoData
from autocan.protocols.uds import Uds, UdsNegative
from tests_raw_fakes import FakeEcu, FakeRawAdapter


async def make(ecus, **opts):
    a = FakeRawAdapter(ecus, {"functional_settle": 0.02, **opts})
    await a.connect()
    return a


async def test_block_size_and_stmin_of_the_ecu_are_obeyed_when_sending_a_long_request():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: b"\x6E\xF1\x90", fc_bs=2, fc_stmin=0x14)       # 20 ms between frames
    a = await make([ecu])
    payload = bytes.fromhex("2EF190") + bytes(range(40))                                      # 43 bytes: FF + 6 CF
    t0 = time.monotonic()
    res = await a.request(DiagRequest(payload, tx_id=0x7E0, timeout=1.0))
    dt = time.monotonic() - t0
    assert ecu.received == [payload] and res[0].payload == b"\x6E\xF1\x90"
    cfs = [f for f in ecu.frames_in if f[0] >> 4 == 2]
    assert len(cfs) == 6
    assert dt >= 0.02 * 5 * 0.9                                   # at least five STmin gaps between six frames
    await a.close()


async def test_unusable_stmin_values_fall_back_to_127_ms_as_the_standard_says():
    from autocan.protocols.isotp import stmin_to_seconds
    assert stmin_to_seconds(0x80) == pytest.approx(0.127) and stmin_to_seconds(0xFF) == pytest.approx(0.127)


async def test_physical_29bit_normal_fixed_addressing_uds_roundtrip():
    seen = []

    def handler(p, f):
        seen.append(p)
        return b"\x62\xF1\x90" + b"WVWTE5T0000000001"

    ecu = FakeEcu(0x18DA10F1, 0x18DAF110, handler, extended=True)
    a = await make([ecu], extended=True)
    u = Uds(a, 0x18DA10F1, extended=True)
    assert u.rx_id == 0x18DAF110
    vin = await u.read_did(0xF190)
    assert vin == b"WVWTE5T0000000001"
    assert seen == [bytes.fromhex("22F190")]
    sent = [f for f in a.sent if f.arb_id == 0x18DA10F1]
    assert sent and all(f.extended for f in sent)
    await a.close()


async def test_session_control_and_tester_present_positive_and_negative():
    def handler(p, f):
        if p[:2] == b"\x10\x03":
            return bytes.fromhex("5003003201F4")                      # P2 = 50 ms, P2* = 5000 ms (ISO 14229-2)
        if p[:2] == b"\x10\x02":
            return bytes.fromhex("7F1022")                            # conditionsNotCorrect (engine running)
        if p[:2] == b"\x3E\x00":
            return b"\x7E\x00"
        return bytes([0x7F, p[0], 0x11])

    ecu = FakeEcu(0x7E0, 0x7E8, handler)
    a = await make([ecu])
    u = Uds(a, 0x7E0)
    assert await u.session(0x03) == bytes.fromhex("003201F4")
    await u.tester_present()
    with pytest.raises(UdsNegative) as e:
        await u.session(0x02)
    assert e.value.nrc == 0x22
    with pytest.raises(UdsNegative) as e:
        await u.request(bytes.fromhex("1101"))
    assert e.value.nrc == 0x11
    await a.close()


async def test_two_pending_answers_in_a_row_with_gaps_longer_than_the_request_timeout_still_get_the_final_answer():
    # P2 = 0.15 s here, the ECU needs 3 x 0.4 s: only P2* may keep the request alive
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: bytes.fromhex("6201 0203".replace(" ", "")), pending=3, pending_gap=0.4)
    a = await make([ecu])
    res = await a.request(DiagRequest(bytes.fromhex("220102"), tx_id=0x7E0, timeout=0.15))
    assert res[0].payload == bytes.fromhex("62010203")
    await a.close()


async def test_silent_ecu_is_nodata_quickly_and_does_not_block_the_next_request():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: None)
    other = FakeEcu(0x7E1, 0x7E9, lambda p, f: b"\x7E\x00")
    a = await make([ecu, other])
    with pytest.raises(NoData):
        await a.request(DiagRequest(b"\x3E\x00", tx_id=0x7E0, timeout=0.1))
    assert (await a.request(DiagRequest(b"\x3E\x00", tx_id=0x7E1, timeout=0.3)))[0].payload == b"\x7E\x00"
    await a.close()


async def test_functional_request_is_one_frame_on_0x7DF_padded_to_eight_bytes():
    ecu = FakeEcu(0x7E0, 0x7E8, lambda p, f: bytes.fromhex("410C1AF8"))
    a = await make([ecu])
    await a.request(DiagRequest(b"\x01\x0c", timeout=0.3))
    fr = [f for f in a.sent if f.arb_id == 0x7DF]
    assert fr and len(fr[0].data) == 8 and fr[0].data[:3] == b"\x02\x01\x0c"
    await a.close()
