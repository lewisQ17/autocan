"""Aankoopcontrole: the verdict from fabricated scans (no car). All numbers invented for the tests."""
import asyncio
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.extras import purchase as pc
from autocan.extras.routes import add_routes
from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
from autocan.session.jobs import JobRunner
from autocan.session.settings import Settings
from autocan.session.signals import SignalBus

NOW = 1_760_000_000.0
VIN = "ZARFAEBN7J7000000"


def mons(incomplete=(), diesel=False):
    names = ["Verbrandingsmislukkingen (misfire)", "Brandstofsysteem", "Componenten", "Katalysator", "Brandstofdampsysteem (EVAP)", "Zuurstofsensor"]
    return [{"name_nl": n, "name": n, "available": True, "complete": n not in incomplete,
             "group": "gemeenschappelijk" if i < 3 else "benzine"} for i, n in enumerate(names)]


def vehicle(mil=False, codes=None, ready=None, values=None, deep=False, vin=VIN, idents=None):
    codes = codes or {}
    ecus = [{"key": "7e0", "name": "Motor", "source": "obd", "dtcs": {"stored": [{"code": c} for c in codes.get("stored", [])],
                                                                    "pending": [{"code": c} for c in codes.get("pending", [])],
                                                                    "permanent": [{"code": c} for c in codes.get("permanent", [])], "uds": []},
             "identification": idents or []}]
    if deep:
        ecus.append({"key": "abs", "name": "ABS", "source": "uds", "dtcs": {"uds": [{"code": c} for c in codes.get("uds", [])]}, "identification": []})
    return {"vin": vin, "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}, "mil": mil, "scanned_at": NOW - 5, "ecus": ecus,
            "readiness": ready if ready is not None else mons(), "protocol": "CAN",
            "values": [{"key": k, "value": v, "ok": True} for k, v in (values or {}).items()], "dtc_count": 0}


def check(veh, signals=None, history=None, car=None, claimed=None):
    return pc.PurchaseCheck(lambda: veh, (lambda: {"values": signals or {}}), (lambda: history or {"vins": []}), (lambda: car), lambda: NOW).run(claimed)


def state(res, fid):
    return next(f for f in res["findings"] if f["id"] == fid)["state"]


def test_no_scan_is_not_assessable():
    r = check(None)
    assert r["available"] is False and r["verdict"] == "onvoldoende" and r["findings"] == [] and r["cannot_see_nl"]


def test_clean_car_never_gets_a_guarantee():
    r = check(vehicle(values={"dist_since_clear": 5200, "warmups": 90, "odometer": 61000}), claimed=61000)
    assert r["verdict"] == "geen_aanwijzingen" and r["level"] == "ok"
    assert "geen garantie" in r["headline_nl"].lower()
    assert state(r, "cleared") == "goed" and state(r, "odometer") == "goed" and state(r, "mil") == "goed"
    assert len(r["cannot_see_nl"]) >= 4 and "fout of onvolledig" in r["disclaimer_nl"]
    assert not any(w in r["headline_nl"].lower() for w in ("veilig", "perfect", "in orde"))


def test_freshly_wiped_codes_are_the_classic_red_flag():
    # empty code list + lamp off, but monitors reset and the counters near zero
    r = check(vehicle(ready=mons(incomplete=["Katalysator", "Brandstofdampsysteem (EVAP)", "Zuurstofsensor"]),
                      values={"dist_since_clear": 12, "warmups": 2}))
    assert r["verdict"] == "waarschuwing" and r["level"] == "crit"
    assert state(r, "readiness") == "slecht" and state(r, "cleared") == "slecht"
    assert any("gewist" in a or "wat er onlangs" in a for a in r["ask_seller_nl"])
    assert "geen bewijs" in next(f for f in r["findings"] if f["id"] == "readiness")["detail_nl"]


def test_recent_clear_with_ready_monitors_is_only_a_question():
    r = check(vehicle(values={"dist_since_clear": 40, "warmups": 3}))
    assert state(r, "cleared") == "let_op" and r["verdict"] == "let_op"


