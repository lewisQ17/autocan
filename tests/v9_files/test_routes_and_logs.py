"""Files of other loggers: routes with GPS (laps and logs), .ld, measurement files as a log, and two logs on one time axis."""
import json
import math
import os
import struct
from pathlib import Path

import pytest
from aiohttp import FormData

from autocan.extras.laps import LapTimer
from autocan.session.errors import BadRequest
from autocan.tabletools.logtools import load
from autocan.tune.manager import TuneManager
from autocan.v9.files import logs, mdf, motec_ld, trackfiles

from .conftest import T0, circuit
from .test_mdf import mdf3

F = "/api/v9/files/"


@pytest.fixture
def mgr(tmp_path):
    return TuneManager(None, home=tmp_path)


# ---- f4: reading ----------------------------------------------------------------------------------------------------------------
# The example rows of the maker's page "VBO file structure": positions in minutes, west is plus.
VBO = """File created on 10/01/2002 @ 12:05:30

[header]
satellites
time
latitude
longitude
velocity kmh
heading
height
Brake_Pressure

[channel units]
bar

[laptiming]
Start   +00060.000000 +03119.0000 +00060.000000 +03119.1000 \u00ac Start / Finish

[column names]
sats time lat long velocity heading height Brake_Pressure

[data]
005 120501.10 +03119.09973 +00058.49277 086.400 065.43 +00151.11 +1.5E+01
005 120501.20 +03119.09974 +00058.49275 090.000 065.43 +00151.12 +2.0E+01
"""


def test_vbo():
    for raw in (VBO.encode("utf-8"), VBO.encode("latin-1")):
        got = trackfiles.parse(raw, "a.vbo")
        f = got["fixes"][0]
        assert f["lat"] == pytest.approx(3119.09973 / 60) and f["lon"] == pytest.approx(-58.49277 / 60)
        assert f["spd"] == pytest.approx(24) and f["alt"] == 151.11 and got["fixes"][1]["t"] == pytest.approx(0.1)
        assert got["start"] == pytest.approx(1010664301.1)                      # 10 January 2002, 12:05:01.1 UTC
        assert [c for c in got["channels"] if c[0] == "Brake_Pressure"] == [("Brake_Pressure", "bar", [15.0, 20.0])]
        assert got["line"]["a"] == {"lat": pytest.approx(3119 / 60), "lon": pytest.approx(-1.0)}


def test_gpx_without_outside_entities():
    gpx = ('<?xml version="1.0"?>{d}<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
           '<trkpt lat="50.9" lon="5.2"><ele>40</ele><time>2026-05-01T10:00:00Z</time></trkpt>'
           '<trkpt lat="50.901" lon="5.2"><time>2026-05-01T12:00:01.5+02:00</time></trkpt></trkseg></trk></gpx>')
    got = trackfiles.parse(gpx.format(d="").encode(), "a.gpx")
    assert [f["t"] for f in got["fixes"]] == [0, 1.5] and got["fixes"][0]["alt"] == 40 and got["start"] == 1777629600
    bad = gpx.format(d='<!DOCTYPE gpx [<!ENTITY x SYSTEM "file:///etc/passwd">]>').encode()
    with pytest.raises(BadRequest):
        trackfiles.parse(bad, "a.gpx")


def nmea(body):
    x = 0
    for ch in body:
        x ^= ord(ch)
    return f"${body}*{x:02X}\r\n"


def test_nmea():
    text = nmea("GPRMC,123519.00,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W") + \
        nmea("GPGGA,123520.00,4807.039,N,01131.010,E,1,08,0.9,545.4,M,46.9,M,,") + nmea("GNRMC,123520.00,A,4807.039,N,01131.010,E,022.4,084.4,230394,,") + \
        "$GPRMC,123521.00,A,4807.050,N,01131.020,E,022.4,084.4,230394,,*00\r\n" + nmea("GPRMC,123522.00,V,,,,,,,230394,,")
    got = trackfiles.parse(text.encode(), "gps.txt")
    f = got["fixes"]
    assert len(f) == 2 and f[0]["lat"] == pytest.approx(48 + 7.038 / 60) and f[0]["spd"] == pytest.approx(22.4 * 1852 / 3600)
    assert f[1]["alt"] == 545.4 and "1" in got["notes"][0] and got["start"] == 764426119


