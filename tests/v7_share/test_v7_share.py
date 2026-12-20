"""v7: recipe packs (export/import) and the brand catalogues."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
from autocan.service import catalog, recipe_share as rs
from autocan.service.owner_store import OwnerRecipeStore
from autocan.session.errors import BadRequest

TOKEN = "t-v7"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}


def base_recipe(rid="eigen_lamp_test"):
    r = next(copy.deepcopy(i) for i in catalog.load_bundled() if i["id"] == "giorgio_bcm_lampen")
    for k in [k for k in r if k.startswith("_")] + ["source", "group", "confidence_nl"]:
        r.pop(k, None)
    for s in r["steps"]:
        for k in [k for k in s if k.startswith("_")]:
            s.pop(k)
    r["id"] = rid
    r["confidence"] = "eigen"
    r["sources"] = ["eigen:meekijkkabel"]
    for s in r["steps"]:
        if s["type"] == "io":
            s["did"] = "0x0912"
            if s["control"] == "short_term_adjust":
                s["state"] = "01"
    r["status"] = "klaar"
    return r


def pack_of(*recipes, **kw):
    return rs.export_pack(list(recipes), kw.get("author", "Tester"))


@pytest.fixture
def owner(tmp_path):
    return OwnerRecipeStore(tmp_path)


def test_export_import_roundtrip_lands_onbevestigd(tmp_path, owner):
    owner.add_confirmed(base_recipe())
    pack = rs.export_pack(owner.list_valid(), "Tester")
    assert pack["format"] == rs.FORMAT and pack["schema"] == 1 and pack["created"].endswith("Z")
    e = pack["recipes"][0]
    assert len(e["sha256"]) == 64 and e["status"] == "klaar"
    assert "mac" not in e["recipe"] and not any(k.startswith("_") for k in e["recipe"])
    items = rs.check_pack(rs.parse_pack(json.dumps(pack)))
    store = rs.ImportStore(tmp_path / "other")
    store.add_pack(pack, items)
    (row,) = store.list()
    assert row["status"] == "onbevestigd" and row["runnable"] is False


def test_tampered_sha_rejected():
    pack = pack_of(base_recipe())
    pack["recipes"][0]["recipe"]["max_seconds"] = 29
    with pytest.raises(BadRequest, match="controlesom"):
        rs.check_pack(rs.parse_pack(pack))


def _rehash(pack):
    for e in pack["recipes"]:
        e["sha256"] = rs.recipe_sha256(e["recipe"])
    return pack


@pytest.mark.parametrize("mutate", [
    lambda r: r["steps"].insert(1, {"id": "sx", "type": "write", "did": "0xF190", "data": "00", "backup": True}),
    lambda r: r["steps"][0].update(sid=0x34),
    lambda r: r["steps"][0].update(sid=0x28),
    lambda r: r["steps"][0].update(exec="os.system('x')"),
    lambda r: r.update(evil="x"),
    lambda r: r["module"].update(role="immo"),
    lambda r: r["module"].update(role="ecm"),
    lambda r: r.update(name_nl="Kilometerstand aanpassen"),
    lambda r: r.update(name_nl="Sleutel programmeren"),
    lambda r: r.update(what_nl="chassis ZARFAEBN7J7123456 hier"),
])
def test_forbidden_pack_rejected_whole(mutate):
    good, bad = base_recipe("eigen_ok_one"), base_recipe("eigen_bad_one")
    mutate(bad)
    pack = _rehash(pack_of(good, bad))
    with pytest.raises(BadRequest, match="niet geïmporteerd"):
        rs.check_pack(rs.parse_pack(pack))


def test_vin_written_hex_rejected():
    r = base_recipe()
    r["kind"] = "service"
    r["steps"] = [{"id": "s1", "type": "write", "did": "0x1234", "data": ("ZARFAEBN7J7123456").encode().hex(), "backup": True}]
    r["verify"] = [{"type": "read_did", "did": "0x1234", "expect": "", "text_nl": "x"}]
    r["module"]["role"] = "bcm"
    assert rs._vin_problem(r)


def test_size_format_and_json_limits():
    with pytest.raises(BadRequest, match="te groot"):
        rs.parse_pack(b"{" + b" " * rs.MAX_PACK_BYTES + b"}")
    with pytest.raises(BadRequest):
        rs.parse_pack("not json")
    with pytest.raises(BadRequest):
        rs.parse_pack({"format": "other", "schema": 1, "recipes": [{}]})
    with pytest.raises(BadRequest):
        rs.parse_pack({"format": rs.FORMAT, "schema": 1, "recipes": []})


def test_duplicate_and_taken_ids_rejected():
    pack = pack_of(base_recipe())
    with pytest.raises(BadRequest, match="bestaat al"):
        rs.check_pack(rs.parse_pack(pack), taken_ids={"eigen_lamp_test"})


def test_author_forbidden_text():
    with pytest.raises(BadRequest):
        rs.export_pack([base_recipe()], "kilometer tool")


# ---- HTTP ---------------------------------------------------------------------------------------------------
@pytest.fixture
async def cl(tmp_path):
    owner = OwnerRecipeStore(tmp_path)
    owner.add_confirmed(base_recipe())
    engine = SimpleNamespace(recipes=lambda *a, **k: list(catalog.load_bundled()) + owner.list_valid())
    sess = SimpleNamespace(home=tmp_path, v6=SimpleNamespace(owner=owner, engine=engine))
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    rs.add_routes(app, sess)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.owner, c.sess = owner, sess
        yield c


async def test_http_human_only(cl):
    for m, p in (("POST", "/api/v6/share/export"), ("POST", "/api/v6/share/import"), ("POST", "/api/v6/share/pending/x/confirm"),
                 ("DELETE", "/api/v6/share/pending/x")):
        assert (await cl.request(m, p, json={})).status == 403
        r = await cl.request(m, p, json={}, headers={UI_HEADER: TOKEN, "Authorization": "Bearer a"})
        assert r.status == 403


def test_server_fence_regex_covers_share():
    from autocan.server.app import _UI_ONLY_V6
    for p in ("export", "import", "pending/abc", "pending/abc/confirm"):
        assert _UI_ONLY_V6.match(f"/api/v6/share/{p}")


async def test_http_flow_confirm_needs_human_and_revalidates(cl, tmp_path):
    r = await cl.post("/api/v6/share/export", json={"ids": ["eigen_lamp_test"], "author": "Tester"}, headers=UI)
    assert r.status == 200
    pack = (await r.json())["pack"]
    assert (await cl.post("/api/v6/share/export", json={"ids": ["nope_nope"]}, headers=UI)).status == 404
    # same id already exists as owner recipe -> refused
    assert (await cl.post("/api/v6/share/import", json={"pack": pack}, headers=UI)).status == 400
    cl.owner.delete("eigen_lamp_test")
    r = await cl.post("/api/v6/share/import", json={"pack": pack}, headers=UI)
    assert r.status == 200, await r.text()
    assert (await r.json())["imported"] == [{"id": "eigen_lamp_test", "status": "onbevestigd"}]
    assert cl.owner.get("eigen_lamp_test") is None                       # not in the catalogue before confirmation
    assert (await (await cl.get("/api/v6/share/pending")).json())["items"][0]["status"] == "onbevestigd"
    r = await cl.post("/api/v6/share/pending/eigen_lamp_test/confirm", json={}, headers=UI)
    assert r.status == 200 and (await r.json())["tested_by_owner"] is False
    assert cl.owner.get("eigen_lamp_test")["confidence"] == "eigen"
    assert (await (await cl.get("/api/v6/share/pending")).json())["items"] == []


async def test_http_forbidden_pack_stores_nothing(cl):
    cl.owner.delete("eigen_lamp_test")
    bad = base_recipe("eigen_bad_two")
    bad["steps"][0]["sid"] = 0x34
    r = await cl.post("/api/v6/share/import", json={"pack": _rehash(pack_of(bad))}, headers=UI)
    assert r.status == 400
    assert (await (await cl.get("/api/v6/share/pending")).json())["items"] == []


# ---- brand catalogues ---------------------------------------------------------------------------------------
BRANDS = ("vag", "bmw", "psa_stellantis", "ford", "toyota")


def test_brand_catalogues_load_and_are_honest():
    items, errors = catalog.load_bundled_report()
    assert errors == []
    for b in BRANDS:
        mine = [i for i in items if i["group"] == f"brand_{b}"]
        assert len(mine) >= 3
        for r in mine:
            assert r["bron"].startswith("https://") and r["sources"]
            assert r["sim_only"] is False and r["confidence"] == "onbevestigd"
            for s in [*r["steps"], *r["verify"]]:
                if r["status"] == "leren_nodig" and s.get("type") in ("routine", "routine_result"):
                    assert s.get("rid") is None                       # never invented
        reset = next(r for r in mine if r["id"].endswith("service_reset"))
        assert reset["status"] == "leren_nodig" and reset["learn_hint_nl"]
        assert any(r["status"] == "klaar" for r in mine)


@pytest.mark.parametrize("mutate", [
    lambda r: r.update(warnings_nl=["Daarna de kilometerstand aanpassen"]),
    lambda r: r.update(target_board_nl=["Sleutel programmeren via OBD"]),
    lambda r: r.update(params=[{"name": "x", "label_nl": "Nieuwe kilometerstand", "type": "hex"}]),
    lambda r: r.update(verify=[{"type": "read_did", "did": "0x1234", "expect": "", "text_nl": "EGR off gelukt"}]),
    lambda r: r.update(warnings_nl=["chassis ZARFAEBN7J7123456"]),
])
def test_forbidden_words_in_every_text_field_rejected(mutate):
    bad = base_recipe("eigen_bad_text")
    mutate(bad)
    with pytest.raises(BadRequest, match="niet geïmporteerd"):
        rs.check_pack(rs.parse_pack(_rehash(pack_of(bad))))
