from __future__ import annotations

import asyncio
import math
import time
from pathlib import Path

import pytest

from autocan.core.model import Blocked, CanFrame
from autocan.decode.fingerprint import DbcCatalog
from autocan.decode.manager import DecodeManager, is_diagnostic
from autocan.session.errors import BadRequest, NotFound
from autocan.session.learned import LearnedStore
from autocan.session.signals import SignalBus


class FakeGuard:
    def __init__(self, critical=()):
        self.critical = set(critical)

    def is_critical_id(self, arb_id, bus):
        return arb_id in self.critical


def make(tmp_path: Path, critical=(), **kw) -> DecodeManager:
    bus = SignalBus()
    guard = FakeGuard(critical)
    store = LearnedStore(tmp_path / "geleerd.json", bus, guard)
    return DecodeManager(bus, store, guard, catalog=DbcCatalog([]), **kw)


def feed(m: DecodeManager, arb, payloads, t0: float, dt: float, bus: int = 0, x: bool = False) -> None:
    for i, d in enumerate(payloads):
        m.on_frame(CanFrame(arb_id=arb, data=d, ts=t0 + i * dt, bus=bus, extended=x))


async def pump(m: DecodeManager, budget=None):
    frames, m._pending = m._pending, []
    up = m._engine.process(frames, None, budget)
    m._apply(up)


def counting(n, extra=0):
    return [bytes([extra, i % 256, (i >> 8) & 0xFF, 0, 0, 0, 0, 0]) for i in range(n)]


def test_diagnostic_filter():
    assert is_diagnostic(0x7E8, False) and is_diagnostic(0x7DF, False)
    assert is_diagnostic(0x18DAF110, True) and is_diagnostic(0x18DB33F1, True)
    assert not is_diagnostic(0x749, False)       # a broadcast message in opendbc's Giorgio DBC
    assert not is_diagnostic(0x0FC, False)


async def test_frames_only_count_while_running_and_diag_is_skipped(tmp_path):
    m = make(tmp_path)
    m.on_frame(CanFrame(arb_id=0x100, data=b"\x01"))
    assert not m._pending
    await m.start()
    m.on_frame(CanFrame(arb_id=0x7E8, data=b"\x01"))
    m.on_frame(CanFrame(arb_id=0x100, data=b"\x01", error=True))
    m.on_frame(CanFrame(arb_id=0x100, data=b"\x01", rx=False))
    m.on_frame(CanFrame(arb_id=0x100, data=b"\x01"))
    assert len(m._pending) == 1 and m.status()["diagnose_overgeslagen"] == 1
    await m.close()


async def test_stop_is_clean_and_results_stay(tmp_path):
    m = make(tmp_path)
    await m.start()
    feed(m, 0x100, counting(200), time.time() - 1, 0.005)
    await asyncio.sleep(0.6)
    assert m.status()["frames"] == 200
    assert m.messages()["items"][0]["id"] == 0x100
    await asyncio.wait_for(m.stop(), 3)
    assert m.status()["running"] is False and m.messages()["items"]
    tasks = [t for t in asyncio.all_tasks() if t.get_name() == "decode"]
    assert not tasks
    await m.close()


async def test_start_twice_is_one_task_and_restart_works(tmp_path):
    m = make(tmp_path)
    await m.start()
    first = m._task
    await m.start()
    assert m._task is first
    await m.stop()
    await m.start()
    assert m.status()["running"]
    await m.close()


async def test_cancel_while_worker_busy_does_not_hang(tmp_path):
    m = make(tmp_path)
    await m.start()
    feed(m, 0x100, counting(5000), time.time() - 5, 0.001)
    await asyncio.sleep(0.27)
    await asyncio.wait_for(m.close(), 5)


async def test_reset_forgets_the_old_car(tmp_path):
    m = make(tmp_path)
    await m.start()
    feed(m, 0x100, counting(100), time.time() - 1, 0.01)
    await pump(m)
    assert m.messages()["items"]
    m.reset()
    assert m.messages()["items"] == [] and m.status()["frames"] == 0
    await m.close()


async def test_a_bad_batch_does_not_kill_the_loop(tmp_path, monkeypatch):
    m = make(tmp_path)
    await m.start()
    calls = []

    def boom(*a):
        calls.append(1)
        raise RuntimeError("stuk")

    monkeypatch.setattr(m._engine, "process", boom)
    await asyncio.sleep(0.6)
    assert len(calls) >= 2 and not m._task.done()
    await m.close()