def test_csv_of_a_lap_timer():
    text = ("This file is created using a lap timer\nSession title,Test\n\ntimestamp,lap_number,latitude,longitude,speed,bearing,rpm\n"
            "unix time,,deg,deg,m/s,deg,rpm\n,,gps,gps,gps,gps,obd\n"
            "1777629600.0,1,50.9,5.2,10.0,90,3000\n1777629600.1,1,50.9001,5.2,11,90,3100\n1777629600.2,2,50.9002,5.2,12,90,3200\n")
    got = trackfiles.parse(text.encode(), "x.csv")
    assert [f["spd"] for f in got["fixes"]] == [10, 11, 12] and got["laps"] == [1, 1, 2] and got["start"] == 1777629600
    assert got["channels"] == [("rpm", "rpm", [3000, 3100, 3200])]
    semi = "Tijd (s);Lat;Lon;Snelheid (km/h)\n0;50,9;5,2;36\n1;50,91;5,2;72\n"
    assert [f["spd"] for f in trackfiles.parse(semi.encode(), "x.csv")["fixes"]] == [pytest.approx(10), pytest.approx(20)]


@pytest.mark.parametrize("raw", [b"", b"[header]\ntime\n[data]\n", b"<gpx></gpx>", b"lat,lon\n1,2\n", b"lat,lon,time\n999,2,1\n0,0,2\n",
                                 b"<gpx>" + b"<a>" * 5000, b"\xff" * 400, VBO.replace("12050", "xx").encode()])
def test_no_route_in_it(raw):
    with pytest.raises(BadRequest):
        trackfiles.parse(raw, "a.vbo")


# ---- f4: writing and laps --------------------------------------------------------------------------------------------------------
def test_vbo_round_trip():
    fx = circuit(1)
    line = {"a": {"lat": 50.9, "lon": 5.2}, "b": {"lat": 50.91, "lon": 5.21}, "name": "Testbaan"}
    got = trackfiles.parse(trackfiles.write_vbo(fx, line=line), "a.vbo")
    assert len(got["fixes"]) == len(fx) and got["start"] == pytest.approx(T0)
    for a, b in zip(fx[::50], got["fixes"][::50]):
        assert b["t"] == pytest.approx(a["t"] - T0, abs=0.01)
        assert (b["lat"], b["lon"]) == (pytest.approx(a["lat"], abs=2e-7), pytest.approx(a["lon"], abs=2e-7))
        assert b["spd"] == pytest.approx(a["spd"], abs=0.001) and b["alt"] == pytest.approx(a["alt"], abs=0.01)
    assert got["line"]["b"] == {"lat": pytest.approx(50.91), "lon": pytest.approx(5.21)}


