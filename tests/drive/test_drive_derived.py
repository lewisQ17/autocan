from __future__ import annotations

import math
import random

import pytest
from drive_helpers import STEP, T0, Seg, SimCar, accelerate, brake, cruise

from autocan.kb import giulia
from autocan.session.derived import DerivedSignals, match_gear
from autocan.session.signals import SignalBus

P = giulia.GIULIA_2_0_PETROL


def make(**kw):
    bus = SignalBus()
    d = DerivedSignals(bus)
    d.start()
    return bus, d, SimCar(bus, **kw)


class Rec:
    """Records every published value of a key."""
    def __init__(self, bus, key):
        self.vals = []
        bus.subscribe(lambda s: self.vals.append((s.t, s.value)) if s.key == key else None)


# ---------------------------------------------------------------- gear
def test_match_gear_is_exact_for_every_gear():
    for g in range(1, 9):
        speed = 90.0
        rpm = speed * P.rpm_per_kmh(g)
        got, why = match_gear(P, speed, rpm)
        if rpm < 600:
            assert got is None
        else:
            assert got == g, (g, why)


def test_match_gear_refuses_low_speed_low_rpm_and_slip():
    assert match_gear(P, 5.0, 1500)[0] is None            # converter slip at crawling speed
    assert match_gear(P, 60.0, 400)[0] is None
    assert match_gear(P, 60.0, 60 * P.rpm_per_kmh(3) * 1.2)[0] is None      # 20 % converter slip fits no gear
    assert match_gear(P, 60.0, 60 * P.rpm_per_kmh(8) * 0.6)[0] is None


def test_match_gear_never_returns_a_wrong_gear_for_tyre_or_axle_errors():
    rnd = random.Random(7)
    for _ in range(3000):
        g = rnd.randint(1, 8)
        scale = rnd.uniform(0.93, 1.07)
        speed = rnd.uniform(20, 200)
        rpm = speed * P.rpm_per_kmh(g, scale)
        got, _ = match_gear(P, speed, rpm)
        assert got in (None, g), (g, scale, speed, got)


def test_pid_a4_gives_the_gear_and_the_source():
    bus, d, car = make(a4=True)
    car.run([accelerate(120, 2.0, 55), cruise(5)])
    assert car.get("afgeleid.versnelling_bron") == "pid_a4"
    assert car.get("afgeleid.versnelling") == car.gear
    assert "PID A4" in bus.get("afgeleid.versnelling").label


def test_gear_estimate_follows_a_pull_through_the_gears():
    bus, d, car = make()
    gears = Rec(bus, "afgeleid.versnelling")
    srcs = Rec(bus, "afgeleid.versnelling_bron")
    truth = []
    for seg in [accelerate(180, 1.8, 50), cruise(8)]:
        steps = int(seg.dur / STEP)
        for _ in range(steps):
            car.step(seg)
            truth.append((car.t, car.gear, car.speed))
    # compare in steady moments (>= 30 km/h, not within 1.2 s of a shift)
    import bisect
    pub_t = [t for t, _ in gears.vals]
    wrong = right = steady = 0
    last_shift = -9.0
    prev = None
    for t, g, sp in truth:
        if prev is not None and g != prev:
            last_shift = t
        prev = g
        if sp < 30 or t - last_shift < 1.2:
            continue
        steady += 1
        i = bisect.bisect_right(pub_t, t + 0.011) - 1
        v = gears.vals[i][1] if i >= 0 else None
        if v is None:
            continue
        if v == g:
            right += 1
        else:
            wrong += 1
    assert right >= 0.85 * steady, (right, wrong, steady)
    assert wrong <= 0.01 * (right + wrong), (right, wrong)
    assert max(v for _, v in gears.vals if v) >= 7              # it reached the top gears
    assert all(s in ("geschat", None) for _, s in srcs.vals)
    assert "geschat" in bus.get("afgeleid.versnelling").label


