"""Shared helpers for tests/learn: fake settings, clock and a fake UDS ECU."""
from __future__ import annotations

from autocan.core.model import CanFrame, DiagRequest, DiagResponse, NoData


class FakeSettings(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class FakeAdapter:
    """One ECU answering 0x10, 0x22 and 0x2E. `write_error` = NRC or "silent" to refuse writes."""

    def __init__(self, dids: dict[int, bytes], write_error=None, corrupt_write=False):
        self.dids = dict(dids)
        self.write_error = write_error
        self.corrupt_write = corrupt_write
        self.requests: list[bytes] = []
        self.sent: list[CanFrame] = []

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        p = bytes(req.payload)
        self.requests.append(p)
        rx = (req.tx_id or 0) + 8
        if p[0] == 0x10:
            return [DiagResponse(rx, bytes([0x50, p[1], 0, 50, 1, 244]))]
        if p[0] == 0x22:
            did = p[1] << 8 | p[2]
            if did not in self.dids:
                return [DiagResponse(rx, bytes([0x7F, 0x22, 0x31]))]
            return [DiagResponse(rx, bytes([0x62, p[1], p[2]]) + self.dids[did])]
        if p[0] == 0x2E:
            if self.write_error == "silent":
                raise NoData("geen antwoord")
            if self.write_error is not None:
                return [DiagResponse(rx, bytes([0x7F, 0x2E, self.write_error]))]
            did = p[1] << 8 | p[2]
            self.dids[did] = bytes(p[3:]) if not self.corrupt_write else b"\x00" * len(p[3:])
            return [DiagResponse(rx, bytes([0x6E, p[1], p[2]]))]
        return [DiagResponse(rx, bytes([0x7F, p[0], 0x11]))]

    async def send_frame(self, frame: CanFrame) -> None:
        self.sent.append(frame)


def frame(arb: int, data: bytes, ts: float, bus: int = 1, ext: bool = False) -> CanFrame:
    return CanFrame(arb_id=arb, data=data, ts=ts, bus=bus, extended=ext)
