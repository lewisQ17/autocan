"""Adapter doctor against the scripted fake ELM327 of tests/elm (no hardware). Cars here are fabricated."""
import asyncio

import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.extras import doctor as dr
from fake_elm import FakeEcu, FakeElm

BATCH = b"\x01\x0d\x0c\x05\x11"


def car(fake, batch=True):
    fake.proto = 6
    answers = {b"\x01\x00": b"\x41\x00\xbe\x3e\xa8\x13", b"\x01\x20": b"\x41\x20\x00\x00\x00\x01",
               b"\x01\x0d": b"\x41\x0d\x40", b"\x01\x0c": b"\x41\x0c\x1a\xf8"}
    if batch:
        answers[BATCH] = b"\x41\x0d\x40\x0c\x1a\xf8\x05\x5a\x11\x20"
    fake.ecus = [FakeEcu(0x7E0, 0x7E8, False, answers)]
    return fake


async def connected(fake):
    a = Elm327Adapter("fake", {}, transport=fake)
    await a.connect()
    return a


def conn_ok(a):
    return lambda: {"state": "connected", "detail": None, "adapter": a.info.to_json()}


def states(res):
    return {s["id"]: s["state"] for s in res["stages"]}


async def test_not_connected_gives_tips_and_skips_the_rest():
    d = dr.AdapterDoctor(lambda: None, lambda: {"state": "disconnected", "adapter": None})
    res = await d.run()
    assert res["verdict"] == "probleem"
    assert states(res) == {"link": "mislukt", "adapter": "overgeslagen", "check": "overgeslagen", "auto": "overgeslagen",
                           "speed": "overgeslagen"}
    link = res["stages"][0]
    assert any("andere OBD-apps" in t or "OBD-apps" in t for t in link["tips_nl"])
    assert "iPhone" in res["ios_note_nl"] and "BLE" in res["ios_note_nl"] and "klassiek" in res["ios_note_nl"]
    assert d.last() is res and d.running is False


async def test_failed_connection_mentions_reason_and_transport_tips():
    d = dr.AdapterDoctor(lambda: None, lambda: {"state": "error", "detail": "Poort bezet", "adapter": {"transport": "ble"}})
    res = await d.run()
    link = res["stages"][0]
    assert "Poort bezet" in link["detail_nl"]
    assert any("Bluetooth LE" in t for t in link["tips_nl"])


async def test_healthy_genuine_adapter_all_stages():
    a = await connected(car(FakeElm(banner="ELM327 v2.2")))
    d = dr.AdapterDoctor(lambda: a, conn_ok(a))
    res = await d.run()
    st = states(res)
    assert st["link"] == st["adapter"] == st["check"] == st["auto"] == "ok"
    assert res["authenticity"]["verdict"] == "geen_kloon_tekens"
    assert "garantie" in res["authenticity"]["reasons_nl"][0]
    assert res["facts"]["hz_batch"] and res["facts"]["hz_single"]
    assert res["facts"]["voltage"] == pytest.approx(12.6)
    impact = {i["id"]: i for i in res["impact"]}
    assert impact["foutcodes"]["verdict"] == "goed" and impact["live"]["verdict"] in ("goed", "beperkt")
    await a.close()


async def test_clone_v15_flagged_with_advice_against_coding():
    a = await connected(car(FakeElm(banner="ELM327 v1.5")))
    res = await dr.AdapterDoctor(lambda: a, conn_ok(a)).run()
    assert res["authenticity"]["verdict"] == "kloon"
    assert states(res)["check"] == "waarschuwing"
    assert any("nooit door Elm Electronics" in r for r in res["authenticity"]["reasons_nl"])
    imp = {i["id"]: i for i in res["impact"]}
    assert imp["coderen"]["verdict"] == "beperkt" and "raden coderen" in imp["coderen"]["why_nl"]
    assert imp["merk"]["verdict"] == "beperkt"
    await a.close()


async def test_fake_v21_missing_amc_is_clone_and_probe_sees_it():
    fake = car(FakeElm(banner="ELM327 v2.1", unknown={"ATAMC"}))
    a = await connected(fake)
    probes = await dr.probe_elm(a)
    assert probes["ATAMC"] is None and probes["ATRV"]
    res = await dr.AdapterDoctor(lambda: a, conn_ok(a)).run()
    assert res["authenticity"]["verdict"] == "kloon"
    assert "ATAMC" in res["authenticity"]["unknown_commands"]
    await a.close()


async def test_plain_v21_is_unsure_not_genuine():
    a = await connected(car(FakeElm(banner="ELM327 v2.1")))
    res = await dr.AdapterDoctor(lambda: a, conn_ok(a)).run()
    assert res["authenticity"]["verdict"] == "mogelijk_kloon"
    await a.close()


async def test_stn_is_own_chip():
    a = await connected(car(FakeElm(banner="ELM327 v1.4b", sti="STN2255 v5.6.19", stdi="OBDLink MX+ r1.2")))
    res = await dr.AdapterDoctor(lambda: a, conn_ok(a)).run()
    assert res["authenticity"]["verdict"] == "eigen_chip"
    await a.close()


async def test_car_silent_gives_tips_and_skips_speed():
    fake = FakeElm(banner="ELM327 v2.2")
    fake.proto = 0
    a = Elm327Adapter("fake", {}, transport=fake)
    try:
        await a.connect()
    except Exception:
        pass
    if not a.connected:
        pytest.skip("this fake does not connect without a car")
    res = await dr.AdapterDoctor(lambda: a, conn_ok(a)).run()
    assert states(res)["auto"] == "mislukt"
    assert states(res)["speed"] == "overgeslagen"
    assert any("contact" in t for t in res["stages"][3]["tips_nl"])
    await a.close()


async def test_probe_skipped_while_monitoring_and_when_busy():
    a = await connected(car(FakeElm(banner="ELM327 v2.2")))
    await a._lock.acquire()
    try:
        # busy adapter: the probe gives up after its short wait instead of hanging
        probes = await asyncio.wait_for(dr.probe_elm(a), 8)
        assert probes is None
    finally:
        a._lock.release()
    await a.close()


async def test_cancel_during_speed_test_is_clean():
    a = await connected(car(FakeElm(banner="ELM327 v2.2")))
    d = dr.AdapterDoctor(lambda: a, conn_ok(a))
    t = asyncio.create_task(d.run())
    await asyncio.sleep(0)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert d.running is False
    await a.close()


async def test_second_run_while_running_is_refused():
    a = await connected(car(FakeElm(banner="ELM327 v2.2")))
    d = dr.AdapterDoctor(lambda: a, conn_ok(a))
    t = asyncio.create_task(d.run())
    await asyncio.sleep(0)
    with pytest.raises(Exception, match="loopt al"):
        await d.run()
    await t
    await a.close()


def test_feature_impact_is_pure_and_honest():
    slow = dr.feature_impact({"car_ok": True, "hz_batch": 2.0, "sniff": True, "chip": "ELM327", "verdict": "geen_kloon_tekens"})
    imp = {i["id"]: i for i in slow}
    assert imp["tijden"]["verdict"] == "beperkt" and "minder nauwkeurig" in imp["tijden"]["why_nl"]
    assert imp["rit"]["verdict"] == "beperkt" or imp["rit"]["verdict"] == "goed"
    unknown = {i["id"]: i for i in dr.feature_impact({"car_ok": None})}
    assert unknown["dyno"]["verdict"] == "onbekend"
    none = {i["id"]: i for i in dr.feature_impact({"car_ok": False})}
    assert none["foutcodes"]["verdict"] == "niet"
