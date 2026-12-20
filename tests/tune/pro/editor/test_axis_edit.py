"""Axis editing (docs/V5.md): Axis.editable from the definition, AxisEdit through check/apply/export, editor sessions.
Real TuneManager on a temp home; no car. Nothing here was tested on a real ECU."""
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import error_mw
from autocan.core.model import Blocked
from autocan.tune.manager import BadRequest, TuneBlocked, TuneManager
from autocan.tune.pro.editor_routes import add_routes
from autocan.tune.tables import read_table

SIZE = 4096
RPM = [1000, 2000, 3000, 4000]
DEF = {"format": "autocan-caldef", "version": 1, "name": "as", "family": "sim", "image_size": SIZE, "tables": [
    {"name": "Ontsteking A", "address": "0x100", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "deg",
     "category": "ontsteking", "role": "ignition_base",
     "x_axis": {"name": "Toerental", "unit": "rpm", "address": "0x080", "count": 4, "dtype": "u16"},
     "y_axis": {"name": "Belasting", "unit": "%", "values": [20, 40, 60]}},
    {"name": "Ontsteking B", "address": "0x200", "rows": 1, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "deg",
     "category": "ontsteking", "role": "ignition_base",
     "x_axis": {"name": "Toerental", "unit": "rpm", "address": "0x080", "count": 4, "dtype": "u16"}},
    {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%",
     "x_axis": {"name": "Toerental EGR", "unit": "rpm", "address": "0x0C0", "count": 4, "dtype": "u16"}},
]}


def image() -> bytes:
    b = bytearray(SIZE)
    for i, v in enumerate(RPM):
        b[0x80 + 2 * i:0x82 + 2 * i] = v.to_bytes(2, "big")
        b[0xC0 + 2 * i:0xC2 + 2 * i] = v.to_bytes(2, "big")
    for i in range(12):
        b[0x100 + 2 * i:0x102 + 2 * i] = (100 + 10 * i).to_bytes(2, "big")
    for i in range(4):
        b[0x200 + 2 * i:0x202 + 2 * i] = (150 + i).to_bytes(2, "big")
    b[0x300:0x304] = bytes([10, 12, 14, 16])
    return bytes(b)


@pytest.fixture
def mgr(tmp_path):
    m = TuneManager(None, home=tmp_path)
    d = m.defs.import_def(json.dumps(DEF).encode(), "as.json")
    stock = m.store.import_image(image(), None, "import", "stock")
    m.store.mark_stock(stock.id, human=True, ecu_key="sim:HW:SW:SER")
    return m, d["id"], stock.id


def _ax(idx, value, table="Ontsteking A", axis="x", reason="as verschuiven"):
    return {"table": table, "axis": axis, "index": idx, "value": value, "reason": reason}


def test_definition_marks_axes_in_the_image_editable(mgr):
    m, d, _stock = mgr
    t = {t.name: t for t in m._def(d).tables}
    assert t["Ontsteking A"].x_axis.editable is True and t["Ontsteking A"].y_axis.editable is False


def test_check_rules_monotonic_ten_percent_and_forbidden(mgr):
    m, d, stock = mgr
    assert m._image(stock).stock
    ok = m.check({"image": stock, "def": d, "axis_edits": [_ax(2, 3200)]})              # +6.7 %: fine
    assert ok["blocking"] is False and ok["axis_needs_confirm"] is False
    far = m.check({"image": stock, "def": d, "axis_edits": [_ax(2, 3500)]})             # +16.7 %: the human confirms
    assert far["blocking"] is True and far["axis_needs_confirm"] is True
    assert any(i["rule"] == "T3-as-bevestig" for i in far["issues"])
    conf = m.check({"image": stock, "def": d, "axis_edits": [_ax(2, 3500)], "confirm_axis": True})
    assert conf["blocking"] is False and any(i["severity"] == "let_op" for i in conf["issues"])
    mono = m.check({"image": stock, "def": d, "axis_edits": [_ax(1, 3100)], "confirm_axis": True})
    assert mono["blocking"] is True and any(i["rule"] == "as-monotoon" for i in mono["issues"])
    forb = m.check({"image": stock, "def": d, "axis_edits": [_ax(1, 2100, table="EGR doel")]})
    assert forb["blocking"] is True and any(i["rule"] == "T2" for i in forb["issues"])
    fixed = m.check({"image": stock, "def": d, "axis_edits": [_ax(1, 41, axis="y")]})
    assert fixed["blocking"] is True and any(i["rule"] == "as" for i in fixed["issues"])
    with pytest.raises(BadRequest):
        m.check({"image": stock, "def": d, "axis_edits": [{"table": "Ontsteking A", "axis": "z", "index": 0, "value": 1}]})


