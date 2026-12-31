"""Our own protocol code against independent, widely used libraries (MIT; test tools only, never shipped): same input, same outcome.

A difference means one of the two is wrong, so look it up in the standard before changing a test. Installed with the `dev` extra."""
from __future__ import annotations

import asyncio
import random
import re
import time

import pytest

from autocan.adapters import doip
from autocan.kb import uds_info
from autocan.obdx import j1939
from autocan.protocols import isotp as own

isotp = pytest.importorskip("isotp")
j1939_ref = pytest.importorskip("j1939")
doip_ref = pytest.importorskip("doipclient.messages")
udsoncan = pytest.importorskip("udsoncan")

TX, RX = 0x7E0, 0x7E8
LENGTHS = [1, 6, 7, 8, 9, 13, 14, 62, 63, 64, 100, 255, 256, 4094, 4095, 4096, 5000]


class Wire:
    """The reference stack on one side; `out` holds what it sent, `inn` what it will receive."""

    def __init__(self, fd: bool, block: int = 0, stmin: int = 0):
        self.out: list[bytes] = []
        self.inn: list[bytes] = []
        self.errors: list[Exception] = []
        params = {"tx_padding": 0xCC, "blocksize": block, "stmin": stmin, "max_frame_size": 6000}
        if fd:
            params |= {"tx_data_length": 64, "can_fd": True}
        self.fd = fd
        self.stack = isotp.TransportLayerLogic(rxfn=self._rx, txfn=lambda m: self.out.append(bytes(m.data)), error_handler=self.errors.append,
                                               address=isotp.Address(isotp.AddressingMode.Normal_11bits, rxid=TX, txid=RX), params=params)

    def _rx(self, timeout: float):
        return isotp.CanMessage(arbitration_id=TX, data=self.inn.pop(0), extended_id=False, is_fd=self.fd) if self.inn else None


def payload(n: int) -> bytes:
    return random.Random(n).randbytes(n)


@pytest.mark.parametrize("fd", [False, True])
@pytest.mark.parametrize("n", LENGTHS)
def test_isotp_we_receive_what_the_reference_sends(n, fd):
    wire, rx, data, got = Wire(fd), own.Reassembler(padding=0xCC), payload(n), None
    wire.stack.send(data)
    end = time.monotonic() + 10
    while got is None and time.monotonic() < end:
        wire.stack.process()
        for frame in wire.out:
            res = rx.feed(frame)
            assert res.error is None, res.error
            if res.send:
                wire.inn.append(res.send)
            got = res.payload or got
        wire.out.clear()
    assert got == data and not wire.errors


@pytest.mark.parametrize("block", [0, 3])
@pytest.mark.parametrize("fd", [False, True])
@pytest.mark.parametrize("n", LENGTHS)
async def test_isotp_the_reference_receives_what_we_send(n, fd, block):
    wire, data = Wire(fd, block=block), payload(n)

    async def send(frame: bytes) -> None:
        wire.inn.append(frame)
        while wire.inn:
            wire.stack.process()

    async def recv(timeout: float) -> bytes | None:
        return wire.out.pop(0) if wire.out else await asyncio.sleep(0.001)

    await own.send_payload(data, send, recv, tx_dl=64 if fd else 8, padding=0xCC)
    assert wire.stack.recv() == data and not wire.errors


def test_isotp_separation_time_bytes_mean_the_same():
    for raw in [*range(0x80), *range(0xF1, 0xFA)]:
        ref = isotp.protocol.PDU(isotp.CanMessage(arbitration_id=TX, data=bytes([0x30, 0, raw])))
        assert own.parse_fc(bytes([0x30, 0, raw])).stmin == pytest.approx(ref.stmin_sec), hex(raw)


def test_doip_messages_are_byte_for_byte_the_same():
    body = doip_ref.RoutingActivationRequest(0x0E00, 0).pack()
    assert body == (0x0E00).to_bytes(2, "big") + bytes(5)
    body = doip_ref.DiagnosticMessage(0x0E00, 0x1010, bytes.fromhex("22F190")).pack()
    client = pytest.importorskip("doipclient").DoIPClient
    assert doip.pack(doip.DIAG, body) == client._pack_doip(0x02, 0x8001, body)
    car = bytes(b"ZARFAEBN5K7000001") + (0x1010).to_bytes(2, "big") + bytes(range(12)) + b"\x00"
    ref, mine = doip_ref.VehicleIdentificationResponse.unpack(car, len(car)), doip.parse_vehicle(car, "x")
    assert (mine["vin"], mine["logical_address"], mine["eid"], mine["gid"]) == (ref.vin, ref.logical_address, ref.eid.hex(), ref.gid.hex())


def test_j1939_ids_and_fault_codes():
    rnd = random.Random(1939)
    for _ in range(2000):
        can_id = rnd.getrandbits(29)
        ref = j1939_ref.MessageId(can_id=can_id)
        prio, pgn, sa, da = j1939.split_id(can_id)
        addressed = (ref.parameter_group_number >> 8) & 0xFF < 240
        assert (prio, sa) == (ref.priority, ref.source_address)
        assert pgn == (ref.parameter_group_number & ~0xFF if addressed else ref.parameter_group_number)
        assert j1939.make_id(pgn, sa, da, prio) == can_id
        raw = rnd.getrandbits(31).to_bytes(4, "little")         # conversion method 0: the layout both describe
        ref_dtc, out = j1939_ref.DTC(dtc=int.from_bytes(raw, "little")), j1939.decode_dm(b"\x00\x00" + raw)["dtcs"]
        if out:
            assert (out[0]["spn"], out[0]["fmi"], out[0]["count"] or 127) == (ref_dtc.spn, ref_dtc.fmi, ref_dtc.oc or 127)


def test_uds_refusal_codes_mean_the_same():
    """0x38-0x3A follow ISO 14229-1:2020 here, the library keeps the older names; 0x3B-0x4F are reserved for the older data link security."""
    ref = {v: k for k, v in vars(udsoncan.Response.Code).items() if isinstance(v, int) and v and not 0x38 <= v <= 0x4F}

    def plain(name: str) -> str:
        return re.sub(r"[^a-z]", "", name.lower()).replace("derivation", "").replace("exceeded", "exceed")
    assert {c: plain(uds_info.NRCS[c][0]) for c in ref if c in uds_info.NRCS} == {c: plain(n) for c, n in ref.items()}
