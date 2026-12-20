"""Learned proxi recipes: diff, store, export/import, routes, agent tools. All data is FABRICATED (func_fixtures)."""
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.agent.tooldefs import BY_NAME, validate
from autocan.functions import learn
from autocan.functions.learn import LearnStore, diff_dumps
from autocan.functions.manager import FunctionsManager
from autocan.functions.routes import add_routes
from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
from autocan.session.errors import BadRequest, NotFound

from func_fixtures import as_text, fabricated_proxi

TOKEN = "t-123"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}
VIN = "ZARFAEBN7J7000000"


def pair(base=0, idx=100, a=0x00, b=0x04):
    x = fabricated_proxi(base=base, overrides={idx + base: a})
    y = fabricated_proxi(base=base, overrides={idx + base: b})
    return as_text(x), as_text(y)


def test_diff_bits_and_base_zero():
    before, after = pair(base=0)
    d = diff_dumps(before, after)
    assert len(d["changes"]) == 1 and d["read_only"] is True
    c = d["changes"][0]
    assert (c["index0"], c["before"], c["after"]) == (100, "00", "04")
    assert c["bits_set"] == [2] and c["bits_cleared"] == [] and c["before_bits"] == "00000000" and c["after_bits"] == "00000100"
    assert d["index_base"]["base"] == 0 and c["byte_no"] == 100


def test_diff_base_one_and_unknown_shows_both():
    d = diff_dumps(*pair(base=1))
    assert d["index_base"]["base"] == 1 and d["changes"][0]["byte_no"] == d["changes"][0]["index0"] + 1
    x = fabricated_proxi(output_sit=False, overrides={5: 1})
    x = bytearray(x)
    x[88] = 0x00
    y = bytearray(x)
    y[7] = 0x80
    d = diff_dumps(as_text(bytes(x)), as_text(bytes(y)))
    c = d["changes"][0]
    assert d["index_base"]["base"] is None and c["byte_no"] is None
    assert (c["byte_no_als_0"], c["byte_no_als_1"]) == (7, 8) and any("nummering" in w for w in d["warnings"])
    assert diff_dumps(as_text(bytes(x)), as_text(bytes(y)), 1)["changes"][0]["byte_no"] == 8


def test_diff_cleared_bits_identical_length_and_errors():
    d = diff_dumps(*pair(a=0xFF, b=0x0F))
    assert d["changes"][0]["bits_cleared"] == [4, 5, 6, 7]
    same = as_text(fabricated_proxi())
    assert diff_dumps(same, same)["identical"] is True
    with pytest.raises(BadRequest, match="niet even lang"):
        diff_dumps(same, as_text(fabricated_proxi()[:100]))
    with pytest.raises(BadRequest):
        diff_dumps("zzz", same)
    with pytest.raises(BadRequest, match="index_base"):
        diff_dumps(*pair(), index_base=2)


def test_diff_many_changes_warns():
    x = fabricated_proxi()
    y = bytes(b ^ 1 if 20 <= i < 30 else b for i, b in enumerate(x))
    d = diff_dumps(as_text(x), as_text(y))
    assert len(d["changes"]) == 10 and any("10 bytes" in w for w in d["warnings"])


def mk(tmp_path, t=1_800_000_000.0):
    return LearnStore(tmp_path, clock=lambda: t, vin=lambda: VIN)


def test_store_agent_concept_human_confirmed(tmp_path):
    st = mk(tmp_path)
    b, a = pair()
    r = st.store({"name": "Testinstelling aan", "before": b, "after": a, "make": "Alfa Romeo", "model": "Giulia", "year": 2018})
    rec = r["recipe"]
    assert r["stored"] and rec["status"] == "concept" and rec["human_confirmed"] is False
    assert rec["provenance"] == "zelf geleerd" and rec["learned_at"] == "2027-01-15" and rec["same_vin"] is True
    assert "vin_hash" not in rec and VIN not in json.dumps(rec) and VIN not in (tmp_path / "functions" / "learned" / f"{rec['id']}.json").read_text()
    assert len(rec["dumps"]["before_sha256"]) == 64 and rec["can_apply"] == "nee" and rec["fits"] == "deze_auto"
    # a concept never overwrites a human-confirmed one; a human can confirm
    h = st.store({"name": "Testinstelling aan", "before": b, "after": a}, human=True)
    assert h["recipe"]["status"].startswith("bevestigd") and h["updated"] is True
    again = st.store({"name": "Testinstelling aan", "before": b, "after": a})
    assert again["stored"] is False and st.get(rec["id"])["human_confirmed"] is True
    assert st.list()["count"] == 1


