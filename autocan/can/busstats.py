"""Bus figures: how full each bus is, from the real length of every frame on the wire and the bitrate of that bus.

A classic CAN frame is SOF up to the CRC, with a stuff bit after every five equal bits, then 13 bits that are never stuffed (CRC
delimiter, ACK, ACK delimiter, end of frame and the gap to the next frame): ISO 11898-1. The stuff bits depend on the content, so
they are counted, not guessed. CAN FD sends its middle part at a second bitrate; without that bitrate the load stays unknown.
"""
from __future__ import annotations

import time
from collections import deque
from functools import lru_cache
from typing import Any, Callable

from ..core.model import CanFrame, Capability

TAIL_BITS = 13
WINDOW_S = 2.0
BUCKET_S = 0.25

_CRC15 = []
for _i in range(256):
    _c = _i << 7
    for _ in range(8):
        _c = ((_c << 1) ^ 0x4599) & 0x7FFF if _c & 0x4000 else (_c << 1) & 0x7FFF
    _CRC15.append(_c)


def crc15(value: int, bits: int) -> int:
    """CRC-15/CAN over `bits` bits of value. Leading zeros do not change a CRC that starts at zero."""
    crc = 0
    for b in value.to_bytes((bits + 7) // 8, "big"):
        crc = ((crc << 8) & 0x7FFF) ^ _CRC15[(crc >> 7) ^ b]
    return crc


def _step(state: int, bit: int) -> tuple[int, int]:
    """state = bit value * 5 + run length (0..4) of equal bits so far."""
    last, run = divmod(state, 5)
    if run and bit == last:
        run += 1
        if run == 5:                       # a stuff bit of the other value follows and starts a new run
            return (1 - bit) * 5 + 1, 1
        return bit * 5 + run, 0
    return bit * 5 + 1, 0


_BYTE_STEP: list[list[tuple[int, int]]] = []
for _s in range(10):
    _row = []
    for _b in range(256):
        _st, _n = _s, 0
        for _k in range(7, -1, -1):
            _st, _a = _step(_st, (_b >> _k) & 1)
            _n += _a
        _row.append((_st, _n))
    _BYTE_STEP.append(_row)


def stuff_bits(value: int, bits: int) -> int:
    state, n = 0, 0
    odd = bits % 8
    for k in range(bits - 1, bits - 1 - odd, -1):
        state, a = _step(state, (value >> k) & 1)
        n += a
    for b in (value & ((1 << (bits - odd)) - 1)).to_bytes((bits - odd) // 8, "big"):
        state, a = _BYTE_STEP[state][b]
        n += a
    return n


def _dlc(n: int) -> int:
    return n if n <= 8 else next(9 + i for i, size in enumerate((12, 16, 20, 24, 32, 48, 64)) if n <= size)


@lru_cache(maxsize=4096)
def classic_bits(arb: int, ext: bool, data: bytes) -> int:
    """Bits on the wire of a classic CAN data frame, gap to the next frame included."""
    n = len(data)
    if ext:                                # SOF, 11 id bits, SRR=1, IDE=1, 18 id bits, RTR=0, r1=0, r0=0, DLC
        head, hb = ((arb >> 18) << 2 | 3) << 18 | (arb & 0x3FFFF), 32
        head, hb = head << 7 | n, hb + 7
    else:                                  # SOF, 11 id bits, RTR=0, IDE=0, r0=0, DLC
        head, hb = arb << 7 | n, 19
    value, bits = head << 8 * n | int.from_bytes(data, "big"), hb + 8 * n
    value, bits = value << 15 | crc15(value, bits), bits + 15
    return bits + stuff_bits(value, bits) + TAIL_BITS


@lru_cache(maxsize=4096)
def fd_bits(arb: int, ext: bool, data: bytes, brs: bool) -> tuple[int, int]:
    """(bits at the normal bitrate, bits at the data bitrate) of a CAN FD frame. Without BRS everything is at the normal one."""
    size = next(s for s in (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64) if s >= len(data))
    data = data.ljust(size, b"\x00")
    if ext:                                # SOF, id, SRR=1, IDE=1, id, RRS=0, FDF=1, res=0, BRS
        head, hb = (((arb >> 18) << 2 | 3) << 18 | (arb & 0x3FFFF)) << 4 | 0b0100 | int(brs), 36
    else:                                  # SOF, id, RRS=0, IDE=0, FDF=1, res=0, BRS
        head, hb = arb << 5 | 0b00100 | int(brs), 17
    arb_bits = hb + stuff_bits(head, hb)
    value, bits = (head << 5 | _dlc(size)) << 8 * size | int.from_bytes(data, "big"), hb + 5 + 8 * size    # ESI=0, DLC, data
    dynamic = stuff_bits(value, bits) - stuff_bits(head, hb)
    crc = 17 if size <= 16 else 21
    fixed = 6 if size <= 16 else 7         # stuff count (4) and CRC carry a fixed stuff bit before every four bits
    rest = 5 + 8 * size + dynamic + 4 + crc + fixed
    return (arb_bits + TAIL_BITS, rest) if brs else (arb_bits + rest + TAIL_BITS, 0)


class _Bus:
    __slots__ = ("frames", "errors", "bits", "dbits", "fd_unknown")

    def __init__(self) -> None:
        self.frames = self.errors = self.bits = self.dbits = 0
        self.fd_unknown = False


class BusStats:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._buses: dict[int, _Bus] = {}
        self._hist: deque[tuple[float, dict[int, tuple[int, int, int]]]] = deque()

    def add(self, f: CanFrame) -> None:
        b = self._buses.get(f.bus)
        if b is None:
            b = self._buses[f.bus] = _Bus()
        if f.error:
            b.errors += 1
            return
        b.frames += 1
        if f.fd:
            n, d = fd_bits(f.arb_id, f.extended, f.data, f.brs)
            b.bits += n
            b.dbits += d
            if not f.brs:
                b.fd_unknown = True
        else:
            b.bits += classic_bits(f.arb_id, f.extended, f.data)

    def clear(self) -> None:
        self._buses.clear()
        self._hist.clear()

    def tick(self) -> None:
        """Remember the counters; called a few times a second while the monitor runs."""
        now = self._clock()
        if self._hist and now - self._hist[-1][0] < BUCKET_S * 0.8:
            return
        self._hist.append((now, {i: (b.frames, b.bits, b.dbits) for i, b in self._buses.items()}))
        while len(self._hist) > 2 and self._hist[1][0] <= now - WINDOW_S:
            self._hist.popleft()

    def summary(self, session: Any) -> list[dict]:
        """One entry per bus of the adapter: load in percent (None = not known), frames a second and error frames."""
        ad = session.conn.connected_adapter()
        info = getattr(ad, "info", None)
        if info is None:
            return []
        running = bool(session.monitor_running)
        filtered = bool(session.monitor_filters)
        only = session.monitor_bus
        old = self._hist[0] if self._hist else None
        new = self._hist[-1] if self._hist else None
        span = new[0] - old[0] if old and new else 0.0
        replay_speed = getattr(ad, "speed", 1.0) if ad.kind == "replay" else 1.0
        can_sniff = Capability.SNIFF in info.capabilities
        out = []
        for b in info.buses:
            mine = self._buses.get(b.index)
            seen = running and can_sniff and only in (None, b.index)
            item = {"index": b.index, "name": b.name, "bitrate": b.bitrate, "load_pct": None, "fps": None,
                    "errors": mine.errors if mine else 0, "why": None}
            if seen and span >= BUCKET_S:
                f0, n0, d0 = old[1].get(b.index, (0, 0, 0))
                f1, n1, d1 = new[1].get(b.index, (0, 0, 0))
                item["fps"] = round((f1 - f0) / span, 1)
                if not b.bitrate:
                    item["why"] = "bitrate"
                elif filtered:
                    item["why"] = "filter"             # we only see part of the traffic
                elif replay_speed != 1.0:
                    item["why"] = "speed"
                elif (d1 > d0 and not b.data_bitrate) or (mine and mine.fd_unknown and ad.kind == "gvret"):
                    item["why"] = "fd"                 # no second bitrate, or an adapter that does not say whether it was used
                else:
                    busy = (n1 - n0) / b.bitrate + ((d1 - d0) / b.data_bitrate if b.data_bitrate else 0.0)
                    item["load_pct"] = round(min(100.0, 100.0 * busy / span), 1)
            out.append(item)
        return out

    def load_pct(self, session: Any, index: int) -> float | None:
        """For the status bar: the load of one bus, None = unknown."""
        return next((b["load_pct"] for b in self.summary(session) if b["index"] == index), None)