async def test_pending_is_bounded(tmp_path, monkeypatch):
    import autocan.decode.manager as mod
    monkeypatch.setattr(mod, "PENDING_MAX", 10)
    m = make(tmp_path)
    m._running = True
    for i in range(25):
        m.on_frame(CanFrame(arb_id=0x100, data=b"\x01"))
    assert len(m._pending) == 10 and m.status()["dropped"] == 15


async def test_flood_of_ids_is_bounded(tmp_path, monkeypatch):
    import autocan.decode.engine as eng
    monkeypatch.setattr(eng, "MAX_IDS", 20)
    m = make(tmp_path)
    m._running = True
    for i in range(100):
        m.on_frame(CanFrame(arb_id=0x100 + i, data=b"\x01", ts=1.0))
    await pump(m)
    assert m.status()["ids"] == 20 and m.status()["dropped"] == 80


# ---- changed feed ------------------------------------------------------------------------------
def steady_then_press(n_before=800, n_press=30, n_after=100, dt=0.02, t0=None):
    t0 = t0 if t0 is not None else time.time() - (n_before + n_press + n_after) * dt
    payloads = []
    for i in range(n_before + n_press + n_after):
        pressed = n_before <= i < n_before + n_press
        payloads.append(bytes([0x40 if pressed else 0x00, 0, 7, 0]))
    return t0, dt, payloads


async def test_button_press_appears_in_changed_feed(tmp_path):
    m = make(tmp_path)
    m._running = True
    t0, dt, payloads = steady_then_press()
    feed(m, 0x2A0, payloads[:400], t0, dt)
    await pump(m)
    feed(m, 0x2A0, payloads[400:], t0 + 400 * dt, dt)
    await pump(m)
    items = m.changed(0)["items"]
    assert items, "de knop had moeten opvallen"
    first = items[0]
    assert first["id"] == 0x2A0 and first["from"] == 0 and first["to"] == 1
    assert first["t"] == pytest.approx(t0 + 800 * dt, abs=dt * 2)
    assert "2A0" in first["desc"]
    assert len(items) == 2                       # in and out, nothing else


async def test_continuous_movement_is_not_news(tmp_path):
    m = make(tmp_path)
    m._running = True
    t0 = time.time() - 30
    payloads = [int(3000 + 2000 * math.sin(i / 90)).to_bytes(2, "big") + bytes(2) for i in range(3000)]
    for start in range(0, 3000, 500):
        feed(m, 0x300, payloads[start:start + 500], t0 + start * 0.01, 0.01)
        await pump(m)
    assert m.changed(t0 + 10)["items"] == []


async def test_first_seconds_of_a_message_are_not_news(tmp_path):
    m = make(tmp_path)
    m._running = True
    t0 = time.time() - 4
    feed(m, 0x301, [bytes([i % 2, 0]) for i in range(100)], t0, 0.03)
    await pump(m)
    assert m.changed(0)["items"] == []


async def test_changed_since_filters_and_rejects_nonsense(tmp_path):
    m = make(tmp_path)
    m._feed.extend([{"t": 10.0, "x": 1}, {"t": 20.0, "x": 2}])
    assert [e["x"] for e in m.changed(15.0)["items"]] == [2]
    with pytest.raises(BadRequest):
        m.changed("gisteren")


# ---- label and action --------------------------------------------------------------------------
async def test_label_saves_a_learned_signal(tmp_path):
    m = make(tmp_path)
    m._running = True
    feed(m, 0x2A0, counting(200), time.time() - 5, 0.02)
    await pump(m)
    item = m.label({"bus": 0, "id": 0x2A0, "start": 15, "len": 8, "name": "Mijn waarde", "unit": "bar"})
    assert item["key"] == "geleerd.mijn_waarde" and item["unit"] == "bar" and item["byte_order"] == "big"
    assert item["flags"] == ["automatisch"]
    with pytest.raises(BadRequest):
        m.label({"bus": 0, "id": 0x2A0, "start": 63, "len": 200, "name": "te lang"})
    with pytest.raises(BadRequest):
        m.label({"bus": 0, "id": 0x2A0, "start": "x", "len": 8, "name": "fout"})
    with pytest.raises(NotFound):
        m.label({"bus": 0, "id": 0x999, "start": 0, "len": 8, "name": "weg"})
    with pytest.raises(BadRequest):
        m.label({"bus": 0, "id": 0x2A0, "start": 15, "len": 8, "name": "Mijn waarde"})