def test_unknown_stays_unknown_when_the_car_does_not_report_the_counters():
    r = check(vehicle())
    f = next(f for f in r["findings"] if f["id"] == "cleared")
    assert f["state"] == "onbekend" and f["facts"]["dist_since_clear_km"] is None and f["facts"]["warmups"] is None
    assert "niets over zeggen" in f["detail_nl"]
    assert state(r, "odometer") == "onbekend"


def test_codes_and_lamp():
    r = check(vehicle(mil=True, codes={"stored": ["P0420"], "permanent": ["P0420"], "pending": ["P0171"]}, values={"dist_since_clear": 900, "warmups": 20}))
    assert r["verdict"] == "waarschuwing"
    assert state(r, "mil") == "slecht" and state(r, "codes") == "slecht"
    assert "niet wissen" in next(f for f in r["findings"] if f["id"] == "codes")["detail_nl"]
    assert r["codes"]["permanent"] == ["P0420"]


def test_pending_only_is_a_question_and_other_modules_need_a_deep_scan():
    r = check(vehicle(codes={"pending": ["P0171"]}))
    assert state(r, "codes") == "let_op" and state(r, "modules") == "onbekend"
    r = check(vehicle(deep=True, codes={"uds": ["C0040"]}))
    assert state(r, "modules") == "slecht"


def test_odometer_sources_disagree_and_agree():
    r = check(vehicle(values={"odometer": 61000}), claimed=38000)
    assert state(r, "odometer") == "slecht" and r["odometer"]["agree"] is False and "verschillen" in " ".join(r["odometer"]["differences"])
    assert r["verdict"] == "waarschuwing"
    r = check(vehicle(values={"odometer": 61000}), claimed=61050)
    assert state(r, "odometer") == "goed" and r["odometer"]["agree"] is True
    r = check(vehicle(values={"odometer": 61000}))
    assert state(r, "odometer") == "let_op" and "één bron" in next(f for f in r["findings"] if f["id"] == "odometer")["detail_nl"].lower()
    # a manufacturer value counts as a second source, in km only
    sig = {"mfr.kilometerstand": {"v": 79000, "u": "km", "src": "mfr", "label": "Kilometerstand", "t": NOW - 3}}
    r = check(vehicle(values={"odometer": 61000}), signals=sig)
    assert r["odometer"]["agree"] is False and len(r["odometer"]["sources"]) == 2
    sig = {"mfr.odometer": {"v": 61000 * 0.62, "u": "mi", "src": "mfr", "label": "Odometer", "t": NOW - 3}}
    assert len(check(vehicle(values={"odometer": 61000}), signals=sig)["odometer"]["sources"]) == 1       # unknown unit is ignored, not guessed
    stale = {"mfr.odometer": {"v": 1, "u": "km", "src": "mfr", "label": "Odometer", "t": NOW - 5000}}
    assert len(check(vehicle(values={"odometer": 61000}), signals=stale)["odometer"]["sources"]) == 1


def test_manual_garage_km_is_a_source_but_obd_copy_is_not():
    car = {"km": 70000, "km_source": "hand"}
    r = check(vehicle(values={"odometer": 61000}), car=car)
    assert r["odometer"]["agree"] is False
    car = {"km": 61000, "km_source": "obd"}
    assert len(check(vehicle(values={"odometer": 61000}), car=car)["odometer"]["sources"]) == 1


def test_clear_distance_larger_than_the_odometer_cannot_be_true():
    r = check(vehicle(values={"dist_since_clear": 40000, "warmups": 50, "odometer": 20000}))
    f = next(f for f in r["findings"] if f["id"] == "cleared")
    assert f["state"] == "slecht" and "kan niet kloppen" in f["detail_nl"]
    # the 16-bit counter is full: no conclusion from it
    r = check(vehicle(values={"dist_since_clear": 65535, "warmups": 255, "odometer": 120000}))
    assert state(r, "cleared") == "goed"


def test_never_cleared_since_new():
    r = check(vehicle(values={"dist_since_clear": 30100, "warmups": 200, "odometer": 30150}))
    assert "nooit gewist" in next(f for f in r["findings"] if f["id"] == "cleared")["detail_nl"]


