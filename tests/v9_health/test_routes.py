"""The measurements on simulated cars, healthy and ailing, through the real server. Simulation only: nothing here was tried on a car."""
import asyncio
import json
import time

from aiohttp import FormData

from autocan.core.model import CanFrame
from autocan.extras.purchase import PurchaseCheck
from autocan.sim import VirtualCar
from autocan.v9.health import dpf, ev
from .test_crank import trace, wav
from .test_verdicts import idle_trace

KONA = {"make": "Hyundai", "model": "Kona Electric", "year": 2020}
FOCUS = {"make": "Ford", "model": "Focus", "year": 2017, "engine": "1.0 benzine"}
GOLF = {"make": "Volkswagen", "model": "Golf", "year": 2019, "engine": "2.0 diesel"}


async def battery(app, **options):
    await app.connect("kona", KONA, parked=True, **options)
    app.car.load_amps = 2.0
    job, view = await app.job("ev", {"phase": "rest"})
    assert job.state == "done", job.error
    return view["ev"]


async def test_healthy_battery_at_rest_and_under_load(app, monkeypatch):
    v = await battery(app)
    rest = v["rest"]
    assert len(rest["cells"]) == 98 and rest["soh"] == 96 and rest["step"] == 0.02 and abs(rest["amp"] - 2) < 0.2 and len(rest["temps"]) >= 4
    assert v["verdict"] == "goed" and "belasting" in " ".join(v["missing"])
    monkeypatch.setattr(ev, "LOAD_S", 1.0)
    monkeypatch.setattr(ev.measure, "__defaults__", (None, 1.0))
    app.car.load_amps = 180.0
    job, view = await app.job("ev", {"phase": "load"})
    assert job.state == "done", job.error
    assert abs(view["ev"]["load"]["amp"] - 180) < 1 and view["ev"]["verdict"] == "goed" and not view["ev"]["missing"]


async def test_weak_cell_is_named_and_reaches_the_purchase_check(app, monkeypatch):
    v = await battery(app, kwaal="cel")
    assert v["verdict"] != "goed" and any("Nummer 37" in p["text"] for p in v["parts"])
    monkeypatch.setattr(ev.measure, "__defaults__", (None, 1.0))
    app.car.load_amps = 180.0
    _, view = await app.job("ev", {"phase": "load"})
    assert view["ev"]["verdict"] == "slecht" and any("Nummer 37 zakt" in p["text"] for p in view["ev"]["parts"])
    batt = app.s.vehicle["traction_battery"]
    assert batt["soh"] == 71 and batt["cells"]["verdict"] == "slecht" and "Nummer 37" in batt["cells"]["text"]
    await app.scan()                                                # a new scan does not forget it
    assert app.s.vehicle["traction_battery"]["cells"]["verdict"] == "slecht"
    assert PurchaseCheck(lambda: app.s.vehicle)._check_traction_battery(app.s.vehicle)["state"] != "goed"      # how the cells weigh in: test_links.py
    row = view["ev"]["history"][0]
    assert row["simulated"] is True and "vin" not in json.dumps(view).lower()
    left = await app("DELETE", f"ev/{row['t']}")
    assert len(left["ev"]["history"]) == 1
    await app("DELETE", f"ev/{row['t']}", status=404)


async def cylinders(app, **options):
    await app.connect("focus", FOCUS, parked=True, **options)
    job, view = await app.job("cyl")
    assert job.state == "done", job.error
    return view


async def test_even_cylinders(app):
    view = await cylinders(app)
    c = view["cyl"]
    assert view["fuel"] == "petrol" and view["applies"] == {"ev": False, "dpf": view["applies"]["dpf"], "cyl": True}
    assert c["verdict"] == "goed" and c["weak"] is None and set(c["last"]["misfires"]) == {"1", "2", "3"}
    assert {x["kind"] for x in c["last"]["lists"]} == {"correction", "misfire"}


