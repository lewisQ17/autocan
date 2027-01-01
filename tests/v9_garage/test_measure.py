import asyncio
import math
import random
import time
from types import SimpleNamespace

import pytest

from autocan.service.pdf_report import extract_text
from autocan.session.drive import PerfTimers, perf_range
from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus
from autocan.v9.garage import battery, drag, tyres

TEST = {"t": time.time(), "rust": {"volt": 12.45}, "start": {"min_volt": 9.3}, "laden": {"mediaan": 14.6}}
T0 = 1_700_000_000.0


# ---- battery -------------------------------------------------------------------------------------------------------
def test_same_reading_means_something_else_for_another_battery_and_temperature():
    flooded, agm = battery.judge(TEST, "nat", 21), battery.judge(TEST, "agm", 21)
    assert flooded["percent"] == 81 and agm["percent"] == 62
    by = lambda r: {p["id"]: p["verdict"] for p in r["parts"]}  # noqa: E731
    assert by(flooded)["rust"] == "goed" and by(agm)["rust"] == "let op"
    assert by(flooded)["start"] == "slecht" and by(battery.judge(TEST, "nat", -5))["start"] == "let op"
    assert by(battery.judge(TEST, "nat", None))["start"] is None and by(battery.judge(TEST, "nat", -20))["start"] is None
    li = battery.judge({"rust": {"volt": 13.2}}, "lithium", 20)
    assert li["percent"] is None and li["verdict"] == "onbekend"
    assert battery.judge({}, "nat", 20, load={"off": 14.2, "on": 12.9})["verdict"] == "slecht"


def wave(dead=False, amp=0.08, n=6000, noise=0.002):
    """Six-pulse rectifier on a battery; with a dead diode one of the six pulses is missing."""
    rnd = random.Random(1)
    t = [i * 1e-5 for i in range(n)]
    v = []
    for x in t:
        phase = (x * 400) % 1.0 * 6
        k = int(phase)
        h = math.cos((phase - k - 0.5) * math.pi / 3) - 0.866
        if dead and k == 3:
            h = -0.866 * math.sin((phase - k) * math.pi)
        v.append(14.1 + amp * h / 0.134 + rnd.uniform(-noise, noise))
    return t, v


def test_ripple_finds_a_missing_wave_and_a_high_level():
    good, bad = battery.ripple(*wave()), battery.ripple(*wave(dead=True))
    assert good["rms"] < 0.1 and not good["uneven"] and good["waves"] > 100 and good["dc"] == pytest.approx(14.15, abs=0.05)
    assert bad["uneven"] and battery.judge({}, "nat", None, ripple=bad)["verdict"] != "goed"
    assert battery.judge({}, "nat", None, ripple=good)["verdict"] == "goed"
    loud = battery.ripple(*wave(dead=True, amp=0.25))
    assert loud["rms"] >= 0.3 and battery.judge({}, "nat", None, ripple=loud)["verdict"] == "slecht"


def test_scope_file_units_decimals_and_nonsense():
    rows = "\n".join(f"{i * 0.01:.2f};{14100 + i % 5}".replace(".", ",") for i in range(200))
    t, v = battery.read_scope("Time;Channel A\n(ms);(mV)\n\n" + rows)
    assert t[1] == pytest.approx(1e-5) and v[0] == pytest.approx(14.1)
    t, v = battery.read_scope("x,y\n" + "\n".join(f"{i},1.5" for i in range(120)))
    assert len(t) == 120 and v[3] == 1.5
    for bad in ("", "a,b\n1,2", "\n".join("1,2" for _ in range(200))):
        with pytest.raises(BadRequest):
            battery.read_scope(bad)