def test_gear_unknown_when_standing_or_stale():
    bus, d, car = make()
    car.run([cruise(3, 0)])
    assert car.get("afgeleid.versnelling") is None
    car.run([accelerate(100, 2.0, 50), cruise(4)])
    assert car.get("afgeleid.versnelling") is not None
    # speed signal stops: after >3 s the bus reports unknown (fresh() semantics)
    t = car.t
    assert bus.fresh("afgeleid.versnelling", now=t + 10) is None


def test_gear_estimate_learns_the_scale_from_pid_a4_and_keeps_working_without_it():
    bus, d, car = make(a4=True, scale=1.06)
    car.run([accelerate(110, 1.5, 40), cruise(15)])
    assert 1.03 < d.status()["schaal"] < 1.09
    car.a4 = False
    car.run([cruise(6)])
    assert car.get("afgeleid.versnelling_bron") == "geschat"
    assert car.get("afgeleid.versnelling") == car.gear


def test_gear_estimate_switches_itself_off_when_ratios_do_not_fit_the_car():
    bus, d, car = make(scale=1.11)                       # an axle ratio that fits none of the gears
    gears = Rec(bus, "afgeleid.versnelling")
    car.run([accelerate(130, 1.5, 40), cruise(40)])
    assert d.status()["profiel_past"] is False
    shown = [v for t, v in gears.vals if v is not None and t > car.t - 20]
    assert shown == []                                   # unknown, not wrong


def test_pid_a4_calibration_repairs_a_large_axle_ratio_error():
    # the EU final drive is not verified: with PID A4 the scale is learned, even when it is a gear-step off
    bus, d, car = make(a4=True, scale=1.25)
    car.run([accelerate(140, 1.5, 40), cruise(15)])
    assert d.status()["schaal"] == pytest.approx(1.25, abs=0.04)
    car.a4 = False
    car.run([cruise(6)])
    assert car.get("afgeleid.versnelling_bron") == "geschat"
    assert car.get("afgeleid.versnelling") == car.gear


def test_diesel_engine_gets_no_gear_estimate_from_the_petrol_profile():
    bus, d, car = make(engine_type="diesel")
    car.run([accelerate(100, 2.0, 50), cruise(5)])
    assert car.get("afgeleid.versnelling") is None


# ---------------------------------------------------------------- acceleration
def test_longitudinal_acceleration_from_speed():
    bus, d, car = make()
    car.run([Seg(dur=1.0, accel=0.0, pedal=0), Seg(dur=6.0, accel=2.5, pedal=60)])
    a = car.get("afgeleid.versnelling_ms2")
    assert a == pytest.approx(2.5, abs=0.4)
    assert car.get("afgeleid.versnelling_g") == pytest.approx(a / 9.80665, abs=0.01)
    car.run([cruise(3)])
    assert abs(car.get("afgeleid.versnelling_ms2")) < 0.5


# ---------------------------------------------------------------- boost
def test_boost_is_map_minus_baro():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("baro", 100, "kPa", "obd", t=T0)
    bus.publish("map", 215, "kPa", "obd", t=T0 + 0.1)
    assert bus.fresh("afgeleid.boost_kpa", now=T0 + 0.2) == 115.0
    bus.publish("map", 35, "kPa", "obd", t=T0 + 0.5)
    assert bus.fresh("afgeleid.boost_kpa", now=T0 + 0.6) == -65.0


def test_boost_is_unknown_without_baro_and_never_assumes_an_atmosphere():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("rpm", 2500, "", "obd", t=T0)
    bus.publish("map", 200, "kPa", "obd", t=T0 + 0.1)
    assert bus.fresh("afgeleid.boost_kpa", now=T0 + 0.2) is None


def test_boost_uses_the_map_seen_with_the_engine_off_as_baro():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("rpm", 0, "", "obd", t=T0)
    bus.publish("map", 99, "kPa", "obd", t=T0 + 0.1)          # ignition on, engine off
    bus.publish("rpm", 2000, "", "obd", t=T0 + 20)
    bus.publish("map", 180, "kPa", "obd", t=T0 + 20.1)
    assert bus.fresh("afgeleid.boost_kpa", now=T0 + 20.2) == 81.0


