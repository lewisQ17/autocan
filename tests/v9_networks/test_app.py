"""The items of this area through the whole program: HTTP, guard, scan and module screens' data."""
import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app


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

        async def call(path, body=None, headers=h, status=200, method="POST"):
            r = await c.request(method, path, json=body if method == "POST" else None, headers=headers)
            assert r.status == status, await r.text()
            return await r.json()

        async def connect(**options):
            await s.connect({"kind": "simulator", "options": {"parked": True, **options}})

        async def scan():
            job = s.start_ecu_scan({"include_29bit": False})
            for _ in range(600):
                await asyncio.sleep(0.05)
                if s.job(job["id"])["state"] not in ("running", "queued"):
                    break
            return {e["key"]: e for e in s.vehicle["ecus"]}
        yield s, call, connect, scan


async def test_tp20_through_the_card(app):
    s, call, connect, _ = app
    await connect(tp20=True)
    body = {"link": "tp20", "tx": 1}
    assert await call("/api/v9/networks/tp20/find", {}) == {"modules": [1, 7]}
    await call("/api/v9/networks/tp20/find", {}, headers={}, status=403)                     # the human's
    assert (await call("/api/v8/obdx/kwp", {**body, "what": "ident"}))["ident"]
    assert (await call("/api/v8/obdx/kwp", {**body, "what": "block", "local_id": 1}))["block"]["values"][0]["value"] == 840
    await call("/api/v8/obdx/kwp", {**body, "what": "clear", "confirm": True}, status=403)   # writing not allowed
    s.settings.update({"allow_write": True})
    out = await call("/api/v8/obdx/kwp", {**body, "what": "clear", "confirm": True})
    assert len(out["before"]) == 2 and out["dtcs"] == [] and (s.home / "gewist" / out["saved"]).is_file()
    await call("/api/v8/obdx/kwp", {"link": "kw1281", "tx": 1, "what": "dtcs"}, status=403)  # no such cable here


async def test_tp20_is_not_tried_on_another_make_or_a_used_id(app, monkeypatch):
    s, call, connect, _ = app
    await connect(tp20=True)
    monkeypatch.setattr(s, "_is_simulation", lambda: False)
    s.vehicle = {"vin_info": {"manufacturer": "Fiat"}, "ecus": []}
    log = s.conn.adapter._extras.tp20[0].log
    await call("/api/v9/networks/tp20/find", {}, status=403)
    s.vehicle = {"vin_info": {"manufacturer": "Audi"}, "ecus": []}
    s.conn.adapter._extras.chatter(0x200, 0.05)                                                # the car itself sends 200
    await call("/api/v9/networks/tp20/find", {}, status=403)
    assert log == []


async def test_building_codes_and_supported_codes(app):
    s, call, connect, scan = app
    await connect()
    await scan()
    d = await call("/api/v9/networks/modules/7e0/dtc-extra", method="GET")
    assert [(x["code"], x["percent"]) for x in d["building"]] == [("P0301", 67)] and d["building"][0]["title_nl"]
    assert d["supported_count"] == len(d["supported"]) > 2 and "P0420" in [x["code"] for x in d["supported"]]
    from autocan.sim.ecus import SimEcu, neg
    plain = SimEcu._uds_read_dtc

    async def refuses(self, p):
        return neg(0x19, 0x12) if p[1] in (0x14, 0x0A) else await plain(self, p)
    SimEcu._uds_read_dtc = refuses
    try:
        d = await call("/api/v9/networks/modules/7e0/dtc-extra", method="GET")
    finally:
        SimEcu._uds_read_dtc = plain
    assert d["building"] is None and d["supported"] is None


async def test_bmw_module_in_the_module_screens(app):
    s, call, connect, scan = app
    await connect(ext_module=True)
    assert "6f1-12" in await scan()
    top = await call("/api/v6/topology", method="GET")
    assert {m["address"] for m in top["modules"]} >= {"6F1:12", "6F1:60"}
    got = await call("/api/v6/modules/6f1-60/dtcs/read", {})
    assert [x["code"] for x in got["dtcs"]] == ["U0100"]
    s.settings.update({"allow_write": True})
    cleared = await call("/api/v6/modules/6f1-60/dtcs/clear", {})
    mods = s.conn.adapter._extras.modules
    assert cleared["cleared"] and [len([d for d in m.dtcs if d.status & 1]) for m in mods] == [1, 0]     # only that one