def test_store_validation(tmp_path):
    st = mk(tmp_path)
    b, a = pair()
    with pytest.raises(BadRequest, match="naam"):
        st.store({"name": "x", "before": b, "after": a})
    with pytest.raises(BadRequest, match="gelijk"):
        st.store({"name": "Niets gewijzigd", "before": b, "after": b})
    with pytest.raises(BadRequest, match="gekozen bytes"):
        st.store({"name": "Verkeerde byte", "before": b, "after": a, "indexes": [3]})
    with pytest.raises(BadRequest, match="lijst"):
        st.store({"name": "Verkeerde byte", "before": b, "after": a, "indexes": "100"})
    x = fabricated_proxi()
    y = bytes(v ^ 1 if i < 40 else v for i, v in enumerate(x))
    with pytest.raises(BadRequest, match="te veel"):
        st.store({"name": "Alles veranderd", "before": as_text(x), "after": as_text(y)})
    ok = st.store({"name": "Alleen byte 3", "before": as_text(x), "after": as_text(y), "indexes": [3]})
    assert [c["index0"] for c in ok["recipe"]["changes"]] == [3]


def test_fits_by_model_and_unknown_vin(tmp_path):
    st = LearnStore(tmp_path, clock=lambda: 1.0, vin=lambda: None)
    b, a = pair()
    rid = st.store({"name": "Testinstelling aan", "before": b, "after": a, "make": "Alfa Romeo", "model": "Giulia"})["recipe"]["id"]
    assert st.get(rid, {"make": "alfa romeo", "model": "giulia"})["fits"] == "zelfde_model"
    assert st.get(rid, {"make": "Fiat", "model": "500"})["fits"] == "model_onbekend_of_anders"
    assert st.get(rid)["same_vin"] is False


def test_export_import_labels_and_hardening(tmp_path):
    src = mk(tmp_path / "a")
    b, a = pair()
    src.store({"name": "Testinstelling aan", "before": b, "after": a, "make": "Alfa Romeo", "model": "Giulia"}, human=True)
    exp = src.export()
    blob = json.dumps(exp)
    assert exp["format"] == learn.FORMAT and exp["count"] == 1 and VIN not in blob and "vin_hash" not in blob
    assert "human_confirmed" not in blob
    dst = LearnStore(tmp_path / "b", clock=lambda: 1_800_000_000.0, vin=lambda: VIN)
    with pytest.raises(BadRequest, match="mens"):
        dst.import_json(blob, human=False)
    res = dst.import_json(blob, human=True)
    assert len(res["added"]) == 1 and "niet geverifieerd" in res["message_nl"]
    rec = dst.list()["items"][0]
    assert rec["provenance"] == "van een andere gebruiker, niet geverifieerd" and rec["status"] == "niet geverifieerd"
    assert rec["human_confirmed"] is False and rec["same_vin"] is False and rec["warning_nl"] and rec["can_apply"] == "nee"
    assert dst.import_json(exp, human=True)["skipped_existing"] == 1
    # tampered file claims a verified provenance, a vin hash and bad changes
    bad = json.loads(blob)
    r0 = bad["recipes"][0]
    r0.update(provenance="zelf geleerd", human_confirmed=True, vin_hash="x", apply_mode="tool", name="Andere naam")
    other = LearnStore(tmp_path / "c", clock=lambda: 1.0, vin=lambda: VIN)
    other.import_json(bad, human=True)
    got = other.list()["items"][0]
    assert got["provenance"].startswith("van een andere") and got["human_confirmed"] is False and got["apply_mode"] == "none"
    bad["recipes"] += [{"name": "ab"}, dict(r0, name="Kapotte wijziging", changes=[{"index0": 1, "before": "ZZ", "after": "01"}]),
                       dict(r0, name="Gelijk", changes=[{"index0": 1, "before": "01", "after": "01"}]), "x"]
    res = other.import_json(bad, human=True)
    assert res["rejected"] == [2, 3, 4, 5]
    for junk in ("{", "[]", {"format": "anders", "recipes": []}, {"format": learn.FORMAT, "version": 9, "recipes": []}):
        with pytest.raises(BadRequest):
            other.import_json(junk, human=True)


