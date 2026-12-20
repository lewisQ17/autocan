"""Test doubles for the RAW module: a RawCanAdapter on an in-memory bus and hand-written ISO-TP ECUs."""
from __future__ import annotations

import asyncio
from typing import Callable

from autocan.adapters.raw_base import RawCanAdapter
from autocan.core.model import AdapterInfo, BusInfo, CanFrame, Capability


class FakeEcu:
    """An ECU on the fake bus. Hand-written ISO-TP (independent of autocan.protocols.isotp).

    handler(payload, functional) -> response payload | list of payloads (sent in order) | None (stay silent)
    """

    def __init__(self, req_id: int, resp_id: int, handler: Callable[[bytes, bool], object], *,
                 extended: bool = False, bus: int = 0, delay: float = 0.002, pending: int = 0,
                 pending_gap: float = 0.05, fc_bs: int = 0, fc_stmin: int = 0, pad: int = 0x55):
        self.req_id = req_id
        self.resp_id = resp_id
        self.handler = handler
        self.extended = extended
        self.bus = bus
        self.delay = delay
        self.pending = pending
        self.pending_gap = pending_gap
        self.fc_bs = fc_bs
        self.fc_stmin = fc_stmin
        self.pad = pad
        self.adapter: "FakeRawAdapter | None" = None
        self.received: list[bytes] = []          # complete request payloads
        self.frames_in: list[bytes] = []
        self._tx_cfs: list[bytes] = []
        self._rx_buf = bytearray()
        self._rx_len = 0
        self._fc_event: asyncio.Event | None = None
        self._fc_frame: bytes = b""

    # -- bus side
    def on_frame(self, f: CanFrame) -> None:
        func_id = 0x18DB33F1 if self.extended else 0x7DF
        if f.bus != self.bus or f.extended != self.extended:
            return
        if f.arb_id not in (self.req_id, func_id):
            return
        d = f.data
        self.frames_in.append(d)
        pci = d[0] >> 4
        if pci == 0:
            payload = bytes(d[1:1 + (d[0] & 0xF)])
            self._handle(payload, f.arb_id == func_id)
        elif pci == 1 and f.arb_id == self.req_id:
            self._rx_len = ((d[0] & 0xF) << 8) | d[1]
            self._rx_buf = bytearray(d[2:8])
            self._send(bytes([0x30, self.fc_bs, self.fc_stmin]) + bytes([self.pad] * 5))
        elif pci == 2 and f.arb_id == self.req_id:
            self._rx_buf += d[1:8]
            if len(self._rx_buf) >= self._rx_len:
                self._handle(bytes(self._rx_buf[:self._rx_len]), False)
            elif self.fc_bs and (d[0] & 0xF) % self.fc_bs == 0:
                self._send(bytes([0x30, self.fc_bs, self.fc_stmin]) + bytes([self.pad] * 5))
        elif pci == 3 and f.arb_id == self.req_id:
            self._fc_frame = bytes(d)
            if self._fc_event:
                self._fc_event.set()

    def _send(self, data: bytes) -> None:
        assert self.adapter is not None
        self.adapter.from_bus(CanFrame(self.resp_id, data, bus=self.bus, extended=self.extended))

    def _handle(self, payload: bytes, functional: bool) -> None:
        self.received.append(payload)
        resp = self.handler(payload, functional)
        if resp is None:
            return
        resps = resp if isinstance(resp, list) else [resp]
        asyncio.get_running_loop().create_task(self._respond(payload, resps))

    async def _respond(self, req: bytes, resps: list[bytes]) -> None:
        await asyncio.sleep(self.delay)
        for _ in range(self.pending):
            self._send(bytes([0x03, 0x7F, req[0], 0x78]) + bytes([self.pad] * 4))
            await asyncio.sleep(self.pending_gap)
        for p in resps:
            await self._send_payload(p)

    async def _send_payload(self, p: bytes) -> None:
        if len(p) <= 7:
            self._send(bytes([len(p)]) + p + bytes([self.pad] * (7 - len(p))))
            return
        n = len(p)
        self._fc_event = asyncio.Event()
        self._send(bytes([0x10 | (n >> 8), n & 0xFF]) + p[:6])
        await asyncio.wait_for(self._fc_event.wait(), 1.0)
        fc = self._fc_frame
        assert fc[0] == 0x30, fc
        pos, sn = 6, 1
        while pos < n:
            chunk = p[pos:pos + 7]
            self._send(bytes([0x20 | sn]) + chunk + bytes([self.pad] * (7 - len(chunk))))
            pos += 7
            sn = (sn + 1) & 0xF
            await asyncio.sleep(0)


class FakeRawAdapter(RawCanAdapter):
    kind = "fake"

    def __init__(self, ecus: list[FakeEcu] | None = None, options: dict | None = None, nbus: int = 1,
                 listen_only: tuple[int, ...] = ()):
        super().__init__("fake", options)
        self.ecus = ecus or []
        for e in self.ecus:
            e.adapter = self
        self.sent: list[CanFrame] = []
        self.nbus = nbus
        self.listen_only_buses = listen_only
        self.opened = 0
        self.closed = 0

    def from_bus(self, f: CanFrame) -> None:
        asyncio.get_running_loop().call_soon(self._dispatch, f)

    async def _open(self) -> AdapterInfo:
        self.opened += 1
        return AdapterInfo(kind="fake", name="Fake", transport="virtual", address="fake",
                           buses=[BusInfo(i, f"CAN{i}", 500_000, listen_only=i in self.listen_only_buses)
                                  for i in range(self.nbus)],
                           capabilities={Capability.FD})

    async def _close(self) -> None:
        self.closed += 1

    async def _send(self, frame: CanFrame) -> None:
        self.sent.append(frame)
        loop = asyncio.get_running_loop()
        for e in self.ecus:
            loop.call_soon(e.on_frame, frame)
