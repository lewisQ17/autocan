"""MoTeC CSV export, the drawn route and lap tracks. All data is fabricated; nothing here was opened in MoTeC i2."""
import csv
import io
import json
import math
import time

import pytest

from autocan.extras import gps as g
from autocan.extras import laps as lp
from autocan.extras import motec
from autocan.session.errors import BadRequest, NotFound
from test_ex_routes import client, env, jget, jpost       # noqa: F401  (fixtures of the HTTP tests)

LAT0, LON0 = 50.8800, 4.7000
KX, KY = math.cos(math.radians(LAT0)) * 111_320.0, 110_574.0
A_M, B_M = 150.0, 80.0          # an oval of 300 x 160 m, start/finish at the bottom, driven anti-clockwise


def oval_fix(t, theta, spd=None):
    return {"t": t, "lat": LAT0 + (-B_M * math.cos(theta)) / KY, "lon": LON0 + (A_M * math.sin(theta)) / KX, "acc": 5.0, "spd": spd,
            "hdg": None, "alt": None}


def oval(t0, laps, lap_s=45.0, hz=1.0, lead_s=10.0):
    """Fixes of `laps` laps, starting `lead_s` before the line; speed (m/s) follows from the distance driven between fixes."""
    n = int((laps * lap_s + lead_s + 3.0) * hz)           # three seconds past the last crossing so it completes
    fixes = []
    for i in range(n + 1):
        t = i / hz
        theta = 2 * math.pi * (t - lead_s) / lap_s
        fixes.append(oval_fix(t0 + t, theta))
    for a, b in zip(fixes, fixes[1:]):
        a["spd"] = g.haversine_m(a, b) / (b["t"] - a["t"])
    fixes[-1]["spd"] = fixes[-2]["spd"]
    return fixes


def lines(text):
    return text.split("\n")


def parse(text):
    """(header rows, channel names, units, data rows) of a MoTeC CSV text, read with the csv module like any reader would."""
    rows = list(csv.reader(io.StringIO(text)))
    blank = [i for i, r in enumerate(rows) if not r]
    head = rows[:blank[0]]
    rest = [r for r in rows[blank[-1] + 1:] if r]
    return head, rest[0], rest[1], rest[2:]


# ---- the format ------------------------------------------------------------------------------------------------------------------
def test_header_block_is_the_known_layout(tmp_path):
    t0 = 1_760_000_000.0
    trip = {"started": t0, "summary": {"distance_km": 1.2}, "name": "Test",
            "samples": [{"t": 0.5 * i, "v": 10 + i, "n": 1500 + 10 * i} for i in range(1, 21)]}
    text = motec.trip_csv(trip, [], {"make": "Alfa Romeo", "model": "Giulia", "year": 2019})
    head, names, units, rows = parse(text)
    assert [r[0] for r in head] == ["Format", "Venue", "Vehicle", "Driver", "Device", "Comment", "Log Date", "Log Time", "Sample Rate",
                                    "Duration", "Range"]
    assert head[0][:2] == ["Format", "MoTeC CSV File"] and head[0][4] == "Workbook"
    assert head[2][1] == "Alfa Romeo Giulia 2019"
    assert head[4][1] == "AutoCAN"
    assert head[8][1:3] == ["2", "Hz"] and head[9][1:3] == ["9.5", "s"] and head[10][1] == "Entire Outing"
    assert head[10][5] == "1200"                                       # end distance in metres, from the trip's own distance
    assert "Niet geprobeerd" in head[5][1] or "Niet geprobeerd in MoTeC i2" in head[5][1]
    assert names[0] == "Time" and units[0] == "s"
    assert names[1:] == ["Ground Speed", "Engine RPM"] and units[1:] == ["km/h", "rpm"]
    assert len(rows) == 20 and rows[0][0] == "0" and rows[1][0] == "0.5"
    # every non-empty field is quoted, the two empty lines sit between the header and the channel names
    raw = lines(text)
    assert raw[11] == "" and raw[12] == "" and raw[13].startswith('"Time"')
    assert all(f.startswith('"') and f.endswith('"') for f in raw[13].split(","))
    assert raw[0].startswith('"Format","MoTeC CSV File",,,"Workbook"')