def test_laps_over_a_line_from_the_file_over_lap_numbers_and_over_a_place_it_finds(tmp_path):
    lt = LapTimer(tmp_path)
    fx = circuit(3)
    found = lt.import_session(fx, source="a.vbo")
    assert found["imported"] == "zelf gekozen" and [x["time_s"] for x in found["laps"]] == [pytest.approx(60, abs=0.05)] * 3
    line = found["line"]
    assert lt.import_session(fx, line=line)["imported"] == "bestand"
    numbers = [int((f["t"] - T0) // 60) + 1 for f in fx]
    by_number = lt.import_session(fx, lap_numbers=numbers)
    assert by_number["imported"] == "rondenummers" and by_number["laps"][0]["time_s"] == pytest.approx(60, abs=0.05)
    assert lt.line is None and len(lt.track(found["id"])) == len(fx)            # your own line stays untouched, the route is kept
    with pytest.raises(BadRequest, match="nergens twee keer"):
        lt.import_session([{"t": T0 + i, "lat": 50 + i / 1000, "lon": 5.0, "spd": 20} for i in range(100)])


async def upload(c, path, raw, name, status=200):
    form = FormData()
    form.add_field("file", raw, filename=name)
    r = await c.post(F + path, data=form, headers=c.ui)
    assert r.status == status, await r.text()
    return await r.json()


async def test_laps_through_the_server(client):
    got = await upload(client, "laps/import", trackfiles.write_vbo(circuit(3)), "rit.vbo")
    assert got["laps"] == 3 and any("zelf een plek" in n for n in got["notes"])
    r = await client.get(f"{F}laps/{got['id']}.vbo")
    again = trackfiles.parse(await r.read(), "a.vbo")
    assert again["line"] and len(again["fixes"]) == len(circuit(3))
    ld = motec_ld.parse(await (await client.get(f"{F}laps/{got['id']}.ld")).read())
    names = {g["cols"][0][0]: g["cols"][0][2] for g in ld["groups"]}
    assert max(names["Lap Number"]) == 4 and max(names["Ground Speed"]) == pytest.approx(33 * 3.6, abs=0.1)
    assert "route" in (await upload(client, "laps/import", b"niets", "a.vbo", 400))["error"]
    form = FormData()
    form.add_field("file", b"x", filename="a.vbo")
    assert (await client.post(F + "laps/import", data=form)).status == 403


async def test_a_trip_as_vbo_and_ld(client):
    folder = Path(os.environ["AUTOCAN_HOME"]) / "gps"
    folder.mkdir(exist_ok=True)
    (folder / "20260101-1200.jsonl").write_text("".join(json.dumps(f) + "\n" for f in circuit(1)))
    r = await client.get(F + "trips/20260101-1200.vbo")
    assert r.status == 200 and len(trackfiles.parse(await r.read(), "a.vbo")["fixes"]) == len(circuit(1))
    assert motec_ld.is_ld(await (await client.get(F + "trips/20260101-1200.ld")).read())
    assert (await client.get(F + "trips/20260101-1300.vbo")).status == 400


# ---- f10 ------------------------------------------------------------------------------------------------------------------------
def test_ld_round_trip():
    n = 500
    t = [i / 20 for i in range(n)]
    cols = [("rpm", "rpm", [3000 + 500 * math.sin(i / 9) for i in range(n)]), ("lat", "deg", [50.9 + i / 1e5 for i in range(n)]), ("gat", "", [None] * n)]
    raw, left = motec_ld.write(t, cols, start=T0, rate=20, vehicle="Auto", venue="Baan")
    assert left == ["gat"] and motec_ld.is_ld(raw)
    got = motec_ld.parse(raw)
    a, b = got["groups"]
    assert a["t"][-1] == pytest.approx(t[-1]) and a["cols"][0][:2] == ("rpm", "rpm") and a["cols"][0][2] == pytest.approx(cols[0][2], rel=1e-6)
    assert b["cols"][0][2] == pytest.approx(cols[1][2], abs=1e-7)               # a position keeps its digits
    assert got["vehicle"] == "Auto" and got["venue"] == "Baan" and got["start"] == pytest.approx(T0, abs=1)


def test_ld_follows_the_known_header():
    """Numbers as described by the public project ldparser: marks and places a reader looks at."""
    raw, _ = motec_ld.write([0, 0.1], [("a", "V", [1.0, 2.0])], start=T0, rate=10)
    mark, meta, data, event = struct.unpack("<I4xII20xI", raw[:40])
    assert mark == 0x40 and event and raw[94:96] and struct.unpack_from("<2f", raw, data) == (1.0, 2.0)
    prev, nxt, where, count = struct.unpack_from("<IIII", raw, meta)
    assert (prev, nxt, where, count) == (0, 0, data, 2)


def test_ld_hostile():
    raw, _ = motec_ld.write([0, 0.1], [("a", "V", [1.0, 2.0]), ("b", "V", [1.0, 2.0])], start=T0, rate=10)
    meta = struct.unpack_from("<I", raw, 8)[0]
    loop = bytearray(raw)
    struct.pack_into("<I", loop, meta + 4, meta)
    big = bytearray(raw)
    struct.pack_into("<I", big, meta + 12, 0xFFFFFFFF)
    for bad in (loop, big, raw[:meta + 10], b"\x40" + bytes(15)):
        with pytest.raises(BadRequest):
            motec_ld.parse(bytes(bad))


# ---- f0, f4, f10: as a log --------------------------------------------------------------------------------------------------------
def test_measurement_files_become_a_log(mgr, tmp_path):
    def run(raw, name):
        p = tmp_path / "upload"
        p.write_bytes(raw)
        r = logs.import_file(mgr, p, name)
        return load(mgr, r["id"]), r
    lg, _ = run(mdf3(), "meting.dat")
    assert lg.t == [0, 0.5, 1, 1.5, 2] and lg.cols["rpm" if "rpm" in lg.cols else "toeren"][0] == 1000
    lg, _ = run(trackfiles.write_vbo(circuit(1)), "rit.vbo")
    assert lg.cols["gps_speed" if "gps_speed" in lg.cols else "speed"][0] == pytest.approx(90, abs=0.01)
    lat = next(v for k, v in lg.cols.items() if k.startswith("lat"))
    assert lat[0] == pytest.approx(50.994, abs=1e-6)                             # seven digits, or the route would move in steps
    raw = motec_ld.write([0, 0.1, 0.2], [("Engine RPM", "rpm", [900, 950, 1000])], start=T0, rate=10)[0]
    lg, _ = run(raw, "x.ld")
    assert next(iter(lg.cols.values())) == [900, 950, 1000]
    with pytest.raises(BadRequest, match="herkennen"):
        run(b"\x00\x01\x02", "x.bin")


def two(mgr, offset, clocks=True):
    f = lambda t: 90 + 30 * math.sin(t / 7) + 15 * math.sin(t / 2.3)  # noqa: E731
    ta, tb = [i * 0.1 for i in range(3000)], [i * 0.25 for i in range(900)]
    a = logs.store(mgr, [{"t": ta, "cols": [("speed", "km/h", [f(t) for t in ta]), ("rpm", "rpm", [30 * f(t) for t in ta])]}], "a.mf4", start=T0 if clocks else 0)
    b = logs.store(mgr, [{"t": tb, "cols": [("GPS speed", "km/h", [f(t + offset) for t in tb]), ("lat", "deg", [50 + t / 1e4 for t in tb])]}], "b.vbo",
                   start=T0 + offset + 3600 if clocks else 0)
    return a["id"], b["id"]


@pytest.mark.parametrize("offset", [0.0, 31.4, -12.5])
def test_finding_the_shift_from_the_speed(mgr, offset):
    a, b = two(mgr, offset, clocks=False)
    got = logs.shift_of(load(mgr, a), load(mgr, b))
    assert got["clock"] is None and got["speed"] == pytest.approx(offset, abs=0.21) and got["match"] > 0.95


def test_equal_laps_are_told_apart_by_the_clock(mgr):
    """A drive of equal laps fits on every lap; the clocks say which one it was, give or take half a minute."""
    lap = lambda t: 90 + 30 * math.sin(2 * math.pi * t / 60) + 9 * math.sin(2 * math.pi * t / 13.7 * 13.7 / 15)  # noqa: E731
    a = logs.store(mgr, [{"t": [i * 0.1 for i in range(4000)], "cols": [("speed", "km/h", [lap(i * 0.1) for i in range(4000)])]}], "a.mf4", start=T0)
    b = logs.store(mgr, [{"t": [i * 0.2 for i in range(900)], "cols": [("GPS speed", "km/h", [lap(i * 0.2 + 7) for i in range(900)])]}], "b.vbo", start=T0 + 140)
    assert logs.shift_of(load(mgr, a["id"]), load(mgr, b["id"]))["speed"] == pytest.approx(127, abs=0.21)


def test_the_clock_and_no_match(mgr):
    a, b = two(mgr, 20.0)
    assert logs.shift_of(load(mgr, a), load(mgr, b))["clock"] == pytest.approx(3620, abs=0.11)
    rnd = __import__("random").Random(5)
    c = logs.store(mgr, [{"t": [float(i) for i in range(200)], "cols": [("speed", "km/h", [rnd.random() * 100 for _ in range(200)])]}], "c.mf4")["id"]
    assert logs.shift_of(load(mgr, a), load(mgr, c))["speed"] is None


def test_merge(mgr):
    a, b = two(mgr, 31.4)
    got = load(mgr, logs.merge(mgr, a, b, 31.4)["id"])
    i = 1000
    v = {k: c[i] for k, c in got.cols.items()}
    speeds = [x for k, x in v.items() if "speed" in k]
    assert len(speeds) == 2 and speeds[0] == pytest.approx(speeds[1], abs=3.5) and {k for k in got.cols} >= {"rpm"}
    with pytest.raises(BadRequest, match="overlappen"):
        logs.merge(mgr, a, b, 5000)
    with pytest.raises(BadRequest):
        logs.merge(mgr, a, a, 0)


async def test_log_routes(client):
    one = await upload(client, "logs/import", mdf3(), "a.dat")
    two_ = await upload(client, "logs/import", trackfiles.write_vbo(circuit(1)), "b.vbo")
    r = await client.get(f"{F}logs/shift", params={"a": one["id"], "b": two_["id"]})
    assert r.status == 200 and set(await r.json()) == {"clock", "speed", "match"}
    r = await client.post(F + "logs/merge", json={"a": one["id"], "b": two_["id"], "shift": 0}, headers=client.ui)
    assert r.status == 200, await r.text()
    r = await client.get(f"{F}logs/{one['id']}.ld")
    assert motec_ld.is_ld(await r.read())
    assert (await client.post(F + "logs/merge", json={"a": one["id"], "b": two_["id"]})).status == 403
    assert mdf.is_mdf(mdf3()[:64])
