"""Regression tests: learn.finish must not block the event loop, and open windows must stay bounded."""
import asyncio
import time

import pytest

from autocan.session import learn as learn_mod
from autocan.session.errors import BadRequest
from learn_fakes import frame
from test_learn_learn import ID, env, plain, press_cycle  # noqa: F401 - env is a fixture


async def test_finish_async_leaves_the_event_loop_free(env, monkeypatch):
    ls, store, guard, bus, clock, tmp = env
    s = ls.start("Spiegels", "knop")
    press_cycle(ls, s["id"], clock, plain)
    real = ls._finish_analyse

    def slow(sess):
        time.sleep(0.4)                              # stands in for seconds of analysis on a busy bus
        return real(sess)
    monkeypatch.setattr(ls, "_finish_analyse", slow)
    ticks = []

    async def heartbeat():
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.02)
    hb = asyncio.ensure_future(heartbeat())
    res = await ls.finish_async(s["id"])
    hb.cancel()
    assert res["candidates"] and len(ticks) >= 10     # the loop kept running during the 0.4 s analysis


async def test_finish_async_matches_finish_and_is_idempotent(env):
    ls, store, guard, bus, clock, tmp = env
    s = ls.start("Spiegels", "knop")
    press_cycle(ls, s["id"], clock, plain)
    a = await ls.finish_async(s["id"])
    b = await ls.finish_async(s["id"])
    assert a == b and ls.finish(s["id"]) == a


async def test_finish_async_validates_on_the_loop(env):
    ls, *_ = env
    s = ls.start("x", "knop")
    with pytest.raises(BadRequest, match="Nog niet genoeg"):
        await ls.finish_async(s["id"])


def test_distinct_payloads_per_window_are_capped(env, monkeypatch):
    ls, store, guard, bus, clock, tmp = env
    s = ls.start("x", "knop")
    ls.mark(s["id"], "rust")
    for i in range(learn_mod.MAX_DISTINCT_PER_ID * 4):
        ls.on_frame(frame(0x321, i.to_bytes(8, "big"), clock() + i * 0.001))
    w = ls._sessions[s["id"]].current
    assert len(w.counts[(1, 0x321, False)]) == learn_mod.MAX_DISTINCT_PER_ID
    assert w.overflow == learn_mod.MAX_DISTINCT_PER_ID * 3
    # a payload that was already counted keeps counting
    ls.on_frame(frame(0x321, (0).to_bytes(8, "big"), clock() + 9))
    assert w.counts[(1, 0x321, False)][(0).to_bytes(8, "big")] == 2


def test_idle_sessions_are_pruned_from_the_frame_path(env):
    ls, store, guard, bus, clock, tmp = env
    s = ls.start("x", "knop")
    clock.advance(learn_mod.SESSION_TTL + learn_mod.PRUNE_EVERY + 1)
    ls.on_frame(frame(0x321, b"\x00", clock()))
    assert s["id"] not in ls._sessions