def test_history_rollback_and_vanished_codes():
    hist = {"vins": [{"vin": VIN, "scans": [
        {"t": NOW - 1, "odometer_km": 61000, "alle_codes": []},                       # this scan itself (ignored)
        {"t": NOW - 86400 * 20, "odometer_km": 74000, "alle_codes": ["P0420"]}]}]}
    r = check(vehicle(values={"odometer": 61000, "dist_since_clear": 500, "warmups": 30}, ready=mons(incomplete=["Katalysator"])), history=hist)
    assert "niet terug" in r["odometer"]["rollback_nl"] and state(r, "odometer") == "slecht"
    h = next(f for f in r["findings"] if f["id"] == "history")
    assert h["state"] == "slecht" and "P0420" in h["detail_nl"]
    r = check(vehicle(values={"odometer": 80000, "dist_since_clear": 500, "warmups": 30}), history=hist)
    assert next(f for f in r["findings"] if f["id"] == "history")["state"] == "let_op"


def test_vin_mismatch_between_modules():
    other = "ZARFAEBN7J7999999"
    v = vehicle(idents=[{"did": 0xF190, "name": "VIN", "value": other}])
    f = next(f for f in check(v)["findings"] if f["id"] == "vin")
    assert f["state"] == "let_op" and other in f["detail_nl"]
    assert next(f for f in check(vehicle())["findings"] if f["id"] == "vin")["state"] == "goed"


def test_unreadable_basics_are_not_assessable():
    v = vehicle(ready=[])
    v["mil"], v["ecus"], v["dtc_count"] = None, [], None
    r = check(v)
    assert r["verdict"] == "onvoldoende"


def test_report_html_is_printable_and_escapes():
    r = check(vehicle(codes={"stored": ["<b>P0420</b>"]}, values={"odometer": 61000}), claimed=38000)
    h = pc.PurchaseCheck.report_html(r)
    assert h.startswith("<!doctype html>") and "<script" not in h and "&lt;b&gt;P0420" in h
    assert "Wat dit niet kan zien" in h and "Vragen aan de verkoper" in h and "@media print" in h


def test_claimed_km_validation():
    from autocan.session.errors import BadRequest
    assert pc.clean_claimed({"claimed_km": 61000}) == 61000
    assert pc.clean_claimed({}) is None
    for bad in (-1, "abc", True, 1e12):
        with pytest.raises(BadRequest):
            pc.clean_claimed({"claimed_km": bad})


# ---- over HTTP --------------------------------------------------------------------------------------------------------------------------
@pytest.fixture
async def client(tmp_path):
    home = tmp_path / "home"
    (home / "recordings").mkdir(parents=True)
    bus = SignalBus()
    sess = SimpleNamespace(home=home, bus=bus, trips=None, recorder=None, jobs=JobRunner(lambda j: None), settings=Settings(home / "settings.json"),
                           vehicle=vehicle(values={"odometer": 61000, "dist_since_clear": 12, "warmups": 1},
                                           ready=mons(incomplete=["Katalysator", "Zuurstofsensor", "Brandstofdampsysteem (EVAP)"])),
                           emit=lambda t, d: None, version="t", conn=None, live=None, sgw=None, insights=None, perf=None)
    sess.signals_json = lambda: {"values": bus.snapshot()}
    sess.dtc_list = lambda: {"dtcs": []}
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    mgr = add_routes(app, sess)
    await mgr.start()
    async with TestClient(TestServer(app)) as c:
        c.sess = sess
        yield c
    await mgr.close()


async def test_http_purchase_check_and_report(client):
    r = await client.get("/api/purchase-check")
    j = await r.json()
    assert r.status == 200 and j["verdict"] == "waarschuwing" and j["available"] is True
    r = await client.post("/api/purchase-check", json={"claimed_km": 20000})
    j = await r.json()
    assert j["odometer"]["claimed_km"] == 20000 and j["odometer"]["agree"] is False
    r = await client.get("/api/purchase-check?claimed_km=61000,0")
    assert (await r.json())["odometer"]["claimed_km"] == 61000
    r = await client.get("/api/purchase-check?claimed_km=abc")
    assert r.status == 400 and "getal" in (await r.json())["error"]
    r = await client.get("/api/purchase-check/report?claimed_km=61000")
    assert r.status == 200 and r.content_type == "text/html" and "Aankoopcontrole" in await r.text()
    client.sess.vehicle = None
    j = await (await client.get("/api/purchase-check")).json()
    assert j["available"] is False and j["verdict"] == "onvoldoende"
