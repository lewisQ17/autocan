from __future__ import annotations

import json
import time

import pytest
from drive_helpers import STEP, T0, Seg, SimCar, accelerate, brake, cruise

from autocan.session.derived import DerivedSignals
from autocan.session.drive import TripRecorder
from autocan.session.errors import BadRequest, NotFound
from autocan.session.signals import SignalBus


class Rig:
    def __init__(self, tmp_path, auto=True, price=None, **car_kw):
        self.bus = SignalBus()
        self.derived = DerivedSignals(self.bus)
        self.derived.start()
        self.emitted: list[tuple[str, object]] = []
        self.auto_on = auto
        self.car = SimCar(self.bus, **car_kw)
        self.dir = tmp_path / "trips"
        self.rec = TripRecorder(self.bus, self.dir, lambda k, d: self.emitted.append((k, d)), lambda: self.auto_on,
                                clock=lambda: self.car.t, fuel_price=(lambda: price) if price else None)
        self.car.rec = self.rec

    def events(self):
        return [d for k, d in self.emitted if k == "trip_event"]

    def kinds(self, meta=None):
        return {e["kind"] for e in self.events()}


def finish(rig):
    meta = rig.rec.stop()
    assert meta is not None
    return rig.rec.get(meta["id"])


# ------------------------------------------------------------------------------------------------ scenarios
def warmup_trip(tmp_path, **kw):
    rig = Rig(tmp_path, auto=False, coolant=25.0, **kw)
    rig.rec.start()
    rig.car.run([Seg(dur=20, accel=0, pedal=0), Seg(dur=9, accel=1.8, pedal=85, load=85.0),
                 cruise(70, 25), brake(60), Seg(dur=10, accel=0, pedal=0)])
    return rig, finish(rig)


def hard_trip(tmp_path, **kw):
    rig = Rig(tmp_path, auto=False, coolant=88.0, hold_coolant=True, **kw)
    rig.rec.start()
    c = rig.car
    c.run([Seg(dur=3, accel=0, pedal=0)])
    c.run([Seg(dur=7, accel=3.9, pedal=100, load=95.0)])                        # hard pull
    c.run([Seg(dur=4, accel=-4.5, pedal=0, load=8.0)])                          # hard braking
    c.run([Seg(dur=6, accel=2.0, pedal=70, load=85.0)])
    c.speed = 40
    c.run([Seg(dur=6, accel=3.0, pedal=100, load=95.0, force_gear=2)])          # screams in 2nd: >6000 rpm
    c.speed = 60
    c.run([Seg(dur=6, accel=0, pedal=70, load=82.0, force_gear=7)])             # lugging: 1270 rpm at 80 % load
    c.speed = 90
    c.run([Seg(dur=30, accel=0, pedal=75, load=82.0, force_gear=4)])            # learn normal ignition
    c.run([Seg(dur=4, accel=0, pedal=75, load=82.0, force_gear=4, advance_offset=-8.0)])  # pulled timing
    c.run([Seg(dur=4, accel=0, pedal=75, load=82.0, force_gear=4)])
    c.speed = 140
    c.run([Seg(dur=40, accel=0, pedal=45, load=60.0, force_gear=7)])
    c.run([brake(140, 4.0)])
    c.run([Seg(dur=5, accel=0, pedal=0)])
    return rig, finish(rig)


def eco_trip(tmp_path, **kw):
    rig = Rig(tmp_path, auto=False, coolant=90.0, hold_coolant=True, **kw)
    rig.rec.start()
    c = rig.car
    c.run([Seg(dur=4, accel=0, pedal=0)])
    c.run([Seg(dur=34, accel=0.7, pedal=22, load=30.0)])
    c.run([cruise(200, 18)])
    c.run([Seg(dur=34, accel=-0.7, pedal=0, load=8.0), Seg(dur=6, accel=0, pedal=0)])
    return rig, finish(rig)


