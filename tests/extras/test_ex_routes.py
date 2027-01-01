"""The whole extras package through HTTP against a fake session (no car, no hardware). All data fabricated."""
import asyncio
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.extras.routes import EXTRAS_KEY, add_routes, build_manager
from autocan.server.app import CLIENT_HEADER, UI_HEADER, UI_TOKEN_KEY, error_mw
from autocan.session.jobs import JobRunner
from autocan.session.settings import Settings
from autocan.session.signals import SignalBus

TOKEN = "tok-test"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}
T0 = 1_760_000_000.0


class FakeTrips:
    def __init__(self):
        self.running = False
        self.items = {"20251009-101500": {"id": "20251009-101500", "started": T0, "ended": T0 + 60, "summary": {"distance_km": 1.2, "max_speed_kmh": 80, "score": {"total": 77}},
                                          "samples": [{"t": float(i), "v": 40 + i, "n": 2000 + 10 * i, "ct": 90} for i in range(30)]}}

    def list(self):
        return [{k: v for k, v in t.items() if k != "samples"} for t in self.items.values()]

    def get(self, tid):
        from autocan.session.errors import NotFound
        if tid not in self.items:
            raise NotFound("Deze rit bestaat niet (meer).")
        return self.items[tid]

    def status(self):
        return {"running": self.running, "id": "20251009-101500" if self.running else None}


