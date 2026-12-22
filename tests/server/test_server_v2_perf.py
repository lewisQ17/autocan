"""The event loop stays free: monitor hot path + observers + flush at 3000 frames/s, measured."""
from __future__ import annotations

import time

from autocan.core.model import CanFrame
from autocan.session import Session


def _frames(n: int) -> list[CanFrame]:
    out = []
    for i in range(n):
        arb = 0x100 + (i % 40)
        out.append(CanFrame(arb_id=arb, data=bytes([i & 0xFF, 0, 1, 2, 3, 4, 5, 6]), bus=(i % 2)))
    return out


def test_hot_path_cost_at_3000_frames_per_second(home, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    s = Session()
    sid = s.learn.start("knop", "knop")["id"]      # a learning session in its action window is the most expensive observer
    s.learn.mark(sid, "actie")
    s.agg.observers = [s.learn.on_frame, s.learned.on_frame, s._observe_sgw_frame]
    s._monitor_on_obd_bus = True
    frames = _frames(30000)
    hot = flush = float("inf")
    for _ in range(3):                             # the best round: a busy CI machine only ever makes it slower, slow code is slow every time
        t0 = time.perf_counter()
        for f in frames:
            s.agg.on_frame(f)
        t1 = time.perf_counter()
        s.agg.flush()
        hot, flush = min(hot, t1 - t0), min(flush, time.perf_counter() - t1)
    us = hot * 1e6 / len(frames)
    print(f"hot path {us:.1f} us/frame; flush 30k frames {flush * 1000:.1f} ms")
    # 3000 frames/s must cost well under 10 % of one core; flush (every 150 ms) must not stall the loop
    assert us * 3000 < 100_000, f"{us:.1f} us/frame"
    assert flush < 0.5, f"flush duurde {flush * 1000:.0f} ms"


async def test_flush_with_real_dbc_decode_stays_cheap(home, monkeypatch):
    """One 150 ms batch of a 3000 frames/s bus, decoded with a real DBC, with all v2 listeners on the SignalBus."""
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    s = Session()
    s.derived.start()
    await s.dbc.load_bundled("fca_giorgio")
    await s.dbc.load_bundled("autocan_giulia_body_sim")
    ids = [m.frame_id for item in s.dbc._loaded for m in item.db.messages][:40]
    batch = [CanFrame(arb_id=ids[i % len(ids)], data=bytes([i & 0xFF, 2, 3, 4, 5, 6, 7, 8]), bus=(i % 2)) for i in range(450)]
    worst = 0.0
    for _ in range(30):
        for f in batch:
            s.agg.on_frame(f)
        t0 = time.perf_counter()
        s.agg.flush()
        worst = max(worst, time.perf_counter() - t0)
    s.derived.stop()
    print(f"flush met DBC-decodering: slechtste {worst * 1000:.1f} ms")
    assert worst < 0.05, f"{worst * 1000:.1f} ms"
