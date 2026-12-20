"""Test-side ISO-TP tester (independent from autocan.protocols / autocan.adapters, written for the sim tests)."""
from __future__ import annotations

import asyncio
import time

from autocan.core.model import CanFrame


class Tester:
    __test__ = False
    """Attach to a VirtualCar, send requests, reassemble answers per responder id."""

    def __init__(self, car, bus: int = 0):
        self.car = car
        self.bus = bus
        self.q: asyncio.Queue[CanFrame] = asyncio.Queue()
        self.log: list[tuple[float, CanFrame]] = []
        car.attach(self._on)

    def _on(self, f: CanFrame) -> None:
        self.log.append((time.monotonic(), f))
        if f.bus == 0 and ((not f.extended and 0x7E8 <= f.arb_id <= 0x7EF) or
                           (f.extended and (f.arb_id & 0x1FFFFF00) == 0x18DAF100)):
            self.q.put_nowait(f)

    def send(self, arb_id: int, data: bytes, ext: bool = False) -> None:
        self.car.receive(CanFrame(arb_id=arb_id, data=data.ljust(8, b"\xcc"), bus=self.bus, extended=ext))

    async def frame(self, timeout: float = 0.5) -> CanFrame | None:
        try:
            return await asyncio.wait_for(self.q.get(), timeout)
        except asyncio.TimeoutError:
            return None

    def drain(self) -> None:
        while not self.q.empty():
            self.q.get_nowait()

    async def request(self, tx_id: int, payload: bytes, ext: bool = False, window: float = 0.15,
                      fc: tuple[int, int] = (0, 0), fc_ids: dict[int, int] | None = None,
                      wait_pending: bool = True) -> dict[int, list[bytes]]:
        """Send `payload` (SF or FF+CFs honouring the ECU's FC) and collect complete answers per rx id.

        fc = (block size, STmin) we answer to a first frame. Returns {rx_id: [payload, ...]} incl. 7F xx 78.
        """
        self.drain()
        if len(payload) <= 7:
            self.send(tx_id, bytes([len(payload)]) + payload, ext)
        else:
            await self._send_multi(tx_id, payload, ext)
        out: dict[int, list[bytes]] = {}
        partial: dict[int, tuple[int, bytearray, int]] = {}
        loop = asyncio.get_running_loop()
        deadline = loop.time() + window
        while True:
            f = await self.frame(max(0.0, deadline - loop.time()))
            if f is None:
                break
            d = f.data
            kind = d[0] >> 4
            if kind == 0:
                p = d[1:1 + (d[0] & 0x0F)]
                out.setdefault(f.arb_id, []).append(bytes(p))
                if wait_pending and len(p) >= 3 and p[0] == 0x7F and p[2] == 0x78:
                    deadline = loop.time() + 5.0
                    continue
            elif kind == 1:
                total = ((d[0] & 0x0F) << 8) | d[1]
                partial[f.arb_id] = (total, bytearray(d[2:8]), 1)
                target = (fc_ids or {}).get(f.arb_id)
                if target is None:
                    target = f.arb_id - 8 if not ext else (f.arb_id & 0xFFFF0000) | ((f.arb_id & 0xFF) << 8) | 0xF1
                self.send(target, bytes([0x30, fc[0], fc[1]]), ext)
                self._fc_target = target
                self._fc_block = fc[0]
                self._cf_in_block = 0
            elif kind == 2:
                total, buf, sn = partial[f.arb_id]
                assert d[0] & 0x0F == sn, "wrong sequence number"
                buf += d[1:1 + min(7, total - len(buf))]
                sn = (sn + 1) & 0x0F
                partial[f.arb_id] = (total, buf, sn)
                if len(buf) >= total:
                    out.setdefault(f.arb_id, []).append(bytes(buf))
                    del partial[f.arb_id]
                elif self._fc_block:
                    self._cf_in_block += 1
                    if self._cf_in_block >= self._fc_block:
                        self._cf_in_block = 0
                        self.send(self._fc_target, bytes([0x30, fc[0], fc[1]]), ext)
            # after a final answer only wait a short idle time, unless another responder is still pending
            deadline = loop.time() + (5.0 if self._pending_ids(out) else 0.1)
        return out

    @staticmethod
    def _pending_ids(out: dict[int, list[bytes]]) -> bool:
        return any(len(v[-1]) >= 3 and v[-1][0] == 0x7F and v[-1][2] == 0x78 for v in out.values())

    async def _send_multi(self, tx_id: int, payload: bytes, ext: bool) -> None:
        n = len(payload)
        self.send(tx_id, bytes([0x10 | (n >> 8), n & 0xFF]) + payload[:6], ext)
        rest = payload[6:]
        sn = 1
        i = 0
        while i < len(rest):
            fcf = await self.frame(1.0)
            assert fcf is not None and fcf.data[0] == 0x30, f"expected FC, got {fcf}"
            bs, stmin = fcf.data[1], fcf.data[2]
            self.fc_seen = (bs, stmin)
            count = 0
            while i < len(rest) and (bs == 0 or count < bs):
                self.send(tx_id, bytes([0x20 | sn]) + rest[i:i + 7], ext)
                sn = (sn + 1) & 0x0F
                i += 7
                count += 1
                await asyncio.sleep(stmin / 1000.0 if stmin <= 0x7F else 0.001)


def vin_check(vin: str) -> bool:
    values = {**{str(i): i for i in range(10)},
              **dict(A=1, B=2, C=3, D=4, E=5, F=6, G=7, H=8, J=1, K=2, L=3, M=4, N=5, P=7, R=9,
                     S=2, T=3, U=4, V=5, W=6, X=7, Y=8, Z=9)}
    weights = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)
    r = sum(values[c] * w for c, w in zip(vin, weights)) % 11
    return vin[8] == ("X" if r == 10 else str(r))