async def test_label_takes_scale_from_a_found_field(tmp_path):
    m = make(tmp_path)
    m._results[(0, 0x10, False)] = {"bus": 0, "id": 0x10, "x": False, "dlc": 8, "fields": [
        {"start": 7, "len": 8, "order": "big", "scale": 0.5, "offset": -40.0, "unit": "°C"}]}
    item = m.label({"bus": 0, "id": 0x10, "start": 7, "len": 8, "name": "temp"})
    assert (item["scale"], item["offset"], item["unit"]) == (0.5, -40.0, "°C")


async def test_id_on_both_formats_needs_x(tmp_path):
    m = make(tmp_path)
    m._results[(0, 0x10, False)] = {"dlc": 8, "fields": []}
    m._results[(0, 0x10, True)] = {"dlc": 8, "fields": []}
    with pytest.raises(BadRequest):
        m.label({"bus": 0, "id": 0x10, "start": 0, "len": 8, "name": "a"})


async def press_action(m, arb=0x2A0, payload_fn=None):
    await m.start()
    t0 = time.time() - 20
    dt = 0.02
    n_before, n_press, n_after = 800, 15, 100
    for i in range(n_before + n_press + n_after):
        pressed = n_before <= i < n_before + n_press
        d = payload_fn(i, pressed) if payload_fn else bytes([0x40 if pressed else 0, 0, 7, 0])
        m.on_frame(CanFrame(arb_id=arb, data=d, ts=t0 + i * dt))
    frames, m._pending = m._pending, []
    loop = asyncio.get_running_loop()
    up = await loop.run_in_executor(m._pool, m._engine.process, frames, None, None)
    m._apply(up)


async def test_action_is_captured_untested_and_without_counter(tmp_path):
    m = make(tmp_path)
    await press_action(m)
    got = await m.action({"bus": 0, "id": 0x2A0, "name": "Spiegel", "window_s": 10})
    action = got["action"]
    assert action["kind"] == "actie" and action["tested"] is False and got["test_nodig"] is True
    assert action["frames"] and all(f["d"] == "40000700" for f in action["frames"]) and len(action["frames"]) <= 10
    assert got["changed_bits"] == [{"byte": 0, "bit": 6}]
    await m.close()


async def test_action_with_rolling_counter_is_refused(tmp_path):
    m = make(tmp_path)
    await press_action(m, payload_fn=lambda i, p: bytes([0x40 if p else 0, 0, i % 16, 0]))
    with pytest.raises(Blocked):
        await m.action({"bus": 0, "id": 0x2A0, "name": "Met teller", "window_s": 10})
    assert m._learned.list() == []
    await m.close()


async def test_action_on_critical_id_is_refused_by_the_store(tmp_path):
    m = make(tmp_path, critical={0x2A0})
    await press_action(m)
    with pytest.raises(Blocked):
        await m.action({"bus": 0, "id": 0x2A0, "name": "Gevaar", "window_s": 10})
    await m.close()


async def test_action_without_a_recent_change_says_so(tmp_path):
    m = make(tmp_path)
    await m.start()
    t0 = time.time() - 20
    for i in range(400):
        m.on_frame(CanFrame(arb_id=0x2A0, data=bytes(4), ts=t0 + i * 0.05))
    frames, m._pending = m._pending, []
    up = await asyncio.get_running_loop().run_in_executor(m._pool, m._engine.process, frames, None, None)
    m._apply(up)
    with pytest.raises(BadRequest):
        await m.action({"bus": 0, "id": 0x2A0, "name": "Niets", "window_s": 5})
    await m.close()


async def test_action_window_is_checked(tmp_path):
    m = make(tmp_path)
    await press_action(m)
    for bad in (0, 1000, "lang", True):
        with pytest.raises(BadRequest):
            await m.action({"bus": 0, "id": 0x2A0, "name": "X", "window_s": bad})
    await m.close()


# ---- summary and gateway ------------------------------------------------------------------------
async def test_summary_is_plain_dutch(tmp_path):
    m = make(tmp_path, monitor_on=lambda: True)
    m._results[(0, 1, False)] = {"bus": 0, "id": 1, "x": False, "category": "bekend", "fields": [
        {"name": "VEHICLE_SPEED", "value": 3.0, "kind": "waarde", "matched_signal": None}]}
    m._results[(0, 2, False)] = {"bus": 0, "id": 2, "x": False, "category": "gevonden", "fields": [
        {"name": None, "value": 3.0, "kind": "waarde", "matched_signal": "rpm"}]}
    m._results[(0, 3, False)] = {"bus": 0, "id": 3, "x": False, "category": "onbekend", "fields": []}
    s = m.summary()
    assert s["text"].startswith("2 van 3 berichten herkend")
    assert "snelheid" in s["can_read"] and "toerental" in s["can_read"]
    assert "niet op jouw auto nagekeken" in s["text"]


