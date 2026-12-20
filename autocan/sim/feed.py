"""Ground-truth change feed of the simulated car: what a person (or a test) just did with a button, as events.

Shape of one event = the shape of `GET /api/decode/changed` in docs/V3.md, so a test can lay the two side by side:
    {"t": wall clock (time.time(), the clock of CanFrame.ts), "sim_t": drive-cycle seconds, "bus": 1, "id": 960,
     "field": "SW_SELECT", "from": 0, "to": 2, "desc": "Spiegelknop: rechter spiegel gekozen"}

Who writes to it: BodyState (mirror switch, mirror motors, seat heating, drive-mode knob, doors). The feed is the
TRUTH about what happened; the decoder under test has to find the same moments from the frames alone. Simulation
only; the field names are those of the made-up comfort-bus DBC (autocan_giulia_body_sim.dbc), not of a real car.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Callable

log = logging.getLogger("autocan.sim.feed")

MAX_EVENTS = 1000


class ChangeFeed:
    """Bounded list of events, oldest first. Never raises; listeners that fail are ignored."""

    def __init__(self, maxlen: int = MAX_EVENTS, sim_time: Callable[[], float] | None = None):
        self._events: deque[dict] = deque(maxlen=maxlen)
        self._sim_time = sim_time or (lambda: 0.0)
        self._listeners: list[Callable[[dict], None]] = []
        self.total = 0                      # events ever recorded (the deque forgets old ones)

    def record(self, bus: int, msg_id: int, field: str, old: Any, new: Any, desc: str,
               t: float | None = None) -> dict | None:
        if old == new:
            return None
        ev = {"t": round(time.time() if t is None else t, 6), "sim_t": round(float(self._sim_time()), 3),
              "bus": int(bus), "id": int(msg_id), "field": field, "from": old, "to": new, "desc": desc}
        self._events.append(ev)
        self.total += 1
        for cb in list(self._listeners):
            try:
                cb(ev)
            except Exception:  # noqa: BLE001 - a broken listener must not break the car
                log.debug("listener faalde", exc_info=True)
        return ev

    def since(self, t: float = 0.0) -> list[dict]:
        """Events with wall-clock time >= t (the same meaning as `?since=` of the decode feed)."""
        return [dict(e) for e in self._events if e["t"] >= t]

    def all(self) -> list[dict]:
        return [dict(e) for e in self._events]

    def last(self, n: int = 10) -> list[dict]:
        return [dict(e) for e in list(self._events)[-max(0, n):]]

    def clear(self) -> None:
        self._events.clear()

    def subscribe(self, cb: Callable[[dict], None]) -> Callable[[], None]:
        """Call `cb(event)` for every new event; returns the unsubscribe function."""
        self._listeners.append(cb)

        def off() -> None:
            if cb in self._listeners:
                self._listeners.remove(cb)
        return off

    def __len__(self) -> int:
        return len(self._events)
