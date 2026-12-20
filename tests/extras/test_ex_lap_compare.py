"""Comparing two laps on the map (GET /api/lap-compare): cut at the line, lined up by distance, gap per sector, plain verdict.

Everything here is a fabricated oval driven at 1 fix per second, like a phone. Lap 3 loses one second in the middle of the lap only."""
import math
import re

import pytest
from autocan.extras import laps as lp
from autocan.session.errors import BadRequest, NotFound

LAT0, LON0 = 50.88, 4.70
KX, KY = math.cos(math.radians(LAT0)) * 111_320.0, 110_574.0
A, B, LAP_S = 45.0, 25.0, 17.3
SLOW_LAP, EXTRA, SLOW_FROM, SLOW_TO = 2, 1.0, 0.42, 0.58      # lap 3 (0-based 2) takes 1 s longer between 42 % and 58 % of the turn


class Clock:
    def __init__(self, t=1_760_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def theta_at(s: float) -> tuple[float, float]:
    """(angle, speed factor) after s seconds: steady laps, except the slow stretch of one lap."""
    before = SLOW_LAP * LAP_S
    if s < before:
        return 2 * math.pi * s / LAP_S, 1.0
    u = s - before
    q0, mid = SLOW_FROM * LAP_S, (SLOW_TO - SLOW_FROM) * LAP_S + EXTRA
    slow_len = LAP_S + EXTRA
    if u >= slow_len:
        return 2 * math.pi * (SLOW_LAP + 1 + (u - slow_len) / LAP_S), 1.0
    if u < q0:
        f, k = u / LAP_S, 1.0
    elif u < q0 + mid:
        f, k = SLOW_FROM + (SLOW_TO - SLOW_FROM) * (u - q0) / mid, (SLOW_TO - SLOW_FROM) * LAP_S / mid
    else:
        f, k = SLOW_TO + (u - q0 - mid) / LAP_S, 1.0
    return 2 * math.pi * (SLOW_LAP + f), k


def at(theta: float, k: float = 1.0, t: float = 0.0) -> dict:
    w = 2 * math.pi / LAP_S
    dx, dy = A * math.cos(theta), B * math.sin(theta)
    return {"t": t, "lat": LAT0 + (-B * math.cos(theta)) / KY, "lon": LON0 + (A * math.sin(theta)) / KX, "acc": 5.0,
            "spd": w * math.hypot(dx, dy) * k, "hdg": (math.degrees(math.atan2(dx, dy)) + 360) % 360, "alt": None}


def drive(timer: lp.LapTimer, clk: Clock, seconds: float, offset: float = -0.63) -> list[dict]:
    laps = []
    s = offset
    while s < seconds:
        th, k = theta_at(s)
        r = timer.feed(at(th, k, clk.t + s))
        if r:
            laps.append(r)
        s += 1.0
    clk.t += seconds
    return laps


@pytest.fixture()
def session(tmp_path):
    clk = Clock()
    t = lp.LapTimer(tmp_path, clk)
    t.set_line({"lat": LAT0 - B / KY, "lon": LON0, "heading": 90.0, "name": "Testbaan"})
    t.start()
    laps = drive(t, clk, LAP_S * 4 + EXTRA + 3)
    assert [l["n"] for l in laps] == [1, 2, 3, 4]
    t.stop()
    return t, laps


def test_lap_fixes_are_cut_at_the_line(session):
    t, laps = session
    s = t._store.data["sessions"][0]
    pts = lp.lap_fixes(s, 3, t.track(s["id"]))
    assert pts[0]["t"] == 0.0
    assert pts[-1]["t"] == pytest.approx(laps[2]["time_s"], abs=0.02)
    assert all(b["t"] > a["t"] for a, b in zip(pts, pts[1:]))
    # start and end lie on the finish line (the bottom of the oval), within a metre
    for p in (pts[0], pts[-1]):
        assert abs((p["lat"] - (LAT0 - B / KY)) * KY) < 1.0 and abs((p["lon"] - LON0) * KX) < 4.0
    with pytest.raises(NotFound):
        lp.lap_fixes(s, 9, t.track(s["id"]))
    assert lp.lap_fixes(s, 1, []) is None                                          # no route kept: honest None, not a guess


def test_slow_lap_loses_its_time_in_the_middle(session):
    t, laps = session
    sid = t._store.data["sessions"][0]["id"]
    assert laps[2]["time_s"] == pytest.approx(LAP_S + EXTRA, abs=0.1)
    r = t.compare(f"{sid}:2", f"{sid}:3")
    c = r["compare"]
    assert c["faster"] == "a" and c["diff_s"] == pytest.approx(EXTRA, abs=0.1)
    assert c["a"]["name_nl"] == "ronde 2" and c["b"]["name_nl"] == "ronde 3"
    # the gap along the lap: about zero at the start, the whole second at the end, and it grows in the middle third
    d = c["delta"]
    assert len(d) == lp.DELTA_POINTS + 1 and d[0][1] == pytest.approx(0, abs=0.05)
    assert d[-1][1] == pytest.approx(EXTRA, abs=0.12)
    assert all(b[0] >= a[0] for a, b in zip(d, d[1:]))                              # x (time in lap A) only goes forward
    s1, s2, s3 = c["sectors"]
    assert s2["faster"] == "a" and s2["diff_s"] == pytest.approx(EXTRA, abs=0.25)
    assert abs(s1["diff_s"]) < 0.2 and abs(s3["diff_s"]) < 0.2
    assert sum(s["diff_s"] for s in c["sectors"]) == pytest.approx(c["delta"][-1][1], abs=0.01)
    assert s2["name_nl"].startswith("deel 2") and s2["start"]["lat"] and s2["mid"]["lon"]
    v = " ".join(c["verdict_nl"])
    assert re.match(r"Ronde 2 was (0,9\d|1,0\d) s sneller dan ronde 3 \(17,\d\d s tegen 18,\d\d s\)\.", v), v
    assert "Het meeste verschil zat in deel 2" in v
    assert any("halve seconde" in x for x in c["caveats_nl"])
    assert c["line"] and c["a"]["points"] and len(c["a"]["points"][0]) == 4
    assert c["a"]["distance_m"] == pytest.approx(c["b"]["distance_m"], rel=0.03)
    assert "Boven de nul ligt ronde 2 voor" in c["delta_help_nl"]


def test_swapped_order_flips_the_sign(session):
    t, _ = session
    sid = t._store.data["sessions"][0]["id"]
    c = t.compare(f"{sid}:3", f"{sid}:2")["compare"]
    assert c["faster"] == "b" and c["diff_s"] == pytest.approx(-EXTRA, abs=0.1)
    assert c["sectors"][1]["faster"] == "b"
    assert c["verdict_nl"][0].startswith("Ronde 2 was")


def test_equal_laps_are_called_about_the_same(session):
    t, _ = session
    sid = t._store.data["sessions"][0]["id"]
    c = t.compare(f"{sid}:2", f"{sid}:4")["compare"]
    assert c["faster"] is None and "ongeveer even snel" in c["verdict_nl"][0]
    assert all(s["faster"] is None for s in c["sectors"])
    assert len(c["verdict_nl"]) == 1                                                # no made-up "biggest difference"


def test_default_pick_is_best_against_latest_and_choices_are_listed(session):
    t, laps = session
    r = t.compare()
    assert len(r["choices"]) == 4 and all(":" in c["key"] for c in r["choices"])
    best = min((l for l in laps if not l["uncertain"]), key=lambda l: l["time_s"])
    assert r["a"].endswith(f":{best['n']}")
    assert r["b"] != r["a"] and r["b"].endswith(":4" if best["n"] != 4 else ":3")
    assert r["compare"] and r["default_nl"]


def test_bad_requests_say_why(session, tmp_path):
    t, _ = session
    sid = t._store.data["sessions"][0]["id"]
    for a, b in ((f"{sid}:2", f"{sid}:2"), ("x", f"{sid}:1"), (f"{sid}:2", None), ("../x:1", f"{sid}:1")):
        with pytest.raises(BadRequest):
            t.compare(a, b)
    with pytest.raises(NotFound):
        t.compare(f"{sid}:2", "abc123:1")
    with pytest.raises(NotFound):
        t.compare(f"{sid}:2", f"{sid}:7")
    empty = lp.LapTimer(tmp_path / "leeg", Clock())
    r = empty.compare()
    assert r["compare"] is None and "minstens twee ronden" in r["note_nl"]


def test_two_sessions_compare_with_dates_and_another_circuit_is_refused(tmp_path):
    clk = Clock()
    t = lp.LapTimer(tmp_path, clk)
    t.set_line({"lat": LAT0 - B / KY, "lon": LON0, "heading": 90.0})
    for _ in range(2):
        t.start()
        drive(t, clk, LAP_S * 2 + 3)
        t.stop()
        clk.t += 3600
    s1, s2 = t._store.data["sessions"]
    c = t.compare(f"{s1['id']}:1", f"{s2['id']}:1")["compare"]
    assert c["a"]["name_nl"].startswith("ronde 1 van ") and c["a"]["name_nl"] != c["b"]["name_nl"]
    # a session on a line 5 km away is another circuit
    s2["line"] = lp.line_from_heading(LAT0 + 0.05, LON0, 90.0, 30.0)
    with pytest.raises(BadRequest, match="hetzelfde circuit"):
        t.compare(f"{s1['id']}:1", f"{s2['id']}:1")


def test_lap_nl_matches_the_web_format():
    assert lp.lap_nl(17.3) == "17,30 s"
    assert lp.lap_nl(72.345) == "1:12,35" or lp.lap_nl(72.345) == "1:12,34"
    assert lp.lap_nl(None) == "–"
