"""Trip rules per kind of car (v3.2, "not Alfa-centred"): the petrol rules (low-speed pre-ignition, rev limit, boost, knock) stay silent on a
diesel, hybrid or electric car; a hybrid whose engine stands still while it drives does not end its trip; a catalogue consumption exists
only for the car it was written for. Simulation only."""
from __future__ import annotations

from drive_helpers import Seg, SimCar, cruise

from autocan.session.drive import TripRecorder
from autocan.session.signals import SignalBus
from autocan.session.derived import DerivedSignals


class Rig:
    def __init__(self, tmp_path, kind=None, reference=None):
        self.bus = SignalBus()
        self.derived = DerivedSignals(self.bus)
        self.derived.start()
        self.emitted: list[tuple[str, object]] = []
        self.car = SimCar(self.bus)
        self.rec = TripRecorder(self.bus, tmp_path / "trips", lambda k, d: self.emitted.append((k, d)), lambda: True,
                                clock=lambda: self.car.t, car_kind=lambda: kind, reference_l100=lambda: reference)
        self.car.rec = self.rec


def _engine_off_after_driving(rig):
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(10)])
    assert rig.rec.status()["running"]
    # the simulated car rolls on for ~24 s with rpm 0 (1 m/s2 drag) and then stands still, rpm 0, for the rest of the 130 s
    rig.car.run([Seg(dur=130, accel=0, pedal=0, engine_on=False)])


def test_a_hybrid_that_drives_on_its_battery_does_not_end_its_trip_while_it_rolls(tmp_path):
    hybrid = Rig(tmp_path / "hybrid", kind="hybride")
    _engine_off_after_driving(hybrid)
    assert hybrid.rec.status()["running"] is True, "rpm 0 while rolling is not 'motor uit'; the clock starts when the car stands still"
    petrol = Rig(tmp_path / "petrol", kind="benzine")
    _engine_off_after_driving(petrol)
    assert petrol.rec.status()["running"] is False and petrol.rec.list()[0]["stop_reason"] == "motor uit"
    unknown = Rig(tmp_path / "unknown", kind=None)
    _engine_off_after_driving(unknown)
    assert unknown.rec.status()["running"] is False, "a car not known to be a hybrid keeps the old rule"


def _kinds(rig):
    return {d["kind"] for k, d in rig.emitted if k == "trip_event"}


def test_petrol_only_rules_are_silent_on_a_diesel_hybrid_or_electric_car(tmp_path):
    def run(kind):
        rig = Rig(tmp_path / (kind or "unknown"), kind=kind)
        rig.car.run([Seg(dur=3, accel=0, pedal=0)])
        rig.car.run([Seg(dur=7, accel=3.9, pedal=100, load=95.0)])
        rig.car.speed = 40
        rig.car.run([Seg(dur=6, accel=3.0, pedal=100, load=95.0, force_gear=2)])        # screams in 2nd: over 6000 rpm
        rig.car.speed = 60
        rig.car.run([Seg(dur=6, accel=0, pedal=70, load=82.0, force_gear=7)])           # lugging: 1270 rpm at 80 % load
        return _kinds(rig)
    petrol = run("benzine")
    assert {"lugging", "overtoeren"} <= petrol, f"the petrol rules still work (otherwise this proves nothing): {petrol}"
    assert {"lugging", "overtoeren"} <= run(None), "a car of unknown kind keeps every rule"
    for kind in ("diesel", "hybride", "elektrisch"):
        assert not ({"lugging", "overtoeren", "weinig_turbodruk", "klop_mogelijk"} & run(kind)), kind


def test_without_a_catalogue_consumption_the_score_says_so_and_does_not_penalise(tmp_path):
    def zuinig(reference):
        rig = Rig(tmp_path / ("ref" if reference else "none"), kind="benzine", reference=reference)
        rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(120)])
        rig.rec.stop()
        full = rig.rec.get(rig.rec.list()[0]["id"])
        return full["summary"]["score"]["onderdelen"]["zuinig"]
    without = zuinig(None)
    assert without["beperkt"] is True
    assert not any("richtwaarde" in a["reden"] for a in without["aftrek"]), "no catalogue consumption, no consumption deduction"
    assert "geen catalogusverbruik" in without["uitleg_nl"] or "Geen verbruiksmeting" in without["uitleg_nl"]
