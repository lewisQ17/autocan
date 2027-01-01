"""CAN monitor aggregation: one row per (bus, id, 29-bit), frame rate, changed bits, DBC decoding, raw ring.

`on_frame` runs on the event loop for every frame and only does O(1) work (append to a bounded list). The
`flush()` call (every 150 ms from the session) folds the pending frames into the rows and returns the WebSocket
payload with only the rows that changed. This keeps 3000+ frames/s far away from blocking the loop.

`observers` are called for every frame (learning, learned signals, the Security Gateway detector); they must be O(1).
DBC-decoded signals are handed to `on_signal` from flush(), only when their value changed or at least once per
PUBLISH_REFRESH seconds, so a steady value stays fresh on the SignalBus without one publish per frame.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Callable

from ..core.model import CanFrame
from .dbcman import DbcManager

log = logging.getLogger("autocan.session.monitor")

RAW_RING = 2000
RAW_PER_BATCH = 200
CHANGE_WINDOW = 2.0        # s: a bit is "changed" when it flipped within this window
HZ_WINDOW = 2.0            # s: rate is measured over this window
PENDING_MAX = 100_000      # frames buffered between two flushes before we start dropping
MAX_ROWS = 8192            # protection against a flood of random ids
SILENCE_GAP = 1.5          # s without a single frame: the monitor (or the bus) paused, that gap is nobody's message interval
PUBLISH_REFRESH = 1.0      # s: an unchanged DBC signal is republished this often (SignalBus STALE_AFTER is 3 s)


class _Row:
    __slots__ = ("bus", "id", "x", "count", "first", "last", "data", "ival", "changes", "hist", "mask",
                 "dirty", "hz", "sent_mask", "msg", "signals", "dec_data", "dec_ver", "published",
                 "rx_last", "rx_epoch", "iv_n", "iv_sum", "iv_min", "iv_max")

    def __init__(self, f: CanFrame, now: float):
        self.bus, self.id, self.x = f.bus, f.arb_id, f.extended
        self.count = 0
        self.first = f.ts
        self.last = f.ts
        self.data = b""
        self.ival = 0
        self.changes: deque[tuple[float, int]] = deque()
        self.hist: deque[tuple[float, int]] = deque()
        self.mask = 0
        self.sent_mask = -1
        self.dirty = True
        self.hz = 0.0
        self.msg: str | None = None
        self.signals: list | None = None
        self.dec_data: bytes | None = None
        self.dec_ver = -1
        self.published: dict[str, tuple[object, float]] = {}
        # time between two received messages with this id (our own sent frames do not count)
        self.rx_last: float | None = None
        self.rx_epoch = -1
        self.iv_n = 0
        self.iv_sum = self.iv_min = self.iv_max = 0.0

    def note_interval(self, ts: float, epoch: int) -> None:
        if self.rx_last is not None and self.rx_epoch == epoch and ts >= self.rx_last:
            d = ts - self.rx_last
            self.iv_min = d if self.iv_n == 0 else min(self.iv_min, d)
            self.iv_max = max(self.iv_max, d)
            self.iv_sum += d
            self.iv_n += 1
        self.rx_last, self.rx_epoch = ts, epoch

    def intervals(self) -> dict | None:
        """Milliseconds between two messages, or None while fewer than two were received."""
        if not self.iv_n:
            return None
        return {"n": self.iv_n, "min_ms": round(self.iv_min * 1000, 2), "avg_ms": round(self.iv_sum / self.iv_n * 1000, 2),
                "max_ms": round(self.iv_max * 1000, 2)}

    def to_json(self) -> dict:
        n = len(self.data)
        return {"bus": self.bus, "id": self.id, "x": self.x, "count": self.count, "hz": round(self.hz, 1),
                "d": self.data.hex(), "changed": self.mask.to_bytes(n, "big").hex() if n else "",
                "first": round(self.first, 3), "last": round(self.last, 3), "dlc": n, "msg": self.msg,
                "signals": self.signals}


class MonitorAggregator:
    def __init__(self, dbc: DbcManager, recorder_sink: Callable[[CanFrame], None] | None = None,
                 on_signal: Callable[[str, object, str, str, float], None] | None = None):
        self.dbc = dbc
        self.sink = recorder_sink
        self.on_signal = on_signal         # (key, value, unit, label, t), called from flush(), never per frame
        self.observers: list[Callable[[CanFrame], None]] = []
        self._observer_errors = 0
        self._pending: list[tuple[float, CanFrame]] = []
        self._rows: dict[tuple[int, int, bool], _Row] = {}
        self.raw: deque[CanFrame] = deque(maxlen=RAW_RING)
        self._raw_seq = 0          # frames ever added to the ring
        self._raw_sent = 0         # ring position already sent over WS
        self.total = 0
        self.dropped = 0
        self.errors = 0
        self._fps_hist: deque[tuple[float, int]] = deque()
        self.fps = 0.0
        self._sink_errors = 0
        self.whole: dict[int, bytes] = {}                 # boats: id -> the last whole message its frames formed (v9/buses/routes.py)
        self.on_clear: list[Callable[[], None]] = []      # called by clear(): the long frame buffer empties with the table
        self._epoch = 0                                   # bumps after a silence of SILENCE_GAP (monitor paused, contact off)
        self._last_arrival = 0.0

    # ---- hot path ---------------------------------------------------------------------------
    def on_frame(self, f: CanFrame) -> None:
        if len(self._pending) >= PENDING_MAX:
            self.dropped += 1
            return
        self._pending.append((time.time(), f))
        self.raw.append(f)
        self._raw_seq += 1
        sink = self.sink
        if sink is not None:
            try:
                sink(f)
            except Exception:  # noqa: BLE001 - recording problems must not stop the monitor
                self._sink_errors += 1
                if self._sink_errors in (1, 100) or self._sink_errors % 10000 == 0:
                    log.exception("opname kon frame niet verwerken (%d keer)", self._sink_errors)
        for fn in self.observers:
            try:
                fn(f)
            except Exception:  # noqa: BLE001 - a broken learner must not stop the monitor
                self._observer_errors += 1
                if self._observer_errors in (1, 100) or self._observer_errors % 10000 == 0:
                    log.exception("monitor-luisteraar faalde (%d keer)", self._observer_errors)

    # ---- aggregation ------------------------------------------------------------------------
    def clear(self) -> None:
        self._pending = []
        self._rows.clear()
        self.whole.clear()
        self.raw.clear()
        self._raw_seq = self._raw_sent = 0
        self.total = 0
        self.dropped = 0
        self.errors = 0
        self._fps_hist.clear()
        self.fps = 0.0
        for fn in self.on_clear:
            fn()

    def row_intervals(self, bus: int, arb_id: int, extended: bool) -> dict | None:
        self._fold()
        r = self._rows.get((bus, arb_id, extended))
        return r.intervals() if r is not None else None

    def _fold(self) -> None:
        pending, self._pending = self._pending, []
        rows = self._rows
        for now, f in pending:
            self.total += 1
            if now - self._last_arrival > SILENCE_GAP:
                self._epoch += 1
            self._last_arrival = now
            if f.error:
                self.errors += 1
                continue
            key = (f.bus, f.arb_id, f.extended)
            r = rows.get(key)
            if r is None:
                if len(rows) >= MAX_ROWS:
                    self.dropped += 1
                    continue
                r = rows[key] = _Row(f, now)
            r.count += 1
            r.last = f.ts
            if f.rx:
                r.note_interval(f.ts, self._epoch)
            d = f.data
            if d != r.data:
                v = int.from_bytes(d, "big") if d else 0
                if len(d) == len(r.data):
                    x = v ^ r.ival
                    if x:
                        r.changes.append((now, x))
                else:
                    r.changes.clear()
                r.data, r.ival = bytes(d), v
            r.dirty = True

    def _refresh(self, now: float) -> None:
        cut_c = now - CHANGE_WINDOW
        cut_h = now - HZ_WINDOW
        dbc_ver = self.dbc.version
        for r in self._rows.values():
            ch = r.changes
            while ch and ch[0][0] < cut_c:
                ch.popleft()
            m = 0
            for _, x in ch:
                m |= x
            r.mask = m
            if m != r.sent_mask:
                r.dirty = True
            h = r.hist
            h.append((now, r.count))
            while len(h) > 2 and h[1][0] <= cut_h:
                h.popleft()
            hz = r.hz
            if len(h) >= 2 and h[-1][0] > h[0][0]:
                hz = (h[-1][1] - h[0][1]) / (h[-1][0] - h[0][0])
            if abs(hz - r.hz) >= 0.05:
                r.hz = hz
                r.dirty = True
            if r.dirty and (r.dec_data != r.data or r.dec_ver != dbc_ver):
                res = self.dbc.decode(r.id, r.x, r.data, whole=self.whole.get(r.id))
                r.msg, r.signals = (res if res else (None, None))
                r.dec_data, r.dec_ver = r.data, dbc_ver

    def _publish_signals(self, now: float) -> None:
        """Dirty rows only: a message that stopped arriving is not refreshed, so its signals go stale by themselves."""
        emit = self.on_signal
        if emit is None:
            return
        for r in self._rows.values():
            if not r.dirty or not r.signals or r.msg is None:
                continue
            for s in r.signals:
                name, value = s["name"], s["value"]
                prev = r.published.get(name)
                if prev is not None and prev[0] == value and now - prev[1] < PUBLISH_REFRESH:
                    continue
                r.published[name] = (value, now)
                try:
                    emit(f"dbc.{r.msg}.{name}", value, s.get("unit") or "", name, now)
                except Exception:  # noqa: BLE001 - the monitor must keep running
                    log.exception("DBC-signaal publiceren faalde (%s.%s)", r.msg, name)

    def flush(self) -> dict:
        """Fold pending frames, return the WS 'monitor' payload (changed rows only, new raw frames)."""
        now = time.time()
        self._fold()
        self._fps_hist.append((now, self.total))
        while len(self._fps_hist) > 2 and self._fps_hist[1][0] <= now - 1.0:
            self._fps_hist.popleft()
        if len(self._fps_hist) >= 2 and self._fps_hist[-1][0] > self._fps_hist[0][0]:
            (t0, c0), (t1, c1) = self._fps_hist[0], self._fps_hist[-1]
            self.fps = (c1 - c0) / (t1 - t0)
        self._refresh(now)
        self._publish_signals(now)
        rows = []
        for r in self._rows.values():
            if r.dirty:
                rows.append(r.to_json())
                r.dirty = False
                r.sent_mask = r.mask
        new = self._raw_seq - self._raw_sent
        self._raw_sent = self._raw_seq
        n = min(new, RAW_PER_BATCH, len(self.raw))
        raw = [self.raw[i].to_json() for i in range(len(self.raw) - n, len(self.raw))] if n else []
        return {"t": round(now, 3), "fps": round(self.fps, 1), "dropped": self.dropped, "rows": rows, "raw": raw}

    def table(self) -> list[dict]:
        self._fold()
        self._refresh(time.time())
        return [r.to_json() for r in sorted(self._rows.values(), key=lambda r: (r.bus, r.x, r.id))]

    def redecode(self) -> None:
        """Mark all rows dirty after a DBC change so the next batch carries the new decoding."""
        for r in self._rows.values():
            r.dirty = True