async def test_uneven_cylinder_is_named(app):
    c = (await cylinders(app, kwaal=["cilinder"]))["cyl"]
    assert c["verdict"] == "slecht" and c["weak"] == "2" and c["last"]["misfires"]["2"] == {"avg": 184, "now": 61, "fails": True, "max": 150}
    assert any("corrigeert cilinder 2" in p["text"] and "dezelfde cilinder" in p["text"] for p in c["parts"])


async def filter_of(app, **options):
    await app.connect("golf", GOLF, parked=True, **options)
    job, view = await app.job("dpf")
    assert job.state == "done", job.error
    return view["dpf"]


async def test_filter_of_a_healthy_and_of_an_ailing_diesel(app):
    good = await filter_of(app)
    assert good["verdict"] == "goed" and abs(good["last"]["values"]["since_km"] - 140) < 1 and good["can_watch"]
    await app.s.disconnect()
    bad = await filter_of(app, kwaal="roet")
    assert bad["verdict"] == "let op" and {p["id"] for p in bad["parts"] if p["verdict"] == "let op"} == {"soot", "interrupted"}
    assert bad["history"][0]["percent"] and bad["history"][0]["soot"] == 97.9                  # the same percentage as in the verdict


async def test_the_watch_only_runs_when_asked_and_stops(app):
    await app.connect("golf", GOLF, parked=True)
    await app("POST", "dpf/watch", {"on": True}, status=400)                # nothing measured yet: it does not know what to ask
    await app.job("dpf")
    assert (await app("GET", ""))["dpf"]["watching"] is False
    assert (await app("POST", "dpf/watch", {"on": True}))["dpf"]["watching"] is True
    assert (await app("POST", "dpf/watch", {"on": False}))["dpf"]["watching"] is False
    await app("POST", "dpf/watch", {"on": "ja"}, status=400)


class Fake:
    """Only what the watch looks at."""
    def __init__(self):
        self.said, self.speed = [], 80.0
        self.bus = self

    def fresh(self, key, _age):
        return self.speed

    def toast(self, level, text):
        self.said.append((level, text))


def test_the_watch_counts_burns_and_warns_when_one_is_cut_off():
    now, s, kept = [0.0], Fake(), []
    w = dpf.Watch(s, kept.append, lambda: now[0])
    w.state = {"km": 0.0, "burns": []}

    def look(values, speed=80.0, dt=20):
        now[0] += dt
        s.speed = speed
        w.seen(values)
    for _ in range(9):
        look({"since_km": 500.0, "active": 0})
    assert abs(w.state["km"] - 8 * 20 * 80 / 3600) < 0.01 and not s.said
    look({"since_km": 502.0, "active": 1})
    assert s.said[-1][0] == "info" and "Rij rustig door" in s.said[-1][1]
    look({"since_km": 1.0, "active": 0})
    assert w.state["burns"][-1]["done"] is True and len(s.said) == 1
    look({"since_km": 300.0, "active": 1})
    for _ in range(4):
        look({"since_km": 300.0, "active": 1}, speed=0.0)
    assert [x for x in s.said if "Rij nog even door" in x[1]] == [s.said[-1]]           # said once
    for _ in range(3):
        look({}, speed=None)                                                            # the ignition went off in the middle
    assert w.state["burns"][-1]["done"] is False and "onderbroken" in s.said[-1][1] and kept


async def test_a_car_without_these_values_gets_a_sentence(app):
    await app.connect("oude", parked=True)
    for path, body, word in (("ev", {"phase": "rest"}, "grote accu"), ("dpf", {}, "roetfilter"), ("cyl", {}, "per cilinder")):
        job, _ = await app.job(path, body)
        assert job.state == "error" and word in job.error, path
    await app("POST", "ev", {"phase": "x"}, status=400)


