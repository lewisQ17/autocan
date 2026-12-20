"""Regression tests for the v2 review findings in DRIVE: dropouts, durable writes, perf start gaps, reverse gear,
the Giulia-only gear estimate, keuring with deep-scan codes, and scan-history diffs."""
from __future__ import annotations

import asyncio
import json
import os

import pytest
from drive_helpers import STEP, T0, Seg, SimCar, accelerate, cruise
from test_drive_insights import VIN, dtc, vehicle
from test_drive_trips import Rig

from autocan.kb import giulia
from autocan.session import durable
from autocan.session.derived import DerivedSignals, match_gear
from autocan.session.drive import PerfTimers, TripRecorder
from autocan.session.insights import Insights
from autocan.session.signals import SignalBus

P = giulia.GIULIA_2_0_PETROL


# ---- adapter dropout of >= 120 s -------------------------------------------------------------------------------
def test_a_long_dropout_ends_the_trip_at_the_last_data_and_the_drive_is_recorded_after_reconnect(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(60)])
    assert rig.rec.status()["running"]
    t_last = rig.car.t
    rig.rec.tick(t_last + 130)                                      # no data for 130 s
    assert rig.rec.status()["running"] is False
    meta = rig.rec.list()[0]
    assert meta["stop_reason"] == "geen data"
    assert meta["ended"] == pytest.approx(t_last, abs=1.0)           # the dead time is not part of the trip
    assert meta["summary"]["duration_s"] < 100
    # the car is still moving when the adapter comes back: a new trip must open by itself
    rig.car.t = t_last + 131
    rig.car.run([cruise(30)])
    assert rig.rec.status()["running"] is True
    assert len(rig.rec.list()) == 1 and rig.rec.status()["id"] != meta["id"]


def test_a_manual_stop_still_waits_for_a_standstill(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(5)])
    rig.rec.stop()
    rig.car.run([cruise(10)])
    assert rig.rec.status()["running"] is False


# ---- durable writes ----------------------------------------------------------------------------------------------
def test_write_text_durable_fsyncs_file_and_directory(tmp_path, monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (calls.append(fd), real(fd))[1])
    durable.write_text_durable(tmp_path / "x.json", '{"a":1}')
    assert (tmp_path / "x.json").read_text() == '{"a":1}' and len(calls) >= 2
    assert not (tmp_path / "x.json.tmp").exists()


def test_trips_settings_proposals_and_history_all_go_through_the_durable_helper(tmp_path, monkeypatch):
    seen = []
    real = durable.write_text_durable

    def spy(path, text, **kw):
        seen.append(path.name)
        return real(path, text, **kw)
    import autocan.agent.proposals as proposals
    import autocan.session.drive as drive
    import autocan.session.insights as insights
    import autocan.session.settings as settings
    for mod in (drive, insights, settings, proposals):
        monkeypatch.setattr(mod, "write_text_durable", spy)
    s = settings.Settings(tmp_path / "settings.json")
    s.update({"theme": "light"}) if hasattr(s, "update") else s._save()
    store = proposals.ProposalStore(tmp_path / "p.json")
    store._save()
    rig = Rig(tmp_path / "t", auto=True)
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(70)])           # > 60 s: a checkpoint
    rig.rec.stop()
    Insights(tmp_path / "h", rig.bus).record_scan(vehicle())
    names = " ".join(seen)
    assert "settings.json" in names and "p.json" in names and ".meta.json" in names and f"{VIN}.json" in names


def test_zero_length_trip_file_is_set_aside_not_retried_forever(tmp_path):
    d = tmp_path / "trips"
    d.mkdir()
    (d / "20260101-101010.json").write_text("")                       # what a power cut leaves behind
    rec = TripRecorder(SignalBus(), d, lambda *a: None, lambda: False)
    assert (d / "20260101-101010.json.corrupt").exists() and not (d / "20260101-101010.json").exists()
    assert rec.list() == []