def test_delete_and_ids(tmp_path):
    st = mk(tmp_path)
    b, a = pair()
    rid = st.store({"name": "Testinstelling aan", "before": b, "after": a})["recipe"]["id"]
    with pytest.raises(BadRequest):
        st.delete(rid, human=False)
    for bad in ("../x", "geleerd-zz", ""):
        with pytest.raises(NotFound):
            st.get(bad)
    st.delete(rid, human=True)
    with pytest.raises(NotFound):
        st.delete(rid, human=True)


def test_agent_tool_defs():
    for name, level in (("list_learned_recipes", 1), ("diff_proxi_dumps", 1), ("store_learned_recipe", 2)):
        assert BY_NAME[name].level == level and (BY_NAME[name].route is not None) == (name != "diff_proxi_dumps")
    sch = BY_NAME["store_learned_recipe"].schema
    assert validate(sch, {"name": "abc", "before": "00 01", "after": "00 02"}) is None
    assert validate(sch, {"name": "abc", "before": "00"}) is not None
    assert validate(sch, {"name": "abc", "before": "00 01", "after": "00 02", "human_confirmed": True}) is not None


@pytest.fixture
async def client(tmp_path):
    from types import SimpleNamespace
    sess = SimpleNamespace(home=tmp_path, vehicle={"vin": VIN}, vehicle_profile=lambda: {"make": "Alfa Romeo", "model": "Giulia", "year": 2018, "engine": None},
                           _vin=lambda: VIN)
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    add_routes(app, sess)
    c = TestClient(TestServer(app))
    await c.start_server()
    yield c
    await c.close()


async def test_routes_flow(client):
    b, a = pair()
    r = await client.post("/api/functions/learned/diff", json={"before": b, "after": a})
    assert r.status == 200 and len((await r.json())["data"]["changes"] if "data" in await r.json() else (await r.json())["changes"]) == 1
    # an agent-style call (no UI token) stores a concept
    r = await client.post("/api/functions/learned", json={"name": "Testinstelling aan", "before": b, "after": a})
    j = await r.json()
    j = j.get("data", j)
    assert j["recipe"]["status"] == "concept" and j["recipe"]["car"]["model"] == "Giulia" and j["recipe"]["same_vin"] is True
    rid = j["recipe"]["id"]
    # human UI store confirms
    r = await client.post("/api/functions/learned", json={"name": "Testinstelling aan", "before": b, "after": a}, headers=UI)
    j = await r.json()
    assert j.get("data", j)["recipe"]["human_confirmed"] is True
    # shown with the catalog
    r = await client.get("/api/functions")
    j = await r.json()
    j = j.get("data", j)
    assert j["geleerd"]["count"] == 1
    r = await client.get("/api/functions/learned")
    assert r.status == 200
    exp = await (await client.get("/api/functions/learned/export")).json()
    exp = exp.get("data", exp)
    assert exp["count"] == 1
    # import: no UI token refused, UI token accepted (second car = same ids, so skipped)
    assert (await client.post("/api/functions/learned/import", json=exp)).status == 400
    r = await client.post("/api/functions/learned/import", json=exp, headers=UI)
    assert r.status == 200
    assert (await client.delete(f"/api/functions/learned/{rid}")).status == 400
    assert (await client.delete(f"/api/functions/learned/{rid}", headers=UI)).status == 200
    assert (await client.get(f"/api/functions/learned/{rid}")).status == 404


async def test_agent_diff_tool_handler():
    from autocan.agent.tools import ToolRegistry
    reg = ToolRegistry(api=None)
    b, a = pair()
    out = await reg.execute("diff_proxi_dumps", {"before": b, "after": a})
    assert out["changes"][0]["index0"] == 100 and out["read_only"] is True
