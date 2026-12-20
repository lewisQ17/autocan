"""HTTP for the sensors + dyno areas on a bare app (no car): human-only rules, persistence, datalog columns, overlay."""
import json

import aiohttp
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_TOKEN_KEY, error_mw
from autocan.session.signals import SignalBus
from autocan.tune.datalog import Log, TuneLogger, logs_dir
from autocan.tune.pro import dyno_routes, sensors, sensors_routes

from .test_dyno import PARAMS, pull_log


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    bus = SignalBus()
    session = SimpleNamespace(bus=bus, home=tmp_path, conn=SimpleNamespace(connected_adapter=lambda: None))
    mgr = SimpleNamespace(home=tmp_path)
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = "tok"
    sensors_routes.add_routes(app, session, mgr)
    dyno_routes.add_routes(app, session, mgr)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c, bus, tmp_path


H = {"X-AutoCAN-UI": "tok", "Origin": "http://127.0.0.1"}
S = "/api/tune/pro/sensors"
D = "/api/tune/pro/dyno"
CHANS = [{"id": "wb", "type": "aem_xseries"}]


async def test_sensor_config_is_human_only_and_persists(env):
    c, bus, home = env
    assert (await c.put(S, json={"channels": CHANS})).status == 403
    assert (await c.put(S, json={"channels": CHANS}, headers={**H, "Authorization": "Bearer x"})).status == 403   # an agent is never human
    r = await c.put(S, json={"channels": CHANS}, headers=H)
    assert r.status == 200 and (await r.json())["channels"][0]["id"] == "wb"
    assert (await c.get(S)).status == 200
    r = await c.put(S, json={"channels": [{"id": "x", "type": "innovate_mts"}]}, headers=H)
    assert r.status == 400
    assert json.loads((home / "tune" / "pro" / "sensors.json").read_text())["channels"][0]["type"] == "aem_xseries"
    assert (await c.post(S + "/start", json={})).status == 403
    assert (await c.post(S + "/start", json={}, headers=H)).status == 200
    assert (await c.post(S + "/stop", json={}, headers=H)).status == 200


async def test_protocols_and_log_columns(env):
    c, _, _ = env
    items = (await (await c.get(S + "/protocols")).json())["items"]
    assert {"innovate_mts", "spartan_serial"} <= {p["id"] for p in items if p["status"] == "onbekend"}
    r = await (await c.get(S + "/log_columns?lambda=1&egt=2")).json()
    assert r["extra"]["egt_2"] == "egt_2" and "ext_lambda" in r["extra"]
    assert (await c.get(S + "/log_columns?lambda=x")).status == 400


def test_logger_records_external_keys(tmp_path):
    bus = SignalBus()
    lg = TuneLogger(bus, tmp_path)
    extra, units = sensors.log_columns(1, 1)
    bus.publish("rpm", 3000)
    bus.publish("ext_lambda", 0.88, source="extern")
    bus.publish("egt_1", 640.0, "°C", "extern")
    lid = lg.start("ext", 10, extra=extra, extra_units=units)
    lg.sample()
    lg.stop()
    log = lg.load(lid)
    assert log.col("ext_lambda")[0] == pytest.approx(0.88) and log.col("egt_1")[0] == pytest.approx(640.0)


def _save_log(home, lg: Log, log_id="pull1"):
    d = logs_dir(home)
    d.mkdir(parents=True, exist_ok=True)
    cols = [c for c in ("speed", "rpm", "pedal")]
    rows = ["t," + ",".join(cols)] + [f"{t}," + ",".join(str(lg.cols[c][i]) for c in cols) for i, t in enumerate(lg.t)]
    (d / f"{log_id}.csv").write_text("\n".join(rows) + "\n")
    (d / f"{log_id}.json").write_text(json.dumps({"id": log_id, "name": log_id}))


async def test_dyno_analyze_save_and_overlay(env):
    c, _, home = env
    _save_log(home, pull_log())
    body = {"log": "pull1", **{k: v for k, v in PARAMS.items()}, "std": "din70020", "env": {"t_c": 20, "p_kpa": 101.3, "rh_pct": 40}}
    r = await c.post(D + "/analyze", json=body)
    assert r.status == 200, await r.text()
    res = await r.json()
    assert res["label_nl"] == "Schatting, geen meting" and res["correction"]["std"] == "din70020"
    assert (await c.post(D + "/analyze", json={**body, "save": True})).status == 403          # saving is human-only
    saved = await (await c.post(D + "/analyze", json={**body, "save": True, "name": "run A"}, headers=H)).json()
    assert saved["id"] and (await (await c.get(D + "/runs")).json())["items"][0]["name"] == "run A"
    csv = ("rpm;kW\n" + "\n".join(f"{r_};{30 + r_ * 0.004:.1f}" for r_ in range(2000, 6001, 250))).replace(".", ",")
    fd = aiohttp.FormData()
    fd.add_field("file", csv.encode(), filename="blad.csv", content_type="text/csv")
    fd.add_field("basis", "motor")
    assert (await c.post(D + "/sheets", data=fd)).status == 403
    fd = aiohttp.FormData()
    fd.add_field("file", csv.encode(), filename="blad.csv", content_type="text/csv")
    fd.add_field("basis", "motor")
    r = await c.post(D + "/sheets", data=fd, headers=H)
    assert r.status == 200, await r.text()
    sid = (await r.json())["id"]
    ov = await c.post(D + "/overlay", json={"sheet": sid, "run": saved["id"], "corrected": True})
    assert ov.status == 200, await ov.text()
    assert (await ov.json())["rows"]
    assert (await c.post(D + "/overlay", json={"sheet": "nope", "run": saved["id"]})).status == 404
    assert (await c.delete(f"{D}/sheets/{sid}")).status == 403
    assert (await c.delete(f"{D}/sheets/{sid}", headers=H)).status == 200


