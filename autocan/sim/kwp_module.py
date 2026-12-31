"""Simulated older module that only speaks KWP2000 on CAN (request 0x740, answer 0x760). All values are invented."""
from __future__ import annotations

from typing import Any

from .ecus import EcuSpec, SimEcu, neg

TX, RX = 0x740, 0x760


class KwpEcu(SimEcu):
    def __init__(self, car: Any):
        spec = EcuSpec(key="KWP", name="Comfortmodule KWP (simulatie)", address=0x40, tx11=TX, rx11=RX, ext=False)
        super().__init__(car, spec, extended=False)
        self.codes = [(0x9A, 0x12, 0x60), (0xD1, 0x00, 0x20)]

    async def _serve(self, p: bytes, functional: bool) -> None:
        if not p or functional:
            return
        sid = p[0]
        ident = {0x90: self.car.vin.encode(), 0x91: b"SIM-KWP-HW1", 0x97: b"COMFORT SIM"}
        if p == b"\x10\x81":
            resp = b"\x50\x81"
        elif sid == 0x1A and len(p) == 2 and p[1] in ident:
            resp = bytes([0x5A, p[1]]) + ident[p[1]]
        elif p == b"\x18\x00\xff\x00":
            resp = bytes([0x58, len(self.codes)]) + b"".join(bytes(c) for c in self.codes)
        elif p == b"\x14\xff\x00":
            self.codes = []
            resp = b"\x54\xff\x00"
        elif sid == 0x21 and len(p) == 2 and p[1] == 0x01:
            resp = bytes([0x61, 0x01, int(self.st.battery_v * 10) & 0xFF, int(self.st.speed_kmh) & 0xFF, 0x0A])
        elif p == b"\x3e\x01" or p == b"\x3e\x00":
            resp = b"\x7e"
        else:
            resp = neg(sid, 0x12)
        await self._send_payload(resp)


def build_kwp_module(car: Any) -> SimEcu:
    return KwpEcu(car)