async def test_gm_module_in_the_module_screens(app):
    s, call, connect, scan = app
    await connect(gmlan=True)
    assert "241" in await scan()
    got = await call("/api/v6/modules/241/dtcs/read", {})
    assert [x["code"] for x in got["dtcs"]] == ["B1234", "U0100"]
    s.settings.update({"allow_write": True})
    await call("/api/v6/modules/241/dtcs/clear", {}, status=403)
    assert await call("/api/v9/networks/modules/241/dtc-extra", method="GET") == {"key": "241", "building": None, "supported": None}


async def test_display_values_use_the_periodic_service_by_themselves(app):
    from .test_periodic import ECU, Sender
    s, _, connect, _ = app
    await connect()
    s.settings.update({"allow_write": True})                      # 2A makes a module send by itself: same condition as a change
    ad = s.conn.adapter
    m = Sender(ad.car)
    ad.car._physical[(0x760, False)] = m
    m.start()
    s.vehicle = {"ecus": [dict(ECU, name="P", identification=[], dtcs={})]}
    try:
        for _ in range(4):
            got = await s.v6.modules.read_dids("760", [0xF201], source="display")
            await asyncio.sleep(0.03)
        assert m.requests == ["22f201", "2a0301"] and len(got[0xF201]) == 2
        assert any(x.get("hex") == "2a0301" and x["source"] == "display" for x in s.v6.udslog.since(0)["entries"])
        await s.v6.modules.stop_periodic()
        assert m.requests[-1] == "2a04"
        for close in (lambda: s.settings.update({"allow_write": False}), lambda: s.guard.trip_estop("test")):
            s.settings.update({"allow_write": True})
            close()
            m.requests.clear()
            await s.v6.modules.read_dids("760", [0xF201], source="display")
            await s.v6.modules.read_dids("760", [0xF201], source="display")
            assert not any(q.startswith("2a03") for q in m.requests)
    finally:
        await m.stop()


def test_bus_hint():
    from types import SimpleNamespace as N

    from autocan.v9.networks.routes import bus_hint

    def hint(**kw):
        ad = N(**{"kind": "pythoncan", "error_count": 0, "fd_count": 0, "rx_count": 0, "isotp_fd": False, **kw})
        params = {"kind": "auto", "transport": "python-can", "address": "can0", "options": {"bitrate": 500000}}
        return bus_hint(N(conn=N(connected_adapter=lambda: ad, params=params)))
    assert hint(fd_count=1, rx_count=9)["hint"] == "fd"
    assert hint(error_count=80, rx_count=100)["hint"] == "errors"
    assert hint(error_count=80, rx_count=100)["retry"] == {"kind": "pythoncan", "transport": "python-can", "address": "can0", "options": {
        "bitrate": 500000, "fd": True, "data_bitrate": 2000000, "isotp_fd": True}}
    for quiet in ({"rx_count": 500}, {"error_count": 20, "rx_count": 20}, {"error_count": 80, "rx_count": 9000},
                  {"fd_count": 9, "rx_count": 9, "isotp_fd": True}, {"kind": "elm327", "fd_count": 5}):
        assert hint(**quiet) == {"hint": None}


async def test_kline_is_a_known_way_to_connect(app):
    s, call, *_ = app
    from autocan.adapters.kline import KlineAdapter
    from autocan.v9.networks.sim import KkLine
    KlineAdapter._factory = staticmethod(lambda a, **kw: KkLine(a, **kw))
    try:
        st = await call("/api/connect", {"kind": "kline", "transport": "serial", "address": "/dev/ttyUSB0"})
        assert st["conn"]["adapter"]["protocol"].startswith("ISO 14230")
        assert (await call("/api/v8/obdx/kwp", {"link": "kline", "tx": 0x10, "what": "dtcs"}))["dtcs"] == [{"code": "1234", "status": "60"}]
        await call("/api/connect", {"kind": "kline", "address": ""}, status=400)
    finally:
        KlineAdapter._factory = None


def test_english_catalog_is_complete_for_this_area():
    from pathlib import Path
    en = json.loads((Path(__file__).resolve().parents[2] / "autocan/web/i18n/en/v9_networks.json").read_text(encoding="utf-8"))
    assert len(en) > 50 and all(en.values())
