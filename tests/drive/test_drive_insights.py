from __future__ import annotations

import asyncio
import json
import re

import pytest
from drive_helpers import T0

from autocan.session.insights import Insights, analyze_battery
from autocan.session.signals import SignalBus

VIN = "ZARFAEEN5J7608123"


def healthy(rest=12.65, dip=10.7, charge=14.15, interval=0.1, rpm_known=True):
    s = []
    t = 0.0
    while t < 12:                                           # engine off, rested
        s.append((T0 + t, rest, 0.0 if rpm_known else None))
        t += 1.0
    t_crank = 12.0
    while t_crank < 13.2:                                   # cranking dip
        s.append((T0 + t_crank, dip + (0.3 if 12.3 < t_crank < 12.5 else 0), 250.0 if rpm_known else None))
        t_crank += interval
    t = 13.2
    while t < 40:                                           # running, charging
        s.append((T0 + t, charge + 0.05 * ((int(t * 10) % 3) - 1), 800.0 if rpm_known else None))
        t += 1.0
    return s


def test_battery_healthy():
    r = analyze_battery(healthy())
    assert r["verdict"] == "goed"
    assert r["rust"]["oordeel"] == "goed" and r["start"]["oordeel"] == "goed" and r["laden"]["oordeel"] == "goed"
    assert r["start"]["min_volt"] == pytest.approx(10.7, abs=0.01)
    assert 14.0 < r["laden"]["mediaan"] < 14.3
    text = " ".join(r["lines"])
    assert "Rustspanning 12,65 V" in text and "Laagste spanning tijdens starten 10,70 V" in text
    assert "indicatie" in text


def test_battery_weak_crank_dip_is_bad():
    r = analyze_battery(healthy(dip=9.1))
    assert r["start"]["oordeel"] == "slecht"
    assert r["verdict"] == "slecht"


def test_battery_grey_zone_is_let_op():
    r = analyze_battery(healthy(dip=9.8))
    assert r["start"]["oordeel"] == "let op" and r["verdict"] == "let op"


def test_battery_discharged_at_rest():
    r = analyze_battery(healthy(rest=11.9, dip=9.9))
    assert r["rust"]["oordeel"] == "slecht" and r["verdict"] == "slecht"
    r2 = analyze_battery(healthy(rest=12.3))
    assert r2["rust"]["oordeel"] == "let op"


def test_battery_charging_problems():
    assert analyze_battery(healthy(charge=12.4))["laden"]["oordeel"] == "slecht"
    low = analyze_battery(healthy(charge=13.1))
    assert low["laden"]["oordeel"] == "let op" and "slimme dynamo" in " ".join(low["lines"])
    assert analyze_battery(healthy(charge=15.4))["laden"]["oordeel"] == "slecht"


def test_coarse_sampling_marks_the_dip_as_uncertain():
    r = analyze_battery(healthy(interval=2.0))
    # at most a single value inside the dip: never a confident 'goed'
    assert r["start"] is not None
    assert r["start"]["oordeel"] in ("waarschijnlijk goed", "let op", "slecht")
    assert any("startdip" in b for b in r["beperkingen"])


def test_dip_not_captured_stays_unknown():
    s = [(T0 + i, 12.6, 0.0) for i in range(12)] + [(T0 + 12 + i, 14.1, 800.0) for i in range(30)]
    r = analyze_battery(s)
    assert r["start"] is None
    assert any("startdip is niet gemeten" in l for l in r["lines"])
    assert r["laden"]["oordeel"] == "goed" and r["verdict"] == "goed"


def test_engine_never_started_only_rest_is_judged():
    r = analyze_battery([(T0 + i, 12.55, 0.0) for i in range(20)])
    assert r["laden"] is None and r["start"] is None and r["rust"]["oordeel"] == "goed"
    assert any("niet gestart" in l for l in r["lines"])


def test_without_rpm_the_voltage_jump_is_used():
    r = analyze_battery(healthy(rpm_known=False))
    assert r["start"] is not None and r["laden"] is not None


def test_engine_already_running_is_not_mistaken_for_a_rest_voltage():
    r = analyze_battery([(T0 + i, 14.2, 900.0) for i in range(20)])
    assert r["rust"] is None


def test_no_samples_is_unknown():
    r = analyze_battery([])
    assert r["verdict"] == "onbekend" and r["lines"]


