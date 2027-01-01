"""One question, one answer on loose CAN ids (XCP, CCP, SDO). Every frame leaves through can/sending.Sender, so the settings, the
emergency stop, the critical ids, the comfort-bus rule, the known speed and the rate limit all hold; nothing here relaxes them."""
from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from ...can.sending import CAR_GAP_S, Sender
from ...core.model import Busy, NoData
from ...i18n import t as _t


class Link:
    def __init__(self, session: Any, bus: int, tx: int, rx: int, extended: bool = False):
        self.session, self.bus, self.tx, self.rx, self.ext = session, bus, tx, rx, extended
        self.sender = Sender(session)
        self.ad: Any = None
        self.on_data: Callable[[bytes, float], None] | None = None        # frames that are not the answer to a question
        self._wait: asyncio.Future | None = None
        self._match: Callable[[bytes], bool] = lambda d: True
        self._last = 0.0

    async def open(self) -> None:
        self.ad = self.sender.ready()
        why = self.sender.problem(self.tx, self.ext, self.bus, b"")
        if why and not self.sender.is_diag(self.tx, self.ext):
            from ...core.model import Blocked
            raise Blocked(why)
        if not self.session.monitor_running:
            await self.session.monitor_start({})
        self.session.agg.observers.append(self._on_frame)

    def close(self) -> None:
        if self._on_frame in self.session.agg.observers:
            self.session.agg.observers.remove(self._on_frame)

    def _on_frame(self, f: Any) -> None:
        if not f.rx or f.error or f.arb_id != self.rx or f.extended != self.ext or f.bus != self.bus:
            return
        if self._wait is not None and not self._wait.done() and self._match(f.data):
            self._wait.set_result(bytes(f.data))
        elif self.on_data is not None:
            self.on_data(bytes(f.data), f.ts)

    async def send(self, data: bytes) -> None:
        if not self.sender.simulation():
            pause = self._last + CAR_GAP_S - time.monotonic()
            if pause > 0:
                await asyncio.sleep(pause)
        self._last = time.monotonic()
        await self.sender.send(self.ad, self.tx, self.ext, self.bus, data)

    async def ask(self, data: bytes, match: Callable[[bytes], bool], timeout: float = 1.0) -> bytes:
        if self._wait is not None:
            raise Busy(_t("Er loopt nog een vraag."))
        self._match, self._wait = match, asyncio.get_running_loop().create_future()
        try:
            await self.send(data)
            return await asyncio.wait_for(self._wait, timeout)
        except asyncio.TimeoutError:
            raise NoData(_t("Geen antwoord op bericht {id}.", id=f"{self.rx:X}")) from None
        finally:
            self._wait = None
