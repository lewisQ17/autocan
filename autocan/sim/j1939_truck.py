"""Simulated truck engine (J1939 source address 0x00) on bus 0: periodic values, DM1 by BAM, DM2 on request (RTS/CTS to the
asking address), DM3 and DM11 clear. All values are invented."""
from __future__ import annotations

import asyncio
from typing import Any

from ..core.model import CanFrame
from ..obdx import j1939 as j


def _dm(lamps: int, faults: list[tuple[int, int, int]]) -> bytes:
    out = bytearray([lamps, 0xFF])
    for spn, fmi, oc in faults:
        out += bytes([spn & 0xFF, (spn >> 8) & 0xFF, ((spn >> 16) << 5) | fmi, oc])
    return bytes(out)


class Truck:
    SA = 0x00

    def __init__(self, car: Any):
        self.car = car
        self.active = [(110, 0, 3), (100, 1, 1)]
        self.previous = [(168, 4, 2), (190, 2, 5), (520192, 7, 1)]
        self._pending: bytes | None = None
        self.sent: list[CanFrame] = []

    def _tx(self, pgn: int, data: bytes, da: int = j.GLOBAL) -> None:
        self.car.transmit(CanFrame(arb_id=j.make_id(pgn, self.SA, da), data=data.ljust(8, b"\xff"), bus=0, extended=True))

    def _announce(self, pgn: int, data: bytes, control: int, da: int = j.GLOBAL) -> None:
        n = (len(data) + 6) // 7
        self._tx(j.PGN_TP_CM, bytes([control, len(data) & 0xFF, len(data) >> 8, n, 0xFF]) + pgn.to_bytes(3, "little"), da)

    def _packets(self, data: bytes, da: int = j.GLOBAL) -> None:
        for i in range(0, len(data), 7):
            self._tx(j.PGN_TP_DT, bytes([i // 7 + 1]) + data[i:i + 7], da)

    def send_dm1(self) -> None:
        data = _dm(0x04 if self.active else 0x00, self.active or [(0, 0, 0)])
        if len(data) <= 8:
            self._tx(j.PGN_DM1, data)
        else:
            self._announce(j.PGN_DM1, data, j.CM_BAM)
            self._packets(data)

    def receive(self, f: CanFrame) -> None:
        _, pgn, sa, da = j.split_id(f.arb_id)
        if da not in (self.SA, j.GLOBAL):
            return
        if pgn == j.PGN_REQUEST:
            asked = int.from_bytes(f.data[:3], "little")
            if asked == j.PGN_DM2:
                self._pending = _dm(0x00, self.previous)
                self._announce(j.PGN_DM2, self._pending, j.CM_RTS, sa)
            elif asked in (j.PGN_DM3, j.PGN_DM11):
                if asked == j.PGN_DM3:
                    self.previous = []
                else:
                    self.active = []
                self._tx(0xE800, bytes([0, 0xFF, 0xFF, 0xFF, sa]) + asked.to_bytes(3, "little"), j.GLOBAL)   # ACK
        elif pgn == j.PGN_TP_CM and f.data[0] == j.CM_CTS and self._pending:
            self._packets(self._pending, sa)
            self._pending = None

    async def run(self) -> None:
        tick = 0
        while True:
            s = self.car.state
            self._tx(0xF004, b"\xff\xff" + bytes([int(125 + min(100, max(0, s.rpm / 40)))])
                     + int(s.rpm * 8).to_bytes(2, "little"))
            self._tx(0xFEF1, b"\xff" + int(min(250, max(0, s.speed_kmh)) * 256).to_bytes(2, "little"))
            if tick % 4 == 0:
                self._tx(0xFEEE, bytes([int(s.coolant_c) + 40]) + b"\xff" + int((s.coolant_c + 273) * 32).to_bytes(2, "little"))
                self._tx(0xFEF7, b"\xff\xff\xff\xff" + int(27.6 * 20).to_bytes(2, "little"))
                self._tx(0xFEFC, b"\xff" + bytes([150]))
                self.send_dm1()
            tick += 1
            await asyncio.sleep(0.25)