def test_decline_is_seen_with_the_temperature_taken_out(tmp_path):
    now = [time.time()]
    tests = battery.Tests(tmp_path, clock=lambda: now[0])
    out = tests.judge("a", {"kind": "agm", "temp": 21}, {**TEST, "t": now[0], "start": {"min_volt": 10.6}}, False)
    assert out["view"]["trend"] is None
    now[0] += 86400 * 200
    out = tests.judge("a", {"kind": "agm", "temp": 4}, {**TEST, "t": now[0], "start": {"min_volt": 10.2}}, False)
    assert "even goed" in out["view"]["trend"]                                        # 0.4 V lower, but 17 degrees colder
    now[0] += 86400
    out = tests.judge("a", {"kind": "agm", "temp": 21}, {**TEST, "t": now[0], "start": {"min_volt": 9.8}}, False)
    assert "achteruit" in out["view"]["trend"] and len(out["view"]["tests"]) == 3 and out["view"]["kind"] == "agm"
    with pytest.raises(BadRequest):
        tests.judge("a", {"kind": "agm"}, {**TEST, "t": now[0] - 86400}, False)
    assert battery.Tests(tmp_path).last("a")["start"] == 9.8 and tests.view("b")["tests"] == []


async def test_load_step_compares_off_and_on():
    bus = SignalBus()
    job = SimpleNamespace(update=lambda *a: None)
    session = SimpleNamespace(bus=bus)

    async def car():
        t0 = time.monotonic()
        while True:
            bus.publish("rpm", 850, "tpm", "obd", "", time.time())
            bus.publish("ecu_voltage", 14.2 if time.monotonic() - t0 < 0.3 else 13.6, "V", "obd", "", time.time())
            await asyncio.sleep(0.02)
    task = asyncio.create_task(car())
    try:
        out = await battery.load_step(session, job, 0.3, 0.5, 0.2)
    finally:
        task.cancel()
    assert out["off"] == 14.2 and out["on"] == 13.6
    with pytest.raises(BadRequest):
        await battery.load_step(session, job, 0.1, 0.1, 0.05)                          # nothing comes in


async def test_battery_routes(app):
    await app("POST", "battery/judge", {"kind": "agm", "temp": 10}, status=400)          # no test yet
    await app("POST", "battery/load", status=409)                                       # not connected
    t, v = wave(n=3000)
    res = await app("POST", "battery/ripple", {"text": "s,V\n" + "\n".join(f"{a},{b}" for a, b in zip(t, v))})
    assert res["points"] == 3000
    out = await app("POST", "battery/judge", {"kind": "agm", "temp": 10})
    assert out["parts"][0]["id"] == "rimpel" and (await app("GET", "battery"))["kind"] == "agm"


# ---- tyres ---------------------------------------------------------------------------------------------------------
def test_tyre_sets_count_their_own_kilometres(tmp_path):
    km = [30000]
    s = tyres.TyreSets(tmp_path, lambda _c: km[0])
    w = s.save_set("a", {"season": "winter", "size": "205/55 R16"})
    z = s.save_set("a", {"season": "zomer"})
    s.event(w["id"], {"what": "gemonteerd", "km": 20000, "date": "2026-11-01"})
    assert s.view("a")[0]["driven"] == 10000
    s.event(z["id"], {"what": "gemonteerd", "km": 25000})                             # takes the winter set off
    sets = {x["id"]: x for x in s.view("a")}
    assert sets[w["id"]]["driven"] == 5000 and not sets[w["id"]]["mounted"] and sets[z["id"]]["driven"] == 5000
    m = s.event(z["id"], {"what": "gemeten", "mm": {"vl": 5, "vr": 1.5}})
    assert m["low_mm"] == 1.5 and m["worn"]
    km[0] = None
    assert s.view("a")[0]["driven"] is None                                            # unknown stays unknown
    for bad in ({"what": "gemeten"}, {"what": "raar"}, {"what": "gemeten", "mm": {"vl": 99}}):
        with pytest.raises(BadRequest):
            s.event(z["id"], bad)


