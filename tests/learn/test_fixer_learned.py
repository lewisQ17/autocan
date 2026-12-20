"""Regression tests for the review findings in learned actions and the guard (speed per frame, atomic sends, forged
files, restraint modules, bad delays)."""
import asyncio
import json

import pytest

from autocan.core.model import Blocked, CanFrame
from autocan.session.guard import Guard
from autocan.session.learned import LearnedStore
from autocan.session.signals import SignalBus
from learn_fakes import Clock, FakeSettings

BODY = 737


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    bus = SignalBus()
    guard = Guard(FakeSettings(allow_send=True, allow_write=True), bus, [], tmp_path / "g.json", clock=clock)
    store = LearnedStore(tmp_path / "learned.json", bus, guard, clock=clock)
    bus.publish("speed", 5.0, "km/u", "obd", "Snelheid", t=clock())
    return store, guard, bus, clock, tmp_path


def frames(n, delay=0):
    return [{"id": BODY, "x": False, "bus": 1, "d": f"{i:02x}", "delay_ms": delay} for i in range(n)]


async def make_tested(store, name="act", n=10, delay=0):
    it = store.add_action(name, frames(n, delay), [])
    await store.test_action(it["id"], True, _noop)
    return it["id"]


async def _noop(f):
    return None


# ---- rule 5 per frame --------------------------------------------------------------------------
async def test_speed_is_rechecked_between_frames(env):
    store, guard, bus, clock, _ = env
    aid = await make_tested(store, n=20)
    sent = []

    async def send(f: CanFrame):
        sent.append(f)
        if len(sent) == 2:
            bus.publish("speed", 130.0, "km/u", "obd", "Snelheid", t=clock())
    with pytest.raises(Blocked, match="limiet"):
        await store.send_action(aid, send)
    assert len(sent) == 2                       # the remaining 18 frames never left


async def test_stale_speed_mid_sequence_stops_the_rest(env):
    store, guard, bus, clock, _ = env
    aid = await make_tested(store, n=6)
    sent = []

    async def send(f: CanFrame):
        sent.append(f)
        if len(sent) == 2:
            clock.advance(5.0)                  # no fresh speed reading any more
    with pytest.raises(Blocked, match="snelheid"):
        await store.send_action(aid, send)
    assert len(sent) == 2


# ---- atomic send --------------------------------------------------------------------------------
async def test_cancelling_a_started_send_still_finishes_the_sequence(env):
    store, guard, bus, clock, _ = env
    aid = await make_tested(store, n=10, delay=20)
    sent = []
    first = asyncio.Event()

    async def send(f):
        sent.append(f)
        first.set()
    task = asyncio.ensure_future(store.send_action(aid, send))
    await asyncio.wait_for(first.wait(), 2)
    task.cancel()                               # what halt()/a timeout does to a script's pending send
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.6)
    assert len(sent) == 10


async def test_a_send_that_times_out_in_the_queue_sends_nothing(env):
    store, guard, bus, clock, _ = env
    a = await make_tested(store, "a", n=10, delay=50)
    b = await make_tested(store, "b", n=10, delay=50)
    sent = {"a": 0, "b": 0}

    def sender(tag):
        async def send(f):
            sent[tag] += 1
        return send
    ta = asyncio.ensure_future(store.send_action(a, sender("a")))
    await asyncio.sleep(0.05)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(store.send_action(b, sender("b")), 0.2)
    await ta
    await asyncio.sleep(0.1)
    assert sent == {"a": 10, "b": 0}            # B is not half-sent: it never started


async def test_the_noodstop_still_aborts_a_shielded_send(env):
    store, guard, bus, clock, _ = env
    aid = await make_tested(store, n=10, delay=20)
    sent = []

    async def send(f):
        sent.append(f)
        if len(sent) == 3:
            guard.trip_estop("test")
    with pytest.raises(Blocked, match="noodstop"):
        await store.send_action(aid, send)
    assert len(sent) == 3


# ---- stored items are not trusted ---------------------------------------------------------------
def _write(tmp, items):
    (tmp / "learned.json").write_text(json.dumps(items), encoding="utf-8")


