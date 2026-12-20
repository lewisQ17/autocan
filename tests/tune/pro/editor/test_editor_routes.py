"""HTTP for the pro editor with a real TuneManager on a temp home (no car, no simulator)."""
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import error_mw
from autocan.tune.manager import TuneManager
from autocan.tune.pro.editor_routes import add_routes

SIZE = 4096
DEF = {"format": "autocan-caldef", "version": 1, "name": "t", "family": "sim", "image_size": SIZE, "tables": [
    {"name": "Ontsteking A", "address": "0x100", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "deg",
     "category": "ontsteking", "role": "ignition_base",
     "x_axis": {"name": "Toerental", "unit": "rpm", "values": [1000, 2000, 3000, 4000]},
     "y_axis": {"name": "Belasting", "unit": "%", "values": [20, 40, 60]}},
    {"name": "Ontsteking B", "address": "0x200", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "deg",
     "category": "ontsteking", "role": "ignition_base"},
    {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%"},
]}


def image(delta=0) -> bytes:
    b = bytearray(SIZE)
    for base in (0x100, 0x200):
        for i in range(12):
            b[base + 2 * i:base + 2 * i + 2] = (100 + 10 * i + delta).to_bytes(2, "big")
    b[0x300:0x304] = bytes([10, 12, 14, 16])
    return bytes(b)


@pytest.fixture
async def env(tmp_path):
    mgr = TuneManager(None, home=tmp_path)
    app = web.Application(middlewares=[error_mw])
    add_routes(app, None, mgr)
    d = mgr.defs.import_def(json.dumps(DEF).encode(), "t.json")
    stock = mgr.store.import_image(image(), None, "import", "stock")
    s1 = mgr.store.import_image(image(20), None, "import", "stage 1")
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c, mgr, d["id"], stock.id, s1.id


B = "/api/tune/pro/editor"


async def test_session_ops_undo_editset_check(env):
    c, mgr, d, stock, s1 = env
    r = await c.post(f"{B}/sessions", json={"image": stock, "def": d, "tables": ["Ontsteking A"]})
    assert r.status == 200, await r.text()
    s = await r.json()
    sid = s["id"]
    t = s["tables"]["Ontsteking A"]
    assert t["values"][0][0] == 10.0 and t["x"] == [1000, 2000, 3000, 4000] and t["changed"] == 0
    r = await c.post(f"{B}/sessions/{sid}/op", json={"table": "Ontsteking A", "op": "add_pct",
                                                      "sel": {"r0": 0, "c0": 0, "r1": 1, "c1": 1}, "params": {"value": 10}})
    out = await r.json()
    assert len(out["changed_cells"]) == 4 and out["tables"]["Ontsteking A"]["values"][0][0] == pytest.approx(11.0)
    es = await (await c.get(f"{B}/sessions/{sid}/editset")).json()
    assert es["count"] == 4
    chk = await (await c.post(f"{B}/sessions/{sid}/check", json={})).json()
    assert chk["count"] == 4 and "issues" in chk
    cp = await (await c.post(f"{B}/sessions/{sid}/copy", json={"table": "Ontsteking A",
                                                                "sel": {"r0": 0, "c0": 0, "r1": 0, "c1": 1}})).json()
    assert cp["tsv"] == "11\t12.1"
    u = await (await c.post(f"{B}/sessions/{sid}/undo", json={})).json()
    assert u["done"] and u["tables"]["Ontsteking A"]["changed"] == 0 and u["can_redo"]
    assert (await (await c.get(f"{B}/sessions/{sid}/editset")).json())["count"] == 0
    bad = await c.post(f"{B}/sessions/{sid}/op", json={"table": "Ontsteking A", "op": "set", "params": {"value": "x"}})
    assert bad.status == 400 and "getal" in (await bad.text())
    assert (await c.get(f"{B}/sessions/nope")).status == 404


async def test_pack_and_forbidden_table_refused(env):
    c, mgr, d, stock, s1 = env
    packs = (await (await c.get(f"{B}/packs", params={"image": stock, "def": d})).json())["items"]
    ids = {p["id"]: p for p in packs}
    assert ids["cat:ontsteking"]["tables"] == ["Ontsteking A", "Ontsteking B"]
    r = await c.post(f"{B}/sessions", json={"image": stock, "def": d, "pack": "cat:ontsteking"})
    s = await r.json()
    r = await c.post(f"{B}/sessions/{s['id']}/op", json={"tables": ["Ontsteking A", "Ontsteking B"], "op": "multiply",
                                                          "params": {"value": 1.1}})
    out = await r.json()
    assert {x["table"] for x in out["changed_cells"]} == {"Ontsteking A", "Ontsteking B"} and len(out["changed_cells"]) == 24
    forb = await c.post(f"{B}/sessions", json={"image": stock, "def": d, "tables": ["EGR doel"]})
    assert forb.status == 400 and "verboden" in (await forb.text())
    assert (await c.post(f"{B}/sessions", json={"image": stock, "def": d, "pack": "role:nope"})).status == 404
    assert (await c.post(f"{B}/sessions", json={"image": stock, "def": d, "tables": []})).status == 400


async def test_compare_three_images_delta_and_axis_info(env):
    c, mgr, d, stock, s1 = env
    r = await c.get(f"{B}/compare", params={"def": d, "table": "Ontsteking A", "images": f"{stock},{s1},{stock}"})
    res = await r.json()
    assert res["rows"] == 3 and [i["label"] for i in res["items"]] == ["stock", "stage 1", "stock"]
    assert res["items"][1]["delta_abs"][0][0] == pytest.approx(2.0)
    assert res["items"][1]["delta_pct"][0][0] == pytest.approx(20.0) and res["items"][0]["changed_cells"] == 0
    f = await c.get(f"{B}/compare", params={"def": d, "table": "EGR doel", "images": stock})
    assert (await f.json())["forbidden"] is True                       # viewing is fine, flagged read-only
    assert (await c.get(f"{B}/compare", params={"def": d, "table": "Ontsteking A", "images": ""})).status == 400
    ax = await c.post(f"{B}/axis", json={"image": stock, "def": d, "table": "Ontsteking A", "axis": "x"})
    info = await ax.json()                       # fixed-value axis in the definition: nothing in the image to change
    assert ax.status == 200 and info["editable"] is False and "vaste waarden" in info["reason"]


async def test_editor_has_no_write_path_image_untouched(env):
    c, mgr, d, stock, s1 = env
    before = [i.id for i in mgr.store.list()]
    s = await (await c.post(f"{B}/sessions", json={"image": stock, "def": d, "tables": ["Ontsteking A"]})).json()
    await c.post(f"{B}/sessions/{s['id']}/op", json={"table": "Ontsteking A", "op": "set", "params": {"value": 5}})
    assert [i.id for i in mgr.store.list()] == before