async def test_pressures_come_from_the_signal_list_of_the_make(monkeypatch):
    sig = lambda m, unit, val, hidden=False: SimpleNamespace(suggested=m, hidden=hidden, unit=unit, decode=lambda d, p: SimpleNamespace(ok=True, value=val, unit=unit))  # noqa: E731
    cmd = lambda layer, *s: SimpleNamespace(unsupported=None, address=object(), layer=layer, signals=list(s), response_data=lambda p: p, condition=None)  # noqa: E731
    asked = []

    async def ask(_ad, c, _t):
        asked.append(c)
        return ("geen_antwoord", None, None) if c is cmds[0] else ("antwoordt", b"\x62", None)
    cmds = [cmd("obdb_make", sig("frontLeftTirePressure", "bar", 9.9)), cmd("obdb_model", sig("frontLeftTirePressure", "bar", 2.3), sig("frontLeftTireTemperature", "°C", 25)),
            cmd("obdb_make", sig("rearRightTirePressure", "kPa", 2.0)), cmd("obdb_make", sig("speed", "km/u", 5))]
    monkeypatch.setattr(tyres, "ask_command", ask)
    monkeypatch.setattr(tyres, "hold_reason", lambda c, b: None)
    session = SimpleNamespace(bus=None, conn=SimpleNamespace(require=lambda: SimpleNamespace(has=lambda c: True)),
                              vehicles=SimpleNamespace(profile=lambda: SimpleNamespace(commands=cmds)))
    out = await tyres.read_pressures(session)
    assert out["wheels"] == {"vl": {"kpa": 230.0, "temp": 25}} and out["answered"] == 2   # 2 kPa is no tyre: left out
    assert cmds[0] not in asked and cmds[3] not in asked                                 # already known, or no tyre value


async def test_real_signal_lists_hold_tyre_requests(app):
    app.s.vehicles.set_choice({"make": "Kia", "model": "Niro", "year": 2020})
    cmds = tyres.commands(app.s.vehicles.profile())
    found = {tyres.METRIC[x.suggested] for c in cmds for x in c.signals if x.suggested in tyres.METRIC}
    assert {(w, "kpa") for w in tyres.WHEELS} <= found
    assert (await app("GET", "tyres"))["can_read"] == len(cmds)


# ---- acceleration --------------------------------------------------------------------------------------------------
def drive(pt, bus, accel, seconds, v0=0.0, hz=20, t=T0, until=None):
    i = 0
    while i / hz <= seconds:
        v = v0 + accel * 3.6 * i / hz
        bus.publish("speed", max(0.0, v), "km/u", "obd", "", t + i / hz)
        i += 1
    return t + i / hz


def test_splits_and_eighth_mile_are_exact_for_constant_acceleration():
    bus = SignalBus()
    pt = PerfTimers(bus)
    pt.arm("kwartmijl")
    pt.arm("achtste")
    t = drive(pt, bus, 0.0, 1.0)
    a = 5.0
    drive(pt, bus, a, 15, t=t)
    res = {r["kind"]: r for r in pt.results()}
    lost = 1 / 3.6 / a                                                                  # the clock starts at 1 km/h
    for m, s in zip((18.288, 201.168, 402.336), res["kwartmijl"]["splits"][1:]):
        assert s["m"] == m and s["s"] == pytest.approx(math.sqrt(2 * m / a) - lost, abs=0.03)
        assert s["kmh"] == pytest.approx(math.sqrt(2 * m * a) * 3.6, abs=1.0)
    assert res["achtste"]["seconds"] == pytest.approx(res["kwartmijl"]["splits"][2]["s"], abs=0.02)


def test_own_range_up_down_and_from_standstill():
    bus = SignalBus()
    pt = PerfTimers(bus)
    for k in ("60-140", "0-60", "50-0"):
        pt.arm(k)
    t = drive(pt, bus, 0.0, 1.0)
    t = drive(pt, bus, 4.0, 11, t=t)
    drive(pt, bus, -8.0, 6, v0=4 * 3.6 * 11, t=t)
    res = {r["kind"]: r for r in pt.results()}
    assert res["60-140"]["seconds"] == pytest.approx(80 / 3.6 / 4, abs=0.05) and res["60-140"]["label"] == "60 tot 140 km/u"
    assert res["0-60"]["seconds"] == pytest.approx(59 / 3.6 / 4, abs=0.05)
    assert res["50-0"]["seconds"] == pytest.approx(50 / 3.6 / 8, abs=0.1) and "Remweg" in res["50-0"]["note_nl"]
    assert [perf_range(k) for k in ("100-60", "0-5", "10-0", "60-65", "0-999", "x", None)] == [None] * 7