# ---------------------------------------------------------------- fuel
def _fuel_bus(**vals):
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    t = T0
    for k, v in vals.items():
        bus.publish(k, v, "", "obd", t=t)
    return bus, d, t


def test_fuel_from_maf_and_measured_lambda():
    bus, d, t = _fuel_bus(speed=50, engine_type="benzine", lambda_s1=1.0)
    bus.publish("maf", 10.0, "g/s", "obd", t=t + 0.1)
    # 10 g/s air / 14.1 / 750 g/l * 3600 = 3.404 l/h
    assert bus.fresh("afgeleid.verbruik_lh", now=t + 0.2) == pytest.approx(3.40, abs=0.02)
    assert bus.fresh("afgeleid.verbruik_l100", now=t + 0.2) == pytest.approx(3.40 / 50 * 100, abs=0.1)
    assert "gemeten" in bus.fresh("afgeleid.verbruik_bron", now=t + 0.2)


def test_fuel_prefers_the_cars_own_fuel_rate_pid():
    bus, d, t = _fuel_bus(speed=100, fuel_rate=6.0)
    bus.publish("maf", 30.0, "g/s", "obd", t=t + 0.1)
    assert bus.fresh("afgeleid.verbruik_lh", now=t + 0.2) == pytest.approx(6.0, abs=0.05)
    assert bus.fresh("afgeleid.verbruik_bron", now=t + 0.2) == "motor (PID 5E)"


def test_fuel_cut_in_overrun_is_zero():
    bus, d, t = _fuel_bus(speed=80, lambda_s1=1.95)
    bus.publish("maf", 8.0, "g/s", "obd", t=t + 0.1)
    assert bus.fresh("afgeleid.verbruik_lh", now=t + 0.2) == 0.0


def test_fuel_l100_is_unknown_when_standing():
    bus, d, t = _fuel_bus(speed=0, lambda_s1=1.0)
    bus.publish("maf", 3.0, "g/s", "obd", t=t + 0.1)
    assert bus.fresh("afgeleid.verbruik_lh", now=t + 0.2) is not None
    assert bus.fresh("afgeleid.verbruik_l100", now=t + 0.2) is None


def test_fuel_without_lambda_is_labelled_as_assumption_and_diesel_without_lambda_is_unknown():
    bus, d, t = _fuel_bus(speed=60, engine_type="benzine")
    bus.publish("maf", 10.0, "g/s", "obd", t=t + 0.1)
    assert "aangenomen" in bus.fresh("afgeleid.verbruik_bron", now=t + 0.2)
    bus2, d2, t2 = _fuel_bus(speed=60, engine_type="diesel")
    bus2.publish("maf", 10.0, "g/s", "obd", t=t2 + 0.1)
    assert bus2.fresh("afgeleid.verbruik_lh", now=t2 + 0.2) is None


def test_fuel_unknown_without_any_air_or_fuel_signal():
    bus, d, t = _fuel_bus(speed=60)
    bus.publish("coolant_temp", 90, "", "obd", t=t + 0.1)
    assert bus.get("afgeleid.verbruik_lh") is None


# ---------------------------------------------------------------- power / lambda / small ones
def test_power_from_torque_percentage_and_reference():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("torque_ref", 400, "N·m", "obd", t=T0)
    bus.publish("torque_actual", 50, "%", "obd", t=T0 + 0.1)
    bus.publish("rpm", 3000, "", "obd", t=T0 + 0.2)
    kw = bus.fresh("afgeleid.vermogen_kw", now=T0 + 0.3)
    assert kw == pytest.approx(0.5 * 400 * 3000 * 2 * math.pi / 60 / 1000, abs=0.2)
    bus.publish("friction_torque", 10, "%", "obd", t=T0 + 0.25)
    bus.publish("rpm", 3000, "", "obd", t=T0 + 0.3)
    assert bus.fresh("afgeleid.vermogen_kw", now=T0 + 0.4) == pytest.approx(0.4 * 400 * 3000 * 2 * math.pi / 60 / 1000, abs=0.2)