def test_unknown_stays_empty_and_unmeasured_channels_are_left_out():
    samples = [{"t": 0.5 * i, "v": 20.0 + i} for i in range(1, 13)]
    samples[4].pop("v")                                                 # one missing value in the middle
    samples[5]["n"] = 2000                                              # rpm exists in one sample only
    text = motec.trip_csv({"started": 1_760_000_000.0, "samples": samples}, [])
    head, names, units, rows = parse(text)
    assert names == ["Time", "Ground Speed", "Engine RPM"]
    assert rows[4][1] == "" and rows[4][2] == ""                         # nothing was measured at 2.5 s: empty, not a repeat of 24
    assert rows[3][1] == "24" and rows[5][1] == "26"
    assert rows[5][2] == "2000" and rows[2][2] == "" and rows[6][2] == ""  # rpm only where it was measured
    assert "Coolant Temp" not in names and "GPS Latitude" not in names
    assert ",," in text                                                   # empty cells are bare, like the open-source writer does


def test_gps_channels_join_the_trip_and_follow_the_gps_rate():
    t0 = 1_760_000_000.0
    samples = [{"t": 0.5 * i, "v": 30.0} for i in range(1, 41)]        # 0.5 .. 20 s
    fixes = [{"t": t0 + 1.0 + i, "lat": 50.9 + i * 1e-4, "lon": 4.7, "spd": 8.0, "acc": 5.0} for i in range(0, 15)]
    text = motec.trip_csv({"started": t0, "samples": samples}, fixes)
    head, names, units, rows = parse(text)
    assert names[1:] == ["Ground Speed", "GPS Latitude", "GPS Longitude", "GPS Speed", "GPS Accuracy"]
    assert units[2:] == ["deg", "deg", "km/h", "m"]
    lat = names.index("GPS Latitude")
    assert rows[0][lat] == "50.9"                                         # t = 0.5 s is within 2 s of the first fix at 1 s
    assert rows[-1][lat] == ""                                            # 20 s is more than 2 s after the last fix at 15 s
    assert float(rows[3][names.index("GPS Speed")]) == pytest.approx(28.8)
    assert "ongeveer 1 per seconde" in head[5][1]


def test_gps_with_the_phone_and_the_car_not_sharing_a_clock_is_left_out_of_view():
    """A fix far outside the trip is simply not near any grid time: every GPS cell is empty, not shifted into place."""
    t0 = 1_760_000_000.0
    samples = [{"t": 0.5 * i, "v": 30.0} for i in range(1, 21)]
    fixes = [{"t": t0 + 900 + i, "lat": 50.9, "lon": 4.7, "spd": 8.0, "acc": 5.0} for i in range(5)]
    _h, names, _u, rows = parse(motec.trip_csv({"started": t0, "samples": samples}, fixes))
    assert all(r[names.index("GPS Latitude")] == "" for r in rows)


def test_too_little_data_is_a_clear_refusal():
    with pytest.raises(NotFound):
        motec.trip_csv({"started": 1.0, "samples": [{"t": 0.5, "v": 1}]}, [])
    with pytest.raises(NotFound):
        motec.trip_csv({"started": 1.0, "samples": [{"t": 0.5}, {"t": 1.0}, {"t": 1.5}]}, [])
    with pytest.raises(NotFound, match="route"):
        motec.lap_csv({"laps": []}, [])
    with pytest.raises(BadRequest):
        motec.render({"t0": 1.0}, 1.0, [], None)


def test_strings_cannot_break_the_file():
    text = motec.trip_csv({"started": 1_760_000_000.0, "name": 'Rit "met" quotes\nen regel', "samples": [{"t": 0.5 * i, "v": 5.0} for i in range(1, 6)]},
                          [], {"name": 'Giu"lia\n2'})
    head, *_ = parse(text)
    assert head[2][1] == "Giulia 2" and head[5][4] == "Session" and head[5][5] == "Rit met quotes en regel"


# ---- lap sessions ----------------------------------------------------------------------------------------------------------------
def run_session(tmp_path, laps=3):
    t0 = time.time() - 400
    timer = lp.LapTimer(tmp_path, lambda: t0 + 400)
    start = oval_fix(0, 0.0)
    timer.set_line({"lat": start["lat"], "lon": start["lon"], "heading": 90.0, "name": "Test-oval"})
    timer.start()
    got = [timer.feed(f) for f in oval(t0, laps)]
    return timer, [x for x in got if x], t0


