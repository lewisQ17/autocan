"""The decoder against what the simulator really sends. Run with -s to see the numbers."""
from __future__ import annotations

import pytest
from sim_capture import capture, truth

from autocan.decode.bits import make_run
from autocan.decode.engine import Engine
from autocan.decode.fingerprint import DbcCatalog
from autocan.sim import VirtualCar
from autocan.sim.broadcast import Broadcast

SECONDS = 180.0


def run_engine(catalog: DbcCatalog) -> Engine:
    e = Engine(catalog)
    for frames, refs in capture(SECONDS):
        e.process(frames, refs, None)
    for st in e.ids.values():
        st.next_analyse = 0.0
    e.process([], None, None)
    return e


@pytest.fixture(scope="module")
def blind() -> Engine:
    return run_engine(DbcCatalog([]))


@pytest.fixture(scope="module")
def with_dbc() -> Engine:
    return run_engine(DbcCatalog())


def truth_fields() -> dict:
    """{(bus,id,x): [(name, mask of the signal)]} for the messages without multiplexing; the sim's CRC is always the last byte."""
    br = Broadcast(VirtualCar(seed=1, buses=2), seed=1)
    out, mux = {}, set()
    for item in br.items:
        msg = item.message
        key = (item.bus, msg.frame_id, bool(msg.is_extended_frame))
        if any(s.multiplexer_ids for s in msg.signals):
            mux.add(key)
            continue
        rows = []
        for s in msg.signals:
            if s.name in ("CHECKSUM", "XCHECKSUM") and item.checksum:
                continue
            r = make_run(s.start, s.length, "big" if s.byte_order == "big_endian" else "little", msg.length)
            if r is not None:
                rows.append((s.name, r.mask))
        if item.checksum:
            rows.append(("CHECKSUM", 0xFF))
        out[key] = rows
    return out, mux


def score(engine: Engine, min_jaccard: float) -> tuple[int, int, int]:
    table, _ = truth_fields()
    tp = fp = fn = 0
    for key, st in engine.ids.items():
        if key not in table:
            continue
        active = 0
        for p, c in enumerate(st.flips):
            if c:
                active |= 1 << p
        want = [m & active for _, m in table[key] if m & active]
        got = [f.run.mask & active for f in st.found if f.kind != "constant" and f.run.mask & active]
        used = set()
        for w in want:
            best = None
            for i, g in enumerate(got):
                if i in used:
                    continue
                j = (w & g).bit_count() / (w | g).bit_count()
                if j >= min_jaccard and (best is None or j > best[0]):
                    best = (j, i)
            if best is None:
                fn += 1
            else:
                used.add(best[1])
                tp += 1
        fp += len(got) - len(used)
    return tp, fp, fn


def test_field_boundaries_against_simulator_truth(blind, capsys):
    tp, fp, fn = score(blind, 1.0)
    p, r = tp / (tp + fp), tp / (tp + fn)
    tp8, fp8, fn8 = score(blind, 0.8)
    p8, r8 = tp8 / (tp8 + fp8), tp8 / (tp8 + fn8)
    with capsys.disabled():
        print(f"\nveldgrenzen ({SECONDS:.0f} s rijden, gesimuleerd, zonder DBC, multiplex-berichten uitgesloten):"
              f"\n  exact        precisie {p:.1%}  recall {r:.1%}  (tp {tp}, fp {fp}, fn {fn})"
              f"\n  ≥80% overlap precisie {p8:.1%}  recall {r8:.1%}  (tp {tp8}, fp {fp8}, fn {fn8})")
    assert p >= 0.75 and r >= 0.75
    assert p8 >= 0.8 and r8 >= 0.8


def test_every_simulated_message_is_seen(blind):
    seen = {k for k in blind.ids}
    want = {(b, i, x) for b, i, x, _ in truth()}
    assert want <= seen