# ------------------------------------------------------------------------------------------------ events
def test_warmup_trip_flags_cold_engine_load_with_concrete_dutch_advice(tmp_path):
    rig, trip = warmup_trip(tmp_path)
    ev = [e for e in trip["events"] if e["kind"] == "koud_hard"]
    assert ev, trip["events"]
    e = ev[0]
    assert e["title_nl"] == "Koude motor te hard belast"
    assert "°C" in e["advice_nl"] and "80 °C" in e["advice_nl"] and "3000 tpm" in e["advice_nl"]
    assert e["severity"] in ("info", "let op", "ernstig")
    assert {"t", "kind", "severity", "title_nl", "advice_nl", "values"} <= set(e)
    assert e["values"]["coolant"] < 60
    # cold share: the coolant started at 25 degC and warms 0.3 degC/s, so most of the trip was below 70 degC
    s = trip["summary"]
    assert s["cold"]["share"] is not None and s["cold"]["share"] > 0.5
    assert any(e["kind"] == "koude_rit" for e in trip["events"]) or s["duration_s"] > 15 * 60
    # emitted live too
    assert any(d["kind"] == "koud_hard" and d["trip_id"] == trip["id"] for d in rig.events())


def test_hard_trip_collects_the_expected_events(tmp_path):
    rig, trip = hard_trip(tmp_path)
    kinds = {e["kind"] for e in trip["events"]}
    assert {"hard_optrekken", "hard_remmen", "overtoeren", "lugging", "klop_mogelijk", "hoge_snelheid"} <= kinds, kinds
    for e in trip["events"]:
        assert e["title_nl"] and e["severity"] in ("info", "let op", "ernstig")
        if e["kind"] != "hoge_snelheid":
            assert e["advice_nl"]
    knock = next(e for e in trip["events"] if e["kind"] == "klop_mogelijk")
    assert "indirect" in knock["title_nl"].lower() and "indirect" in knock["advice_nl"].lower()
    assert "klop" not in {e["kind"] for e in trip["events"] if e["kind"].startswith("klop") and e["kind"] != "klop_mogelijk"}
    # no duplicate flood: the cooldown keeps each kind rare
    counts = trip["summary"]["events"]
    assert counts["overtoeren"] <= 2 and counts["hard_remmen"] <= 3


def test_eco_trip_has_no_events_and_a_high_score(tmp_path):
    rig, trip = eco_trip(tmp_path)
    assert trip["events"] == []
    sc = trip["summary"]["score"]
    assert sc["totaal"] >= 85
    assert sc["onderdelen"]["rustig"]["score"] >= 95
    assert sc["onderdelen"]["motor_zorg"]["score"] == 100


def test_hard_trip_scores_lower_than_eco_and_explains_why(tmp_path):
    _, hard = hard_trip(tmp_path / "a")
    _, eco = eco_trip(tmp_path / "b")
    sh, se = hard["summary"]["score"], eco["summary"]["score"]
    assert sh["totaal"] < se["totaal"] - 15
    for name in ("rustig", "motor_zorg", "zuinig"):
        part = sh["onderdelen"][name]
        assert 0 <= part["score"] <= 100
        assert part["uitleg_nl"]
    assert sh["onderdelen"]["rustig"]["aftrek"]
    assert any("hard remmen" in a["reden"] for a in sh["onderdelen"]["rustig"]["aftrek"])
    assert any("overtoeren" in a["reden"] for a in sh["onderdelen"]["motor_zorg"]["aftrek"])
    assert sh["gewichten"] == {"rustig": 0.35, "motor_zorg": 0.40, "zuinig": 0.25}
    assert "richtlijn" in sh["uitleg_nl"].lower()
    tips = hard["summary"]["tips"]
    assert 1 <= len(tips) <= 5 and all(isinstance(t, str) and t for t in tips)


def test_events_for_low_voltage_overheating_trim_boost_and_idle(tmp_path):
    rig = Rig(tmp_path, auto=False, coolant=90.0, hold_coolant=True, volts=11.8, stft=16.0, ltft=12.0)
    rig.rec.start()
    c = rig.car
    c.speed = 60
    c.run([Seg(dur=40, accel=0, pedal=30, load=40.0, force_gear=4)])
    c.coolant = 118.0
    c.run([Seg(dur=10, accel=0, pedal=30, load=40.0, force_gear=4)])
    c.coolant = 90.0
    c.run([Seg(dur=6, accel=0, pedal=95, load=40.0, force_gear=3)])             # full pedal, MAP only ~100 kPa
    c.volts = 14.1
    c.speed = 0
    c.run([Seg(dur=200, accel=0, pedal=0, load=15.0)])
    trip = finish(rig)
    by = {}
    for e in trip["events"]:
        by.setdefault(e["kind"], []).append(e)
    assert by["lage_laadspanning"][0]["severity"] == "ernstig"
    assert "11,8 V" in by["lage_laadspanning"][0]["advice_nl"]
    assert by["oververhitting"][0]["severity"] == "ernstig"
    assert "afkoelen" in by["oververhitting"][0]["advice_nl"]
    assert by["brandstofcorrectie"][0]["severity"] == "ernstig"
    assert "weinig_turbodruk" in by
    assert "lang_stationair" in by
    assert "min" in by["lang_stationair"][0]["advice_nl"]


