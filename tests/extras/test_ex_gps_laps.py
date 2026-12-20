"""GPS intake, GPX/KML export and the lap timer on a synthetic circuit. Everything here is fabricated."""
import json
import math
import xml.etree.ElementTree as ET

import pytest

from autocan.extras import gps as g
from autocan.extras import laps as lp
from autocan.session.errors import BadRequest, NotFound
from autocan.session.signals import SignalBus

LAT0, LON0 = 50.8800, 4.7000
KX, KY = math.cos(math.radians(LAT0)) * 111_320.0, 110_574.0


class Clock:
    def __init__(self, t=1_760_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def fix(t, x, y, acc=5.0, spd=None, hdg=None):
    """x east, y north in metres from the start point."""
    return {"t": t, "lat": LAT0 + y / KY, "lon": LON0 + x / KX, "acc": acc, "spd": spd, "hdg": hdg, "alt": None}


def post(tr, f):
    return tr.add_fix({"lat": f["lat"], "lon": f["lon"], "accuracy_m": f["acc"], "t": f["t"], "speed_ms": f["spd"], "heading": f["hdg"]})


def test_validation_messages(tmp_path):
    clk = Clock()
    tr = g.GpsTracker(tmp_path, SignalBus(), clock=clk)
    for bad in ({}, {"lat": 91, "lon": 4}, {"lat": "x", "lon": 4}, {"lat": 50, "lon": 4, "t": clk.t + 5000}, {"lat": True, "lon": 4}):
        with pytest.raises(BadRequest):
            tr.add_fix(bad)
    r = tr.add_fix({"lat": 50, "lon": 4, "accuracy_m": 500})
    assert r["accepted"] is False and "onnauwkeurig" in r["reason_nl"]
    assert tr.latest() is None


def test_position_stays_off_disk_without_trip_and_off_the_bus(tmp_path):
    bus = SignalBus()
    tr = g.GpsTracker(tmp_path, bus, lambda: {"running": False}, Clock())
    r = tr.add_fix({"lat": 50.0, "lon": 4.0, "accuracy_m": 5, "speed_ms": 10, "heading": 90})
    assert r == {"accepted": True, "stored": False, "trip_id": None}
    assert not (tmp_path / "gps").exists()
    assert bus.get("gps.snelheid").value == 36.0
    assert bus.get("gps.lat") is None and bus.get("gps.lon") is None and bus.get("speed") is None


def test_stored_while_trip_runs_and_exports(tmp_path):
    clk = Clock()
    state = {"running": True, "id": "20261108-101500"}
    tr = g.GpsTracker(tmp_path, None, lambda: state, clk)
    for i in range(5):
        clk.t += 1
        assert post(tr, fix(clk.t, i * 10, 0, spd=10.0))["stored"] is True
    pts = tr.track("20261108-101500")
    assert len(pts) == 5
    trip = {"started": pts[0]["t"] - 0.2, "summary": {"distance_km": 0.04},
            "samples": [{"t": round(f["t"] - pts[0]["t"] + 0.2, 1), "v": 36, "n": 2100} for f in pts]}
    gpx = g.to_gpx(pts, trip, "Test & <rit>")
    root = ET.fromstring(gpx)                                    # well-formed, name escaped
    ns = {"g": "http://www.topografix.com/GPX/1/1", "ac": g.NS_AC}
    assert len(root.findall(".//g:trkpt", ns)) == 5
    assert root.find(".//g:trkpt/g:ele", ns) is None             # unknown altitude is not invented
    assert root.find(".//g:trkpt/g:extensions/ac:rpm", ns).text == "2100"
    assert root.find(".//g:trkpt/g:time", ns).text.endswith("Z")
    kml = ET.fromstring(g.to_kml(pts, trip, "Test"))
    k = {"k": "http://www.opengis.net/kml/2.2", "gx": "http://www.google.com/kml/ext/2.2"}
    assert len(kml.findall(".//gx:Track/gx:coord", k)) == 5 and len(kml.findall(".//gx:Track/k:when", k)) == 5
    assert kml.find(".//k:LineString/k:coordinates", k).text.count(" ") == 4


def test_export_without_points_is_a_clear_error():
    with pytest.raises(NotFound, match="geen GPS-punten"):
        g.to_gpx([])
    with pytest.raises(NotFound):
        g.to_kml([])


def test_bad_trip_id_and_cap(tmp_path):
    tr = g.GpsTracker(tmp_path, None, lambda: {"running": True, "id": "../x"}, Clock())
    with pytest.raises(BadRequest):
        tr.track("../etc")
    assert tr.add_fix({"lat": 50, "lon": 4})["stored"] is False       # a strange trip id never breaks the feed


def lap_timer(tmp_path, clk):
    return lp.LapTimer(tmp_path, clk)


def drive_circuit(timer, clk, laps=3, lap_s=60.0, hz=1.0, accs=5.0):
    """A square-ish loop of 400 m circumference... simplified: straight line back and forth through the finish line.
    The car passes the line at x=0 heading east once per lap."""
    out = []
    t = clk.t
    n = int(lap_s * hz)
    for lap in range(laps + 1):
        for i in range(n):
            tt = t + lap * lap_s + i / hz
            x = -((n / 2) - i) * (200.0 / n)            # from -100 m to +100 m east, then jump back (a loop abstraction)
            r = timer.feed(fix(tt, x, 0.0, acc=accs, spd=20.0))
            if r:
                out.append(r)
        timer._prev = None                               # the loop closes out of view: the next lap starts west of the line
    return out


def test_line_from_heading_and_crossing_direction():
    line = lp.line_from_heading(LAT0, LON0, 90.0, 30.0)           # heading east: line runs north-south
    east = lp.crossing(line, fix(0, -5, 0), fix(1, 5, 0))
    west = lp.crossing(line, fix(0, 5, 0), fix(1, -5, 0))
    assert east and west and east[1] != west[1]
    assert east[0] == pytest.approx(0.5, abs=0.01)
    assert lp.crossing(line, fix(0, -5, 40), fix(1, 5, 40)) is None   # passes beside the line
    assert lp.expected_side(line) == east[1]


def test_laps_counted_with_interpolated_times(tmp_path):
    clk = Clock()
    t = lap_timer(tmp_path, clk)
    t.set_line({"lat": LAT0, "lon": LON0, "heading": 90.0})
    t.start()
    laps = drive_circuit(t, clk, laps=3, lap_s=60.0, hz=1.0)
    assert [l["n"] for l in laps] == [1, 2, 3]
    assert all(l["time_s"] == pytest.approx(60.0, abs=1e-6) for l in laps)
    assert laps[1]["delta_best_s"] == pytest.approx(0.0, abs=1e-6)
    res = t.stop()
    assert res["summary"]["laps"] == 3 and res["summary"]["best_s"] == pytest.approx(60.0)
    assert t.status()["sessions"][0]["lap_count"] == 3


def test_wrong_direction_poor_accuracy_and_short_laps_are_ignored(tmp_path):
    clk = Clock()
    t = lap_timer(tmp_path, clk)
    t.set_line({"lat": LAT0, "lon": LON0, "heading": 90.0})
    t.start()
    # driving west over the line does nothing
    assert t.feed(fix(0, 5, 0)) is None and t.feed(fix(1, -5, 0)) is None and t._lap_start is None
    t._prev = None
    # first crossing east starts the clock
    t.feed(fix(10, -5, 0)); t.feed(fix(11, 5, 0))
    assert t._lap_start == pytest.approx(10.5)
    # a second crossing 5 s later is GPS jitter, not a lap
    t.feed(fix(14, -5, 0)); assert t.feed(fix(15, 5, 0)) is None
    # a crossing with bad accuracy is ignored
    t.feed(fix(70, -5, 0, acc=80)); assert t.feed(fix(71, 5, 0, acc=80)) is None
    # a long gap gives no crossing time
    t._prev = fix(100, -50, 0)
    assert t.feed(fix(110, 50, 0)) is None


def test_two_point_line_locks_direction_on_first_crossing(tmp_path):
    clk = Clock()
    t = lap_timer(tmp_path, clk)
    a, b = fix(0, 0, -20), fix(0, 0, 20)
    t.set_line({"a": {"lat": a["lat"], "lon": a["lon"]}, "b": {"lat": b["lat"], "lon": b["lon"]}})
    t.start()
    t.feed(fix(0, 5, 0)); t.feed(fix(1, -5, 0))               # first crossing, westbound: starts and fixes direction
    t.feed(fix(40, -5, 0)); t.feed(fix(41, 5, 0))             # eastbound: ignored
    assert t.session["laps"] == []
    t.feed(fix(60, 5, 0)); lap = t.feed(fix(61, -5, 0))
    assert lap and lap["time_s"] == pytest.approx(60.0)


def test_line_needs_position_or_heading(tmp_path):
    t = lap_timer(tmp_path, Clock())
    with pytest.raises(BadRequest, match="GPS-positie"):
        t.set_line({})
    with pytest.raises(BadRequest, match="rijrichting"):
        t.set_line({"lat": LAT0, "lon": LON0})
    with pytest.raises(BadRequest, match="start/finish"):
        t.start()


def test_sessions_persist_and_honest_limit_is_shown(tmp_path):
    clk = Clock()
    t = lap_timer(tmp_path, clk)
    t.set_line({"lat": LAT0, "lon": LON0, "heading": 90.0})
    t.start()
    drive_circuit(t, clk, laps=2)
    t.stop()
    t2 = lap_timer(tmp_path, clk)
    assert t2.line is not None and len(t2.status()["sessions"]) == 1
    assert "halve" in t2.status()["limit_nl"]
    sid = t2.status()["sessions"][0]["id"]
    assert len(t2.get_session(sid)["laps"]) == 2
    t2.delete_session(sid)
    with pytest.raises(NotFound):
        t2.get_session(sid)