def test_power_is_unknown_without_reference_torque():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("torque_actual", 50, "%", "obd", t=T0)
    bus.publish("rpm", 3000, "", "obd", t=T0 + 0.1)
    assert bus.get("afgeleid.vermogen_kw") is None


def test_lambda_measured_then_commanded():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("lambda_commanded", 0.9, "", "obd", t=T0)
    assert bus.fresh("afgeleid.lambda", now=T0 + 0.1) == 0.9
    assert bus.fresh("afgeleid.lambda_bron", now=T0 + 0.1) == "gevraagd"
    bus.publish("lambda_s1", 0.97, "", "obd", t=T0 + 0.2)
    assert bus.fresh("afgeleid.lambda", now=T0 + 0.3) == 0.97
    assert bus.fresh("afgeleid.lambda_bron", now=T0 + 0.3) == "gemeten"


def test_accu_pedal_reverse_and_engine_running_fallbacks():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    bus.publish("systeem.accu", 12.3, "V", "systeem", t=T0)
    assert bus.fresh("afgeleid.accu", now=T0 + 0.1) == 12.3
    bus.publish("ecu_voltage", 14.2, "V", "obd", t=T0 + 0.2)
    assert bus.fresh("afgeleid.accu", now=T0 + 0.3) == 14.2
    bus.publish("pedal_rel", 33, "%", "obd", t=T0)
    assert bus.fresh("afgeleid.gaspedaal", now=T0 + 0.1) == 33
    bus.publish("dbc.ENGINE_1.ACCEL_PEDAL", 41.2, "%", "dbc", t=T0 + 0.2)
    assert bus.fresh("afgeleid.gaspedaal", now=T0 + 0.3) == 41.2
    assert bus.fresh("afgeleid.achteruit", now=T0) is None             # nothing known: unknown
    bus.publish("dbc.ENGINE_1.REVERSE", 1, "", "dbc", t=T0)
    assert bus.fresh("afgeleid.achteruit", now=T0 + 0.1) is True
    bus.publish("geleerd.achteruit", 0, "", "geleerd", t=T0 + 0.2)     # the user's learned signal wins
    assert bus.fresh("afgeleid.achteruit", now=T0 + 0.3) is False
    bus.publish("rpm", 800, "", "obd", t=T0)
    assert bus.fresh("afgeleid.motor_draait", now=T0 + 0.1) is True
    bus.publish("rpm", 0, "", "obd", t=T0 + 1)
    assert bus.fresh("afgeleid.motor_draait", now=T0 + 1.1) is False


# ---------------------------------------------------------------- knock (indirect)
def _load_cruise(car, dur, **kw):
    car.run([Seg(dur=dur, accel=0.0, pedal=75, load=82.0, force_gear=4, **kw)])


def _hot_start(car):
    car.run([Seg(dur=14, accel=2.2, pedal=70, load=82.0, force_gear=4)])


def test_knock_is_zero_when_timing_is_normal_under_load():
    bus, d, car = make()
    car.speed = 90
    _load_cruise(car, 30)
    ind = car.get("afgeleid.klop_indicatie")
    assert ind == 0.0


def test_knock_indicator_rises_when_timing_is_pulled_under_load_and_is_labelled_indirect():
    bus, d, car = make()
    car.speed = 90
    _load_cruise(car, 30)                                   # learn the normal advance for this operating point
    _load_cruise(car, 4, advance_offset=-7.0)
    ind = car.get("afgeleid.klop_indicatie")
    assert ind is not None and ind >= 0.9
    assert car.get("afgeleid.ontsteking_terugname") >= 6.0
    lab = bus.get("afgeleid.klop_indicatie").label.lower()
    assert "indirect" in lab


