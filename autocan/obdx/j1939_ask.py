"""Asking a truck something over J1939: first claim an address, then the question. Every frame goes through Session.send and its rules."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from ..core.model import Blocked
from ..i18n import t as _t
from ..session.errors import BadRequest
from ..session.guard import simulator_traffic
from . import j1939 as j

ASK = {"ident": (j.PGN_VIN, j.PGN_COMPONENT, j.PGN_SOFTWARE, j.PGN_ECU), "frozen": (j.PGN_DM4, j.PGN_DM5), "old": (j.PGN_DM2,)}


class TruckAsk:
    def __init__(self, session: Any):
        self.s = session
        self._busy = asyncio.Lock()
        self._claimed_on: Any = None          # the connection on which our address was accepted

    def listener(self) -> j.Listener:
        """The one listener of the truck card (obdx/routes.py): it holds our address and answers a transfer that is meant for us."""
        return next(fn.__self__ for fn in self.s.agg.observers if isinstance(getattr(fn, "__self__", None), j.Listener))

    async def _send(self, arb: int, data: bytes) -> None:
        with simulator_traffic():          # only has an effect while the built-in simulator is connected (docs/V8.md rule 4)
            await self.s.send({"id": arb, "extended": True, "data": data.hex()}, human=True)

    def _gap(self) -> float:
        """Time to object to our address (0.25 s). On a real truck also time for an answer within the limit of loose messages."""
        return 0.25 if self.s._is_simulation() else 1.05

    async def claim(self, ls: j.Listener) -> None:
        """Say who we are before the first question, as the protocol asks; leave when somebody else has the better right."""
        ad = self.s.conn.connected_adapter()
        if ad is not None and self._claimed_on is ad and not ls.taken and ls.address not in ls.nodes:
            return
        for address in (j.TOOL_ADDRESS, j.SECOND_ADDRESS):
            if address in ls.nodes:
                continue
            ls.address, ls.taken, ls.active_until = address, False, time.time() + 5.0
            await self._send(j.make_id(j.PGN_CLAIM, address), ls.name)
            await asyncio.sleep(self._gap())
            if not ls.taken:
                self._claimed_on = ad
                return
        await self._send(j.make_id(j.PGN_CLAIM, j.NO_ADDRESS), ls.name)
        raise Blocked(_t("Twee andere testers gebruiken dit netwerk al. Koppel er een los en probeer opnieuw."))

    async def request(self, *pgns: int) -> None:
        async with self._busy:
            ls = self.listener()
            await self.claim(ls)
            for n, pgn in enumerate(pgns):
                if n:
                    await asyncio.sleep(self._gap())
                ls.active_until = time.time() + 5.0
                await self._send(j.make_id(j.PGN_REQUEST, ls.address), pgn.to_bytes(3, "little"))

    async def ask(self, what: Any) -> dict:
        if what not in ASK:
            raise BadRequest(_t("Kies wat je wilt lezen."))
        await self.request(*ASK[what])
        return {"sent": True}
