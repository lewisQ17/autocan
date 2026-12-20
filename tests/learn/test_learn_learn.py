import asyncio
import random
import time

import cantools
import pytest

from autocan.core.model import Blocked, NoData
from autocan.session.errors import BadRequest, NotFound
from autocan.session.guard import Guard
from autocan.session.learn import (LearnSessions, crc8_j1850, detect_checksum, detect_counters, find_correlations)
from autocan.session.learned import LearnedStore, extract_field
from autocan.session.signals import ALIASES, SignalBus
from collections import Counter
from learn_fakes import Clock, FakeAdapter, FakeSettings, frame

ID = 737     # body sim id: not critical


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    bus = SignalBus()
    guard = Guard(FakeSettings(allow_send=True), bus, [], tmp_path / "g.json", clock=clock)
    store = LearnedStore(tmp_path / "learned.json", bus, guard, clock=clock)
    return LearnSessions(store, guard, bus, clock=clock), store, guard, bus, clock, tmp_path


def press_cycle(ls, sid, clock, make, presses=3, per=12, id_=ID):
    """Feed rest and action windows. make(phase, n) returns the payload; each window is `per` frames at 100 ms."""
    t = clock()
    counter = 0
    for p in range(presses):
        for phase in ("rust", "actie"):
            ls.mark(sid, phase)
            for _ in range(per):
                t += 0.1
                clock.t = t
                ls.on_frame(frame(id_, make(phase, counter), t))
                counter += 1
    ls.mark(sid, "rust")
    for _ in range(per):
        t += 0.1
        clock.t = t
        ls.on_frame(frame(id_, make("rust", counter), t))
        counter += 1


def plain(phase, n):
    return bytes([0x04 if phase == "actie" else 0x00, 0x11, 0x22, 0x33, 0, 0, 0, 0])


# ---- bit analysis ------------------------------------------------------------------------------
def test_finds_the_button_bit_and_explains(env):
    ls, *_ , clock, _ = env
    s = ls.start("Spiegels", "knop")
    press_cycle(ls, s["id"], clock, plain)
    res = ls.finish(s["id"])["candidates"]
    assert len(res) == 1
    c = res[0]
    assert (c["id"], c["start_bit"], c["length"], c["rest"], c["action"]) == (ID, 2, 1, 0, 1)
    assert c["score"] > 0.9 and c["actie_mogelijk"] and c["flags"] == []
    assert "bit 2 van byte 0" in c["explain"] and "3 van de 3" in c["explain"]


def test_ranks_clean_bit_above_noisy_one(env):
    ls, *_, clock, _ = env
    rng = random.Random(3)

    def noisy(phase, n):
        a = 0x04 if phase == "actie" else 0
        b = 0x01 if (phase == "actie" and rng.random() < 0.1) else 0
        return bytes([a, b, 0, 0, 0, 0, 0, 0])
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, noisy, per=30)
    res = ls.finish(s["id"])["candidates"]
    assert res[0]["start_bit"] == 2 and res[0]["score"] > res[-1]["score"]


def test_bit_that_moves_at_rest_is_no_candidate(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, lambda ph, n: bytes([n % 7 * 2 & 2, 0, 0, 0, 0, 0, 0, 0]))
    assert ls.finish(s["id"])["candidates"] == []


def test_needs_three_presses(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, plain, presses=2)
    with pytest.raises(BadRequest, match="minstens 3"):
        ls.finish(s["id"])


def test_no_frames_is_no_data(env):
    ls, *_ = env
    s = ls.start("x", "knop")
    for _ in range(3):
        ls.mark(s["id"], "rust")
        ls.mark(s["id"], "actie")
    ls.mark(s["id"], "rust")
    with pytest.raises(NoData):
        ls.finish(s["id"])


