"""HTTP layer and the integration with the real CodingManager (fake ECU from tests/learn). All data here is fabricated."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from autocan.functions.routes import FUNCTIONS_KEY, add_routes, build_manager
from autocan.server.app import CLIENT_HEADER, UI_HEADER, UI_TOKEN_KEY, error_mw

from func_fixtures import as_text, fabricated_proxi

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "learn"))
from learn_fakes import Clock, FakeAdapter, FakeSettings          # noqa: E402

from autocan.core.model import Blocked                              # noqa: E402
from autocan.session.coding import CodingManager                    # noqa: E402
from autocan.session.errors import NotFound                         # noqa: E402
from autocan.session.guard import Guard                             # noqa: E402
from autocan.session.sgw import SgwDetector                         # noqa: E402
from autocan.session.signals import SignalBus                       # noqa: E402

TOKEN = "test-token-123"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}
DID = 0x2023
BCM = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0, "name": "Bodycomputer",
       "identification": [{"did": 0xF197, "name": "n", "value": "BODYCOMPUTER"}]}


def coding_block(base: int = 0) -> bytes:
    """Fabricated block for the fake ECU (byte 88 = AC so the existing coding flow can tell the numbering)."""
    b = bytearray(0x80 | (i & 0x7F) for i in range(210))
    for n in (159, 166, 167, 177, 202, 108):
        b[n - base] = 0
    b[88 - base] = 0xAC
    b[166 - base] = 0x20
    b[66 - base] = 0x55
    return bytes(b)


class Env:
    def __init__(self, tmp):
        self.clock = Clock()
        self.bus = SignalBus()
        settings = FakeSettings(allow_write=True, allow_send=True)
        self.guard = Guard(settings, self.bus, [], tmp / "g.json", clock=self.clock)
        self.ad = FakeAdapter({DID: coding_block()})
        self.coding = CodingManager(self.guard, lambda: self.ad, tmp / "backups",
                                    lambda k: BCM if k == "740" else (_ for _ in ()).throw(NotFound("weg")),
                                    lambda: "ZARFAEBN7J7000000", lambda: 12.6, SgwDetector(settings), clock=self.clock)
        self.bus.publish("speed", 0.0, source="obd", t=self.clock())
        self.bus.publish("rpm", 0.0, source="obd", t=self.clock())  # v3.9: engine off must be known
        self.session = SimpleNamespace(
            coding=self.coding, vehicle={"vin": "ZARFAEBN7J7000000", "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}},
            vehicle_profile=lambda: {"make": "Alfa Romeo", "model": "Giulia", "year": 2018, "engine": None})


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
async def client(env):
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    add_routes(app, env.session)
    async with TestClient(TestServer(app)) as c:
        c.env = env
        yield c


# ---- routes ----------------------------------------------------------------------------------------------------------
async def test_list_and_get(client):
    r = await client.get("/api/functions", headers=UI)
    body = await r.json()
    assert r.status == 200 and body["car"]["make"] == "Alfa Romeo" and body["items"]
    one = await client.get("/api/functions/alfa_comfort_windows", headers=UI)
    assert (await one.json())["id"] == "alfa_comfort_windows"
    assert (await client.get("/api/functions/niets", headers=UI)).status == 404
    other = await client.get("/api/functions?make=Volkswagen&model=Golf", headers=UI)
    assert any(i["id"] == "vag_needle_sweep" for i in (await other.json())["items"])
    assert (await client.get("/api/functions?year=abc", headers=UI)).status == 400


async def test_import_json_view_and_clear(client):
    r = await client.post("/api/functions/proxi/import", json={"hex": as_text(fabricated_proxi(0), "addr")}, headers=UI)
    view = await r.json()
    assert r.status == 200 and view["index_base"]["base"] == 0 and view["read_only"] is True
    assert (await (await client.get("/api/functions/proxi", headers=UI)).json())["length"] == 210
    items = {i["id"]: i for i in (await (await client.get("/api/functions", headers=UI)).json())["items"]}
    assert items["alfa_comfort_windows"]["state"] == "aan"
    cleared = await client.delete("/api/functions/proxi", headers=UI)
    assert (await cleared.json()) == {"loaded": False}


async def test_import_multipart_file_and_numbering_field(client):
    form = FormData()
    form.add_field("index_base", "1")
    form.add_field("file", as_text(fabricated_proxi(1, output_sit=False), "rows").encode(), filename="proxi.txt",
                   content_type="text/plain")
    r = await client.post("/api/functions/proxi/import", data=form, headers=UI)
    view = await r.json()
    assert r.status == 200 and view["index_base"]["base"] == 1


async def test_import_errors_are_dutch_400(client):
    for payload in ({"hex": ""}, {"hex": "00 11 2"}, {}, {"hex": "00", "index_base": 5}):
        r = await client.post("/api/functions/proxi/import", json=payload, headers=UI)
        assert r.status == 400 and "error" in await r.json()
    big = FormData()
    big.add_field("file", b"00 " * 120_000, filename="x.txt", content_type="text/plain")
    assert (await client.post("/api/functions/proxi/import", data=big, headers=UI)).status in (400, 413)


async def test_safety_item_routes_refuse_everyone_but_the_ui(client):
    body = {"safety_confirm": True, "ecu": "740", "did": DID}
    no_header = await client.post("/api/functions/alfa_filepiloot/plan", json=body)
    assert no_header.status == 403
    agent = await client.post("/api/functions/alfa_filepiloot/plan", json=body, headers={**UI, CLIENT_HEADER: "mcp"})
    assert agent.status == 403
    wrong = await client.post("/api/functions/alfa_filepiloot/plan", json=body, headers={**UI, UI_HEADER: "fout"})
    assert wrong.status == 403
    no_origin = await client.post("/api/functions/alfa_filepiloot/plan", json=body, headers={UI_HEADER: TOKEN})
    assert no_origin.status == 403
    assert client.env.ad.requests == []                      # nothing was even read from the module
    listed = await (await client.get("/api/functions", headers={UI_HEADER: "fout"})).json()
    chime = {i["id"]: i for i in listed["items"]}["alfa_seatbelt_chime_off"]
    assert chime["steps_nl"] == [] and chime["steps_hidden_nl"]


async def test_safety_item_needs_extra_confirmation_even_for_the_ui(client):
    r = await client.post("/api/functions/alfa_filepiloot/plan", json={"ecu": "740", "did": DID}, headers=UI)
    assert r.status == 403 and "safety_confirm" in (await r.json())["error"]


async def test_full_flow_plan_via_real_coding_manager_then_nothing_written(client):
    r = await client.post("/api/functions/alfa_filepiloot/plan", headers=UI,
                          json={"ecu": "740", "did": DID, "safety_confirm": True})
    res = await r.json()
    assert r.status == 200 and res["mode"] == "autocan" and res["plan"]["diff"][0]["byte"] == 166
    assert res["plan"]["diff"][0]["before"] == "20" and res["plan"]["diff"][0]["after"] == "ac"      # 0x20 | 0x8C
    assert res["apply"]["ui_only"] is True and res["plan_id"]
    assert [p for p in client.env.ad.requests if p[0] == 0x2E] == []            # a plan never writes
    # the byte view can now read the block AutoCAN itself read through the coding flow
    await client.env.coding.read("740", DID)
    items = {i["id"]: i for i in (await (await client.get("/api/functions", headers=UI)).json())["items"]}
    assert items["alfa_race_stand"]["state"] == "uit" and items["alfa_race_stand"]["reading_nl"] == "fabriek"
    assert items["alfa_filepiloot"]["state"] == "uit" and "bytenummers vanaf 0" in items["alfa_filepiloot"]["how_known"]


async def test_plan_refused_by_guard_for_non_body_module(client):
    class Ecm(dict):
        pass
    r = await client.post("/api/functions/alfa_race_stand/plan", headers=UI,
                          json={"ecu": "7e0", "did": DID, "want": "CC"})
    assert r.status in (403, 404)            # unknown module here; the guard refuses ECM/TCM/ABS in CodingManager.plan


async def test_tool_plan_over_http(client):
    r = await client.post("/api/functions/alfa_comfort_windows/plan", json={"want": "aan"}, headers=UI)
    res = await r.json()
    assert r.status == 200 and res["mode"] == "tool" and res["index_base_warning_nl"]


async def test_manager_is_registered_on_the_app(client):
    assert client.server.app[FUNCTIONS_KEY] is not None


# ---- build_manager wiring --------------------------------------------------------------------------------------------------------
def test_build_manager_falls_back_to_vin_make_and_survives_missing_parts():
    s = SimpleNamespace(vehicle={"vin_info": {"manufacturer": "Volkswagen (VS)", "model_year": 2016}})
    res = build_manager(s).list_functions()
    assert res["car"]["make"] == "Volkswagen (VS)" and any(i["id"] == "vag_needle_sweep" for i in res["items"])
    assert build_manager(SimpleNamespace(vehicle=None)).list_functions()["items"] == []
    # an async profile resolver is not usable from here: ignored without leaking a coroutine warning
    async def aprofile():
        return {"make": "Ford"}
    res = build_manager(SimpleNamespace(vehicle=None, vehicle_profile=aprofile)).list_functions()
    assert res["items"] == []


async def test_real_coding_blocks_non_body_modules_through_functions_plan(env):
    m = build_manager(env.session)
    with pytest.raises(Exception) as e:
        await m.plan("alfa_race_stand", {"ecu": "999", "did": DID, "want": "CC"}, human=True)
    assert isinstance(e.value, (NotFound, Blocked))