def test_forged_tested_flag_on_disk_does_not_count(env):
    store, guard, bus, clock, tmp = env
    _write(tmp, [{"id": "f1", "name": "forged", "slug": "forged", "kind": "actie", "tested": True, "flags": [],
                  "max_speed_kmh": 15, "created": 1.0, "frames": frames(2)}])
    again = LearnedStore(tmp / "learned.json", bus, guard, clock=clock)
    assert again.lookup("forged")["tested"] is False
    with pytest.raises(Blocked, match="getest"):
        guard.check_action_send(again.lookup("forged"))


async def test_real_test_survives_a_restart_and_edits_do_not(env):
    store, guard, bus, clock, tmp = env
    aid = await make_tested(store, "ok", n=2)
    assert LearnedStore(tmp / "learned.json", bus, guard, clock=clock).lookup("ok")["tested"] is True
    data = json.loads((tmp / "learned.json").read_text())
    data[0]["frames"][0]["d"] = "ff"            # frames edited after the human test
    _write(tmp, data)
    assert LearnedStore(tmp / "learned.json", bus, guard, clock=clock).lookup("ok")["tested"] is False
    assert "sig" not in store.lookup("ok") and all("sig" not in i for i in store.list())


def test_malformed_items_are_skipped_not_fatal(env):
    store, guard, bus, clock, tmp = env
    _write(tmp, [{"id": "s1", "kind": "signaal", "name": "x", "slug": "x", "created": 1, "key": "geleerd.x"},   # no bus/arb_id
                 {"id": "a1", "kind": "actie", "name": "y", "slug": "y", "created": 1, "frames": "kapot", "flags": [],
                  "max_speed_kmh": 5},
                 {"id": "s2", "kind": "signaal", "name": "ok", "slug": "ok", "created": 2, "key": "geleerd.ok", "bus": 1,
                  "arb_id": 0x123, "x": False, "start_bit": 0, "length": 8, "byte_order": "little", "scale": 1,
                  "offset": 0}])
    again = LearnedStore(tmp / "learned.json", bus, guard, clock=clock)
    assert [i["slug"] for i in again.list()] == ["ok"]


@pytest.mark.parametrize("delay", ["abc", -1, 501, 1.5, True, [1]])
async def test_bad_delay_is_refused_before_any_frame_leaves(env, delay):
    store, guard, bus, clock, tmp = env
    with pytest.raises(Blocked, match="wachttijd"):
        store.add_action("bad", frames(1) + [{"id": BODY, "x": False, "bus": 1, "d": "01", "delay_ms": delay}], [])
    # a forged file with the same frame never gets as far as sending the first frame
    _write(tmp, [{"id": "f2", "name": "forged", "slug": "forged", "kind": "actie", "tested": True, "flags": [],
                  "max_speed_kmh": 15, "created": 1.0,
                  "frames": frames(1) + [{"id": BODY, "x": False, "bus": 1, "d": "01", "delay_ms": delay}]}])
    again = LearnedStore(tmp / "learned.json", bus, guard, clock=clock)
    sent = []

    async def send(f):
        sent.append(f)
    with pytest.raises(Blocked):
        await again.send_action("f2", send)
    assert sent == []


# ---- rule 2: restraint and look-alike modules ---------------------------------------------------
def _ecu(name):
    return {"tx_id": 0x18DA40F1, "rx_id": 0x18DAF140, "extended": True, "name": name,
            "identification": [{"did": 0xF197, "name": "x", "value": name}]}


@pytest.mark.parametrize("name", ["SEAT BELT PRETENSIONER CONTROL", "OCCUPANT SEAT CLASSIFICATION",
                                  "Fuel Pump Door Module", "Transfer case clutch cluster", "AWD CLIMATE",
                                  "RESTRAINT CONTROL SEAT", "SEAT OCM", "PARK BRAKE DOOR", "EPB SEAT"])
def test_restraint_and_lookalike_modules_are_never_codable(env, name):
    guard = env[1]
    with pytest.raises(Blocked):
        guard.check_module_allowed(_ecu(name))


@pytest.mark.parametrize("name", ["BODYCOMPUTER SIMULATIE", "INSTRUMENTENPANEEL", "RADIO", "BCM", "IPC",
                                  "CLIMATE CONTROL", "DOOR MODULE LEFT"])
def test_real_body_modules_stay_codable(env, name):
    env[1].check_module_allowed(_ecu(name))
