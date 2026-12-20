"""DRIVE modules against the simulator's drive cycle (autocan.sim.drive.DriveCycle): the car with a ground truth."""
from __future__ import annotations

import bisect

import pytest
from drive_helpers import T0

from autocan.kb import advice, giulia, pids
from autocan.session.derived import DerivedSignals
from autocan.session.drive import TripRecorder
from autocan.sim.drive import DriveCycle


def feed(bus, st, t, tick):
    pub = bus.publish
    pub("rpm", round(st.rpm), "tpm", "obd", "", t)
    pub("speed", round(st.speed_kmh), "km/u", "obd", "", t + 0.01)
    if tick % 2 == 0:
        pub("timing_advance", round(st.timing_deg * 2) / 2, "°", "obd", "", t)
        pub("pedal_d", round(st.pedal_pct, 1), "%", "obd", "", t)
    if tick % 4 == 0:
        pub("coolant_temp", round(st.coolant_c), "°C", "obd", "", t)
        pub("engine_load", round(st.load_pct), "%", "obd", "", t)
        pub("maf", round(st.maf_gs, 2), "g/s", "obd", "", t)
        pub("map", round(st.map_kpa), "kPa", "obd", "", t)
        pub("baro", round(st.baro_kpa), "kPa", "obd", "", t)
        pub("lambda_s1", round(st.lambda_meas, 3), "", "obd", "", t)
        pub("ecu_voltage", round(st.battery_v, 2), "V", "obd", "", t)
        pub("stft_b1", round(st.stft_pct, 1), "%", "obd", "", t)
        pub("ltft_b1", st.ltft_pct, "%", "obd", "", t)
        pub("engine_type", "benzine", "", "obd", "", t)


def run_cycle(seconds=420, seed=1, with_trip=True, tmp=None):
    from autocan.session.signals import SignalBus
    bus = SignalBus()
    d = DerivedSignals(bus)
    d.start()
    cyc = DriveCycle(seed=seed)
    clock = [T0]
    rec = None
    if with_trip:
        rec = TripRecorder(bus, tmp, lambda *_: None, lambda: True, clock=lambda: clock[0])
    gear_log: list[tuple[float, int | None]] = []
    bus.subscribe(lambda s: gear_log.append((s.t, s.value)) if s.key == "afgeleid.versnelling" else None)
    truth = []
    for i in range(int(seconds / 0.25)):
        st = cyc.step(0.25)
        clock[0] = T0 + (i + 1) * 0.25
        feed(bus, st, clock[0], i)
        truth.append((clock[0], st.gear, st.speed_kmh, st.fuel_rate_lh, st.engine_running))
        if rec is not None and i % 2 == 1:
            rec.tick(clock[0])
    return bus, d, rec, gear_log, truth


def test_gear_estimate_matches_the_simulated_gearbox(tmp_path):
    bus, d, rec, gear_log, truth = run_cycle(tmp=tmp_path)
    times = [t for t, _ in gear_log]
    right = wrong = steady = 0
    last_change = -9.0
    prev = None
    for t, g, sp, _, run in truth:
        if prev is not None and g != prev:
            last_change = t
        prev = g
        if sp < 30 or t - last_change < 1.5:
            continue
        steady += 1
        i = bisect.bisect_right(times, t + 0.011) - 1
        v = gear_log[i][1] if i >= 0 else None
        if v is None:
            continue
        if v == g:
            right += 1
        else:
            wrong += 1
    assert steady > 100
    assert wrong <= 0.02 * steady, (right, wrong, steady)       # unknown is fine, a wrong gear is not
    assert right >= 0.6 * steady, (right, wrong, steady)        # the sim uses slightly different ratios than the Giulia table