async def test_no_traffic_with_gateway_says_so(tmp_path):
    t = [0.0]
    m = make(tmp_path, monitor_on=lambda: True, sgw_status=lambda: {"effective": "waarschijnlijk"}, clock=lambda: t[0])
    await m.start()
    t[0] = 10.0
    note = m.status()["note"]
    assert note and "Security Gateway" in note
    assert "Security Gateway" in m.summary()["text"]
    await m.close()


async def test_monitor_off_says_so(tmp_path):
    m = make(tmp_path, monitor_on=lambda: False)
    assert "monitor" in m.status()["note"]


async def test_broken_gateway_status_is_not_fatal(tmp_path):
    def boom():
        raise RuntimeError("x")

    m = make(tmp_path, monitor_on=lambda: True, sgw_status=boom)
    assert m.status()["running"] is False


# ---- with the rest of the app ---------------------------------------------------------------------
async def test_obd_values_reach_the_correlation(tmp_path):
    m = make(tmp_path)
    await m.start()
    t0 = time.time() - 120
    for i in range(120):
        speed = 60 + 50 * math.sin(i / 11) + 8 * math.sin(i / 3)
        m._bus.publish("speed", speed, "km/h", "obd", "Snelheid", t0 + i)
        m._bus.publish("iets_anders", 1.0, "", "obd", "", t0 + i)
        raw = int(speed / 0.0612)
        for k in range(4):
            m.on_frame(CanFrame(arb_id=0x11C, data=raw.to_bytes(2, "big") + bytes([1 if i % 7 == 0 else 0]) + bytes(5), ts=t0 + i + k * 0.25))
    assert set(k for k, q in m._refs.items() if q) == {"speed"}
    deadline = time.time() + 5
    field = None
    while time.time() < deadline and field is None:
        await asyncio.sleep(0.1)
        items = m.messages()["items"]
        field = next((f for it in items for f in it["fields"] if f.get("matched_signal") == "speed"), None)
        if items and field is None:           # the correlation timers run on frame time: send a little more
            m._engine.ids[(0, 0x11C, False)].next_corr = 0.0
            m._engine.ids[(0, 0x11C, False)].next_analyse = 0.0
            m._next_refs = 0.0
            m.on_frame(CanFrame(arb_id=0x11C, data=bytes(8), ts=t0 + 120))
    assert field is not None
    assert field["unit"] == "km/h" and field["scale"] == pytest.approx(0.0612, rel=0.05)
    assert "Volgt snelheid" in field["meaning_nl"]
    await m.close()


async def test_live_simulated_car_end_to_end(tmp_path):
    from autocan.sim import VirtualCar

    m = DecodeManager(SignalBus(), None, None)        # the real catalog
    car = VirtualCar(seed=2, buses=2)
    car.attach(m.on_frame)
    await m.start()
    await car.start()
    try:
        await asyncio.sleep(4.5)
    finally:
        await car.stop()
    await asyncio.sleep(0.3)
    st = m.status()
    assert st["frames"] > 200 and st["ids"] >= 30 and st["dropped"] == 0
    assert {d["name"] for d in st["dbc"]} >= {"fca_giorgio"}
    items = m.messages()["items"]
    engine = next(i for i in items if i["id"] == 0xFC and i["bus"] == 0)
    assert engine["category"] == "bekend" and engine["name"] == "ENGINE_1"
    assert "berichten herkend" in m.summary()["text"]
    await asyncio.wait_for(m.close(), 3)


def test_replay_starting_over_keeps_working():
    from autocan.decode.engine import Engine

    e = Engine(DbcCatalog([]))
    frames = [CanFrame(arb_id=0x100, data=bytes([i & 1]), ts=5000.0 + i) for i in range(100)]
    e.process(frames, None, None)
    again = [CanFrame(arb_id=0x100, data=bytes([i & 1]), ts=1000.0 + i) for i in range(100)]
    up = e.process(again, None, None)
    assert up.analysed >= 1 and e.t == 1099.0


def test_stopped_message_is_not_analysed_every_batch():
    from autocan.decode.engine import Engine

    e = Engine(DbcCatalog([]))
    e.process([CanFrame(arb_id=0x100, data=bytes([i & 1]), ts=1000.0 + i * 0.1) for i in range(100)], None, None)
    e.process([CanFrame(arb_id=0x200, data=b"\x01", ts=1100.0)], None, None)
    analysed = [e.process([CanFrame(arb_id=0x200, data=b"\x01", ts=1100.0 + i * 0.1)], None, None).analysed for i in range(1, 15)]
    assert sum(analysed) <= 3
