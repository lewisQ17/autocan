"""3000 frames/s must not stall the event loop. Prints what it measures; run with -s."""
from __future__ import annotations

import asyncio
import random
import statistics
import time

from autocan.core.model import CanFrame
from autocan.decode.fingerprint import DbcCatalog
from autocan.decode.manager import DecodeManager
from autocan.session.signals import SignalBus

RATE = 3000
IDS = 120


class _Store:
    def add_signal(self, *a):
        raise AssertionError


def traffic(n: int, seed: int = 4) -> list[tuple[int, bytes]]:
    rng = random.Random(seed)
    out = []
    state = [[rng.randrange(256) for _ in range(8)] for _ in range(IDS)]
    for i in range(n):
        idx = i % IDS
        row = state[idx]
        row[6] = (row[6] & 0xF0) | ((row[6] + 1) & 0x0F)
        row[1] = (row[1] + rng.choice((0, 1, 1, 2))) & 0xFF
        row[7] = rng.randrange(256)
        if rng.random() < 0.02:
            row[0] ^= 1 << rng.randrange(8)
        out.append((0x100 + idx, bytes(row)))
    return out


def test_on_frame_cost():
    m = DecodeManager(SignalBus(), _Store(), None, catalog=DbcCatalog([]))
    m._running = True
    frames = [CanFrame(arb_id=0x100 + i % 50, data=bytes(8), ts=float(i)) for i in range(20000)]
    t0 = time.perf_counter()
    for f in frames:
        m.on_frame(f)
    per_frame = (time.perf_counter() - t0) / len(frames)
    print(f"\non_frame: {per_frame * 1e6:.2f} µs per frame")
    assert per_frame < 20e-6


async def test_event_loop_stays_free_at_3000_fps(capsys):
    m = DecodeManager(SignalBus(), _Store(), None, catalog=DbcCatalog([]))
    await m.start()
    seconds = 6.0
    data = traffic(int(RATE * seconds * 1.1))
    lags: list[float] = []
    stop = False

    async def probe():
        while not stop:
            t = time.perf_counter()
            await asyncio.sleep(0.002)
            lags.append(time.perf_counter() - t - 0.002)

    async def source():
        t0 = time.perf_counter()
        i, wall = 0, time.time()
        while time.perf_counter() - t0 < seconds:
            target = int((time.perf_counter() - t0) * RATE)
            while i < target:
                arb, d = data[i]
                m.on_frame(CanFrame(arb_id=arb, data=d, ts=wall + i / RATE))
                i += 1
            await asyncio.sleep(0.005)
        return i

    p = asyncio.create_task(probe())
    sent = await source()
    await asyncio.sleep(0.5)
    stop = True
    await p
    last = m._last
    lags.sort()
    p50, p99, worst = lags[len(lags) // 2], lags[int(len(lags) * 0.99)], lags[-1]
    st = m.status()
    with capsys.disabled():
        print(f"\n{sent} frames in {seconds:.0f} s, {IDS} ids; lus-vertraging p50 {p50 * 1000:.2f} ms, p99 {p99 * 1000:.2f} ms, "
              f"max {worst * 1000:.2f} ms; batch: vouwen {last.fold_s * 1000:.2f} ms, analyse {last.analyse_s * 1000:.2f} ms; "
              f"verwerkt {st['frames']}, gedropt {st['dropped']}; mediaan-lag {statistics.median(lags) * 1000:.2f} ms")
    assert st["dropped"] == 0
    assert st["frames"] >= sent * 0.95
    assert p99 < 0.05, f"p99 {p99}"
    await m.close()


async def test_batch_budget_is_honoured():
    from autocan.decode.engine import Engine

    e = Engine(DbcCatalog([]))
    frames = [CanFrame(arb_id=a, data=d, ts=1000.0 + i / RATE) for i, (a, d) in enumerate(traffic(9000))]
    t0 = time.perf_counter()
    up = e.process(frames, None, 0.02)
    took = time.perf_counter() - t0
    print(f"\n9000 frames: vouwen {up.fold_s * 1000:.1f} ms, totaal {took * 1000:.1f} ms, {up.analysed} berichten geanalyseerd")
    assert up.analysed >= 1
    assert up.analyse_s < 0.5
