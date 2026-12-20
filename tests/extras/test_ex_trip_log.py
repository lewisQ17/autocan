"""The log of a trip must survive a dropping adapter link (and a killed app). Verification of session/drive.py's TripRecorder together with
the GPS track of extras/gps.py. The data is a simulated drive; nothing here has touched a real car."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "drive"))
from drive_helpers import Seg, cruise  # noqa: E402
from test_drive_trips import Rig  # noqa: E402

import autocan.session.drive as drive_mod  # noqa: E402
from autocan.extras.gps import GpsTracker  # noqa: E402
from autocan.session.drive import TripRecorder  # noqa: E402
from autocan.session.signals import SignalBus  # noqa: E402


def drive(tmp_path, seconds=100):
    rig = Rig(tmp_path, auto=False, coolant=90.0, hold_coolant=True)
    rig.rec.start()
    rig.car.run([Seg(dur=15, accel=1.5, pedal=40), cruise(seconds)])
    return rig


def test_link_drop_ends_the_trip_and_the_whole_log_is_on_disk(tmp_path):
    rig = drive(tmp_path)
    gps = GpsTracker(tmp_path / "home", rig.bus, rig.rec.status, lambda: rig.car.t)
    tid = rig.rec.status()["id"]
    for i in range(5):
        gps.add_fix({"lat": 50.8 + i * 0.001, "lon": 4.7, "t": rig.car.t - 5 + i, "accuracy_m": 5})
    last_data = rig.car.t
    # the adapter link drops: no signal arrives any more; only the 0.5 s ticker keeps running
    for k in range(1, 300):
        rig.rec.tick(last_data + k)
    assert rig.rec.status()["running"] is False
    meta = rig.rec.list()[0]
    assert meta["id"] == tid and meta["open"] is False and meta["stop_reason"] == "geen data"
    full = json.loads((rig.dir / f"{tid}.json").read_text())
    assert full["open"] is False and len(full["samples"]) > 150 and full["summary"]["distance_km"] > 1
    assert full["ended"] == pytest.approx(last_data, abs=3.0)            # the dead time is not part of the trip
    assert len(gps.track(tid)) == 5                                      # the route was written while the trip ran
    assert not list(rig.dir.glob("*.tmp"))


def test_killed_app_after_a_link_drop_still_has_the_trip(tmp_path):
    rig = drive(tmp_path, seconds=130)
    tid = rig.rec.status()["id"]
    for k in range(1, 40):                                              # link gone for 20 s, then the app dies (no stop, no close)
        rig.rec.tick(rig.car.t + k * 0.5)
    again = TripRecorder(SignalBus(), rig.dir, lambda *_: None, lambda: False)
    meta = next(m for m in again.list() if m["id"] == tid)
    assert meta["open"] is False and meta["stop_reason"].startswith("onderbroken")
    assert meta["summary"]["distance_km"] > 1 and len(again.get(tid)["samples"]) > 100


def test_closing_the_app_during_a_trip_saves_it(tmp_path):
    rig = drive(tmp_path, seconds=20)
    tid = rig.rec.status()["id"]
    rig.rec.stop(reason="afgesloten")
    assert rig.rec.get(tid)["open"] is False and rig.rec.list()[0]["stop_reason"] == "afgesloten"


def test_a_failed_final_write_is_reported_and_the_checkpoint_survives(tmp_path, monkeypatch):
    """Known limit (disk error, not a link drop): the final write is not retried. The caller is told (save_error) and the last checkpoint
    (at most 60 s old) stays on disk and is finalised at the next start."""
    rig = drive(tmp_path)
    tid = rig.rec.status()["id"]

    def boom(path, data):
        raise OSError("schijf vol")
    monkeypatch.setattr(drive_mod, "_atomic_write", boom)
    meta = rig.rec.stop()
    monkeypatch.undo()
    assert "bewaard" in meta["save_error"]
    assert json.loads((rig.dir / f"{tid}.json").read_text())["samples"]
    again = TripRecorder(SignalBus(), rig.dir, lambda *_: None, lambda: False)
    assert any(m["id"] == tid and m["open"] is False for m in again.list())