def test_low_voltage_warning_is_only_let_op_and_mentions_smart_alternators(tmp_path):
    rig = Rig(tmp_path, auto=False, volts=12.5)
    rig.rec.start()
    rig.car.speed = 60
    rig.car.run([Seg(dur=45, accel=0, pedal=25, load=35.0, force_gear=4)])
    trip = finish(rig)
    e = next(x for x in trip["events"] if x["kind"] == "lage_laadspanning")
    assert e["severity"] == "let op"
    assert "slimme dynamo" in e["advice_nl"]


# ------------------------------------------------------------------------------------------------ fuel
def test_fuel_estimate_is_labelled_and_has_cost_option(tmp_path):
    rig, trip = eco_trip(tmp_path, price=1.8)
    f = trip["summary"]["fuel"]
    assert f["label"] == "schatting"
    assert f["dekking"] >= 0.9
    assert 3.0 < f["l100"] < 12.0
    assert f["liters"] == pytest.approx(f["l100"] * trip["summary"]["distance_km"] / 100.0, rel=0.05)
    assert f["kosten_eur"] == pytest.approx(f["liters"] * 1.8, abs=0.02)
    assert "schatting" in f["uitleg_nl"].lower()
    assert "luchtmassa" in f["bron"]


def test_no_fuel_signals_means_unknown_fuel_and_a_limited_economy_score(tmp_path):
    rig, trip = eco_trip(tmp_path, maf=False, lam=False)
    s = trip["summary"]
    assert s["fuel"] is None
    z = s["score"]["onderdelen"]["zuinig"]
    assert z["beperkt"] is True
    assert "Geen verbruiksmeting" in z["uitleg_nl"]


def test_cost_is_none_without_a_price(tmp_path):
    rig, trip = eco_trip(tmp_path)
    assert trip["summary"]["fuel"]["kosten_eur"] is None


def test_idle_share_is_measured(tmp_path):
    rig = Rig(tmp_path, auto=False, coolant=90.0, hold_coolant=True)
    rig.rec.start()
    c = rig.car
    c.run([Seg(dur=60, accel=0, pedal=0, load=15.0)])
    c.run([Seg(dur=20, accel=1.0, pedal=30, load=40.0), cruise(20)])
    trip = finish(rig)
    share = trip["summary"]["idle"]["share"]
    assert 0.45 < share < 0.65


# ------------------------------------------------------------------------------------------------ short trips
def test_too_short_for_a_score(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.rec.start()
    rig.car.run([Seg(dur=10, accel=0.0, pedal=0)])
    trip = finish(rig)
    assert trip["summary"]["score"]["totaal"] is None
    assert "Te kort" in trip["summary"]["score"]["uitleg_nl"]


# ------------------------------------------------------------------------------------------------ auto start / stop
def test_auto_start_when_moving_and_setting_on(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.car.run([Seg(dur=5, accel=0, pedal=0)])
    assert rig.rec.status()["running"] is False
    rig.car.run([Seg(dur=6, accel=1.5, pedal=40)])
    st = rig.rec.status()
    assert st["running"] is True and st["reason"] == "auto"
    assert st["distance_km"] > 0


def test_no_auto_start_when_setting_off(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.car.run([Seg(dur=10, accel=2.0, pedal=50)])
    assert rig.rec.status()["running"] is False


def test_auto_stop_after_120s_engine_off(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(10)])
    assert rig.rec.status()["running"]
    rig.car.run([Seg(dur=100, accel=-3, pedal=0, engine_on=False)])
    assert rig.rec.status()["running"]                     # 100 s < 120 s: stop-start at a long red light
    rig.car.run([Seg(dur=30, accel=0, pedal=0, engine_on=False)])
    assert rig.rec.status()["running"] is False
    trips = rig.rec.list()
    assert len(trips) == 1 and trips[0]["stop_reason"] == "motor uit"


def test_auto_stop_after_120s_without_data(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(10)])
    t = rig.car.t
    rig.rec.tick(t + 60)
    assert rig.rec.status()["running"]
    rig.rec.tick(t + 130)
    assert rig.rec.status()["running"] is False
    assert rig.rec.list()[0]["stop_reason"] == "geen data"


def test_manual_stop_does_not_restart_until_the_car_has_stood_still(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(5)])
    assert rig.rec.status()["running"]
    assert rig.rec.stop() is not None
    rig.car.run([cruise(10)])
    assert rig.rec.status()["running"] is False
    rig.car.run([brake(rig.car.speed, 3.0), Seg(dur=3, accel=0, pedal=0)])
    rig.car.run([Seg(dur=6, accel=2.0, pedal=50)])
    assert rig.rec.status()["running"] is True


