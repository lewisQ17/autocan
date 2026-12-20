"""Regression tests for review findings at the server/session level (simulator flag, sim switch, learn finish route)."""
from __future__ import annotations

import asyncio

from srv_helpers import connect_sim, sess


async def test_state_marks_the_simulator_as_demo_on_every_screen_width(client):
    st = await (await client.get("/api/state")).json()
    assert st["demo"] is False
    st = await connect_sim(client)
    assert st["demo"] is True
    st = await (await client.get("/api/state")).json()
    assert st["demo"] is True
    await client.post("/api/disconnect")
    assert (await (await client.get("/api/state")).json())["demo"] is False


async def test_sim_press_only_works_on_the_simulator(client):
    r = await client.post("/api/sim/press", json={"item": "spiegel"})
    assert r.status in (400, 409, 422, 501, 503) and (await r.json())["code"] in ("unsupported", "not_connected", "blocked")
    await connect_sim(client)
    r = await client.post("/api/sim/press", json={"item": "spiegel", "side": "links", "direction": "omlaag", "hold_s": 0.3})
    assert r.status == 200 and (await r.json())["ok"] is True
    for bad in ({"item": "motor"}, {"item": "spiegel", "side": "boven"}, {"item": "spiegel", "hold_s": 99},
                {"item": "spiegel", "hold_s": True}):
        r = await client.post("/api/sim/press", json=bad)
        assert r.status == 400, bad


async def test_learn_wizard_can_be_completed_on_the_simulator_with_the_sim_switch(client):
    await connect_sim(client)
    s = await (await client.post("/api/learn/start", json={"name": "spiegel omlaag", "kind": "knop", "bus": 1})).json()
    sid = s["id"]
    await client.post(f"/api/learn/{sid}/mark", json={"phase": "rust"})
    await asyncio.sleep(2.5)
    for _ in range(5):
        await client.post(f"/api/learn/{sid}/mark", json={"phase": "actie"})
        r = await client.post("/api/sim/press", json={"item": "spiegel", "side": "links", "direction": "omlaag", "hold_s": 0.4})
        assert r.status == 200
        await asyncio.sleep(0.8)
        await client.post(f"/api/learn/{sid}/mark", json={"phase": "rust"})
        await asyncio.sleep(1.2)
    r = await client.post(f"/api/learn/{sid}/finish")
    res = await r.json()
    assert r.status == 200 and res["candidates"], res


async def test_learn_finish_route_runs_the_analysis_in_a_thread(client, monkeypatch):
    import threading
    await connect_sim(client)
    s = sess(client)
    seen = {}
    real = s.learn._finish_analyse

    def spy(sess_):
        seen["thread"] = threading.current_thread() is not threading.main_thread()
        return real(sess_)
    monkeypatch.setattr(s.learn, "_finish_analyse", spy)
    sid = (await (await client.post("/api/learn/start", json={"name": "x", "kind": "knop", "bus": 1})).json())["id"]
    await client.post(f"/api/learn/{sid}/mark", json={"phase": "rust"})
    await asyncio.sleep(0.6)
    for _ in range(3):
        await client.post(f"/api/learn/{sid}/mark", json={"phase": "actie"})
        await client.post("/api/sim/press", json={"item": "spiegel", "hold_s": 0.3})
        await asyncio.sleep(0.5)
        await client.post(f"/api/learn/{sid}/mark", json={"phase": "rust"})
        await asyncio.sleep(0.5)
    r = await client.post(f"/api/learn/{sid}/finish")
    assert r.status == 200 and seen.get("thread") is True


async def test_script_started_recording_stops_by_itself(client, monkeypatch):
    from autocan.session import recorder as rec_mod
    monkeypatch.setattr(rec_mod, "FLUSH_EVERY", 0.05)
    await connect_sim(client)
    s = sess(client)
    await s._script_record("start", "test")
    s.recorder.max_seconds = 0.3                                    # the script cap, shortened for the test
    stopped = None
    for _ in range(60):
        await asyncio.sleep(0.1)
        if not s.recorder.running:
            stopped = True
            break
    assert stopped and "automatisch gestopt" in (s.recorder.limit_reason or "")
    assert s.monitor_running is False                               # the monitor the recording started is stopped again


async def test_lost_adapter_is_closed_by_a_task_the_loop_cannot_garbage_collect(client):
    """Without auto-reconnect the lost adapter is closed by a fire-and-forget task; a reference must be kept."""
    await connect_sim(client)
    s = sess(client)
    await client.put("/api/settings", json={"auto_reconnect": False})
    conn = s.conn
    ad = conn.adapter
    closed = asyncio.Event()
    real_close = conn._close

    async def slow_close(a):
        await asyncio.sleep(0.1)
        await real_close(a)
        closed.set()
    conn._close = slow_close
    conn._handle_lost(ad, "kabel eruit")
    assert len(conn._bg) == 1                                   # held while it runs
    await asyncio.wait_for(closed.wait(), 3)
    await asyncio.sleep(0.05)
    assert len(conn._bg) == 0                                   # and released afterwards
