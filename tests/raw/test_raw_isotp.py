import asyncio

import pytest

from autocan.protocols import isotp


def test_single_frame_padding():
    assert isotp.encode_single(b"\x01\x0c") == bytes.fromhex("02010caaaaaaaaaa")
    assert isotp.encode_single(b"\x01\x0c", padding=0xCC) == bytes.fromhex("02010ccccccccccc")
    assert isotp.encode_single(b"\x01\x0c", padding=None) == bytes.fromhex("02010c")


def test_single_frame_fd_escape():
    payload = bytes(range(20))
    f = isotp.encode_single(payload, tx_dl=64)
    assert f[:2] == b"\x00\x14" and f[2:22] == payload
    assert len(f) == 24                      # next valid CAN FD length
    with pytest.raises(ValueError):
        isotp.encode_single(payload, tx_dl=8)


def test_segment_classic_vin():
    vin = b"\x49\x02\x01" + b"ZAREAEBN0K7612345"
    frames = isotp.segment(vin)
    assert frames[0] == bytes.fromhex("1014490201") + b"ZAR"
    assert frames[1] == bytes([0x21]) + b"EAEBN0K"
    assert frames[2] == bytes([0x22]) + b"7612345"
    assert len(frames) == 3


def test_segment_sequence_wraps_and_last_padded():
    payload = bytes(200)
    frames = isotp.segment(payload)
    sns = [f[0] & 0xF for f in frames[1:]]
    assert sns[:17] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 0, 1]
    assert all(len(f) == 8 for f in frames)
    assert frames[-1].endswith(b"\xaa")


def test_segment_fd_and_escape_ff():
    payload = bytes(range(256)) * 20      # 5120 > 4095 -> escaped FF
    frames = isotp.segment(payload, tx_dl=64)
    assert frames[0][:6] == bytes([0x10, 0x00]) + (5120).to_bytes(4, "big")
    assert len(frames[0]) == 64
    r = isotp.Reassembler(max_len=10000)
    res = r.feed(frames[0])
    assert res.send[:3] == b"\x30\x00\x00"
    for f in frames[1:-1]:
        assert r.feed(f).payload is None
    assert r.feed(frames[-1]).payload == payload


def test_reassembler_roundtrip_and_fc_blocks():
    payload = bytes(range(100))
    frames = isotp.segment(payload)
    r = isotp.Reassembler(block_size=4, stmin=0xF3)
    first = r.feed(frames[0])
    assert first.send == bytes.fromhex("3004f3aaaaaaaaaa")
    fcs = 0
    out = None
    for f in frames[1:]:
        res = r.feed(f)
        if res.send:
            fcs += 1
        if res.payload:
            out = res.payload
    assert out == payload
    assert fcs == (len(frames) - 2) // 4


def test_reassembler_wrong_sequence_aborts():
    frames = isotp.segment(bytes(30))
    r = isotp.Reassembler()
    r.feed(frames[0])
    res = r.feed(frames[2])
    assert res.error and "sequence" in res.error
    assert not r.active


def test_reassembler_overflow():
    r = isotp.Reassembler(max_len=50)
    res = r.feed(bytes.fromhex("1064000102030405"))
    assert res.send[:1] == b"\x32" and res.error


def test_reassembler_accepts_any_padding_and_rejects_bad_sf():
    r = isotp.Reassembler()
    assert r.feed(bytes.fromhex("03410d32cccccccc")).payload == bytes.fromhex("410d32")
    assert r.feed(bytes.fromhex("0341")).error
    assert r.feed(bytes.fromhex("0900")).error


def test_stmin():
    assert isotp.stmin_to_seconds(0x00) == 0
    assert isotp.stmin_to_seconds(0x7F) == pytest.approx(0.127)
    assert isotp.stmin_to_seconds(0xF1) == pytest.approx(100e-6)
    assert isotp.stmin_to_seconds(0xF9) == pytest.approx(900e-6)
    assert isotp.stmin_to_seconds(0x80) == pytest.approx(0.127)   # reserved
    assert isotp.stmin_to_seconds(0xFA) == pytest.approx(0.127)
    assert isotp.seconds_to_stmin(0.0003) == 0xF3
    assert isotp.seconds_to_stmin(0.010) == 10


def test_fd_frame_len():
    assert [isotp.fd_frame_len(n) for n in (0, 8, 9, 13, 33, 64)] == [0, 8, 12, 16, 48, 64]


async def test_send_payload_flow_control_wait_and_stmin():
    sent: list[bytes] = []
    fcs = asyncio.Queue()
    fcs.put_nowait(bytes.fromhex("31000000"))        # WAIT
    fcs.put_nowait(bytes.fromhex("0277aa"))           # not FC -> ignored
    fcs.put_nowait(bytes.fromhex("300205"))           # CTS, BS=2, STmin 5 ms
    fcs.put_nowait(bytes.fromhex("300000"))           # CTS, rest

    async def send(d):
        sent.append(d)

    async def recv(t):
        try:
            return await asyncio.wait_for(fcs.get(), t)
        except asyncio.TimeoutError:
            return None

    payload = bytes(range(40))
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await isotp.send_payload(payload, send, recv)
    assert sent == isotp.segment(payload)
    assert loop.time() - t0 >= 0.005


async def test_send_payload_timeout_and_overflow():
    async def send(d):
        pass

    async def silent(t):
        await asyncio.sleep(t)
        return None

    with pytest.raises(isotp.IsoTpTimeout):
        await isotp.send_payload(bytes(20), send, silent, n_bs=0.05)

    async def ovfl(t):
        return bytes.fromhex("320000")

    with pytest.raises(isotp.IsoTpOverflow):
        await isotp.send_payload(bytes(20), send, ovfl)