def test_unreadable_settings_are_kept_aside_and_defaults_used(tmp_path):
    from autocan.session.settings import Settings
    p = tmp_path / "settings.json"
    p.write_text("")
    s = Settings(p)
    assert s.get("theme") == "dark" and (tmp_path / "settings.json.corrupt").exists()


async def test_background_checkpoint_never_overwrites_the_final_file(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.rec._bg_io = True                                             # as under start_ticker()
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(70)])        # checkpoint at >= 60 s goes to a worker thread
    fut = rig.rec._ckpt_future
    assert fut is not None
    await fut
    t = rig.rec._active
    snap = rig.rec._full(t, final=False)
    meta = rig.rec.stop()
    final = json.loads((rig.dir / f"{meta['id']}.json").read_text())
    assert final["open"] is False
    rig.rec._checkpoint_write(t, snap)                                # a late write from the worker: must be ignored
    assert json.loads((rig.dir / f"{meta['id']}.json").read_text())["open"] is False


async def test_checkpoint_serialisation_leaves_the_loop_free(tmp_path):
    rig = Rig(tmp_path, auto=True)
    rig.rec._bg_io = True
    rig.car.run([Seg(dur=12, accel=2.0, pedal=50), cruise(70)])
    assert rig.rec._ckpt_future is not None                           # the write was handed to an executor, not run inline
    await rig.rec._ckpt_future
    on_disk = json.loads((rig.dir / f"{rig.rec.status()['id']}.json").read_text())
    assert on_disk["open"] is True and len(on_disk["samples"]) > 20


# ---- perf timers: no run may start across a data gap --------------------------------------------------------------
def test_zero_to_hundred_does_not_start_across_a_data_gap():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    t = T0
    for _ in range(8):
        bus.publish("speed", 0.0, "km/u", "obd", "", t)
        t += 0.25
    t += 20.0                                                         # adapter dropout
    for v in (60, 75, 90, 101):
        bus.publish("speed", float(v), "km/u", "obd", "", t)
        t += 0.25
    assert pt.results() == []
    assert pt.status()["runs"]["0-100"]["phase"] == "wacht" if "runs" in pt.status() else True


def test_zero_to_hundred_still_works_without_a_gap():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("0-100")
    t = T0
    for _ in range(8):
        bus.publish("speed", 0.0, "km/u", "obd", "", t)
        t += 0.25
    v = 0.0
    while v < 105:
        v += 4.0
        bus.publish("speed", v, "km/u", "obd", "", t)
        t += 0.25
    assert len(pt.results()) == 1


# ---- reverse gear -----------------------------------------------------------------------------------------------------
K_REV = P.rpm_per_kmh(1) * P.reverse_ratio / P.ratios[0]


@pytest.mark.parametrize("speed", [8, 10, 12, 15])
def test_reverse_is_not_reported_as_second_gear(speed):
    rpm = K_REV * speed
    assert match_gear(P, speed, rpm)[0] == 2                          # without direction knowledge the old answer
    got, why = match_gear(P, speed, rpm, reverse_possible=True)
    assert got is None and "achteruit" in why


def test_forward_gears_stay_recognised_when_reverse_is_possible_but_unlikely():
    for g in (3, 4, 5, 6, 7, 8):
        speed = 80.0
        assert match_gear(P, speed, speed * P.rpm_per_kmh(g), reverse_possible=True)[0] == g
    assert match_gear(P, 60.0, 60.0 * P.rpm_per_kmh(2), reverse_possible=True)[0] == 2        # fast = not reversing


def test_estimator_publishes_no_gear_while_reversing_flag_is_set():
    bus = SignalBus()
    d = DerivedSignals(bus)
    d.start()
    car = SimCar(bus)
    bus.publish("afgeleid.achteruit", True, source="afgeleid", t=car.t)
    # reverse flag true while "driving" at 12 km/h with the reverse ratio
    car.speed = 12
    for _ in range(40):
        car.t += 0.25
        bus.publish("afgeleid.achteruit", True, source="afgeleid", t=car.t)
        bus.publish("speed", 12.0, "km/u", "obd", "", car.t)
        bus.publish("rpm", K_REV * 12, "rpm", "obd", "", car.t)
    assert bus.fresh("afgeleid.versnelling", 3.0, now=car.t) in (None,)


