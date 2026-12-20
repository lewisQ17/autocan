from __future__ import annotations

import pytest
from drive_helpers import T0

from autocan.session.drive import PerfTimers, QUARTER_MILE_M
from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus


class Run:
    """Feed a speed profile (function of time since t0, km/h) at `hz` samples per second, like a fast OBD poll."""
    def __init__(self, pt: PerfTimers, bus: SignalBus, hz: float = 10.0, quantise: bool = True):
        self.pt, self.bus, self.dt, self.q = pt, bus, 1.0 / hz, quantise
        self.t = T0

    def feed(self, profile, dur: float) -> None:
        n = int(round(dur / self.dt))
        for i in range(n + 1):
            v = profile(i * self.dt)
            self.bus.publish("speed", round(v) if self.q else v, "km/u", "obd", "", self.t + i * self.dt)
        self.t += n * self.dt + self.dt


def const_accel(a_ms2: float, v0: float = 0.0):
    return lambda t: v0 + a_ms2 * 3.6 * t


def test_zero_to_hundred_is_interpolated_between_samples():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 0.0, 2.0)                                       # standing still: arms the start
    a = 100 / 3.6 / 5.0                                             # exactly 5.0 s to 100 km/h (a = 5.556 m/s2)
    r.feed(const_accel(a), 7.0)
    res = pt.results()
    assert len(res) == 1
    # the clock starts when the speed leaves 1 km/h (0.18 s at this acceleration): 5.0 - 0.18
    assert res[0]["kind"] == "0-100"
    assert res[0]["seconds"] == pytest.approx(5.0 - 1.0 / 3.6 / a, abs=0.02)
    assert res[0]["resolution_s"] == pytest.approx(0.1, abs=0.01)
    assert res[0]["date"].startswith("20")
    assert res[0]["distance_m"] == pytest.approx(0.5 * a * 5.0 ** 2, rel=0.03)
    assert pt.status()["armed"] == []                                # one-shot


def test_zero_to_hundred_with_whole_kmh_samples_stays_within_the_sampling_error():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    r = Run(pt, bus, hz=8, quantise=True)
    r.feed(lambda t: 0.0, 1.0)
    a = 100 / 3.6 / 6.0
    r.feed(const_accel(a), 8.0)
    res = pt.results()[0]
    assert res["seconds"] == pytest.approx(6.0, abs=0.35)
    assert "resolution_s" in res


def test_slow_polling_is_reported_as_inaccurate():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    r = Run(pt, bus, hz=2, quantise=True)
    r.feed(lambda t: 0.0, 2.0)
    r.feed(const_accel(100 / 3.6 / 7.0), 9.0)
    res = pt.results()[0]
    assert res["resolution_s"] >= 0.5
    assert "Let op" in res["note_nl"] and "snelheid en toerental" in res["note_nl"]


def test_does_not_start_unless_the_car_stood_still_after_arming():
    bus = SignalBus()
    pt = PerfTimers(bus)
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 30.0 + 20 * t, 4.0)                              # already rolling
    pt.arm("0-100")
    r.feed(lambda t: 50.0 + 20 * t, 4.0)
    assert pt.results() == []
    assert pt.status()["armed"][0]["phase"] == "wacht"
    assert "stil" in pt.status()["armed"][0]["uitleg_nl"].lower()


def test_run_is_aborted_when_the_driver_lifts():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 0.0, 1.5)
    r.feed(lambda t: 40 * t if t < 2.0 else 80 - 15 * (t - 2.0), 5.0)
    assert pt.results() == []
    assert "losgelaten" in pt.status()["last_abort"]["0-100"]
    assert pt.status()["armed"][0]["phase"] == "wacht"                # re-armed, waiting for a standstill again


def test_missing_data_aborts_a_run():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 0.0, 1.0)
    r.feed(const_accel(3.0), 2.0)
    bus.publish("speed", 85.0, "km/u", "obd", "", r.t + 5.0)          # 5 s hole
    assert pt.results() == []
    assert "geen snelheid" in pt.status()["last_abort"]["0-100"]


