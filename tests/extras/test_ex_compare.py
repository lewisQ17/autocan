"""Ritten vergelijken: two fabricated trips, differences, overlay and the "same road?" honesty."""
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.extras import compare as cm
from autocan.extras.routes import add_routes
from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.session.errors import BadRequest, NotFound
from autocan.session.jobs import JobRunner
from autocan.session.settings import Settings
from autocan.session.signals import SignalBus


def trip(tid, km, dur, score, l100, events=(), speeds=(40, 60, 80), name=None, parts=(70, 80, 90)):
    return {"id": tid, "name": name, "started": 1_760_000_000.0, "reason": "auto",
            "summary": {"distance_km": km, "duration_s": dur, "avg_speed_kmh": km / dur * 3600 if dur else None, "max_speed_kmh": max(speeds),
                        "fuel": {"l100": l100, "liters": km * l100 / 100} if l100 is not None else None,
                        "score": {"totaal": score, "onderdelen": {"rustig": {"score": parts[0]}, "motor_zorg": {"score": parts[1]}, "zuinig": {"score": parts[2]}}}},
            "events": [{"t": 10 + i, "kind": k, "title_nl": k} for i, k in enumerate(events)],
            "samples": [{"t": float(i * 10), "v": float(s), "n": 1500 + 20 * s, "ct": 70 + i} for i, s in enumerate(speeds)]}


def line(lat0, lon0, n=20, step=0.001):
    return [{"lat": lat0 + i * step, "lon": lon0, "t": float(i)} for i in range(n)]


def test_rows_differences_and_better_side():
    a = trip("a", 20.0, 1500, 62, 7.8, ["hard optrekken", "hard optrekken"])
    b = trip("b", 20.4, 1560, 81, 6.4, ["hard optrekken"])
    r = cm.compare(a, b)
    rows = {x["id"]: x for x in r["rows"]}
    assert rows["score"]["better"] == "b" and rows["l100"]["better"] == "b" and rows["events"]["better"] == "b"
    assert rows["distance_km"]["better"] is None and rows["duration_s"]["a"] == 25.0
    assert rows["score"]["diff"] == 19 and rows["score"]["diff_nl"].startswith("+")
    assert any("rit B" in x and "hoger" in x for x in r["verdict_nl"])
    assert r["event_rows"] == [{"title_nl": "hard optrekken", "a": 2, "b": 1}]
    assert r["has_overlay"] and {s["key"] for s in r["overlay"]} >= {"v", "n", "ct"}


def test_unknown_stays_unknown_and_no_winner_is_invented():
    a = trip("a", 20.0, 1500, 62, None)
    b = trip("b", 20.4, 1560, 62, 6.4)
    r = cm.compare(a, b)
    row = next(x for x in r["rows"] if x["id"] == "l100")
    assert row["a"] is None and row["diff"] is None and row["better"] is None and "Onbekend" in row["diff_nl"]
    assert next(x for x in r["rows"] if x["id"] == "score")["better"] == "gelijk"
    assert not any("verbruikte" in x for x in r["verdict_nl"])


def test_same_and_different_route_from_gps():
    a, b = trip("a", 10, 900, 70, 6), trip("b", 10, 900, 70, 6.5)
    same = cm.compare(a, b, line(50.8, 4.7), line(50.8001, 4.7001))
    assert same["route"]["same_route"] is True
    diff = cm.compare(a, b, line(50.8, 4.7), line(51.2, 5.1))
    assert diff["route"]["same_route"] is False
    assert diff["verdict_nl"][0].startswith("Dit waren waarschijnlijk twee verschillende wegen")
    assert not any("verbruikte" in x for x in diff["verdict_nl"])            # no fuel verdict across different roads
    none = cm.compare(a, b)
    assert none["route"]["same_route"] is None and "weten we niet" in none["route"]["note_nl"]
    far = cm.compare(trip("a", 10, 900, 70, 6), trip("b", 30, 2000, 70, 6))
    assert far["route"]["same_route"] is False


def test_route_is_thinned_and_bad_points_dropped():
    pts = line(50.0, 4.0, 2000, 0.00001) + [{"lat": 999, "lon": 4}, {"lat": None, "lon": 1}]
    r = cm.compare(trip("a", 5, 600, 70, 6), trip("b", 5, 600, 70, 6), pts, pts)
    assert len(r["route"]["a"]) <= cm.MAX_ROUTE_POINTS and all(abs(p["lat"]) <= 90 for p in r["route"]["a"])


def test_overlay_is_downsampled():
    big = trip("a", 5, 600, 70, 6, speeds=list(range(1000)))
    r = cm.compare(big, trip("b", 5, 600, 70, 6))
    assert max(len(s["a"]) for s in r["overlay"]) <= cm.MAX_OVERLAY_POINTS + 1


def test_same_trip_is_refused():
    t = trip("a", 5, 600, 70, 6)
    with pytest.raises(BadRequest):
        cm.compare(t, dict(t))
    with pytest.raises(BadRequest):
        cm.compare(t, None)


@pytest.fixture
async def client(tmp_path):
    home = tmp_path / "home"
    (home / "recordings").mkdir(parents=True)
    trips = {"20251009-101500": trip("20251009-101500", 20, 1500, 62, 7.8, ["x"]), "20251010-101500": trip("20251010-101500", 20, 1500, 80, 6.1)}

    class T:
        running = False

        def list(self):
            return [{k: v for k, v in t.items() if k != "samples"} for t in trips.values()]

        def get(self, tid):
            if tid not in trips:
                raise NotFound("Deze rit bestaat niet (meer).")
            return trips[tid]

        def status(self):
            return {"running": False, "id": None}

    bus = SignalBus()
    sess = SimpleNamespace(home=home, bus=bus, trips=T(), recorder=None, jobs=JobRunner(lambda j: None), settings=Settings(home / "settings.json"),
                           vehicle=None, emit=lambda t, d: None, version="t", conn=None, live=None, sgw=None, insights=None, perf=None)
    sess.signals_json = lambda: {"values": {}}
    sess.dtc_list = lambda: {"dtcs": []}
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    mgr = add_routes(app, sess)
    await mgr.start()
    async with TestClient(TestServer(app)) as c:
        c.mgr = mgr
        yield c
    await mgr.close()


async def test_http_compare(client):
    # GPS of trip a (stored while it ran) is used for the route
    for p in line(50.8, 4.7, 5):
        client.mgr.gps._append("20251009-101500", {**p, "acc": 5.0})
    r = await client.get("/api/trip-compare?a=20251009-101500&b=20251010-101500")
    j = await r.json()
    assert r.status == 200 and j["a"]["id"] == "20251009-101500" and any(x["id"] == "score" and x["better"] == "b" for x in j["rows"])
    assert len(j["route"]["a"]) == 5 and j["route"]["b"] == []
    r = await client.get("/api/trip-compare?a=20251009-101500&b=20251009-101500")
    assert r.status == 400
    r = await client.get("/api/trip-compare?a=20251009-101500")
    assert r.status == 400
    r = await client.get("/api/trip-compare?a=20251009-101500&b=20990101-000000")
    assert r.status == 404