def test_apply_writes_only_the_axis_and_export_honours_the_confirmation(mgr):
    m, d, stock = mgr
    with pytest.raises(TuneBlocked):
        m.apply({"image": stock, "def": d, "axis_edits": [_ax(2, 3500)]}, human=True)     # > 10 % without confirmation
    with pytest.raises(Blocked):
        m.apply({"image": stock, "def": d, "axis_edits": [_ax(2, 3200)]}, human=False)    # agents never apply
    res = m.apply({"image": stock, "def": d, "axis_edits": [_ax(2, 3500)], "confirm_axis": True}, human=True)
    new = m._image(res["image"]["id"])
    t = {t.name: t for t in m._def(d).tables}
    assert read_table(new, t["Ontsteking A"]).x == [1000, 2000, 3500, 4000]
    assert read_table(new, t["Ontsteking B"]).x == [1000, 2000, 3500, 4000]                # shared axis moves too
    changed = [i for i in range(SIZE) if new.data[i] != image()[i]]
    assert changed and all(0x84 <= i < 0x86 for i in changed)
    diff = m.diff(stock, new.id, d)["items"]
    assert any(it["kind"] == "as" and it["points"][0]["b"] == 3500 for it in diff)
    assert not any(it["kind"] == "bytes" for it in diff)
    name, data = m.export(new.id, d, human=True)                                           # confirmed: export passes
    assert name.endswith(".zip") and data
    plain = m.apply({"image": stock, "def": d, "axis_edits": [_ax(1, 2100)]}, human=True)  # within 10 %
    m.export(plain["image"]["id"], d, human=True)
    with pytest.raises(TuneBlocked):
        m.apply({"image": stock, "def": d, "axis_edits": [_ax(1, 2100, table="EGR doel")]}, human=True)


def test_proposal_with_axis_edits_is_stored_never_applied(mgr):
    m, d, stock = mgr
    before = len(m.store.list())
    p = m.propose_edits({"image": stock, "def": d, "axis_edits": [_ax(2, 3500)], "note": "as"}, human=False,
                        author="claude")
    assert p["applied"] is False and p["axis_needs_confirm"] is True
    assert p["editset"]["axis_edits"][0]["value"] == 3500 and p["editset"]["author"] == "agent:claude"
    assert len(m.store.list()) == before
    with pytest.raises(BadRequest):
        m.propose_edits({"image": stock, "def": d, "axis_edits": [_ax(2, 3200, reason=" ")]}, human=False)
    with pytest.raises(TuneBlocked):
        m.propose_edits({"image": stock, "def": d, "axis_edits": [_ax(2, 3200, table="EGR doel")]}, human=False)


@pytest.fixture
async def env(mgr):
    m, d, stock = mgr
    app = web.Application(middlewares=[error_mw])
    add_routes(app, None, m)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c, m, d, stock


B = "/api/tune/pro/editor"


async def test_editor_session_axis_undo_editset_check_propose(env):
    c, m, d, stock = env
    s = await (await c.post(f"{B}/sessions", json={"image": stock, "def": d, "tables": ["Ontsteking A"]})).json()
    sid, t = s["id"], s["tables"]["Ontsteking A"]
    assert t["x_editable"] is True and t["y_editable"] is False and "vaste waarden" in t["y_reason"]
    r = await c.post(f"{B}/sessions/{sid}/axis", json={"table": "Ontsteking A", "axis": "x", "index": 2, "value": 3200})
    out = await r.json()
    assert r.status == 200 and out["changed_points"] == [2] and out["tables"]["Ontsteking A"]["x"][2] == 3200
    bad = await c.post(f"{B}/sessions/{sid}/axis", json={"table": "Ontsteking A", "axis": "x", "index": 2, "value": 900})
    assert bad.status == 400 and "stijgend" in await bad.text()
    ro = await c.post(f"{B}/sessions/{sid}/axis", json={"table": "Ontsteking A", "axis": "y", "index": 0, "value": 21})
    assert ro.status == 400
    es = await (await c.get(f"{B}/sessions/{sid}/editset")).json()
    assert es["axis_count"] == 1 and es["axis_edits"][0]["index"] == 2 and es["count"] == 0
    chk = await (await c.post(f"{B}/sessions/{sid}/check", json={})).json()
    assert chk["blocking"] is False and chk["axis_count"] == 1
    undo = await (await c.post(f"{B}/sessions/{sid}/undo")).json()
    assert undo["tables"]["Ontsteking A"]["x"] == RPM and undo["tables"]["Ontsteking A"]["axis_changed"]["x"] == []
    redo = await (await c.post(f"{B}/sessions/{sid}/redo")).json()
    assert redo["tables"]["Ontsteking A"]["x"][2] == 3200
    prop = await c.post(f"{B}/sessions/{sid}/propose", json={"reason": "meer vulling rond 3000 tpm"})
    body = await prop.json()
    assert prop.status == 200, body
    assert body["applied"] is False and body["editset"]["axis_edits"][0]["value"] == 3200
    info = await (await c.post(f"{B}/axis", json={"image": stock, "def": d, "table": "Ontsteking A", "axis": "x"})).json()
    assert info["editable"] is True and len(info["rules"]) == 4