async def test_dyno_input_validation(env):
    c, _, home = env
    assert (await c.get(D + "/correction?std=j1349&t_c=25&p_kpa=99&rh_pct=0")).status == 200
    assert (await c.get(D + "/correction?std=j1349&t_c=abc&p_kpa=99")).status == 400
    assert (await c.post(D + "/analyze", json={"log": "../x", **PARAMS})).status == 400
    assert (await c.post(D + "/analyze", json={"log": "nietbestaand", **PARAMS})).status == 400
    assert (await c.post(D + "/analyze", json={"log": "x"})).status == 400                      # no weight -> refused


async def test_spartan3_roundtrip_over_http(env):
    c, bus, home = env
    ch = [{"id": "sp", "type": "spartan3_can", "arb_id": 0x400, "label": "Spartan"}]
    r = await c.put(S, json={"channels": ch}, headers=H)
    assert r.status == 200
    j = (await r.json())["channels"][0]
    assert j["type"] == "spartan3_can" and j["arb_id"] == 0x400 and j["extended"] is False
    assert (await c.put(S, json={"channels": [{"id": "sp", "type": "spartan3_can", "arb_id": 0x800}]}, headers=H)).status == 400
    assert (await c.put(S, json={"channels": [{"id": "sp", "type": "spartan_serial"}]}, headers=H)).status == 400
    assert json.loads((home / "tune" / "pro" / "sensors.json").read_text())["channels"][0]["type"] == "spartan3_can"
    items = {p["id"]: p for p in (await (await c.get(S + "/protocols")).json())["items"]}
    assert items["spartan3_can"]["status"] == "ingebouwd" and items["spartan3_can"]["bron"].startswith("https://")
    hub = c.server.app[sensors_routes.SENSORS_KEY]
    hub.feed_frame(sensors.sim_spartan3_frame(0.95))
    live = (await (await c.get(S)).json())["channels"][0]
    assert live["state"] == "ok" and live["last"]["ext_lambda"] == pytest.approx(0.95)
    hub.feed_frame(sensors.sim_spartan3_frame(0.95, temp_c=200))
    live = (await (await c.get(S)).json())["channels"][0]
    assert live["state"] == "opwarmen" and "ext_lambda" not in live["last"] and live["state_nl"]


async def test_innovate_isp2_roundtrip_over_http(env):
    c, bus, home = env
    ch = [{"id": "iv", "type": "innovate_isp2", "address": "/dev/ttyUSB9", "label": "LC-1"}]
    r = await c.put(S, json={"channels": ch}, headers=H)
    assert r.status == 200
    j = (await r.json())["channels"][0]
    assert j["type"] == "innovate_isp2" and j["options"]["baud"] == 19200 and "sync" not in j
    assert (await c.put(S, json={"channels": [{"id": "iv", "type": "innovate_isp2"}]}, headers=H)).status == 400      # no port
    assert json.loads((home / "tune" / "pro" / "sensors.json").read_text())["channels"][0]["type"] == "innovate_isp2"
    items = {p["id"]: p for p in (await (await c.get(S + "/protocols")).json())["items"]}
    assert items["innovate_isp2"]["status"] == "ingebouwd" and items["innovate_isp2"]["bron"].startswith("https://web.archive.org/")
    hub = c.server.app[sensors_routes.SENSORS_KEY]
    hub.feed_serial("iv", sensors.sim_isp2_packet(lc1=[{"func": 0, "af": 147, "l": 491}]))
    live = (await (await c.get(S)).json())["channels"][0]
    assert live["state"] == "ok" and live["last"]["ext_lambda"] == pytest.approx(0.991)
    hub.feed_serial("iv", sensors.sim_isp2_packet(lc1=[{"func": 4, "af": 147, "l": 491}]))
    live = (await (await c.get(S)).json())["channels"][0]
    assert live["state"] == "opwarmen" and "ext_lambda" not in live["last"] and "49,1" in live["state_nl"]
    assert live["lambdas"][0]["state"] == "opwarmen"