def test_80_to_120():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("80-120")
    r = Run(pt, bus, hz=10, quantise=False)
    a = 40 / 3.6 / 4.0                                                # 4.0 s from 80 to 120
    r.feed(lambda t: 60 + 3.6 * a * t if 60 + 3.6 * a * t < 80 else 80 + 3.6 * a * (t - 20 / 3.6 / a), 9.0)
    res = pt.results()
    assert len(res) == 1 and res[0]["kind"] == "80-120"
    assert res[0]["seconds"] == pytest.approx(4.0, abs=0.03)
    assert res[0]["speed_kmh"] == 120.0


def test_80_to_120_aborts_when_speed_falls_back():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("80-120")
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 70 + 8 * t if t < 3 else 94 - 10 * (t - 3), 6.0)
    assert pt.results() == []
    assert "80-120" in pt.status()["last_abort"]


def test_100_to_0_with_braking_distance():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("100-0")
    r = Run(pt, bus, hz=20, quantise=False)
    d = 9.0                                                           # m/s2
    t_stop = 100 / 3.6 / d
    r.feed(lambda t: 120.0 if t < 1 else max(0.0, 120 - 3.6 * d * (t - 1)), 1 + 120 / 3.6 / d + 1)
    res = pt.results()
    assert len(res) == 1
    expected_t = 100 / 3.6 / d
    assert res[0]["seconds"] == pytest.approx(expected_t, abs=0.1)
    assert res[0]["distance_m"] == pytest.approx((100 / 3.6) ** 2 / (2 * d), rel=0.08)
    assert "Remweg" in res[0]["note_nl"]


def test_quarter_mile_time_and_trap_speed():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("kwartmijl")
    r = Run(pt, bus, hz=20, quantise=False)
    r.feed(lambda t: 0.0, 1.0)
    a = 5.0                                                           # constant 5 m/s2
    r.feed(const_accel(a), 14.0)
    res = pt.results()[0]
    t_exact = (2 * QUARTER_MILE_M / a) ** 0.5                         # 12.67 s
    assert res["seconds"] == pytest.approx(t_exact - 1.0 / 3.6 / a, abs=0.08)
    assert res["speed_kmh"] == pytest.approx(a * t_exact * 3.6, abs=2.5)
    assert res["distance_m"] == pytest.approx(QUARTER_MILE_M, abs=0.1)
    assert "Eindsnelheid" in res["note_nl"]


def test_arm_all_runs_several_timers_from_one_pull():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("alle")
    r = Run(pt, bus, hz=20, quantise=False)
    r.feed(lambda t: 0.0, 1.0)
    r.feed(const_accel(4.0), 16.0)
    kinds = {x["kind"] for x in pt.results()}
    assert {"0-100", "80-120", "kwartmijl"} <= kinds


def test_results_are_persisted_and_clearable(tmp_path):
    bus = SignalBus()
    path = tmp_path / "perf.json"
    pt = PerfTimers(bus, path)
    pt.arm("0-100")
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 0.0, 1.0)
    r.feed(const_accel(4.0), 9.0)
    assert path.exists()
    pt2 = PerfTimers(SignalBus(), path)
    assert pt2.results()[0]["seconds"] == pt.results()[0]["seconds"]
    pt2.clear_results()
    assert PerfTimers(SignalBus(), path).results() == []


def test_corrupt_store_is_ignored(tmp_path):
    p = tmp_path / "perf.json"
    p.write_text("{not json")
    assert PerfTimers(SignalBus(), p).results() == []


def test_arm_validation_and_hint():
    pt = PerfTimers(SignalBus())
    with pytest.raises(BadRequest):
        pt.arm("0-200")
    h = pt.polling_hint()
    assert h["pids"] == [0x0D, 0x0C] and h["interval_ms"] <= 100
    assert "afgesloten terrein" in pt.status()["warning_nl"]
    pt.arm("0-100")
    assert pt.disarm("0-100")["armed"] == []


def test_noise_and_garbage_speed_do_not_raise():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("alle")
    for i, v in enumerate(["x", None, float("nan"), 5, 3, -2, 1e9]):
        bus.publish("speed", v, "km/u", "obd", "", T0 + i * 0.1)
    assert pt.results() == []


def test_emits_status_updates():
    seen = []
    bus = SignalBus()
    pt = PerfTimers(bus, emit=lambda k, d: seen.append(k))
    pt.arm("0-100")
    r = Run(pt, bus, hz=10, quantise=False)
    r.feed(lambda t: 0.0, 1.0)
    r.feed(const_accel(4.0), 9.0)
    assert seen.count("perf") >= 2