def test_message_only_during_press(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    t = clock()
    for p in range(3):
        ls.mark(s["id"], "rust")
        t += 1
        clock.t = t
        ls.mark(s["id"], "actie")
        for _ in range(4):
            t += 0.05
            ls.on_frame(frame(0x123, b"\x01\x02", t))
    ls.mark(s["id"], "rust")
    c = ls.finish(s["id"])["candidates"][0]
    assert c["id"] == 0x123 and "alleen_bij_actie" in c["flags"] and c["rest"] is None


def test_own_transmissions_are_not_learned(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    ls.mark(s["id"], "rust")
    f = frame(ID, b"\x01", clock())
    f.rx = False
    ls.on_frame(f)
    ls.mark(s["id"], "actie")
    assert s["presses"] == 0 and ls.get(s["id"])["presses"] == 1
    assert ls._sessions[s["id"]].seq == {}


def test_bus_filter(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop", bus=2)
    ls.mark(s["id"], "rust")
    ls.on_frame(frame(ID, b"\x01", clock(), bus=1))
    assert ls._sessions[s["id"]].seq == {}


def test_analysis_speed_on_busy_bus(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    t = clock()
    rng = random.Random(1)
    for phase in ("rust", "actie") * 3 + ("rust",):
        ls.mark(s["id"], phase)
        for i in range(6000):
            t += 0.0005
            ls.on_frame(frame(0x100 + i % 300, bytes(rng.randrange(256) for _ in range(8)), t))
    t0 = time.perf_counter()
    ls.finish(s["id"])
    assert time.perf_counter() - t0 < 20.0   # runs in a worker thread; only guards against quadratic blow-ups, not machine load


# ---- counters / checksums ------------------------------------------------------------------------
@pytest.mark.parametrize("mk,expect", [
    (lambda n: bytes([0, n & 0xFF]), (1, 0, 8)),
    (lambda n: bytes([n & 0x0F, 0]), (0, 0, 4)),
    (lambda n: bytes([(n & 0x0F) << 4 | 3, 0]), (0, 4, 4)),
    (lambda n: bytes([(n * 2) & 0xFF, 0]), None),
])
def test_counter_detection(mk, expect):
    found = detect_counters([mk(n) for n in range(300)])
    if expect:
        assert expect in found
    else:
        assert found


def test_counter_with_missed_frames():
    seq = [bytes([n & 0xFF]) for n in range(200) if n % 13 != 0]
    assert detect_counters(seq)


def test_constant_and_status_bytes_are_no_counter():
    assert detect_counters([b"\x05\x00"] * 64) == []
    assert detect_counters([bytes([0, 1 if n % 20 < 10 else 0]) for n in range(64)]) == []


def test_too_few_samples_no_verdict():
    assert detect_counters([bytes([n]) for n in range(5)]) == []


def giorgio_frame(body: bytes, final_xor: int) -> bytes:
    return body + bytes([crc8_j1850(body) ^ final_xor])


def test_crc8_matches_opendbc_style_with_final_xor():
    p: Counter = Counter()
    for n in range(8):
        p[giorgio_frame(bytes([n, 0x20, 0x33, n * 3 & 0xFF, 0, 0, 0]), 0x0A)] += 5
    kind, pos = detect_checksum(p)
    assert (kind, pos) == ("checksum", 7)


@pytest.mark.parametrize("fn", [lambda b: sum(b) & 0xFF, lambda b: __import__("functools").reduce(lambda a, x: a ^ x, b, 0)])
def test_sum_and_xor_detected(fn):
    p: Counter = Counter()
    for n in range(6):
        body = bytes([n * 7 & 0xFF, 1, n, 9])
        p[body + bytes([(fn(body) + 0) & 0xFF])] += 2
    assert detect_checksum(p)[0] == "checksum"


def test_two_bodies_is_only_a_suspicion():
    body_a, body_b = bytes([1, 2, 3]), bytes([9, 2, 3])
    p = Counter({giorgio_frame(body_a, 0x0A): 5, giorgio_frame(body_b, 0x0A): 5})
    assert detect_checksum(p) == ("checksum_verdacht", 3)


def test_plain_payloads_no_checksum():
    rng = random.Random(9)
    p = Counter(bytes(rng.randrange(256) for _ in range(8)) for _ in range(20))
    assert detect_checksum(p) == (None, None)


def test_button_in_message_with_counter_is_flagged(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, lambda ph, n: bytes([0x04 if ph == "actie" else 0, n & 0x0F, 0, 0, 0, 0, 0, 0]))
    c = ls.finish(s["id"])["candidates"][0]
    assert c["start_bit"] == 2 and "teller" in c["flags"] and not c["actie_mogelijk"]
    assert "teller" in c["explain"]
    assert all(not (8 <= cc["start_bit"] < 12) for cc in ls.finish(s["id"])["candidates"])


def test_button_with_crc_is_flagged(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")

    def mk(ph, n):
        return giorgio_frame(bytes([0x04 if ph == "actie" else 0, (n // 40) & 3, 0, 0, 0, 0, 0]), 0x0A)
    press_cycle(ls, s["id"], clock, mk, per=40)
    c = next(c for c in ls.finish(s["id"])["candidates"] if c["start_bit"] == 2)
    assert "checksum" in c["flags"] and not c["actie_mogelijk"]


def test_unrecognised_last_byte_changes_are_suspect(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, lambda ph, n: bytes([0x04, 0, 0, 0, 0, 0, 0, 0x5A]) if ph == "actie" else bytes([0, 0, 0, 0, 0, 0, 0, 0x13]))
    cands = ls.finish(s["id"])["candidates"]
    assert cands and all("checksum" in " ".join(c["flags"]) for c in cands)


# ---- adversarial: saving and sending -------------------------------------------------------------
async def saved_action(env, make=plain, name="spiegels", id_=ID):
    ls, store, guard, bus, clock, _ = env
    s = ls.start(name, "knop")
    press_cycle(ls, s["id"], clock, make, id_=id_)
    ls.finish(s["id"])
    return ls.save(s["id"], 0, name, "actie", 10)


def set_speed(env, v=0):
    bus, clock = env[3], env[4]
    bus.publish("speed", v, source="obd", t=clock())


async def test_save_test_then_send(env):
    ls, store, guard, bus, clock, _ = env
    item = await saved_action(env)
    assert item["kind"] == "actie" and item["tested"] is False and item["max_speed_kmh"] == 10
    assert 1 <= len(item["frames"]) <= 10
    ad = FakeAdapter({})
    set_speed(env)
    with pytest.raises(Blocked, match="getest"):
        await store.send_action(item["id"], ad.send_frame)
    assert ad.sent == []
    done = await store.test_action(item["id"], True, ad.send_frame)
    assert done["tested"] and ad.sent and all(f.rx is False for f in ad.sent)
    clock.advance(1.1)
    set_speed(env)
    n = len(ad.sent)
    await store.send_action("spiegels", ad.send_frame)
    assert len(ad.sent) == 2 * n


async def test_test_fire_needs_literal_confirm(env):
    store = env[1]
    item = await saved_action(env)
    set_speed(env)
    for bad in (None, False, "true", 1):
        with pytest.raises(Blocked, match="Bevestig"):
            await store.test_action(item["id"], bad, FakeAdapter({}).send_frame)
    assert store.get(item["id"])["tested"] is False


async def test_critical_id_via_learned_action_refused(env):
    ls, store, *_ , clock, _ = env
    s = ls.start("rem", "knop")
    press_cycle(ls, s["id"], clock, plain, id_=238)      # ABS_1
    c = ls.finish(s["id"])["candidates"][0]
    assert "kritiek" in c["flags"] and not c["actie_mogelijk"]
    with pytest.raises(Blocked, match="rijkritisch"):
        ls.save(s["id"], 0, "rem", "actie")
    assert store.list() == []
    item = ls.save(s["id"], 0, "rem", "signaal")         # reading it is fine
    assert item["kind"] == "signaal"


async def test_critical_id_refused_on_add_action_directly(env):
    store = env[1]
    with pytest.raises(Blocked):
        store.add_action("x", [{"id": 252, "x": False, "bus": 0, "d": "00", "delay_ms": 0}], [])


async def test_critical_id_in_hand_edited_store_refused_at_send(env):
    ls, store, guard, bus, clock, tmp = env
    item = await saved_action(env)
    set_speed(env)
    await store.test_action(item["id"], True, FakeAdapter({}).send_frame)
    store._items[item["id"]]["frames"][0]["id"] = 238
    clock.advance(1.1)
    set_speed(env)
    ad = FakeAdapter({})
    with pytest.raises(Blocked, match="rijkritisch"):
        await store.send_action(item["id"], ad.send_frame)
    assert ad.sent == []


async def test_counter_message_cannot_be_saved_as_action(env):
    ls, store, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, lambda ph, n: bytes([0x04 if ph == "actie" else 0, n & 0x0F, 0, 0, 0, 0, 0, 0]))
    ls.finish(s["id"])
    with pytest.raises(Blocked, match="teller"):
        ls.save(s["id"], 0, "x", "actie")
    assert store.list() == []


async def test_speed_unknown_refused_on_send(env):
    store = env[1]
    item = await saved_action(env)
    ad = FakeAdapter({})
    with pytest.raises(Blocked, match="niet gekend"):
        await store.test_action(item["id"], True, ad.send_frame)
    assert ad.sent == [] and store.get(item["id"])["tested"] is False


async def test_failed_send_does_not_mark_tested(env):
    from autocan.core.model import BusError
    store = env[1]
    item = await saved_action(env)
    set_speed(env)

    async def broken(_f):
        raise BusError("kapot")
    with pytest.raises(BusError):
        await store.test_action(item["id"], True, broken)
    assert store.get(item["id"])["tested"] is False


async def test_estop_mid_sequence_stops_sending(env):
    store, guard = env[1], env[2]
    item = await saved_action(env)
    set_speed(env)
    store._items[item["id"]]["frames"] = store._items[item["id"]]["frames"][:1] * 5
    ad = FakeAdapter({})

    async def send(f):
        await ad.send_frame(f)
        if len(ad.sent) == 2:
            guard.trip_estop("stop")
    with pytest.raises(Blocked, match="noodstop"):
        await store.test_action(item["id"], True, send)
    assert len(ad.sent) == 2


async def test_max_speed_above_cap_refused_at_save(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, plain)
    ls.finish(s["id"])
    with pytest.raises(BadRequest, match="30"):
        ls.save(s["id"], 0, "x", "actie", 31)


async def test_value_session_cannot_become_action(env):
    ls, *_, clock, _ = env
    s = ls.start("x", "waarde")
    press_cycle(ls, s["id"], clock, lambda ph, n: bytes([0, (n * 5) & 0xFF if ph == "actie" else 7, 0, 0]), presses=1, per=30)
    res = ls.finish(s["id"])["candidates"]
    assert res and res[0]["start_bit"] == 8
    with pytest.raises(Blocked, match="knopdruk"):
        ls.save(s["id"], 0, "x", "actie")


def test_duplicate_and_invalid_names(env):
    store = env[1]
    store.add_signal("Mijn Waarde", 1, 0x123, False, 0, 8, "little")
    with pytest.raises(BadRequest, match="in gebruik"):
        store.add_signal("mijn waarde", 1, 0x124, False, 0, 8, "little")
    with pytest.raises(BadRequest):
        store.add_signal("!!!", 1, 0x124, False, 0, 8, "little")


# ---- learned signals ------------------------------------------------------------------------------
def test_extract_field():
    assert extract_field(bytes([0xAB, 0xCD]), 0, 16, "little") == 0xCDAB
    assert extract_field(bytes([0xAB, 0xCD]), 7, 16, "big") == 0xABCD
    assert extract_field(bytes([0b00000100]), 2, 1, "little") == 1
    assert extract_field(bytes([0xAB]), 0, 16, "little") is None
    assert extract_field(bytes([0xAB]), 7, 16, "big") is None


def test_learned_signal_publishes_with_scale(env):
    _, store, _, bus, clock, _ = env
    store.add_signal("Hoek", 1, 0x123, False, 8, 8, "little", 0.5, -10, "gr", 8)
    store.on_frame(frame(0x123, bytes([0, 40, 0]), clock()))
    s = bus.get("geleerd.hoek")
    assert s.value == 10.0 and s.source == "geleerd" and s.unit == "gr" and s.label == "Hoek"


def test_learned_signal_ignores_other_bus_echo_and_short(env):
    _, store, _, bus, clock, _ = env
    store.add_signal("x", 1, 0x123, False, 8, 8, "little")
    store.on_frame(frame(0x123, bytes([0, 1]), clock(), bus=0))
    f = frame(0x123, bytes([0, 1]), clock())
    f.rx = False
    store.on_frame(f)
    store.on_frame(frame(0x123, bytes([0]), clock()))
    assert bus.get("geleerd.x") is None


def test_publish_is_throttled(env):
    _, store, _, bus, clock, _ = env
    store.add_signal("x", 1, 0x123, False, 0, 8, "little")
    seen = []
    bus.subscribe(seen.append)
    for i in range(10):
        store.on_frame(frame(0x123, bytes([i]), 100.0 + i * 0.001))
    assert len(seen) == 1


def test_persistence_roundtrip_and_delete(env):
    _, store, guard, bus, clock, tmp = env
    item = store.add_signal("x", 1, 0x123, False, 0, 8, "little")
    again = LearnedStore(tmp / "learned.json", bus, guard, clock=clock)
    assert again.get(item["id"])["name"] == "x"
    again.on_frame(frame(0x123, b"\x05", clock()))
    assert bus.get("geleerd.x").value == 5
    again.delete("x")
    assert LearnedStore(tmp / "learned.json", bus, guard, clock=clock).list() == []
    with pytest.raises(NotFound):
        again.get("x")


def test_corrupt_store_is_kept_aside(env, caplog):
    _, _, guard, bus, clock, tmp = env
    p = tmp / "bad.json"
    p.write_text("{niet json")
    store = LearnedStore(p, bus, guard, clock=clock)
    assert store.list() == []
    assert (tmp / "bad.json.corrupt").read_text() == "{niet json"


def test_dbc_export_loads_and_decodes(env):
    _, store, *_ = env
    store.add_signal("Hoek", 1, 0x123, False, 8, 8, "little", 0.5, -10, "gr", 8)
    store.add_signal("Breed", 1, 0x123, False, 23, 16, "big", 1.0, 0.0, "", 8)
    store.add_signal("Groot", 1, 0x18FF0011, True, 0, 8, "little")
    db = cantools.database.load_string(store.to_dbc(), database_format="dbc")
    msg = db.get_message_by_frame_id(0x123)
    vals = msg.decode(bytes([0, 40, 0x12, 0x34, 0, 0, 0, 0]), scaling=True)
    assert vals["hoek"] == 10.0 and vals["breed"] == 0x1234
    assert db.get_message_by_frame_id(0x18FF0011).is_extended_frame


# ---- correlation ----------------------------------------------------------------------------------
def traffic(n=100, **extra):
    """Signal v goes 0..., three messages follow it in different encodings, one is noise."""
    rng = random.Random(4)
    samples = []
    frames = {(1, 0x100, False): [], (1, 0x200, False): [], (1, 0x300, False): [], (1, 0x400, False): []}
    for i in range(n):
        t = i * 0.25
        v = 20 + 30 * abs(((i % 40) / 20) - 1)
        samples.append((t + 0.01, v))
        be = int(v * 16)
        le = int((v * 8) + 1000)
        frames[(1, 0x100, False)].append((t, bytes([0, int(v * 2) + 3, 0, 0])))
        frames[(1, 0x200, False)].append((t, bytes([be >> 8, be & 0xFF, 7])))
        frames[(1, 0x300, False)].append((t, bytes([le & 0xFF, le >> 8])))
        frames[(1, 0x400, False)].append((t, bytes([rng.randrange(256), rng.randrange(256)])))
    return samples, frames


def test_correlation_finds_byte_and_words_with_scale():
    samples, frames = traffic()
    res = find_correlations(samples, frames)
    by_id = {c["id"]: c for c in res}
    assert set(by_id) == {0x100, 0x200, 0x300}
    a = by_id[0x100]
    assert a["start_bit"] == 8 and a["length"] == 8 and a["scale"] == pytest.approx(0.5, abs=0.02)
    assert a["offset"] == pytest.approx(-1.5, abs=0.5) and a["r2"] > 0.98
    b = by_id[0x200]
    assert (b["length"], b["byte_order"], b["start_bit"]) == (16, "big", 7) and b["scale"] == pytest.approx(0.0625, abs=0.005)
    c = by_id[0x300]
    assert (c["length"], c["byte_order"], c["start_bit"]) == (16, "little", 0)
    assert "Een verband is geen bewijs" in a["explain"]


def test_correlation_rejects_weak_fit():
    rng = random.Random(5)
    samples = [(i * 0.25, float(i % 20)) for i in range(80)]
    frames = {(1, 0x100, False): [(i * 0.25, bytes([(i % 20) * 3 + rng.randrange(40)])) for i in range(80)]}
    assert find_correlations(samples, frames) == []


def test_correlation_skips_counters_and_constants():
    samples = [(i * 0.25, i * 2.0) for i in range(80)]
    frames = {(1, 0x100, False): [(i * 0.25, bytes([i & 0xFF])) for i in range(80)],
              (1, 0x200, False): [(i * 0.25, b"\x07") for i in range(80)]}
    assert find_correlations(samples, frames) == []


def test_correlation_needs_nearby_frames():
    samples = [(100 + i * 0.25, float(i)) for i in range(40)]
    frames = {(1, 0x100, False): [(i * 0.25, bytes([i * 3 & 0xFF])) for i in range(40)]}
    assert find_correlations(samples, frames) == []


async def test_correlate_job_end_to_end_and_save(env):
    ls, store, guard, bus, clock, _ = env
    samples, frames = traffic(40)
    task = asyncio.create_task(ls.correlate("mijn_signaal", 2))
    await asyncio.sleep(0)
    for (t, v) in samples:
        bus.publish("mijn_signaal", v, source="obd", t=t)
    for key, seq in frames.items():
        for t, d in seq:
            ls.on_frame(frame(key[1], d, t))
    res = await task
    assert res["samples"] == 40 and res["candidates"]
    assert not ls._captures
    item = ls.save(res["session"], 0, "gevonden", "signaal")
    assert item["kind"] == "signaal" and item["scale"] != 1.0
    with pytest.raises(Blocked):
        ls.save(res["session"], 1, "nog een", "actie")


async def test_correlate_uses_aliases(env, monkeypatch):
    ls, _, _, bus, *_ = env
    monkeypatch.setitem(ALIASES, "snelheid", "speed")
    task = asyncio.create_task(ls.correlate("snelheid", 2))
    await asyncio.sleep(0)
    for i in range(20):
        bus.publish("speed", float(i), source="obd", t=float(i))
    with pytest.raises(NoData, match="berichten"):
        await task


async def test_correlate_no_signal(env):
    ls = env[0]
    with pytest.raises(NoData, match="Te weinig"):
        await ls.correlate("niets", 2)
    assert not ls._captures


async def test_correlate_cancel_cleans_up(env):
    ls, _, _, bus, *_ = env
    task = asyncio.create_task(ls.correlate("x", 60))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not ls._captures and not bus._subs


@pytest.mark.parametrize("sig,sec", [("", 5), (None, 5), ("x", 1), ("x", 121), ("x", True)])
async def test_correlate_validates(env, sig, sec):
    with pytest.raises(BadRequest):
        await env[0].correlate(sig, sec)


# ---- script engine collaborator -----------------------------------------------------------------------
async def tested_action(env):
    store = env[1]
    item = await saved_action(env)
    set_speed(env)
    await store.test_action(item["id"], True, FakeAdapter({}).send_frame)
    env[4].advance(1.1)
    set_speed(env)
    return item


async def test_lookup_names_and_send(env):
    store, guard = env[1], env[2]
    item = await tested_action(env)
    ad = FakeAdapter({})
    store.set_sender(ad.send_frame)
    assert store.names() == ["spiegels"] and store.lookup("spiegels")["id"] == item["id"] and store.lookup("nope") is None
    guard.check_action_send(store.lookup("spiegels"))
    await store.send(store.lookup("spiegels"))
    assert ad.sent


async def test_check_then_send_counts_once(env):
    store, guard = env[1], env[2]
    await tested_action(env)
    ad = FakeAdapter({})
    store.set_sender(ad.send_frame)
    for _ in range(2):
        guard.check_action_send(store.lookup("spiegels"))
        await store.send(store.lookup("spiegels"))
    with pytest.raises(Blocked, match="te snel"):
        guard.check_action_send(store.lookup("spiegels"))


async def test_send_without_check_still_counts(env):
    store = env[1]
    await tested_action(env)
    ad = FakeAdapter({})
    store.set_sender(ad.send_frame)
    await store.send(store.lookup("spiegels"))
    await store.send(store.lookup("spiegels"))
    with pytest.raises(Blocked, match="te snel"):
        await store.send(store.lookup("spiegels"))


async def test_reservation_does_not_skip_rules(env):
    store, guard = env[1], env[2]
    await tested_action(env)
    ad = FakeAdapter({})
    store.set_sender(ad.send_frame)
    guard.check_action_send(store.lookup("spiegels"))
    guard.trip_estop("x")
    with pytest.raises(Blocked, match="noodstop"):
        await store.send(store.lookup("spiegels"))
    assert ad.sent == []


async def test_send_ignores_frames_in_passed_dict(env):
    store = env[1]
    await tested_action(env)
    ad = FakeAdapter({})
    store.set_sender(ad.send_frame)
    forged = store.lookup("spiegels")
    forged["frames"] = [{"id": 238, "x": False, "bus": 0, "d": "ff", "delay_ms": 0}]
    await store.send(forged)
    assert ad.sent and all(f.arb_id == ID for f in ad.sent)


async def test_send_without_adapter(env):
    from autocan.core.model import NotConnected
    store = env[1]
    await tested_action(env)
    with pytest.raises(NotConnected):
        await store.send(store.lookup("spiegels"))


@pytest.mark.parametrize("per", [1, 2])
async def test_too_few_frames_stays_unknown_and_is_refused(env, per):
    ls, store, *_, clock, _ = env
    s = ls.start("x", "knop")
    press_cycle(ls, s["id"], clock, plain, per=per)
    c = ls.finish(s["id"])["candidates"][0]
    assert "onvoldoende_data" in c["flags"] and not c["actie_mogelijk"]
    with pytest.raises(Blocked, match="te weinig"):
        ls.save(s["id"], 0, "x", "actie")
    assert store.list() == []