def test_lap_session_keeps_its_route_and_exports_beacons(tmp_path):
    timer, got, t0 = run_session(tmp_path, laps=3)
    assert [l["n"] for l in got] == [1, 2, 3] and all(l["time_s"] == pytest.approx(45.0, abs=0.01) for l in got)
    assert timer.status()["track_points"] > 100 and "route" in timer.status()["privacy_nl"]
    res = timer.stop()
    sid = res["finished"]["id"]
    assert (tmp_path / "laps_tracks" / f"{sid}.json").exists() and res["finished"]["has_track"] is True
    fixes = timer.track(sid)
    assert len(fixes) == 3 * 45 + 10 + 3 + 1 and fixes[0]["lat"] == pytest.approx(oval_fix(0, 0.0 - 2 * math.pi * 10 / 45)["lat"], abs=1e-6)
    sess = timer.get_session(sid)
    text = motec.lap_csv(sess, fixes, {"make": "Alfa Romeo", "model": "Giulia"})
    head, names, units, rows = parse(text)
    assert [r[0] for r in head][-2:] == ["Range", "Beacon Markers"]
    assert head[1][1] == "Test-oval"
    beacons = head[-1][1].split(" ")
    assert len(beacons) == 4                                              # the first crossing plus three laps
    vals = [float(b) for b in beacons]
    assert vals[0] == pytest.approx(10.0, abs=0.05)
    assert [round(b - a, 1) for a, b in zip(vals, vals[1:])] == [45.0, 45.0, 45.0]
    assert "," not in head[-1][1] and all(len(b.split(".")[-1]) <= 3 for b in beacons)
    assert names[1:] == ["GPS Latitude", "GPS Longitude", "GPS Speed", "GPS Accuracy", "Lap Number"]
    ln = names.index("Lap Number")
    assert [rows[0][ln], rows[11][ln], rows[56][ln], rows[-1][ln]] == ["0", "1", "2", "4"]       # 0 = before the line, then the lap that is running
    assert len(rows) == len(fixes)
    assert head[8][1:3] == ["1", "Hz"]
    # the line was drawn on the right place: the lat/lon of the first row is the first fix
    assert float(rows[0][1]) == pytest.approx(fixes[0]["lat"], abs=1e-7)


def test_session_without_a_lap_leaves_no_route_on_disk(tmp_path):
    timer, got, _t0 = run_session(tmp_path, laps=0)
    assert got == []
    timer.stop()
    assert not (tmp_path / "laps_tracks").exists()


def test_deleting_a_session_deletes_its_route(tmp_path):
    timer, _got, _t0 = run_session(tmp_path, laps=2)
    sid = timer.stop()["finished"]["id"]
    path = tmp_path / "laps_tracks" / f"{sid}.json"
    assert path.exists()
    timer.delete_session(sid)
    assert not path.exists() and timer.track(sid) == []
    with pytest.raises(BadRequest):
        timer.track("../x")


def test_old_sessions_without_a_route_are_still_readable(tmp_path):
    timer, _got, _t0 = run_session(tmp_path, laps=2)
    sid = timer.stop()["finished"]["id"]
    (tmp_path / "laps_tracks" / f"{sid}.json").unlink()
    assert timer.track(sid) == []
    with pytest.raises(NotFound, match="route"):
        motec.lap_csv(timer.get_session(sid), timer.track(sid))


# ---- route for drawing -------------------------------------------------------------------------------------------------------------
def test_thin_keeps_ends_and_order():
    items = list(range(5000))
    out = g.thin(items, 1200)
    assert len(out) == 1200 and out[0] == 0 and out[-1] == 4999 and out == sorted(out)
    assert g.thin([1, 2, 3], 1200) == [1, 2, 3]