async def test_starter_trace_as_a_file_and_bad_uploads(app):
    def form(data, name="start.wav", **kw):
        f = FormData()
        for k, v in {"kind": "geluid", "cylinders": "4", **kw}.items():
            f.add_field(k, v)
        f.add_field("file", data, filename=name)
        return f
    _, v, m = trace("geluid", hz=8000, weak=2, size=0.55)
    view = await app("POST", "crank", data=form(wav([[x - 2400 for x in v], [a * 2000 for a in m]], 8000), order="1-3-4-2"))
    last = view["crank"]["last"]
    assert last["verdict"] == "slecht" and min(last["cylinders"], key=lambda r: r["percent"])["cylinder"] == 2 and len(last["trace"]["values"]) > 200
    await app("POST", "crank", data=form(b"niets"), status=400)
    await app("POST", "crank", data=form(b"niets", cylinders="vier"), status=400)
    await app("POST", "crank", {"kind": "stroom"}, status=400)
    await app("POST", "crank", data=form(b"niets"), status=403, headers={})


def record(app, name, t, rpm):
    from autocan.session import recorder
    d = recorder.recording_path(name)
    d.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"type": "header", "version": 1})]
    for a, r in zip(t, rpm):
        f = CanFrame(252, (int(max(0, r)) << 2).to_bytes(2, "big") + bytes(6), 1_700_000_000 + a)
        lines.append(json.dumps(f.to_json()))
    d.write_text("\n".join(lines))


async def test_idle_and_cranking_from_a_can_recording(app):
    record(app, "rustig.jsonl", *idle_trace(100, 0))
    record(app, "schudt.jsonl", *idle_trace(100, 20))
    record(app, "traag.jsonl", *idle_trace(4, 9, seconds=40))
    await app("POST", "cyl/idle", {"name": "rustig.jsonl"}, status=400)                # no DBC loaded: no engine speed known
    await app.s.dbc.load_bundled("fca_giorgio")
    view = await app("POST", "cyl/idle", {"name": "rustig.jsonl"})
    assert view["cyl"]["idle"]["verdict"] == "goed" and view["cyl"]["idle"]["signal"] == "ENGINE_RPM" and view["cyl"]["verdict"] == "goed"
    assert (await app("POST", "cyl/idle", {"name": "schudt.jsonl"}))["cyl"]["verdict"] == "slecht"
    r = await app("POST", "cyl/idle", {"name": "traag.jsonl"}, status=400)
    assert "Gewone OBD-waarden zijn te traag" in r["error"]
    t, v, _ = trace("toerental", hz=100, weak=3, size=0.4)
    record(app, "start.jsonl", t, v)
    view = await app("POST", "crank/recording", {"name": "start.jsonl", "cylinders": 4})
    assert view["crank"]["last"]["verdict"] == "slecht"
    await app("POST", "crank/recording", {"name": "../x", "cylinders": 4}, status=400)
    await app("POST", "crank/recording", {"cylinders": 4}, status=400)


async def test_only_a_person_in_the_app_starts_a_measurement(app):
    for path in ("ev", "dpf", "dpf/watch", "cyl", "cyl/idle", "crank/recording"):
        await app("POST", path, {}, status=403, headers={})
    await app("DELETE", "ev/1", status=403, headers={})
    assert (await app("GET", "", headers={}))["ev"]["verdict"] == "onbekend"
    assert not app.s.jobs.running()


async def test_measuring_needs_a_connection(app):
    for path in ("ev", "dpf", "cyl"):
        r = await app("POST", path, {"phase": "rest"}, status=409)
        assert r["error"]


def test_ailments_of_the_simulator():
    assert VirtualCar.from_options({"car": "kona", "kwaal": "cel,roet"}).kwaal == {"cel", "roet"} and not VirtualCar().kwaal
    try:
        VirtualCar(kwaal="griep")
    except ValueError as e:
        assert "kies uit" in str(e)
    else:
        raise AssertionError("onbekende kwaal geaccepteerd")


async def test_history_is_cleaned_with_the_garage_car(app):
    await app.connect("focus", FOCUS, parked=True)
    car = app.s.extras.garage.create({"name": "Focus", "vin": app.s.vehicle["vin"]})
    app.s.extras.garage.activate(car["id"])
    await app.job("cyl")
    assert (await app("GET", ""))["cyl"]["history"]
    app.s.extras.garage.delete(car["id"])
    assert not (await app("GET", ""))["cyl"]["history"]
    await asyncio.sleep(0)
    assert time.time()
