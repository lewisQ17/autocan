"""SimBus: shares one VirtualCar between several emulated adapters (ELM327 sessions, GVRET clients).

Frames the car transmits go to every subscriber. A frame a subscriber sends goes into the car and to every
OTHER subscriber (like a real bus: other nodes see it, the sender does not get an echo).
"""
from __future__ import annotations

import logging
from typing import Callable

from ..core.model import CanFrame
from .car import VirtualCar

log = logging.getLogger("autocan.sim.bus")

Listener = Callable[[CanFrame], None]


class SimBus:
    def __init__(self, car: VirtualCar):
        self.car = car
        self._listeners: dict[int, Listener] = {}
        self._next_id = 1
        self._errors = 0
        car.attach(self._from_car)

    def subscribe(self, listener: Listener) -> int:
        token = self._next_id
        self._next_id += 1
        self._listeners[token] = listener
        return token

    def unsubscribe(self, token: int | None) -> None:
        if token is not None:
            self._listeners.pop(token, None)

    def send(self, frame: CanFrame, origin: int | None = None) -> None:
        """Transmit `frame` onto the simulated bus from subscriber `origin` (None = anonymous)."""
        if frame.bus >= self.car.buses:
            return
        seen = CanFrame(arb_id=frame.arb_id, data=bytes(frame.data), ts=frame.ts, bus=frame.bus,
                        extended=frame.extended, fd=frame.fd, brs=frame.brs, rx=True)
        self.car.receive(seen)
        self._fan_out(seen, skip=origin)

    def _from_car(self, frame: CanFrame) -> None:
        self._fan_out(frame, skip=None)

    def _fan_out(self, frame: CanFrame, skip: int | None) -> None:
        for token, cb in list(self._listeners.items()):
            if token == skip:
                continue
            try:
                cb(frame)
            except Exception:  # noqa: BLE001 - one broken client must not break the others
                self._errors += 1
                if self._errors in (1, 10) or self._errors % 1000 == 0:
                    log.exception("simulatie-bus: luisteraar gaf een fout (%d keer)", self._errors)