# --------------------------------------------------------------------------- async run
async def test_battery_test_run_collects_from_the_bus_and_stores_the_result(tmp_path):
    bus = SignalBus()
    ins = Insights(tmp_path, bus)
    prog: list = []

    async def feed():
        t = 1.7e9
        import time
        t = time.time()
        for i in range(8):
            bus.publish("rpm", 0, "", "obd", t=t + i * 0.1)
            bus.publish("ecu_voltage", 12.6, "V", "obd", t=t + i * 0.1)
            await asyncio.sleep(0.02)
        t2 = t + 5
        for i in range(10):
            bus.publish("rpm", 250, "", "obd", t=t2 + i * 0.05)
            bus.publish("ecu_voltage", 10.4 if 2 < i < 6 else 11.5, "V", "obd", t=t2 + i * 0.05)
            await asyncio.sleep(0.01)
        for i in range(40):
            bus.publish("rpm", 850, "", "obd", t=t2 + 1 + i * 0.5)
            bus.publish("ecu_voltage", 14.2, "V", "obd", t=t2 + 1 + i * 0.5)
            await asyncio.sleep(0.005)

    task = asyncio.create_task(feed())
    res = await ins.battery_test(duration_s=3.0, progress=lambda f, txt: prog.append((f, txt)), run_after_start_s=8.0)
    await task
    assert res["verdict"] == "goed", res
    assert res["start"]["min_volt"] == pytest.approx(10.4, abs=0.01)
    assert "PID 42" in res["bron"]
    assert prog and prog[-1][0] == 1.0
    assert ins.last_battery()["verdict"] == "goed"
    stored = json.loads((tmp_path / "battery.json").read_text())
    assert stored["history"][0]["start"] == pytest.approx(10.4, abs=0.01)
    assert bus._subs == []                                   # always unsubscribed


async def test_battery_test_cancel_unsubscribes(tmp_path):
    bus = SignalBus()
    ins = Insights(tmp_path, bus)
    task = asyncio.create_task(ins.battery_test(duration_s=30))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus._subs == []


async def test_battery_test_without_any_voltage_ends_unknown(tmp_path):
    bus = SignalBus()
    ins = Insights(tmp_path, bus)
    res = await ins.battery_test(duration_s=0.3)
    assert res["verdict"] == "onbekend"


# --------------------------------------------------------------------------- keuring
def dtc(code, title="Test"):
    return {"code": code, "title_nl": title, "severity": "let op"}


def vehicle(**kw):
    v = {"vin": VIN, "protocol": "ISO 15765-4", "battery_v": 12.5, "mil": False, "dtc_count": 0,
         "readiness": [{"name": "Katalysator", "available": True, "complete": True},
                       {"name": "EVAP", "available": True, "complete": True},
                       {"name": "EGR", "available": False, "complete": None}],
         "values": [{"key": "dist_since_clear", "value": 800}, {"key": "odometer", "value": 23456.0}],
         "ecus": [{"key": "ECM", "name": "Motor", "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": []}}],
         "scanned_at": T0, "summary": {"level": "ok", "title": "Alles in orde", "lines": ["Geen fouten"]}}
    v.update(kw)
    return v


def test_keuring_klaar(tmp_path):
    k = Insights(tmp_path, SignalBus()).keuring(vehicle())
    assert k["verdict"] == "klaar"
    assert any("Alle 2 keuringstests" in l for l in k["lines"])


def test_keuring_mil_on_is_not_ready(tmp_path):
    k = Insights(tmp_path, SignalBus()).keuring(vehicle(mil=True))
    assert k["verdict"] == "niet klaar" and any("motorlampje" in l for l in k["lines"])


def test_keuring_permanent_codes(tmp_path):
    v = vehicle()
    v["ecus"][0]["dtcs"]["permanent"] = [dtc("P0420")]
    k = Insights(tmp_path, SignalBus()).keuring(v)
    assert k["verdict"] == "niet klaar"
    assert any("permanente" in l and "P0420" in l for l in k["lines"])


def test_keuring_incomplete_monitors_and_recent_clear(tmp_path):
    v = vehicle()
    v["readiness"][1]["complete"] = False
    v["values"] = [{"key": "dist_since_clear", "value": 12}]
    k = Insights(tmp_path, SignalBus()).keuring(v)
    assert k["verdict"] == "niet klaar"
    assert any("EVAP" in l and "nog niet klaar" in l for l in k["lines"])
    assert any("gewist" in l for l in k["lines"])


def test_keuring_unknown_when_nothing_was_read(tmp_path):
    ins = Insights(tmp_path, SignalBus())
    assert ins.keuring(None)["verdict"] == "onbekend"
    assert ins.keuring({})["verdict"] == "onbekend"
    v = vehicle(mil=None, readiness=[])
    k = ins.keuring(v)
    assert k["verdict"] == "onbekend"


