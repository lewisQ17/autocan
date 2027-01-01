"""UDS 2A ReadDataByPeriodicIdentifier: the module sends a few values by itself, over and over, instead of being asked each time.

  2A mode id..   mode 01 slow, 02 medium, 03 fast, 04 stop; each id is the low byte of a data identifier F2xx  ->  6A
  then either    the value on the ordinary answer id, as an ISO-TP message `id data..`
  or             a loose message `id data..` without ISO-TP header on an id of its own (not guessed here: see below)

Checked against public summaries of ISO 14229-1 (Scapy contrib/automotive/uds.py for the modes and layout, the pyudskit documentation),
not against the standard. Only identifiers the module has by itself (F200-F2FF) are asked: building new ones takes service 2C, and that
is never sent (service/forbidden.py). Loose messages on an unknown id are not looked for, because any car message could look like one;
such a module is stopped again and read the ordinary way with 22. Never tried on a real car.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, DiagRequest, physical_response_id

log = logging.getLogger("autocan.periodic")

FAST, STOP = 0x03, 0x04
FIRST_VALUE_S = 1.0                # a module that accepts 2A but sends nothing we can read
STALE_S = 1.5
LEAVE_S = 3.0                      # nobody looked for this long: stop
MAX_IDS = 7                        # the request then still fits one frame


def is_periodic_did(did: int) -> bool:
    return 0xF200 <= did <= 0xF2FF and did & 0xFF not in (0x62, 0x6A, 0x7F)


class Stream:
    """The running values of one module."""

    def __init__(self, adapter: Adapter, ecu: dict, lengths: dict[int, int], log_tx: Callable[[bytes], None] | None = None):
        self.adapter, self.ecu, self.lengths = adapter, ecu, lengths        # did -> bytes, learnt by reading it once with 22
        self._log_tx = log_tx
        self.values: dict[int, tuple[float, bytes]] = {}
        self.asked_at = time.monotonic()
        self._task: asyncio.Task | None = None
        self._first = asyncio.Event()

    def _request(self, payload: bytes) -> DiagRequest:
        e = self.ecu
        if self._log_tx is not None:
            self._log_tx(payload)
        return DiagRequest(payload, e["tx_id"], e.get("rx_id"), bool(e.get("extended")), int(e.get("bus") or 0), 1.0, False)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> bool:
        """True when the module accepts and really sends."""
        ids = bytes(d & 0xFF for d in self.lengths)
        ext = bool(self.ecu.get("extended"))
        rx = self.ecu.get("rx_id") or physical_response_id(self.ecu["tx_id"], ext)
        ready = asyncio.Event()
        self._task = asyncio.create_task(self._listen(rx, ext, ready), name="uds-periodic")
        await ready.wait()
        try:
            answer = (await self.adapter.request(self._request(bytes([0x2A, FAST]) + ids)))[0]
            if not answer.negative:
                async with asyncio.timeout(FIRST_VALUE_S):
                    await self._first.wait()
                return True
        except (AdapterError, TimeoutError) as e:
            log.info("2A niet bruikbaar op %X: %s", self.ecu["tx_id"], e)
        await self.stop()
        return False

    async def _listen(self, rx: int, ext: bool, ready: asyncio.Event) -> None:
        bus = int(self.ecu.get("bus") or 0)
        try:
            async with self.adapter.conversation(bus, {rx}, ext) as c:
                # an ordinary long answer on this id must not be cut in two by our values
                self.adapter.unasked[(bus, rx)] = self._is_value
                ready.set()
                while time.monotonic() - self.asked_at < LEAVE_S:
                    f = await c.recv(0.25)
                    if f is not None:
                        self._take(f.data)
        except AdapterError as e:
            log.debug("2A luisteren stopt: %s", e)
        finally:
            self.adapter.unasked.pop((bus, rx), None)
            ready.set()
        if self.adapter.connected:               # the screen was left
            await self._say_stop()

    def _is_value(self, d: bytes) -> bool:
        """A single ISO-TP frame `n id data`. The length must be exactly what reading the value once gave, and the id may not read
        as the start of an ordinary answer (62, 6A, 7F)."""
        return (len(d) >= 3 and not d[0] >> 4 and d[0] < len(d) and d[1] not in (0x62, 0x6A, 0x7F)
                and self.lengths.get(0xF200 | d[1]) == d[0] - 1)

    def _take(self, d: bytes) -> None:
        if self._is_value(d):
            self.values[0xF200 | d[1]] = (time.monotonic(), bytes(d[2:1 + d[0]]))
            self._first.set()

    async def _say_stop(self) -> None:
        try:
            await self.adapter.request(self._request(bytes([0x2A, STOP])))
        except AdapterError as e:
            log.debug("2A 04: %s", e)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.adapter.connected:
                await self._say_stop()

    def get(self, did: int) -> bytes | None:
        self.asked_at = time.monotonic()
        t, data = self.values.get(did, (0.0, b""))
        return data if time.monotonic() - t < STALE_S else None


class PeriodicReader:
    """Per module: try 2A once, remember a refusal as long as the connection lasts."""

    def __init__(self) -> None:
        self._streams: dict[str, Stream] = {}
        self._refused: set[tuple[int, str]] = set()

    async def read(self, adapter: Any, ecu: dict, dids: list[int], known: dict[int, int],
                   log_tx: Callable[[bytes], None] | None = None) -> dict[int, bytes]:
        """Values that are running; {} = ask the ordinary way. `known`: lengths from that ordinary way."""
        key = str(ecu.get("key"))
        want = [d for d in dids if is_periodic_did(d) and 0 < known.get(d, 0) <= 6]
        if not want or ecu.get("address_ext") is not None or not hasattr(adapter, "conversation") or (id(adapter), key) in self._refused:
            return {}
        s = self._streams.get(key)
        if s is None or not s.running or s.adapter is not adapter or not set(want[:MAX_IDS]) <= set(s.lengths):
            if s is not None:
                await s.stop()
            s = self._streams[key] = Stream(adapter, ecu, {d: known[d] for d in want[:MAX_IDS]}, log_tx)
            if not await s.start():
                self._refused.add((id(adapter), key))
                del self._streams[key]
                return {}
        return {d: v for d in want if (v := s.get(d)) is not None}

    async def stop(self) -> None:
        streams, self._streams = list(self._streams.values()), {}
        for s in streams:
            await s.stop()
