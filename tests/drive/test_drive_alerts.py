from __future__ import annotations

from drive_helpers import Seg, SimCar

from autocan.session.derived import DerivedSignals, ALIASES  # noqa: F401
from autocan.session.drive import AlertMonitor, TripRecorder
from autocan.session.signals import SignalBus


class Rig:
    def __init__(self, enabled=True, **kw):
        self.bus = SignalBus()
        self.sent = []
        self.on = enabled
        self.car = SimCar(self.bus, **kw)
        self.mon = AlertMonitor(self.bus, lambda k, d: self.sent.append((k, d)), lambda: self.on, clock=lambda: self.car.t)

    def run(self, segs):
        for s in segs:
            for _ in range(int(s.dur / 0.25)):
                self.car.step(s)
                if int(self.car.t * 4) % 4 == 0:
                    self.mon.tick(self.car.t)


def test_overheating_alert_fires_without_a_trip_and_clears():
    r = Rig(coolant=118.0, hold_coolant=True)
    r.car.speed = 80
    r.run([Seg(dur=12, accel=0, pedal=30, load=40.0, force_gear=4)])
    fired = [d for k, d in r.sent if k == "alert" and d["state"] == "actief"]
    assert len(fired) == 1
    a = fired[0]
    assert a["kind"] == "oververhitting" and a["severity"] == "ernstig"
    assert "afkoelen" in a["advice_nl"]
    assert r.mon.active()[0]["kind"] == "oververhitting"
    r.car.coolant = 90.0
    r.run([Seg(dur=10, accel=0, pedal=30, load=40.0, force_gear=4)])
    assert r.mon.active() == []
    assert [d["state"] for k, d in r.sent] == ["actief", "voorbij"]


def test_low_voltage_alert_needs_the_engine_running():
    r = Rig(volts=11.7)
    r.run([Seg(dur=15, accel=0, pedal=0, engine_on=False, volts=11.7)])         # engine off: a low battery is normal news
    assert r.sent == []
    r.car.speed = 50
    r.run([Seg(dur=14, accel=0, pedal=25, load=30.0, force_gear=4)])
    assert [d["kind"] for k, d in r.sent] == ["lage_laadspanning"]
    assert r.sent[0][1]["severity"] == "ernstig"


def test_nothing_fires_for_a_normal_drive_and_disabled_monitor_is_silent():
    r = Rig()
    r.car.speed = 80
    r.run([Seg(dur=60, accel=0, pedal=25, load=35.0, force_gear=5)])
    assert r.sent == []
    r2 = Rig(enabled=False, coolant=120.0, hold_coolant=True)
    r2.car.speed = 80
    r2.run([Seg(dur=15, accel=0, pedal=25, load=35.0, force_gear=5)])
    assert r2.sent == []


def test_broken_listener_does_not_stop_the_monitor():
    bus = SignalBus()
    calls = []

    def bad(kind, data):
        calls.append(kind)
        raise RuntimeError("listener bug")

    car = SimCar(bus, coolant=116.0, hold_coolant=True)
    mon = AlertMonitor(bus, bad, clock=lambda: car.t)
    car.speed = 60
    for _ in range(80):
        car.step(Seg(dur=1, accel=0, pedal=20, load=30.0, force_gear=4))
        mon.tick(car.t)
    assert calls                                    # fired, raised, and the monitor kept going


async def test_alert_ticker_cancels_cleanly():
    mon = AlertMonitor(SignalBus(), lambda *_: None)
    mon.start_ticker()
    await mon.close()
    assert mon._task is None
