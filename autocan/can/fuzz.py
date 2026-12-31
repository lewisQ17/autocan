"""Random messages, only for the built-in simulator: to see what your own simulated car or DBC does with nonsense.

On a real car random messages can switch or upset anything, so this refuses there, at the start and again for every message.
Drive-critical and diagnostic ids are left out, also on the simulator.
"""
from __future__ import annotations

import random
import re
import time
from collections import deque
from typing import Any

from ..core.model import Blocked
from ..i18n import t as _t
from ..session.errors import BadRequest
from .play import Item
from .sending import Pace, Run, Sender

MAX_RATE = 500
MAX_COUNT = 100_000
LOG_MAX = 20_000
_BYTE = re.compile(r"^(?:\?\?|\*|([0-9a-f]{1,2})(?:-([0-9a-f]{1,2}))?)$", re.I)


def byte_ranges(text: Any) -> list[tuple[int, int]]:
    """'00-FF 10 ??' -> [(0, 255), (16, 16), (0, 255)]: one word per byte, so it also sets the length."""
    words = text.replace(",", " ").split() if isinstance(text, str) else []
    if not 1 <= len(words) <= 8:
        raise BadRequest(_t("Geef 1 tot 8 bytes op, bv. 00-FF 10 ?? 00-0F."))
    out = []
    for w in words:
        m = _BYTE.match(w)
        if not m:
            raise BadRequest(_t("Ik begrijp '{w}' niet: schrijf een byte (10), een bereik (00-0F) of ??.", w=w[:20]))
        if m.group(1) is None:
            out.append((0, 255))
        else:
            lo = int(m.group(1), 16)
            hi = int(m.group(2), 16) if m.group(2) else lo
            out.append((min(lo, hi), max(lo, hi)))
    return out


def _int(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise BadRequest(_t("{what} moet een getal van {lo} tot {hi} zijn.", what=what, lo=lo, hi=hi))
    return v


class Fuzz:
    def __init__(self, sender: Sender, body: dict):
        self.sender = sender
        self.ext = body.get("extended") is True
        top = 0x1FFFFFFF if self.ext else 0x7FF
        a, b = _int(body.get("id_from"), _t("Eerste ID"), 0, top), _int(body.get("id_to"), _t("Laatste ID"), 0, top)
        self.lo, self.hi = min(a, b), max(a, b)
        self.bus = _int(body.get("bus", 0), _t("Bus"), 0, 15)
        self.ranges = byte_ranges(body.get("bytes"))
        self.rate = _int(body.get("rate", 20), _t("Berichten per seconde"), 1, MAX_RATE)
        self.count = _int(body.get("count", 100), _t("Aantal"), 1, MAX_COUNT)
        self.seed = _int(body.get("seed", random.randrange(1_000_000)), _t("Startgetal"), 0, 2**31)
        self.rnd = random.Random(self.seed)
        self.skipped = 0
        self.log: deque[tuple[int, float, Item]] = deque(maxlen=LOG_MAX)
        self.run: Run | None = None

    def _need_simulator(self) -> None:
        if not self.sender.simulation():
            raise Blocked(_t("Willekeurige berichten kunnen alleen op de ingebouwde simulator: op een echte auto kunnen ze van alles in werking zetten of storen."))

    def _allowed(self, arb: int) -> bool:
        return not self.sender.is_diag(arb, self.ext) and self.sender.problem(arb, self.ext, self.bus, b"") is None

    def _pick(self) -> int:
        for _ in range(1000):
            arb = self.rnd.randint(self.lo, self.hi)
            if self._allowed(arb):
                return arb
            self.skipped += 1
        # a narrow range that is nearly all forbidden: look at every id before giving up
        for arb in range(self.lo, min(self.hi, self.lo + 4096) + 1):
            if self._allowed(arb):
                return arb
        raise Blocked(_t("Alle ID's in dit bereik horen bij rijkritische systemen of diagnose. Kies een ander bereik."))

    def start(self) -> Run:
        self._need_simulator()
        ad = self.sender.ready()
        if self.bus not in {b.index for b in ad.info.buses}:
            raise BadRequest(_t("Deze adapter heeft geen bus {bus}.", bus=self.bus))
        self._pick()                                  # nothing to send = say so now
        self.rnd.seed(self.seed)
        self.skipped = 0
        self.run = Run("fuzz", "willekeurig", self.count)
        self.run.launch(ad, self._work)
        return self.run

    async def _work(self, run: Run) -> None:
        pace, t0 = Pace(), time.time()
        for i in range(self.count):
            self._need_simulator()
            arb = self._pick()
            data = bytes(self.rnd.randint(a, b) for a, b in self.ranges)
            await self.sender.send(run.adapter, arb, self.ext, self.bus, data)
            run.note(data)
            self.log.append((i, time.time(), Item(time.time() - t0, self.bus, arb, self.ext, data)))
            if i + 1 < self.count:
                await pace.wait(1 / self.rate)

    async def stop(self, why: str | None = None) -> None:
        if self.run is not None:
            await self.run.stop(why)

    def to_json(self) -> dict:
        return {**(self.run.to_json() if self.run else {}), "seed": self.seed, "skipped": self.skipped, "logged": len(self.log)}

    def tail(self, n: int = 200) -> list[dict]:
        rows = list(self.log)[-n:]
        return [{**it.to_json(), "n": i, "t": round(t, 3)} for i, t, it in rows]