def test_reaction_time_and_false_start():
    for delay, want in ((0.5, 0.5), (-0.5, -0.5)):
        bus = SignalBus()
        pt = PerfTimers(bus)
        pt.arm("0-100")
        t = drive(pt, bus, 0.0, 1.0)
        pt.set_reaction("0-100", t - delay)
        drive(pt, bus, 6.0, 6, t=t)
        assert pt.results()[0]["reaction_s"] == pytest.approx(want, abs=0.1)
    pt.arm("80-120")
    with pytest.raises(BadRequest):
        pt.set_reaction("80-120", T0)


def test_slope_needs_distance_and_height():
    def fixes(n, step, dh, alt=True):
        return [{"t": T0 + i, "lat": 50 + i * step / 111_195, "lon": 4.0, "alt": 100 + i * dh if alt else None} for i in range(n)]
    s = drag.slope(fixes(12, 40, -0.8), T0, T0 + 11)
    assert s["pct"] == pytest.approx(-1.6, abs=0.3) and s["err"] > 0
    assert drag.slope(fixes(12, 5, -1), T0, T0 + 11) is None and drag.slope(fixes(12, 40, 1, False), T0, T0 + 11) is None
    ctx = drag.context_from(SimpleNamespace(gps=SimpleNamespace(ring=fixes(12, 40, -0.8))))({"t0": T0, "t": T0 + 11})
    assert "te gunstig" in ctx["slope_note"]


def test_time_slip():
    run = {"kind": "kwartmijl", "label": "Kwart mijl (402 m)", "seconds": 12.5, "speed_kmh": 180.0, "distance_m": 402.3, "t": T0, "resolution_s": 0.1,
           "splits": [{"m": 0.3048, "s": 0.3, "kmh": 6.0}, {"m": 18.288, "s": 2.5, "kmh": 50.0}], "reaction_s": -0.1, "slope_pct": 0.2, "slope_err": 0.7}
    text = "\n".join(extract_text(drag.slip_pdf(run, {"name": "Auto"}, "Geen officiele meting.")))
    for part in ("12,50 s", "180,0 km/u", "60 voet", "12,20 s", "te vroeg", "+/- 0,7 %", "Geen officiele"):
        assert part in text


async def test_drag_routes(app):
    await app("POST", "drag/arm", {"kind": "0-100"}, status=409)
    await app.s.connect({"kind": "simulator", "options": {"parked": True}})
    out = await app("POST", "drag/arm", {"kind": "achtste", "reaction": True})
    assert 3 <= out["green_in_s"] <= 5.5 and out["armed"][0]["label"] == "Achtste mijl (201 m)"
    await app("POST", "drag/arm", {"kind": "10-5"}, status=400)
    await app("GET", "drag/slip.pdf?t=1", status=404)
    assert (await app("GET", "tyres"))["sets"] == []
    await app("POST", "tyres/read", {}, status=403, headers={})
    assert "wheels" in await app("POST", "tyres/read", {})


async def test_load_step_and_real_run_on_the_simulated_car(app, monkeypatch):
    monkeypatch.setattr(battery.load_step, "__defaults__", (1.0, 1.5, 0.5))
    await app.s.connect({"kind": "simulator", "options": {}})
    await asyncio.sleep(7)                                                              # the simulated driver starts the engine by himself
    job = await app("POST", "battery/load")
    for _ in range(100):
        await asyncio.sleep(0.1)
        if app.s.jobs.get(job["id"]).state != "running":
            break
    done = app.s.jobs.get(job["id"])
    assert done.state == "done", done.error
    assert 11 < done.result["off"] < 16 and (await app("GET", "battery"))["load"] == done.result
    assert "battery" not in app.s._polls
