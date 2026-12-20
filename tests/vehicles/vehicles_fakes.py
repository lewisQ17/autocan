"""Test doubles for the vehicles module: an Adapter that answers from a dict, and a Job stand-in."""
from __future__ import annotations

import asyncio
from typing import Callable

from autocan.core.adapter import Adapter
from autocan.core.model import AdapterInfo, Capability, DiagRequest, DiagResponse, NoData


class FakeAdapter(Adapter):
    """`answers`: {(tx_id, payload_bytes): response payload bytes | None (silent) | callable(req) -> bytes|None}.
    A request that is not in `answers` is silent (NoData), like a module that is not in this car."""
    kind = "fake"

    def __init__(self, answers: dict | None = None, default: Callable | None = None, delay: float = 0.0):
        super().__init__("fake")
        self.answers = answers or {}
        self.default = default
        self.delay = delay
        self.sent: list[DiagRequest] = []
        self._up = True
        self.info = AdapterInfo("fake", "fake", "virtual", "fake", capabilities={Capability.DIAG})

    async def connect(self) -> AdapterInfo:
        return self.info

    async def close(self) -> None:
        self._up = False

    @property
    def connected(self) -> bool:
        return self._up

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        self.sent.append(req)
        if self.delay:
            await asyncio.sleep(self.delay)
        ans = self.answers.get((req.tx_id, bytes(req.payload)))
        if ans is None and req.tx_id is None and req.payload == b"\x01\x00":
            ans = b"\x41\x00\xBE\x1F\xA8\x13"
        if ans is None and self.default is not None:
            ans = self.default(req)
        if callable(ans):
            ans = ans(req)
        if ans is None:
            raise NoData("Geen antwoord.")
        rx = req.rx_id if req.rx_id is not None else (req.tx_id + 8 if req.tx_id is not None else 0x7E8)
        return [DiagResponse(rx, bytes(ans))]


class FakeJob:
    def __init__(self):
        self.progress = 0.0
        self.step = ""
        self.log: list[str] = []

    def update(self, progress=None, step=None, logline=None):
        if progress is not None:
            self.progress = progress
        if step:
            self.step = step
        if logline:
            self.log.append(logline)

    def note(self, line: str) -> None:
        self.log.append(line)


def nrc(service: int, code: int) -> bytes:
    return bytes([0x7F, service, code])


TORQUE = ('"Name","ShortName","ModeAndPID","Equation","Min Value","Max Value","Units","Header"\n'
          '"Transmission Temperature(Method 3)","Trans","0105","A-40",0,200,"C","TCM"\n'
          '"ATF temp","ATF","2204FE","A-40",-40,215,"C","7E1"\n'
          '"Coolant","ECT","0105","A-40",-40,215,"C",""\n'
          '"Weird","W","220011","LOOKUP(A)",0,1,"","7E0"\n'
          '"Virtual","V","220012","[220011]*2",0,1,"","7E0"\n'
          '"Writer","Wr","2E0001","A",0,1,"","7E0"\n').encode()
CARSCANNER = ("﻿Long description;Short description;Header;Command ID;Formula;Measure unit;Max;Min\n"
              "DPF clogging (DA10F1);DPF;DA10F1;2218E4;((A*256)+B)*1000/65535;%;100.0;0.0\n"
              "Intake temp petrol;IAT;DA10F1;221935;A-40;°C;215;-40\n").encode("utf-8")