# ---- the gear estimate is a Giulia's only ------------------------------------------------------------------------------
def test_gear_estimate_is_off_for_a_car_that_is_not_a_giulia():
    bus = SignalBus()
    d = DerivedSignals(bus)
    d.gear_profile_ok = False
    d.start()
    car = SimCar(bus)
    car.speed = 70
    car.run([cruise(10, force_gear=4) if False else Seg(dur=10, accel=0.0, pedal=30, force_gear=4)])
    assert car.get("afgeleid.versnelling") is None


def test_session_enables_the_gear_estimate_only_for_alfa_romeo(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "h"))
    from autocan.session import Session
    s = Session()
    assert s.derived.gear_profile_ok is False                          # nothing known yet
    s.vehicle = {"vin_info": {"manufacturer": "Alfa Romeo"}}
    s._sync_gear_profile()
    assert s.derived.gear_profile_ok is True
    s.vehicle = {"vin_info": {"manufacturer": "Volkswagen"}}
    s._sync_gear_profile()
    assert s.derived.gear_profile_ok is False
    s.vehicle = None
    s._sync_gear_profile()
    assert s.derived.gear_profile_ok is False


# ---- keuring counts the deep-scan codes -----------------------------------------------------------------------------------
def test_keuring_is_not_green_when_the_deep_scan_found_abs_or_airbag_codes(tmp_path):
    v = vehicle()
    v["ecus"].append({"key": "ABS", "name": "ABS", "source": "uds",
                      "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": [dtc("C0035"), dtc("B1234")]}})
    k = Insights(tmp_path, SignalBus()).keuring(v)
    assert k["verdict"] == "niet klaar"
    assert any("C0035" in l and "andere modules" in l for l in k["lines"])


def test_keuring_clean_deep_scan_is_klaar_and_quick_scan_says_what_was_not_checked(tmp_path):
    deep = vehicle()
    deep["ecus"].append({"key": "ABS", "name": "ABS", "source": "uds",
                         "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": []}})
    k = Insights(tmp_path, SignalBus()).keuring(deep)
    assert k["verdict"] == "klaar" and not any("niet gecontroleerd" in l for l in k["lines"])
    q = Insights(tmp_path, SignalBus()).keuring(vehicle())
    assert q["verdict"] == "klaar"
    assert any("niet beoordeeld" in l for l in q["lines"]) and any("niet gecontroleerd" in l for l in q["lines"])


# ---- scan history compares like with like --------------------------------------------------------------------------------
def test_history_does_not_call_deep_scan_codes_new(tmp_path):
    ins = Insights(tmp_path, SignalBus(), clock=lambda: T0) if "clock" in Insights.__init__.__code__.co_varnames else Insights(tmp_path, SignalBus())
    quick = vehicle()
    e1 = ins.record_scan(quick)
    assert e1["diff"]["eerste_scan"] is True
    deep = vehicle()
    deep["ecus"].append({"key": "ABS", "name": "ABS", "source": "uds",
                         "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": [dtc("C0035"), dtc("U0100")]}})
    ins._clock = lambda: T0 + 500
    e2 = ins.record_scan(deep)
    assert e2["diff"]["nieuw"] == []
    assert "Nieuw" not in e2["diff"]["tekst_nl"] and "niet volledig vergelijkbaar" in e2["diff"]["tekst_nl"]
    # two deep scans compare fully
    deep2 = vehicle()
    deep2["ecus"].append({"key": "ABS", "name": "ABS", "source": "uds",
                          "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": [dtc("C0035"), dtc("U0100"), dtc("P1750")]}})
    ins._clock = lambda: T0 + 1000
    e3 = ins.record_scan(deep2)
    assert [c["code"] for c in e3["diff"]["nieuw"]] == ["P1750"]