# --------------------------------------------------------------------------- history
def test_history_diff_between_scans_and_battery_trend(tmp_path):
    now = [T0]
    ins = Insights(tmp_path, SignalBus(), clock=lambda: now[0])
    v1 = vehicle(battery_v=12.6)
    v1["ecus"][0]["dtcs"]["stored"] = [dtc("P0300"), dtc("P0420")]
    e1 = ins.record_scan(v1)
    assert e1["diff"]["eerste_scan"] is True
    now[0] += 3600
    v2 = vehicle(battery_v=12.4, mil=True)
    v2["ecus"][0]["dtcs"]["stored"] = [dtc("P0420"), dtc("P0171")]
    v2["values"] = [{"key": "odometer", "value": 23500.0}]
    e2 = ins.record_scan(v2)
    d = e2["diff"]
    assert [c["code"] for c in d["nieuw"]] == ["P0171"]
    assert [c["code"] for c in d["verdwenen"]] == ["P0300"]
    assert d["nieuw"][0]["title_nl"]                              # Dutch description from kb.dtc
    assert "Nieuw: P0171" in d["tekst_nl"] and "Verdwenen: P0300" in d["tekst_nl"] and "gaat nu branden" in d["tekst_nl"]
    assert "44 km" in d["tekst_nl"]
    h = ins.history()
    assert len(h["vins"]) == 1
    entry = h["vins"][0]
    assert entry["vin"] == VIN and entry["aantal"] == 2 and "Alfa Romeo" in entry["label"]
    assert entry["scans"][0]["t"] > entry["scans"][1]["t"]        # newest first
    # both scans had no rpm on the bus -> engine state unknown -> no trend claimed
    assert entry["battery_trend"]["tekst_nl"].startswith("Te weinig vergelijkbare")


def test_history_battery_trend_with_engine_off_readings(tmp_path):
    bus = SignalBus()
    now = [T0]
    ins = Insights(tmp_path, bus, clock=lambda: now[0])
    for i, v in enumerate((12.7, 12.5, 12.3)):
        bus.publish("rpm", 0, "", "obd", t=now[0])
        ins.record_scan(vehicle(battery_v=v))
        now[0] += 86400 * 30
    tr = ins.history()["vins"][0]["battery_trend"]
    assert "12,70 V → 12,30 V" in tr["tekst_nl"] and "−0,40 V" in tr["tekst_nl"]


def test_identical_rescan_within_two_minutes_does_not_flood_history(tmp_path):
    now = [T0]
    ins = Insights(tmp_path, SignalBus(), clock=lambda: now[0])
    for _ in range(4):
        ins.record_scan(vehicle())
        now[0] += 20
    assert ins.history()["vins"][0]["aantal"] == 1


def test_unknown_vin_goes_to_its_own_bucket_and_bad_vin_is_not_a_path(tmp_path):
    ins = Insights(tmp_path, SignalBus())
    ins.record_scan(vehicle(vin=None))
    ins.record_scan(vehicle(vin="../../etc/passwd"))
    files = sorted(p.name for p in (tmp_path / "history").glob("*.json"))
    assert files == ["onbekend.json"]
    assert not list(tmp_path.glob("*passwd*"))


def test_corrupt_history_file_is_survived(tmp_path):
    ins = Insights(tmp_path, SignalBus())
    (tmp_path / "history" / f"{VIN}.json").write_text("{broken")
    e = ins.record_scan(vehicle())
    assert e["diff"]["eerste_scan"] is True
    assert ins.history()["vins"][0]["aantal"] == 1


def test_history_empty(tmp_path):
    assert Insights(tmp_path, SignalBus()).history() == {"vins": []}


# --------------------------------------------------------------------------- report
def test_report_html_is_self_contained_escaped_and_complete(tmp_path):
    now = [T0]
    ins = Insights(tmp_path, SignalBus(), clock=lambda: now[0])
    v = vehicle(mil=True)
    v["ecus"][0]["dtcs"]["stored"] = [dtc("P0420", "Katalysator <script>alert(1)</script>")]
    ins.record_scan(v)
    ins._store_battery(analyze_battery(healthy(), T0))
    trips = [{"started": T0, "summary": {"distance_km": 12.3, "duration_s": 1500,
                                          "score": {"totaal": 77}, "fuel": {"l100": 7.9}}}]
    perf = [{"label": "0 tot 100 km/u", "kind": "0-100", "seconds": 6.12, "date": "2026-11-08T12:00:00+01:00"}]
    page = ins.report_html(v, trips, perf)
    assert page.startswith("<!doctype html>") and "lang=nl-BE" in page
    assert ZAR_OK(page)
    assert "<script" not in page.lower().replace("&lt;script&gt;", "")
    assert "&lt;script&gt;" in page
    for needle in ("P0420", "Keuring-check", "NIET KLAAR", "Alfa Romeo", "Accutest", "Laatste ritten", "77", "Prestatiemetingen",
                   "6,12 s", "@media print", "geen vervanging van een diagnose"):
        assert needle in page, needle
    # no external resources, no scripts
    assert not re.search(r"(src|href)\s*=\s*['\"]?https?://", page)
    assert "<script" not in page.lower().replace("&lt;script&gt;", "")


def ZAR_OK(page):
    return "ZARFAEEN5J7608123" in page


def test_report_without_scan_still_renders(tmp_path):
    page = Insights(tmp_path, SignalBus()).report_html(None)
    assert "AutoCAN-rapport" in page and "ONBEKEND" in page
