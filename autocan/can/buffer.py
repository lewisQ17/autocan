"""The long frame buffer behind the Stream tab: the last CAPACITY frames in flat arrays (about 25 bytes a frame, never more).

add() is O(1) and runs for every frame on the event loop. Every frame has a sequence number that only ever goes up, so a page
("200 frames before number N") stays right while new frames arrive. page() and select() may run in a worker thread: they work on
sequence numbers and drop whatever was overwritten while they were reading.
"""
from __future__ import annotations

import math
from array import array

from ..core.model import CanFrame
from .filters import IdFilter

CAPACITY = 300_000
MAX_IDS = 8192              # ids for which the time since the previous message is kept
MAX_PAGE = 1000
F_EXT, F_FD, F_BRS, F_TX, F_ERR = 1, 2, 4, 8, 16


class FrameBuffer:
    def __init__(self, capacity: int = CAPACITY):
        self.capacity = capacity
        self.head = 0                   # number of the next frame
        self.start = 0                  # everything before this number was cleared
        self._ts: array | None = None   # allocated with the first frame
        self._last: dict[tuple[int, int, bool], float] = {}
        self._long: dict[int, bytes] = {}      # data of CAN FD frames (more than 8 bytes), by slot

    def _alloc(self) -> None:
        n = self.capacity
        self._ts = array("d", bytes(8 * n))
        self._dt = array("f", bytes(4 * n))
        self._id = array("I", bytes(4 * n))
        self._bus = bytearray(n)
        self._flags = bytearray(n)
        self._len = bytearray(n)
        self._data = bytearray(8 * n)

    # ---- hot path ---------------------------------------------------------------------------
    def add(self, f: CanFrame) -> None:
        if self._ts is None:
            self._alloc()
        i = self.head % self.capacity
        key = (f.bus, f.arb_id, f.extended)
        last = self._last.get(key)
        if last is not None or len(self._last) < MAX_IDS:
            self._last[key] = f.ts
        self._ts[i] = f.ts
        self._dt[i] = math.nan if last is None else f.ts - last
        self._id[i] = f.arb_id & 0x1FFFFFFF
        self._bus[i] = f.bus & 0xFF
        self._flags[i] = ((F_EXT if f.extended else 0) | (F_FD if f.fd else 0) | (F_BRS if f.brs else 0)
                          | (0 if f.rx else F_TX) | (F_ERR if f.error else 0))
        d = f.data
        n = len(d)
        self._len[i] = min(n, 255)
        if self._long:
            self._long.pop(i, None)
        if n <= 8:
            self._data[8 * i:8 * i + n] = d
        else:
            self._long[i] = bytes(d)
        self.head += 1

    def clear(self) -> None:
        self.start = self.head
        self._last.clear()

    # ---- reading ----------------------------------------------------------------------------
    @property
    def first(self) -> int:
        return max(self.start, self.head - self.capacity)

    def __len__(self) -> int:
        return self.head - self.first

    def snapshot(self) -> "FrameBuffer":
        """A frozen copy (a few MB): the live buffer runs on, the copy can be read in peace."""
        c = FrameBuffer(self.capacity)
        c.head, c.start = self.head, self.first
        if self._ts is not None:
            c._ts, c._dt, c._id = self._ts[:], self._dt[:], self._id[:]
            c._bus, c._flags, c._len, c._data = self._bus[:], self._flags[:], self._len[:], self._data[:]
            c._long = dict(self._long)
        return c

    def _payload(self, i: int) -> bytes:
        n = self._len[i]
        return bytes(self._data[8 * i:8 * i + n]) if n <= 8 else self._long.get(i, b"")

    def _match(self, i: int, ids: IdFilter | None, bus: int | None, pattern: list[int | None] | None) -> bool:
        if bus is not None and self._bus[i] != bus:
            return False
        fl = self._flags[i]
        if ids and (fl & F_ERR or not ids.passes(self._bus[i], self._id[i], bool(fl & F_EXT))):
            return False
        if pattern:
            if self._len[i] < len(pattern):
                return False
            d = self._payload(i)
            return all(w is None or d[k] == w for k, w in enumerate(pattern))
        return True

    def frame(self, seq: int) -> CanFrame:
        i = seq % self.capacity
        fl = self._flags[i]
        return CanFrame(arb_id=self._id[i], data=self._payload(i), ts=self._ts[i], bus=self._bus[i], extended=bool(fl & F_EXT),
                        fd=bool(fl & F_FD), brs=bool(fl & F_BRS), rx=not fl & F_TX, error=bool(fl & F_ERR))

    def _json(self, seq: int) -> dict:
        dt = self._dt[seq % self.capacity]
        return {"n": seq, **self.frame(seq).to_json(), "dt": None if math.isnan(dt) else round(dt * 1000, 2)}

    def page(self, *, before: int | None = None, after: int | None = None, limit: int = 200, ids: IdFilter | None = None,
             bus: int | None = None, pattern: list[int | None] | None = None) -> dict:
        """Oldest first. `before`: the last `limit` matches below that number. `after`: the first `limit` matches above it.
        Neither: the newest ones."""
        limit = max(1, min(MAX_PAGE, limit))
        first, head = self.first, self.head
        out: list[dict] = []
        if after is not None:
            for seq in range(max(first, after + 1), head):
                if self._match(seq % self.capacity, ids, bus, pattern):
                    if len(out) >= limit:
                        break
                    out.append(self._json(seq))
        else:
            stop = head if before is None else min(head, before)
            for seq in range(stop - 1, first - 1, -1):
                if self._match(seq % self.capacity, ids, bus, pattern):
                    out.append(self._json(seq))
                    if len(out) >= limit:
                        break
            out.reverse()
        now_first = self.first                      # overwritten while we read
        out = [f for f in out if f["n"] >= now_first]
        return {"frames": out, "first": now_first, "head": head, "count": head - now_first, "capacity": self.capacity}

    def select(self, *, lo: int | None = None, hi: int | None = None, ids: IdFilter | None = None, bus: int | None = None,
               pattern: list[int | None] | None = None) -> list[CanFrame]:
        a = max(self.first, lo if lo is not None else 0)
        b = min(self.head, hi + 1 if hi is not None else self.head)
        got = [(seq, self.frame(seq)) for seq in range(a, b) if self._match(seq % self.capacity, ids, bus, pattern)]
        now_first = self.first
        return [f for seq, f in got if seq >= now_first]
