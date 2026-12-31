import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.extras.fuellog import FuelLog
from autocan.obdx import j1939
from autocan.protocols.obd import IPT_NAMES, Obd, parse_ipt
from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app

V = "/api/v8/obdx"


@pytest.fixture
async def app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        s = c.server.app[SESSION_KEY]
        h = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("")).rstrip("/")}

        async def post(path, body=None, headers=h, status=200):
            r = await c.post(V + path, json=body or {}, headers=headers)
            assert r.status == status, await r.text()
            return await r.json()

        async def connect(**options):
            await s.connect({"kind": "simulator", "options": {"parked": True, **options}})
        yield c, s, post, connect


async def test_kwp_module_read_and_clear(app):
    c, s, post, connect = app
    await connect(kwp=True)
    body = {"link": "can", "tx": 0x740, "rx": 0x760}
    ident = await post("/kwp", {**body, "what": "ident"})
    assert ident["session"] and ident["ident"][0]["text"] == s.conn.adapter.car.vin
    assert (await post("/kwp", {**body, "what": "dtcs"}))["dtcs"][0] == {"code": "9A12", "status": "60"}
    assert (await post("/kwp", {**body, "what": "block", "local_id": 1}))["block"]["bytes"]
    await post("/kwp", {**body, "what": "dtcs"}, headers={}, status=403)          # not a human
    await post("/kwp", {**body, "what": "clear"}, status=400)                     # no confirm
    await post("/kwp", {**body, "what": "clear", "confirm": True}, status=403)    # writing not allowed
    s.settings.update({"allow_write": True})
    out = await post("/kwp", {**body, "what": "clear", "confirm": True})
    assert len(out["before"]) == 2 and out["dtcs"] == [] and (s.home / "gewist" / out["saved"]).is_file()
    await post("/kwp", {"link": "kline", "tx": 0x10, "what": "dtcs"}, status=403)  # no K-line here
    await post("/kwp", {"link": "can", "tx": 0x7DF, "what": "clear", "confirm": True}, status=403)


async def test_clear_all_modules_saves_first_and_reports_per_module(app):
    c, s, post, connect = app
    await connect()
    await post("/clear/apply", {"confirm": True, "plan_id": "x"}, status=403)     # nothing shown yet
    plan = await post("/clear/plan")
    assert plan["modules"] and (s.home / "gewist" / plan["saved"]).is_file()
    await post("/clear/apply", {"plan_id": plan["plan_id"]}, status=400)
    await post("/clear/apply", {"confirm": True, "plan_id": plan["plan_id"]}, headers={}, status=403)
    out = await post("/clear/apply", {"confirm": True, "plan_id": plan["plan_id"]})
    assert out["results"][0]["ok"] and len(out["results"]) >= 2
    assert all("name" in r and "ok" in r for r in out["results"])
    await post("/clear/apply", {"confirm": True, "plan_id": plan["plan_id"]}, status=403)   # one list, one time


async def test_freeze_mode09_and_evap(app):
    c, s, post, connect = app
    await connect()
    frz = await post("/freeze")
    assert frz["frames"][0]["dtc"] == "P0420" and frz["current"] and frz["labels"]
    items = {i["infotype"]: i for i in (await post("/mode09"))["items"]}
    assert items["02"]["text"] == s.conn.adapter.car.vin
    assert items["08"]["counters"][0]["name"] == "OBDCOND"
    assert (await post("/mode05"))["available"] is False
    await post("/evap", {"confirm": True}, status=403)                            # writing not allowed
    s.settings.update({"allow_write": True})
    await post("/evap", status=400)
    assert (await post("/evap", {"confirm": True}))["started"]


async def test_record_playback_and_csv(app):
    c, s, post, connect = app
    await post("/record/start", status=409)
    await connect()
    await post("/record/start")
    s.bus.publish("rpm", 900, "rpm", "obd", "Toerental")
    s.bus.publish("=evil", 1, "", "obd", "x")
    s.bus.publish("rpm", 1100, "rpm", "obd", "Toerental")
    name = (await post("/record/stop"))["name"]
    data = await (await c.get(f"{V}/record/{name}")).json()
    assert [p[1] for p in data["series"]["rpm"]["pts"]][-1] == 1100 and data["t1"] >= data["t0"]
    assert "'=evil" in data["series"]
    text = await (await c.get(f"{V}/record/{name}/csv")).text()
    assert text.splitlines()[0].startswith("t,") and "rpm (rpm)" in text.splitlines()[0]
    assert (await c.get(f"{V}/record/..%2Fsettings.json")).status == 404