class Rec:
    def __init__(self):
        self.marks = []

    def mark(self, note):
        from autocan.session.errors import BadRequest
        if not self.marks and getattr(self, "idle", False):
            raise BadRequest("Er loopt geen opname.")
        self.marks.append(note)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    home = tmp_path / "home"
    (home / "recordings").mkdir(parents=True)
    frames = [CanFrame(0x123, bytes([1, 2, 3]), T0 + i * 0.01, 0) for i in range(20)]
    logfmt.write_frames(frames, home / "recordings" / "rit-1.jsonl", "jsonl")
    bus = SignalBus()
    events = []
    session = SimpleNamespace(home=home, bus=bus, trips=FakeTrips(), recorder=Rec(), jobs=JobRunner(lambda j: None), settings=Settings(home / "settings.json"),
                              vehicle={"vin": "ZARFAEBN7J7000000", "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}},
                              emit=lambda t, d: events.append((t, d)), version="test", conn=None, live=None, sgw=None, insights=None, perf=None)
    session.dtc_list = lambda: {"dtcs": [{"code": "P0420", "title_nl": "Katalysator", "severity": "let op", "ecu": "Motor"},
                                         {"code": "P0171", "title_nl": "Mengsel te arm", "severity": "let op", "ecu": "Motor"}]}
    session.signals_json = lambda: {"values": bus.snapshot()}
    session.recording_file = lambda name: __import__("autocan.session.recorder", fromlist=["x"]).resolve(name)
    session.events = events
    return session


@pytest.fixture
async def client(env):
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    mgr = add_routes(app, env)
    await mgr.start()
    async with TestClient(TestServer(app)) as c:
        c.fake, c.mgr = env, mgr
        yield c
    await mgr.close()


async def jget(c, path, **kw):
    r = await c.get(path, **kw)
    return r.status, await r.json()


async def jpost(c, path, body=None, method="post", headers=None):
    r = await getattr(c, method)(path, json=body if body is not None else {}, headers=headers or {})
    return r.status, await r.json()


# ---- garage / maintenance ----------------------------------------------------------------------------------------------------------
async def test_what_is_known_about_the_model_of_a_garage_car(client):
    alfa = await (await client.post("/api/garage", json={"name": "Alfa", "make": "Alfa Romeo", "model": "Giulia", "year": 2024, "engine": "2.0"}, headers=UI)).json()
    other = await (await client.post("/api/garage", json={"name": "Golf", "make": "Volkswagen", "model": "Golf"}, headers=UI)).json()
    f = (await (await client.get(f"/api/garage/{alfa['id']}/facts", headers=UI)).json())["facts"]
    assert f["model"] == "Giulia" and f["engine"] == "2.0 benzine" and any("24V510" in r["refs"].get("us", "") for r in f["recalls"])
    assert (await (await client.get(f"/api/garage/{other['id']}/facts", headers=UI)).json())["facts"] is None
    assert (await client.get("/api/garage/onbekend/facts", headers=UI)).status in (400, 404)


async def test_garage_and_maintenance_http_roundtrip(client):
    s, car = await jpost(client, "/api/garage", {"name": "Giulia", "vin": "ZARFAEBN7J7000000", "km": 41000, "fuel_price_eur_l": 1.85})
    assert s == 200 and car["id"]
    assert client.fake.settings.get("brandstofprijs_eur_l") == 1.85            # the active car's price reaches the settings
    s, g = await jget(client, "/api/garage")
    assert g["active"] == car["id"] and len(g["cars"]) == 1
    s, upd = await jpost(client, f"/api/garage/{car['id']}", {"km": 42000}, method="put")
    assert upd["km"] == 42000
    s, it = await jpost(client, "/api/maintenance", {"title": "Olie", "interval_km": 15000, "last_km": 28000})
    assert it["status"] == "binnenkort" and it["remaining_km"] == 1000
    s, done = await jpost(client, f"/api/maintenance/{it['id']}/done", {})
    assert done["last_km"] == 42000
    r = await client.delete(f"/api/garage/{car['id']}")
    assert r.status == 400 and "confirm" in (await r.json())["error"]
    r = await client.delete(f"/api/garage/{car['id']}?confirm=1")
    assert r.status == 200 and (await r.json())["maintenance_removed"] == 1
    assert client.fake.settings.get("brandstofprijs_eur_l") is None            # the car is gone: its price is not kept
    s, m = await jget(client, "/api/maintenance")
    assert m["items"] == []


async def test_odometer_signal_updates_the_active_car(client):
    await jpost(client, "/api/garage", {"name": "A", "km": 100})
    client.fake.bus.publish("odometer", 250.0, "km", "obd")
    s, g = await jget(client, "/api/garage")
    assert g["cars"][0]["km"] == 250.0 and g["cars"][0]["km_source"] == "obd"


# ---- advice / mode06 / bookmark / alerts / rates ---------------------------------------------------------------------------------------
async def test_dtc_advice_uses_the_stored_codes_automatically(client):
    s, a = await jget(client, "/api/dtc/P0420/advice")
    assert s == 200 and a["drive"] == "ja" and "P0171" in a["order_nl"]             # P0171 is stored: solve it first
    s, a = await jget(client, "/api/dtc/P0420/advice?others=P0300")
    assert a["order_nl"] and "P0300" in a["order_nl"] and "P0171" not in a["order_nl"]
    s, a = await jget(client, "/api/dtc/P0300/advice?mil_flashing=1")
    assert a["drive"] == "nee"
    s, e = await jget(client, "/api/dtc/hallo/advice")
    assert s == 400 and "P0420" in e["error"]
    s, t = await jget(client, "/api/dtc/triage")
    assert [i["code"] for i in t["items"]] == ["P0171", "P0420"]


async def test_mode06_without_adapter_is_polite(client):
    s, m = await jget(client, "/api/mode06")
    assert s == 200 and m["available"] is False and "Geen adapter" in m["reason_nl"]


async def test_bookmark_goes_to_recording_and_list(client):
    client.fake.bus.publish("speed", 87.0, "km/u", "obd")
    client.fake.bus.publish("rpm", 3100, "tpm", "obd")
    s, b = await jpost(client, "/api/log/bookmark", {"note": "motor hapert"})
    assert b["saved_in"] == ["opname", "markeringen"] and b["values"] == {"speed": 87.0, "rpm": 3100.0}
    assert client.fake.recorder.marks == ["Markering: motor hapert"]
    s, lst = await jget(client, "/api/log/bookmarks")
    assert lst["items"][0]["note"] == "motor hapert" and "lat" not in json.dumps(lst)
    client.fake.recorder.idle = True
    client.fake.recorder.marks.clear()
    s, b2 = await jpost(client, "/api/log/bookmark", {})
    assert b2["saved_in"] == ["markeringen"] and b2["note"] == "markering"
    s, e = await jpost(client, "/api/log/bookmark", {"note": 5})
    assert s == 400


async def test_alerts_roundtrip_and_event(client):
    s, g = await jpost(client, "/api/alerts", {"rules": [{"signal": "coolant_temp", "op": ">", "threshold": 100, "sustain_s": 0}]}, method="put")
    assert s == 200 and g["rules"][0]["state"] == "geen waarde"
    client.fake.bus.publish("coolant_temp", 120.0, "°C", "obd", "Koelvloeistof")
    client.mgr.alerts.tick()
    ev = [e for t, e in client.fake.events if t == "alert"]
    assert ev and ev[0]["source"] == "gebruiker" and ev[0]["title_nl"].startswith("Koelvloeistof boven 100")
    s, e = await jpost(client, "/api/alerts", {"rules": [{"signal": "x", "op": "!!", "threshold": 1}]}, method="put")
    assert s == 400


async def test_rates_and_hints(client):
    bus = client.fake.bus
    for i in range(12):
        bus.publish("speed", 50.0 + i, "km/u", "obd", "Snelheid", t=__import__("time").time() - (12 - i) * 0.1)
    s, r = await jget(client, "/api/rates")
    ch = {c["key"]: c for c in r["channels"]}
    assert ch["speed"]["hz"] == pytest.approx(10.0, rel=0.2) and "minder vaak" in r["note_nl"]
    s, h = await jget(client, "/api/rates/hints?features=dyno,tijden")
    assert s == 200 and h["plan"]["fast"] == [] and h["pids"] == []            # no live polling in this fake session


# ---- gps / trips / laps -------------------------------------------------------------------------------------------------------------
async def test_gps_into_a_running_trip_and_gpx_export(client):
    t = __import__("time").time()
    client.fake.trips.running = True
    for i in range(6):
        s, r = await jpost(client, "/api/gps", {"lat": 50.88 + i * 1e-4, "lon": 4.70, "accuracy_m": 6, "speed_ms": 12.0, "t": t + i})
        assert r["stored"] is True and r["trip_id"] == "20251009-101500"
    s, st = await jget(client, "/api/gps")
    assert "lat" not in st and st["has_fix"] is True                                    # coordinates are never read back
    resp = await client.get("/api/trips/20251009-101500/export.gpx")
    body = await resp.text()
    assert resp.status == 200 and "<trkpt" in body and body.count("<trkpt") == 6 and resp.headers["Content-Disposition"].endswith('.gpx"')
    resp = await client.get("/api/trips/20251009-101500/export.kml")
    assert resp.status == 200 and "gx:Track" in await resp.text()
    r = await client.get("/api/trips/20240101-000000/export.gpx")
    assert r.status == 404 and "geen GPS-punten" in (await r.json())["error"]
    s, e = await jpost(client, "/api/gps", {"lat": 200, "lon": 4})
    assert s == 400


async def test_lap_timer_http_flow(client):
    s, st = await jpost(client, "/api/laps", {"action": "set_line", "lat": 50.88, "lon": 4.7, "heading": 90})
    assert st["line"]["a"] and "halve seconde" in st["limit_nl"]
    s, st = await jpost(client, "/api/laps", {"action": "start"})
    assert st["running"] is True
    s, st = await jpost(client, "/api/laps", {"action": "stop"})
    assert st["running"] is False
    s, e = await jpost(client, "/api/laps", {"action": "dans"})
    assert s == 400


# ---- dyno --------------------------------------------------------------------------------------------------------------------------------
async def test_dyno_needs_weight_and_analyses_a_trip(client):
    s, e = await jpost(client, "/api/dyno/run", {})
    assert s == 400 and "gewicht" in e["error"]
    s, st = await jget(client, "/api/dyno")
    assert st["needs_weight"] and "schatting" in st["explain_nl"].lower() and st["polling_hint"]["pids"][:2] == [0x0D, 0x0C]
    # the fake trip has no real pull: a clear Dutch error, not a made-up number
    s, e = await jpost(client, "/api/dyno/run", {"weight_kg": 1400, "source": "trip", "trip_id": "20251009-101500"})
    assert s == 400 and "Geen bruikbare optrekrun" in e["error"]
    # a trip that does contain a full-throttle pull (2 Hz samples, like the trip recorder keeps them)
    client.fake.trips.items["20251009-111500"] = {"id": "20251009-111500", "started": T0, "ended": T0 + 20, "summary": {},
        "samples": [{"t": i * 0.5, "v": round(30 + 10.8 * i * 0.5), "n": round((30 + 10.8 * i * 0.5) * 35), "p": 100} for i in range(14)]}
    s, rec = await jpost(client, "/api/dyno/run", {"weight_kg": 1400, "source": "trip", "trip_id": "20251009-111500"})
    assert s == 200 and rec["label_nl"] == "Schatting, geen meting" and rec["peak"]["kw"] > 20 and rec["quality"] == "laag"
    assert rec["warnings_nl"][0].startswith("Ritten worden maar twee keer")
    s, st = await jget(client, "/api/dyno")
    assert [r["id"] for r in st["results"]] == [rec["id"]]
    r = await client.delete(f"/api/dyno/{rec['id']}")
    assert r.status == 200 and (await jget(client, "/api/dyno"))[1]["results"] == []
    s, e = await jpost(client, "/api/dyno/run", {"weight_kg": 1400, "source": "trip", "trip_id": "20240101-000000"})
    assert s == 404


async def test_dyno_live_job_can_be_started_and_cancelled(client):
    s, job = await jpost(client, "/api/dyno/run", {"weight_kg": 1400, "max_wait_s": 30})
    assert s == 200 and job["kind"] == "dyno" and job["state"] == "running"
    await asyncio.sleep(0.1)
    j = await client.fake.jobs.cancel(job["id"])
    assert j.state == "cancelled" and client.mgr.live_dyno.phase == "uit"


# ---- doctor ------------------------------------------------------------------------------------------------------------------------------
async def test_doctor_without_adapter_runs_as_job(client):
    s, job = await jpost(client, "/api/doctor/run", {})
    assert s == 200 and job["kind"] == "doctor"
    for _ in range(50):
        await asyncio.sleep(0.05)
        j = client.fake.jobs.get(job["id"])
        if j.state != "running":
            break
    assert j.state == "done" and j.result["verdict"] == "probleem"
    s, g = await jget(client, "/api/doctor/run")
    assert g["last"]["verdict"] == "probleem" and "iPhone" in g["ios_note_nl"]


# ---- integrations: a human only -----------------------------------------------------------------------------------------------------------
async def test_integrations_put_refuses_agents_and_scripts(client):
    body = {"http": {"enabled": True, "url": "http://127.0.0.1:9/x"}}
    s, e = await jpost(client, "/api/integrations", body, method="put")
    assert s == 403 and "mens" in e["error"]
    s, e = await jpost(client, "/api/integrations", body, method="put", headers={**UI, CLIENT_HEADER: "mcp"})
    assert s == 403
    s, e = await jpost(client, "/api/integrations", body, method="put", headers={UI_HEADER: "fout", "Origin": "http://127.0.0.1"})
    assert s == 403
    s, g = await jget(client, "/api/integrations")
    assert g["config"]["http"]["enabled"] is False
    s, ok_ = await jpost(client, "/api/integrations", {"http": {"url": "http://127.0.0.1:9/x"}}, method="put", headers=UI)
    assert s == 200 and ok_["config"]["http"]["url"] == "http://127.0.0.1:9/x" and ok_["config"]["http"]["enabled"] is False
    s, e = await jpost(client, "/api/integrations/test", {"target": "http"})
    assert s == 403


# ---- export / convert ----------------------------------------------------------------------------------------------------------------------
async def test_export_catalog_and_zip_contents(client):
    client.fake.bus.publish("speed", 50.0, "km/u", "obd", "Snelheid")
    s, cat = await jget(client, "/api/export/catalog")
    items = {i["id"]: i for i in cat["items"]}
    assert items["ritten"]["available"] and items["ritten"]["count"] == 1 and items["opnames"]["available"] and items["foutcodes"]["count"] == 2
    assert items["rondetijden"]["available"] is False and "csv" in items["foutcodes"]["formats"]
    s, res = await jpost(client, "/api/export", {"what": ["foutcodes", "ritten", "opnames", "signalen", "instellingen", "garage"],
                                                  "format": {"opnames": "savvycan", "ritten": "csv"}, "excel": True})
    assert s == 200 and res["file"].endswith(".zip")
    r = await client.get(res["download"])
    z = zipfile.ZipFile(io.BytesIO(await r.read()))
    names = z.namelist()
    assert {"manifest.json", "LEESMIJ.txt", "foutcodes/foutcodes.csv", "ritten/overzicht.csv", "ritten/20251009-101500.csv", "opnames/rit-1.csv",
            "waarden/waarden.csv", "instellingen/instellingen.json"} <= set(names)
    fc = z.read("foutcodes/foutcodes.csv").decode("utf-8-sig")
    assert fc.splitlines()[0].startswith("code;titel") and "P0420" in fc and "ja" in fc
    assert z.read("opnames/rit-1.csv").decode().startswith("Time Stamp,ID,Extended,Dir,Bus,LEN")
    assert "Wachtwoorden" in z.read("LEESMIJ.txt").decode()
    man = json.loads(z.read("manifest.json"))
    assert [i["id"] for i in man["items"]][0] == "foutcodes"
    assert "token" not in z.read("instellingen/instellingen.json").decode().lower() or '"has_' in z.read("instellingen/instellingen.json").decode().lower()


async def test_export_survives_a_broken_item_and_validates(client):
    s, e = await jpost(client, "/api/export", {"what": []})
    assert s == 400
    s, e = await jpost(client, "/api/export", {"what": ["bestaatniet"]})
    assert s == 400
    s, e = await jpost(client, "/api/export", {"what": ["foutcodes"], "format": {"foutcodes": "gpx"}})
    assert s == 400 and "csv" in e["error"]
    s, res = await jpost(client, "/api/export", {"what": ["rondetijden", "markeringen", "foutcodes"]})
    assert s == 200
    byid = {i["id"]: i for i in res["items"]}
    assert byid["rondetijden"]["warnings"] and byid["foutcodes"]["files"]               # one empty item does not lose the rest


async def test_export_file_download_rejects_path_tricks(client):
    for bad in ("..%2Fsettings.json", "nietbestaand.zip", ".hidden"):
        r = await client.get("/api/export/file/" + bad)
        assert r.status in (400, 404)


async def test_trip_export_gpx_inside_zip_is_reported_when_missing(client):
    s, res = await jpost(client, "/api/export", {"what": ["ritten"], "format": "gpx"})
    assert s == 200 and any("geen GPS-punten" in w for w in res["items"][0]["warnings"])


async def test_convert_recording_and_upload(client):
    s, res = await jpost(client, "/api/logs/convert", {"recording": "rit-1.jsonl", "to": "crtd"})
    assert s == 200 and res["frames"] == 20 and res["to"] == "crtd" and res["download"].startswith("/api/export/file/")
    r = await client.get(res["download"])
    assert (await r.text()).splitlines()[1].split()[1] == "1R11"
    # upload a candump file and get a Vector BLF back
    data = "".join(f"({T0 + i * 0.01:.6f}) can0 123#0102\n" for i in range(5)).encode()
    fd = FormData()
    fd.add_field("file", data, filename="auto.log")
    fd.add_field("to", "blf")
    r = await client.post("/api/logs/convert", data=fd)
    res = await r.json()
    assert r.status == 200 and res["from"] == "candump" and res["frames"] == 5
    blf = await (await client.get(res["download"])).read()
    assert blf[:4] == b"LOGG"
    # bad requests
    s, e = await jpost(client, "/api/logs/convert", {"recording": "rit-1.jsonl", "to": "pdf"})
    assert s == 400
    s, e = await jpost(client, "/api/logs/convert", {"recording": "bestaat-niet.jsonl", "to": "asc"})
    assert s in (400, 404)
    fd = FormData()
    fd.add_field("file", b"dit is tekst, geen log\nregel twee\n", filename="x.txt")
    fd.add_field("to", "asc")
    r = await client.post("/api/logs/convert", data=fd)
    assert r.status == 400 and "herkennen we niet" in (await r.json())["error"]
    s, f = await jget(client, "/api/logs/formats")
    assert {x["id"] for x in f["formats"]} >= {"asc", "candump", "savvycan", "crtd", "blf"}


async def test_build_manager_works_with_a_nearly_empty_session(tmp_path):
    bare = SimpleNamespace(bus=SignalBus(), home=tmp_path)
    mgr = build_manager(bare)
    await mgr.start()
    assert (await mgr.exporter.catalog())["items"]
    assert mgr.dtc_advice("P0420")["drive"] == "ja"
    assert mgr.rate_hints()["plan"]["fast"] == []
    await mgr.close()


async def test_rate_hints_with_live_polling(tmp_path):
    bus = SignalBus()
    live = SimpleNamespace(pids=[0x0D, 0x0C, 0x05, 0x0F, 0x2F], fast={0x0D, 0x0C}, interval_ms=250, running=True)
    mgr = build_manager(SimpleNamespace(bus=bus, home=tmp_path, live=live))
    await mgr.start()
    h = mgr.rate_hints(["dyno"])
    assert sorted(h["plan"]["fast"]) == [0x0C, 0x0D] and h["missing_pids"] == [0x49]
    assert any(x["id"] == "ontbreekt" and "pedal_d" in x["text_nl"] for x in h["suggestions"])
    assert h["pids"] == live.pids and h["plan"]["slow"] == [0x05, 0x0F, 0x2F] and h["plan"]["requests_per_round"] == 2
    await mgr.close()


async def test_fuel_price_follows_the_active_car_but_first_car_keeps_a_global_price(client):
    client.fake.settings.update({"brandstofprijs_eur_l": 1.7})
    s, a = await jpost(client, "/api/garage", {"name": "Eerste"})                 # first car, no price: the user's own price stays
    assert client.fake.settings.get("brandstofprijs_eur_l") == 1.7
    s, b = await jpost(client, "/api/garage", {"name": "Tweede", "fuel_price_eur_l": 2.1})
    await jpost(client, f"/api/garage/{b['id']}", {"activate": True}, method="put")
    assert client.fake.settings.get("brandstofprijs_eur_l") == 2.1
    await jpost(client, f"/api/garage/{a['id']}", {"activate": True}, method="put")  # switching to a car without a price: unknown
    assert client.fake.settings.get("brandstofprijs_eur_l") is None


async def test_lap_event_is_emitted(client):
    import math
    lat0, lon0 = 50.88, 4.70
    kx, ky = math.cos(math.radians(lat0)) * 111_320.0, 110_574.0
    await jpost(client, "/api/laps", {"action": "set_line", "lat": lat0, "lon": lon0, "heading": 90})
    await jpost(client, "/api/laps", {"action": "start"})
    t = __import__("time").time() - 200
    for k, x in enumerate([-5, 5, -5, 5]):
        tt = t + (0 if k < 2 else 60) + (k % 2)
        await jpost(client, "/api/gps", {"lat": lat0, "lon": lon0 + x / kx, "accuracy_m": 5, "t": tt})
    laps = [d for e, d in client.fake.events if e == "lap"]
    assert len(laps) == 1 and laps[0]["n"] == 1 and "Ronde 1" in laps[0]["text_nl"]


async def test_lap_compare_over_http(client):
    """Two laps of a fabricated oval (lap 2 is 1 s slower) through GET /api/lap-compare; bad picks get a Dutch 400/404."""
    import math
    lat0, lon0, a, b, lap_s = 50.88, 4.70, 45.0, 25.0, 17.3
    kx, ky = math.cos(math.radians(lat0)) * 111_320.0, 110_574.0
    laps = client.mgr.laps
    await jpost(client, "/api/laps", {"action": "set_line", "lat": lat0 - b / ky, "lon": lon0, "heading": 90})
    await jpost(client, "/api/laps", {"action": "start"})
    t0 = __import__("time").time() - 300
    s, theta = 0.37, -0.6
    while theta < 2 * math.pi * 3 + 0.5:
        slow = 2 * math.pi * 1.3 < theta < 2 * math.pi * 1.7                     # lap 2 drives 40 % of the lap at 85 % of the speed
        theta += (2 * math.pi / lap_s) * (0.85 if slow else 1.0)
        laps.feed({"t": t0 + s, "lat": lat0 - b * math.cos(theta) / ky, "lon": lon0 + a * math.sin(theta) / kx, "acc": 5.0, "spd": 15.0})
        s += 1.0
    st, done = await jpost(client, "/api/laps", {"action": "stop"})
    assert st == 200 and done["finished"]["lap_count"] == 3
    sid = done["finished"]["id"]
    st, r = await jget(client, f"/api/lap-compare?a={sid}:1&b={sid}:2")
    assert st == 200 and r["compare"]["faster"] == "a" and r["compare"]["diff_s"] > 0.8
    assert len(r["compare"]["sectors"]) == 3 and r["compare"]["verdict_nl"][0].startswith("Ronde 1 was")
    st, d = await jget(client, "/api/lap-compare")
    assert st == 200 and len(d["choices"]) == 3 and d["compare"] is not None
    st, e = await jget(client, f"/api/lap-compare?a={sid}:1&b={sid}:1")
    assert st == 400 and "verschillende" in e["error"]
    st, e = await jget(client, f"/api/lap-compare?a={sid}:1&b=ffff:1")
    assert st == 404