def test_trip_over_the_sim_cycle_is_plausible(tmp_path):
    bus, d, rec, gear_log, truth = run_cycle(tmp=tmp_path)
    meta = rec.stop()
    trip = rec.get(meta["id"])
    s = trip["summary"]
    assert 4 < s["distance_km"] < 12
    assert s["max_speed_kmh"] > 100
    assert s["fuel"] is not None and s["fuel"]["label"] == "schatting"
    # the simulator knows its own fuel use; our estimate (E10 stoichiometry, measured lambda) is within 20 %
    true_l = sum(fr * 0.25 / 3600.0 for _, _, _, fr, run in truth if run)
    assert s["fuel"]["liters"] == pytest.approx(true_l, rel=0.2)
    assert s["cold"]["share"] is not None and 0.1 < s["cold"]["share"] < 0.6   # the sim warms up from 20 degC
    assert trip["samples"] and all("t" in x for x in trip["samples"])
    assert s["score"]["totaal"] is not None
    # unknown stays unknown: the sim has no PID 5C/oil, so no oil figure, no invented numbers
    assert all("oil" not in e["values"] for e in trip["events"])


def test_required_pids_decode_to_every_key_the_derived_signals_read():
    keys = set()
    for p in DerivedSignals.REQUIRED_PIDS:
        assert pids.get(p) is not None, hex(p)
        for v in pids.decode(p, bytes(max(pids.get(p).bytes, 1))):
            keys.add(v.key)
    consumed = {"speed", "rpm", "coolant_temp", "engine_load", "map", "baro", "timing_advance", "maf", "lambda_s1",
                "lambda_commanded", "gear_ratio", "torque_actual", "torque_ref", "stft_b1", "ltft_b1", "ecu_voltage",
                "engine_type", "pedal_d", "fuel_rate", "oil_temp", "intake_temp"}
    assert consumed <= keys, consumed - keys
    assert set(DerivedSignals.FAST_PIDS) <= set(DerivedSignals.REQUIRED_PIDS)
    assert len(set(DerivedSignals.REQUIRED_PIDS)) == len(DerivedSignals.REQUIRED_PIDS) <= 48


def test_advice_texts_never_raise_and_never_print_none():
    for kind in advice.BUILDERS:
        for vals in ({}, {"rpm": None, "coolant": "x"}, {"rpm": 3000, "pedal": 90, "coolant": 40, "accel": -4.0, "volts": 11.5,
                                                           "trim": -30, "retard": 7, "seconds": 400, "map": 110, "load": 80,
                                                           "speed": 140, "oil": 150}):
            e = advice.build_event(kind, vals)
            assert e["title_nl"] and e["severity"] in advice.SEVERITIES
            assert "None" not in e["advice_nl"] and "nan" not in e["advice_nl"].lower()
    assert advice.build_event("bestaat_niet")["advice_nl"] == ""
    assert advice.n(None) == "–" and advice.n(float("nan")) == "–" and advice.n(1234.5, 1, "km") == "1234,5 km"


def test_giulia_profile_and_gauges():
    p = giulia.GIULIA_2_0_PETROL
    assert len(p.ratios) == 8 and list(p.ratios) == sorted(p.ratios, reverse=True)
    assert p.gear_from_transmission_ratio(5.0) == 1 and p.gear_from_transmission_ratio(0.64) == 8
    assert p.gear_from_transmission_ratio(0) is None and p.gear_from_transmission_ratio(2.7) is None
    assert p.gear_from_transmission_ratio(float("nan")) is None
    # 8th gear at 120 km/h: ~2000 rpm with the table values (sanity, not a claim about a real car)
    assert 1700 < 120 * p.rpm_per_kmh(8) < 2300
    js = giulia.gauges_json()
    assert {g["key"] for g in js} >= {"rpm", "speed", "afgeleid.versnelling", "afgeleid.boost_kpa", "afgeleid.klop_indicatie"}
    assert all(g["min"] < g["max"] for g in js)
    klop = next(g for g in js if g["key"] == "afgeleid.klop_indicatie")
    assert "Indirect" in klop["note_nl"] or "indirect" in klop["label_nl"].lower()