def test_start_is_idempotent_and_stop_without_trip_is_none(tmp_path):
    rig = Rig(tmp_path, auto=False)
    assert rig.rec.stop() is None
    a = rig.rec.start()
    b = rig.rec.start()
    assert a["id"] == b["id"]


# ------------------------------------------------------------------------------------------------ storage
def test_store_list_get_delete(tmp_path):
    rig, trip = eco_trip(tmp_path)
    assert trip["samples"] and set(trip["samples"][5]) >= {"t", "v", "n"}
    assert len(trip["samples"]) >= 200 * 2 * 0.9                  # 2 Hz
    lst = rig.rec.list()
    assert len(lst) == 1 and lst[0]["id"] == trip["id"] and "samples" not in lst[0]
    assert lst[0]["summary"]["distance_km"] > 3
    rig.rec.delete(trip["id"])
    assert rig.rec.list() == []
    with pytest.raises(NotFound):
        rig.rec.get(trip["id"])
    with pytest.raises(NotFound):
        rig.rec.delete(trip["id"])


def test_ids_are_validated_against_path_traversal(tmp_path):
    rig = Rig(tmp_path, auto=False)
    for bad in ("../x", "..", "20240101-000000/../../etc", "a", "", None, 5):
        with pytest.raises(BadRequest):
            rig.rec.get(bad)  # type: ignore[arg-type]
        with pytest.raises(BadRequest):
            rig.rec.delete(bad)  # type: ignore[arg-type]


def test_running_trip_cannot_be_deleted(tmp_path):
    rig = Rig(tmp_path, auto=False)
    st = rig.rec.start()
    with pytest.raises(BadRequest):
        rig.rec.delete(st["id"])


def test_crashed_trip_is_finalised_on_next_start(tmp_path):
    rig = Rig(tmp_path, auto=False, coolant=90.0, hold_coolant=True)
    rig.rec.start()
    rig.car.run([Seg(dur=15, accel=1.5, pedal=40), cruise(90)])          # > 60 s: a checkpoint was written
    tid = rig.rec.status()["id"]
    on_disk = json.loads((rig.dir / f"{tid}.json").read_text())
    assert on_disk["open"] is True
    # "crash": a fresh recorder on the same directory
    rec2 = TripRecorder(SignalBus(), rig.dir, lambda *_: None, lambda: False)
    lst = rec2.list()
    assert len(lst) == 1 and lst[0]["open"] is False
    assert lst[0]["stop_reason"].startswith("onderbroken")
    assert lst[0]["summary"]["distance_km"] > 1


def test_unwritable_store_does_not_crash_recording(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.rec.start()
    rig.car.run([Seg(dur=5, accel=2, pedal=40)])
    import shutil
    shutil.rmtree(rig.dir)
    (tmp_path / "trips").write_text("not a directory")             # the store disappeared and is now a file
    rig.car.run([cruise(70)])                                        # checkpoint attempt fails: logged, recording continues
    assert rig.rec.status()["running"]
    assert rig.rec.status()["save_error"]
    meta = rig.rec.stop()
    assert meta is not None and meta["save_error"]


def test_status_and_emit_while_running(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.rec.start()
    rig.car.run([Seg(dur=12, accel=1.5, pedal=40)])
    st = rig.rec.status()
    assert st["running"] and st["duration_s"] > 10 and st["id"]
    assert any(k == "trip" for k, _ in rig.emitted)


async def test_ticker_task_cancels_cleanly(tmp_path):
    bus = SignalBus()
    rec = TripRecorder(bus, tmp_path / "t", lambda *_: None, lambda: False)
    rec.start_ticker()
    rec.start()
    bus.publish("speed", 30, "km/u", "obd")
    bus.publish("rpm", 1800, "tpm", "obd")
    import asyncio
    await asyncio.sleep(1.2)
    assert rec.status()["running"]
    await rec.close()
    assert rec.status()["running"] is False
    assert len(rec.list()) == 1