def field(engine: Engine, msg_name: str, signal: str, bus: int = 0):
    br = [(b, i, x, m) for b, i, x, m in truth() if m.name == msg_name and b == bus][0]
    b, i, x, m = br
    s = m.get_signal_by_name(signal)
    target = make_run(s.start, s.length, "big" if s.byte_order == "big_endian" else "little", m.length)
    st = engine.ids[(b, i, x)]
    best = max((f for f in st.found if f.kind != "constant"), key=lambda f: (f.run.mask & target.mask).bit_count())
    return st, best


def test_counters_and_checksums_are_found(blind):
    total_checksums = 0
    for name in ("ABS_1", "ENGINE_1", "EPS_2", "EPS_1"):
        st, _ = field(blind, name, "COUNTER")
        kinds = [f.kind for f in st.found]
        assert "teller" in kinds and "checksum" in kinds, name
        chk = next(f for f in st.found if f.kind == "checksum")
        assert chk.confidence >= 0.9, name
        total_checksums += 1
    assert total_checksums == 4


def test_speed_is_linked_to_obd_with_the_right_scale(blind):
    st, f = field(blind, "NEW_MSG_11C", "VEHICLE_SPEED")
    m = st.corr.get(f.run.key)
    assert m is not None and m.key == "speed", st.corr
    assert m.scale == pytest.approx(0.017 * 3.6, rel=0.05)      # DBC scale in m/s, OBD speed in km/h
    assert m.confidence >= 0.7


def test_wheel_speeds_all_match_speed(blind):
    hits = 0
    for sig in ("WHEEL_SPEED_FL", "WHEEL_SPEED_FR", "WHEEL_SPEED_RL", "WHEEL_SPEED_RR"):
        st, f = field(blind, "ABS_1", sig)
        m = st.corr.get(f.run.key)
        hits += bool(m and m.key == "speed")
    assert hits >= 3


def test_rpm_and_pedal_are_linked(blind):
    st, f = field(blind, "ENGINE_1", "ENGINE_RPM")
    assert st.corr[f.run.key].key == "rpm"
    assert st.corr[f.run.key].scale == pytest.approx(1.0, rel=0.05)
    st, f = field(blind, "ENGINE_1", "ACCEL_PEDAL")
    assert st.corr[f.run.key].key in ("pedal_d", "rpm")


def test_no_movement_field_claims_a_meaning(blind):
    wrong = []
    for st in blind.ids.values():
        for f in st.found:
            if f.kind == "constant" and st.corr.get(f.run.key):
                wrong.append((st.id, f))
    assert not wrong


def test_tentative_matches_stay_low_confidence(blind):
    for st in blind.ids.values():
        for m in st.corr.values():
            if m.tentative:
                assert m.confidence <= 0.5


def test_fingerprint_picks_the_bundled_dbcs_per_bus(with_dbc):
    assert with_dbc.matches[0].name == "fca_giorgio" and with_dbc.matches[0].hits >= 30
    assert with_dbc.matches[1].name == "autocan_giulia_body_sim"


def test_known_messages_get_names_and_units(with_dbc):
    r = with_dbc._render(with_dbc.ids[(0, 0xFC, False)])
    assert r["category"] == "bekend" and r["name"] == "ENGINE_1"
    rpm = next(f for f in r["fields"] if f["name"] == "ENGINE_RPM")
    assert rpm["source"] == "dbc:fca_giorgio" and rpm["unit"] == "rev/min" and rpm["meaning_nl"] == "Toerental"
    counter = next(f for f in r["fields"] if f["name"] == "COUNTER")
    assert counter["kind"] == "teller"


def test_estimated_scale_is_flagged(with_dbc):
    r = with_dbc._render(with_dbc.ids[(0, 284, False)])
    speed = next(f for f in r["fields"] if f["name"] == "VEHICLE_SPEED")
    assert "schatting" in speed["meaning_nl"] and speed["confidence"] <= 0.6