def test_knock_is_not_assessed_without_load_and_without_a_baseline():
    bus, d, car = make()
    car.speed = 90
    car.run([Seg(dur=10, accel=0, pedal=10, load=25.0, force_gear=5, advance_offset=-9)])
    assert car.get("afgeleid.klop_indicatie") is None            # light load: not assessable
    bus2, d2, car2 = make()
    car2.speed = 90
    car2.run([Seg(dur=1.5, accel=0, pedal=75, load=82.0, force_gear=4, advance_offset=-9)])
    assert bus2.fresh("afgeleid.klop_indicatie") is None            # no baseline yet: unknown, not 'fine'


def test_gear_shift_retard_is_not_reported_as_knock():
    bus, d, car = make(a4=True)
    knock = Rec(bus, "afgeleid.klop_indicatie")
    car.speed = 90
    _load_cruise(car, 30)
    for g in (5, 4, 5, 4):                                   # shifts with torque intervention (-7 deg for 0.5 s)
        car.run([Seg(dur=3, accel=0, pedal=75, load=82.0, force_gear=g)])
    high = [v for _, v in knock.vals if v is not None and v >= 0.3]
    assert high == []


def test_lasting_retard_never_drifts_back_to_calm():
    """Review finding: after ~30 s the baseline followed the retard down and the cockpit showed a green 0 %."""
    bus, d, car = make()
    car.speed = 90
    _load_cruise(car, 30)
    _load_cruise(car, 45, advance_offset=-4.0)
    assert car.get("afgeleid.klop_indicatie") is None                  # unknown, never 0.0 ("rustig")
    drop = car.get("afgeleid.ontsteking_terugname")
    assert drop is not None and drop >= 2.5                            # still compared with the earlier normal level
    sig = bus.get("afgeleid.klop_indicatie")
    assert "langdurig" in sig.label
    _load_cruise(car, 45, advance_offset=-4.0)                         # and it stays that way
    assert car.get("afgeleid.klop_indicatie") is None
    _load_cruise(car, 30)                                              # back at the old advance: normal again
    assert car.get("afgeleid.ontsteking_terugname") in (None, 0.0) or car.get("afgeleid.ontsteking_terugname") < 1.0


# ---------------------------------------------------------------- robustness
def test_garbage_values_do_not_raise_or_publish_numbers():
    bus = SignalBus()
    d = DerivedSignals(bus); d.start()
    for k in ("speed", "rpm", "map", "baro", "maf", "timing_advance", "gear_ratio", "torque_actual"):
        bus.publish(k, "x", "", "obd", t=T0)
        bus.publish(k, None, "", "obd", t=T0 + 0.1)
        bus.publish(k, float("nan"), "", "obd", t=T0 + 0.2)
    assert bus.fresh("afgeleid.versnelling", now=T0 + 0.3) is None
    assert bus.fresh("afgeleid.boost_kpa", now=T0 + 0.3) is None


def test_stop_unsubscribes():
    bus, d, car = make()
    d.stop()
    car.run([accelerate(60, 2.0, 40)])
    assert bus.get("afgeleid.versnelling_ms2") is None


def test_published_list_matches_what_a_rich_stream_publishes():
    bus, d, car = make(a4=True, fuel_pid=True)
    bus.publish("torque_ref", 400, "N·m", "obd", t=T0)
    car.run([Seg(dur=2, accel=0, pedal=0, engine_on=True), accelerate(100, 2.0, 50), cruise(10)])
    bus.publish("torque_actual", 40, "%", "obd", t=car.t)
    bus.publish("rpm", 2500, "", "obd", t=car.t + 0.01)
    bus.publish("dbc.ENGINE_1.REVERSE", 0, "", "dbc", t=car.t)
    bus.publish("geleerd.achteruit", 0, "", "geleerd", t=car.t)
    seen = {k.split(".", 1)[1] for k in bus.snapshot() if k.startswith("afgeleid.")}
    missing = set(DerivedSignals.PUBLISHED) - seen
    assert missing <= {"klop_indicatie", "ontsteking_terugname"} or not missing
    assert not (seen - set(DerivedSignals.PUBLISHED)), seen - set(DerivedSignals.PUBLISHED)