async def test_truck_listens_only_and_reads_dm1_over_bam(app):
    c, s, post, connect = app
    await connect(j1939=True)
    await s.monitor_start({})
    await asyncio.sleep(1.4)
    st = await (await c.get(V + "/j1939")).json()
    faults = [f for f in st["faults"] if f["kind"] == "DM1"][0]
    assert [(d["spn"], d["fmi"]) for d in faults["dtcs"]] == [(110, 0), (100, 1)]
    assert [x["key"] for x in faults["lamps"]] == ["warning"]
    assert {190, 84, 110} <= {v["spn"] for v in st["values"]}
    assert not s.conn.adapter.car.truck.sent and st["faults"] == [faults]          # nothing was asked
    await post("/j1939/dm2", status=403)                                           # sending is off
    s.settings.update({"allow_send": True})
    await post("/j1939/dm2")
    await asyncio.sleep(0.6)
    st = await (await c.get(V + "/j1939")).json()
    dm2 = [f for f in st["faults"] if f["kind"] == "DM2"][0]                       # RTS/CTS transfer
    assert [d["spn"] for d in dm2["dtcs"]] == [168, 190, 520192]
    await post("/j1939/clear", {"which": "dm3"}, status=400)
    await post("/j1939/clear", {"which": "dm3", "confirm": True}, status=403)
    s.settings.update({"allow_write": True})
    assert (await post("/j1939/clear", {"which": "dm3", "confirm": True}))["saved"]
    assert s.conn.adapter.car.truck.previous == []


def test_j1939_identifiers_and_not_available_values():
    assert j1939.split_id(0x18FECA00)[1:] == (0xFECA, 0, 0xFF)
    assert j1939.split_id(0x18EA00F9)[1:] == (0xEA00, 0xF9, 0x00)
    assert j1939.make_id(0xEA00, 0xF9) == 0x18EAFFF9
    assert j1939.decode_spns(0xF004, bytes([0xFF] * 8)) == []


def test_fuel_full_to_full(tmp_path):
    log = FuelLog(tmp_path)
    log.add("a", {"km": 1000, "liters": 40})
    log.add("a", {"km": 1300, "liters": 10, "full": False})
    assert log.view("a")["l100"] is None
    log.add("a", {"km": 1500, "liters": 25, "shown": 6.5})
    view = log.view("a")
    assert view["l100"] == 7.0 and view["factor"] == round(7.0 / 6.5, 3)
    assert log.view("b")["entries"] == []


def test_ipt_names():
    assert parse_ipt(0x0B, bytes([0, 3, 0, 4]))[1] == {"name": "IGNCNTR", "value": 4}
    assert len(IPT_NAMES[0x08]) == 20 and len(IPT_NAMES[0x0B]) == 18


async def test_mode5_converts_only_the_threshold_tids():
    class R:
        def __init__(self, p):
            self.payload, self.rx_id, self.negative = p, 0x10, False

    class Fake:
        async def request(self, req):
            from autocan.core.model import NoData
            if req.payload[2] != 1 or req.payload[1] not in (1, 3):
                raise NoData("x")
            return [R(bytes([0x45, req.payload[1], 1, 90]))]
    rows = await Obd(Fake()).mode5()
    assert [(r["tid"], r["value"], r["unit"]) for r in rows] == [(1, 0.45, "V"), (3, 90, None)]


async def test_kline_module_header_and_init(monkeypatch):
    from autocan.adapters.elm327 import Elm327Adapter
    sent = []

    async def at(cmd, timeout=1.0, optional=False):
        sent.append(cmd)
        return []
    ad = Elm327Adapter("/dev/null")
    monkeypatch.setattr(ad, "_at", at)
    ad._proto = 5
    await ad._set_kline_module(0x10)
    assert sent == ["ATPC", "ATSH8110F1", "ATFI"] and ad.kline
    sent.clear()
    await ad._set_kline_module(0x10)
    assert sent == []
    ad._proto = 4
    await ad._set_kline_module(0x33)
    assert sent == ["ATPC", "ATSH8133F1", "ATIIA33", "ATSI"]


def test_fuel_compares_with_stored_trips(tmp_path):
    from autocan.session.drive import TripRecorder

    meta = TripRecorder._meta({"id": "a", "started": 150.0, "summary": {"distance_km": 400.0, "fuel": {"liters": 20.0}}})
    now = [100.0]
    log = FuelLog(tmp_path, trips=lambda: [meta], clock=lambda: now[0])
    log.add("auto", {"km": 1000, "liters": 40, "full": True})
    now[0] = 200.0
    log.add("auto", {"km": 1500, "liters": 30, "full": True})
    view = log.view("auto")
    assert view["l100"] == 6.0 and view["factor"] == 1.2


# ---- findings of the safety review (31 Dec 2026) ----------------------------------------------------------
async def test_an_emergency_stop_during_the_safety_read_still_counts(app):
    from autocan.core.model import Blocked
    from autocan.obdx.workshop import _stationary
    _c, s, _post, connect = app
    await connect()
    await _stationary(s)
    real = s._refresh_safety_signals

    async def slow():
        await real()
        s.script_estop()                                # the human presses it while the speed is being read
    s._refresh_safety_signals = slow
    with pytest.raises(Blocked, match="noodstop"):
        await _stationary(s)


async def test_a_clear_list_is_only_for_the_car_it_was_read_from(app):
    _c, s, post, connect = app
    await connect()
    plan = await post("/clear/plan")
    await s.disconnect()
    await connect()
    await post("/clear/apply", {"confirm": True, "plan_id": plan["plan_id"]}, status=403)