def test_route_json_speed_sources_and_unknowns():
    t0 = 1_760_000_000.0
    fixes = [{"t": t0 + i, "lat": 50.9 + i * 1e-4, "lon": 4.7, "spd": 10.0 if i < 5 else None, "acc": 5.0, "alt": None, "hdg": None}
             for i in range(10)]
    trip = {"started": t0, "samples": [{"t": float(i), "v": 50} for i in range(10)]}
    r = g.route_json(fixes, trip)
    assert r["count"] == 10 and r["speed_source"] == "gemengd" and r["max_kmh"] == 50 and r["min_kmh"] == 36
    assert r["points"][0][2] == 0.0 and r["points"][5][3] == 50.0 and r["points"][0][3] == 36.0
    assert "GPS en auto" in r["note_nl"]
    none = g.route_json(fixes, None)
    assert none["points"][7][3] is None and none["speed_source"] == "gps"
    plain = g.route_json([{**f, "spd": None} for f in fixes], None)
    assert plain["speed_source"] is None and plain["min_kmh"] is None and "effen" in plain["note_nl"]
    empty = g.route_json([])
    assert empty["points"] == [] and "geen GPS-punten" in empty["note_nl"]


# ---- over HTTP ---------------------------------------------------------------------------------------------------------------------
async def test_trip_route_and_motec_over_http(client):
    t = client.fake.trips.items["20251009-101500"]["started"]
    client.fake.trips.running = True
    for i in range(12):
        s, r = await jpost(client, "/api/gps", {"lat": 50.88 + i * 1e-4, "lon": 4.70, "accuracy_m": 6, "speed_ms": 12.0, "t": time.time() + i})
        assert r["stored"] is True
    client.fake.trips.items["20251009-101500"]["started"] = time.time() - 0.5
    s, route = await jget(client, "/api/trips/20251009-101500/route")
    assert s == 200 and route["count"] == 12 and route["speed_source"] == "gps" and route["points"][0][3] == 43.2
    resp = await client.get("/api/trips/20251009-101500/export.motec.csv")
    body = await resp.text()
    assert resp.status == 200 and resp.content_type == "text/csv" and resp.headers["Content-Disposition"].endswith('-motec.csv"')
    assert body.startswith('"Format","MoTeC CSV File"') and "GPS Latitude" in body and "Ground Speed" in body
    s, none = await jget(client, "/api/trips/20240101-000000/route")
    assert s == 404
    s, info = await jget(client, "/api/motec")
    assert info["tested_in_i2"] is False and "Niet geprobeerd in MoTeC i2" in info["note_nl"] and all(x["url"].startswith("https://") for x in info["sources"])


async def test_lap_route_and_motec_over_http(client):
    start = oval_fix(0, 0.0)
    s, st = await jpost(client, "/api/laps", {"action": "set_line", "lat": start["lat"], "lon": start["lon"], "heading": 90, "name": "Oval"})
    s, st = await jpost(client, "/api/laps", {"action": "start"})
    now = time.time()
    for f in oval(now - 120.0, 2, lead_s=5.0, hz=1.0):
        s, r = await jpost(client, "/api/gps", {"lat": f["lat"], "lon": f["lon"], "accuracy_m": 5, "speed_ms": f["spd"], "t": f["t"]})
        assert s == 200 and r["accepted"] is True
    s, st = await jpost(client, "/api/laps", {"action": "stop"})
    sid = st["finished"]["id"]
    assert st["finished"]["lap_count"] == 2
    s, route = await jget(client, f"/api/laps/{sid}/route")
    assert s == 200 and route["count"] > 90 and len(route["laps"]) == 2 and route["line"]["a"] and route["start_s"] == pytest.approx(5.0, abs=0.2)
    resp = await client.get(f"/api/laps/{sid}/export.motec.csv")
    body = await resp.text()
    assert resp.status == 200 and '"Beacon Markers"' in body and '"Lap Number"' in body
    s, err = await jget(client, "/api/laps/nietbestaand/route")
    assert s == 404


def test_a_crossing_a_few_ms_after_the_last_fix_is_not_lost():
    """Seen once in the real-browser run (4 beacons for 4 laps): the last crossing sat 4 ms after the last saved (rounded) fix."""
    fixes = [{"t": 100.0 + i, "lat": 50.0 + i * 1e-4, "lon": 4.0, "spd": 10.0, "acc": 5.0} for i in range(61)]
    sess = {"timed_from": 110.0, "laps": [{"t": 130.0, "time_s": 20.0}, {"t": 160.004, "time_s": 30.0}], "line": {"name": "x"}}
    head, _names, _units, _rows = parse(motec.lap_csv(sess, fixes))
    beacons = [float(b) for b in head[-1][1].split(" ")]
    assert len(beacons) == 3 and beacons[-1] == pytest.approx(60.0, abs=0.01)
