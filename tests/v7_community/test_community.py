"""v7 community flow: redaction, report + issue URL, recipe submission, opt-in fetch (fake local server, never the real network)."""
from __future__ import annotations

import hashlib
import json
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, _UI_ONLY_V7, error_mw
from autocan.service import catalog, community as cm, recipe_share as rs
from autocan.service.owner_store import OwnerRecipeStore
from autocan.session.errors import BadRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v7_share"))
from test_v7_share import base_recipe  # noqa: E402

TOKEN = "t-comm"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}
VIN = "ZARFAEBN7J7123456"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any real socket connect to a non-loopback host fails the test."""
    real = socket.socket.connect

    def guard(self, addr, *a, **k):
        host = addr[0] if isinstance(addr, tuple) else addr
        assert str(host) in ("127.0.0.1", "::1", "localhost"), f"network access to {host}"
        return real(self, addr, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", guard)


# ---- redaction ------------------------------------------------------------------------------------------------
def red(s, names=None):
    return cm.redact(s, names or [])[0]


@pytest.mark.parametrize("text", [
    f"VIN {VIN} gelezen", VIN, VIN.lower(), "chassis: WVWZZZ1JZ3W386752", "WVWZZZ1JZ3W******", "WVWZZZ1JZ3W•••••• x",
    "ZAR FAE BN7 J7 123456", "ZAR-FAE-BN7-J7-123456", "auto ZAR FAE BN7 J7 123456 klaar", "VIN=ZARFAEBN7J7123456;",
    "(ZARFAEBN7J7123456)", "WVWZZZXXXXXXXXXXX", "vin: abc", "VIN nr: ABC123",
    "F190=" + VIN, "0xF190: whatever", "62F190" + VIN.encode().hex() + "AA",
    VIN.encode().hex(), " ".join(f"{b:02X}" for b in VIN.encode()),
])
def test_vin_variants_removed(text):
    out = red(text)
    assert VIN.lower() not in out.lower() and "WVWZZZ1JZ3W386752" not in out
    assert "7123456" not in out and "123456" not in out.replace("[verwijderd]", "")
    assert cm._MASK in out


@pytest.mark.parametrize("text,secret", [
    ("serial: F18C1234", "F18C1234"), ("Serienummer = ABCD99887", "ABCD99887"), ("ECU serial number: 0042AB77", "0042AB77"),
    ("S/N 123456789", "123456789"), ("SN: 9981123", "9981123"), ("F18C=ABCDEF12", "ABCDEF12"), ("0xF18C: 12345678", "12345678"),
    ("hw serial: \"A B C 123\"", "A B C 123"), ("kenteken: 1-ABC-234", "1-ABC-234"), ("owner: Jan Peeters", "Jan Peeters"),
    ("eigenaar = Peeters", "Peeters"), ("email: jan@example.com", "jan@example.com"), ("mail jan.p@sub.example.org nu", "jan.p@sub"),
    ("api_key: sk-abc123", "sk-abc123"), ("password: hunter2", "hunter2"),
])
def test_serials_and_keyed_values_removed(text, secret):
    assert secret not in red(text)


@pytest.mark.parametrize("text,secret", [
    ("mac 00:1A:7D:DA:71:13", "71:13"), ("bt 00-1a-7d-da-71-13", "da-71"), ("001a.7dda.7113", "7dda"), ("Bluetooth address: 001A7DDA7113", "001A7DDA7113"),
    ("BSSID: AA:BB:CC:DD:EE:FF", "EE:FF"),
    ("ip 192.168.1.20 en 10.0.0.5", "192.168"), ("http://user:pw@example.com/x", "user:pw"), ("fe80::1ff:fe23:4567:890a", "4567"),
    ("2001:db8::8a2e:370:7334", "8a2e"), ("wifi op nas.local en router.lan", "nas.local"), ("host rea.home.arpa", "rea.home"),
])
def test_network_ids_removed(text, secret):
    assert secret not in red(text)


@pytest.mark.parametrize("text,secret", [
    ("/Users/jan/Library/AutoCAN/x.json", "jan"), ("/home/pieter/.autocan/log", "pieter"), ("C:\\Users\\Jan Peeters\\Desktop\\a.txt", "Peeters"),
    ("c:/users/jan/x", "jan"), ("~/Wall/secret", "secret"), ("\\\\nas\\share\\tune.bin", "share"), ("/Volumes/Backup/car", "Backup"),
    ("open /var/folders/zz/abc/T/x", "zz"),
])
def test_paths_removed(text, secret):
    out = red(text)
    assert secret not in out and "<pad>" in out


def test_owner_names_removed_case_insensitive_and_word_bounded():
    out = red("Gemaakt door Jan Peeters (peeters) en janneke", ["Peeters", "Jan"])
    assert "eeters" not in out and "janneke" in out and "Jan " not in out


def test_innocent_text_untouched():
    s = "Alfa Romeo Giulia 2018 2.0 petrol, ELM327, versie 3.9.1, tijd 12:30:45, NRC 0x22, DID 0xF187=ABC, Internationalization"
    assert red(s) == s


def test_redactions_counted_without_values():
    _, counts = cm.redact(f"{VIN} 10.1.2.3 /Users/jan/x", [])
    assert counts.get("VIN") == 1 and counts.get("IP") == 1 and counts.get("pad") == 1
    assert VIN not in json.dumps(counts)


def test_default_names_not_empty_strings():
    assert all(n and len(n) >= 1 for n in cm.default_names())


# ---- report ---------------------------------------------------------------------------------------------------
def report_input(**kw):
    d = {"make": "Alfa Romeo", "model": "Giulia", "year": "2018", "engine": "2.0 T", "adapter_type": "J2534", "adapter": "Tactrix 2.0",
         "recipe": "giorgio_bcm_lampen", "result": "fails", "nrc": "0x22",
         "modules": [{"name": "BCM", "address": "0x7E1", "ident": [
             {"did": "F187", "value": "5123"}, {"did": "0xF190", "value": VIN}, {"did": "F18C", "value": "SER123456"},
             {"did": "F17C", "value": f"x {VIN} y"}]}],
         "notes": f"Mijn VIN is {VIN}, wifi 192.168.0.9, bestand /Users/jan/Downloads/a.bin, mac 00:1A:7D:DA:71:13", "extra_tune": "SECRET_TUNE"}
    d.update(kw)
    return d


def test_report_strips_everything_and_drops_unknown_fields():
    out = cm.build_report(report_input(), ["jan"])
    blob = out["markdown"] + out["json"]
    for bad in (VIN, "SER123456", "192.168.0.9", "/Users/jan", "71:13", "SECRET_TUNE", "extra_tune"):
        assert bad not in blob
    assert "F187" not in blob or "0xF187" in blob
    assert "0xF190" not in blob and "0xF18C" not in blob            # serial DIDs left out completely
    assert "0xF17C" in out["markdown"]                              # other DIDs stay (value still scanned)
    assert "Giulia" in out["markdown"] and "Does not work" in out["markdown"] and "0x22" in out["markdown"]
    assert out["redactions"]["VIN"] >= 1 and out["redactions"]["IP"] >= 1


def test_report_include_switches():
    out = cm.build_report(report_input(include={"modules": False, "car": False, "adapter": False}), [])
    assert "BCM" not in out["markdown"] and "Giulia" not in out["markdown"] and "Tactrix" not in out["markdown"]


def test_report_bad_input_and_bad_dids():
    with pytest.raises(BadRequest):
        cm.build_report([])
    out = cm.build_report({"modules": [{"name": "M", "ident": [{"did": "zzzz", "value": "1"}, {"did": "0x1FFFF", "value": "1"}, 5]}, 7]}, [])
    assert "zzzz" not in out["markdown"]


def test_report_has_no_automatic_fields_beyond_allowlist():
    out = cm.build_report({"make": "X", "recordings": [1], "tune": "t", "key_file": "k", "plugin": "p"}, [])
    assert set(out["report"]) <= {"schema", "kind", "car", "adapter", "app", "modules", "result", "notes"}


# ---- issue URL ------------------------------------------------------------------------------------------------
def test_issue_url_prefills_form_fields():
    out = cm.build_report(report_input(), [])
    iss = out["issue"]
    u = urlsplit(iss["url"])
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://github.com/lewisQ17/autocan/issues/new"
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert q["template"] == "test-report.yml" and q["result"] == "Does not work" and q["nrc"] == "0x22"
    assert q["vehicle"] == "Alfa Romeo Giulia 2018 2.0 T" and q["adapter"].startswith("J2534")
    assert q["report"] == out["markdown"] and iss["complete"] is True and iss["length"] == len(iss["url"]) <= cm.MAX_URL_LEN
    assert VIN not in iss["url"]


def test_issue_url_too_long_degrades_and_flags():
    big = [{"name": f"Module {i}", "address": "0x700", "ident": [{"did": f"F1{j:02X}", "value": "ABCDEFGHIJ" * 6} for j in range(25)]} for i in range(10)]
    out = cm.build_report(report_input(modules=big, notes="n" * 1500), [])
    iss = out["issue"]
    assert iss["complete"] is False and len(iss["url"]) <= cm.MAX_URL_LEN
    q = parse_qs(urlsplit(iss["url"]).query)
    assert "report" not in q and q["template"] == ["test-report.yml"]


def test_issue_url_extreme_falls_back_to_minimal():
    out = cm.issue_url({"car": {"make": "A" * 40, "model": "B" * 60, "year": "", "engine": "C" * 60}, "adapter": {"type": "x", "name": "y" * 80},
                        "app": {"version": "1", "os": "o"}, "result": {"recipe": "r" * 80, "outcome": "works", "nrc": ""},
                        "notes": "é" * 1500}, "m")
    assert len(out["url"]) <= cm.MAX_URL_LEN and out["complete"] is False and "template=test-report.yml" in out["url"]


# ---- submission -----------------------------------------------------------------------------------------------
def test_submission_pack_and_path(tmp_path):
    owner = OwnerRecipeStore(tmp_path)
    owner.add_confirmed(base_recipe())
    s = cm.submission(owner.list_valid(), "Alfa Romeo!", "")
    assert s["repo_path"] == f"community/recipes/alfa-romeo/{s['filename']}" and s["filename"].endswith(".autocan-recipes.json")
    assert s["pack"]["format"] == rs.FORMAT and ".." not in s["repo_path"]
    assert cm.slug("../../etc") == "etc" and cm.slug("") == "algemeen"
    with pytest.raises(BadRequest):
        cm.submission([], "x")


# ---- fetch ----------------------------------------------------------------------------------------------------
def test_http_get_refuses_non_https_and_foreign_hosts():
    for url in ("http://raw.githubusercontent.com/x", "https://evil.example/x", "https://raw.githubusercontent.com.evil.example/x",
                "ftp://raw.githubusercontent.com/x", "file:///etc/passwd", "https://u:p@raw.githubusercontent.com/x", "https://127.0.0.1/x"):
        with pytest.raises(BadRequest):
            cm.http_get(url, 1000)


def test_default_index_is_https_github_raw():
    u = urlsplit(cm.INDEX_URL)
    assert u.scheme == "https" and u.hostname in cm.ALLOWED_HOSTS and u.path.endswith("/community/recipes/index.json")


def test_parse_index_validation():
    ok = cm.parse_index(json.dumps({"schema": 1, "packs": [{"path": "vw/golf.autocan-recipes.json", "sha256": "a" * 64}]}).encode())
    assert ok[0]["path"] == "vw/golf.autocan-recipes.json"
    bad = [b"x", b"[]", json.dumps({"schema": 2, "packs": []}).encode(), json.dumps({"schema": 1, "packs": "x"}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "../x.autocan-recipes.json"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "/etc/passwd"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "https://evil/x.autocan-recipes.json"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "a/b/c/d.autocan-recipes.json"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "a.json"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "a.autocan-recipes.json", "sha256": "zz"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": "a.autocan-recipes.json"}, {"path": "a.autocan-recipes.json"}]}).encode(),
           json.dumps({"schema": 1, "packs": [{"path": f"p{i}.autocan-recipes.json"} for i in range(cm.MAX_PACKS + 1)]}).encode()]
    for b in bad:
        with pytest.raises(BadRequest):
            cm.parse_index(b)


class Fake:
    """Local HTTP server standing in for raw.githubusercontent.com."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.hits: list[str] = []
        app = web.Application()
        app.router.add_get("/{p:.*}", self.get)
        self.app = app

    async def get(self, r):
        p = r.match_info["p"]
        self.hits.append(p)
        if p == "redirect.autocan-recipes.json":
            raise web.HTTPFound("http://127.0.0.1:1/evil")
        if p not in self.files:
            return web.Response(status=404)
        return web.Response(body=self.files[p])


def pack_bytes(*recs, author=""):
    return json.dumps(rs.export_pack(list(recs), author)).encode()


async def fake_client():
    f = Fake()
    srv = TestServer(f.app, host="127.0.0.1")
    await srv.start_server()
    return f, srv, f"http://127.0.0.1:{srv.port}"


async def test_fetch_validates_and_reports_per_pack():
    import asyncio
    f, srv, base = await fake_client()
    try:
        good = pack_bytes(base_recipe("eigen_gem_one"))
        evil = base_recipe("eigen_gem_two")
        evil["steps"][0]["sid"] = 0x34
        evil_pack = rs.export_pack([evil])
        f.files["index.json"] = json.dumps({"schema": 1, "packs": [
            {"path": "a/good.autocan-recipes.json", "sha256": hashlib.sha256(good).hexdigest()},
            {"path": "a/evil.autocan-recipes.json"}, {"path": "a/sum.autocan-recipes.json", "sha256": "0" * 64},
            {"path": "a/missing.autocan-recipes.json"}]}).encode()
        f.files["a/good.autocan-recipes.json"] = good
        f.files["a/evil.autocan-recipes.json"] = json.dumps(evil_pack).encode()
        f.files["a/sum.autocan-recipes.json"] = good
        fetched = await asyncio.to_thread(cm.fetch_community, base, allow_test_http=True)
        by = {x["path"]: x for x in fetched}
        assert by["a/good.autocan-recipes.json"]["error"] is None
        assert "controlesom" in by["a/sum.autocan-recipes.json"]["error"] or "checksum" in by["a/sum.autocan-recipes.json"]["error"]
        assert by["a/missing.autocan-recipes.json"]["error"]
        plan = cm.plan_import(fetched, engine_ids=set(), pending={})
        pb = {p["path"]: p for p in plan}
        assert [r["change"] for r in pb["a/good.autocan-recipes.json"]["recipes"]] == ["new"]
        assert pb["a/evil.autocan-recipes.json"]["error"] and not pb["a/evil.autocan-recipes.json"]["items"]
        again = cm.plan_import(fetched, engine_ids=set(), pending={"eigen_gem_one": pb["a/good.autocan-recipes.json"]["items"][0]["sha256"]})
        assert again[0]["recipes"][0]["change"] == "unchanged"
        assert cm.plan_import(fetched, engine_ids={"eigen_gem_one"}, pending={})[0]["error"]         # id exists in AutoCAN
    finally:
        await srv.close()


async def test_fetch_size_limits_and_no_redirect():
    import asyncio
    f, srv, base = await fake_client()
    try:
        f.files["index.json"] = b" " * (cm.MAX_INDEX_BYTES + 5)
        with pytest.raises(BadRequest, match="te groot"):
            await asyncio.to_thread(cm.fetch_community, base, allow_test_http=True)
        f.files["index.json"] = json.dumps({"schema": 1, "packs": [{"path": "big.autocan-recipes.json"}, {"path": "redirect.autocan-recipes.json"}]}).encode()
        f.files["big.autocan-recipes.json"] = b"{" + b" " * (rs.MAX_PACK_BYTES + 5) + b"}"
        fetched = await asyncio.to_thread(cm.fetch_community, base, allow_test_http=True)
        assert all(x["pack"] is None and x["error"] for x in fetched)
    finally:
        await srv.close()


async def test_fetch_total_limit(monkeypatch):
    import asyncio
    monkeypatch.setattr(cm, "MAX_TOTAL_BYTES", 100)
    monkeypatch.setattr(cm, "FETCH_AT_ONCE", 1)
    f, srv, base = await fake_client()
    try:
        good = pack_bytes(base_recipe("eigen_gem_one"))
        f.files["index.json"] = json.dumps({"schema": 1, "packs": [{"path": "a.autocan-recipes.json"}, {"path": "b.autocan-recipes.json"}]}).encode()
        f.files["a.autocan-recipes.json"] = f.files["b.autocan-recipes.json"] = good
        fetched = await asyncio.to_thread(cm.fetch_community, base, allow_test_http=True)
        assert fetched[0]["error"] and len(fetched) == 1
        assert "b.autocan-recipes.json" not in f.hits
    finally:
        await srv.close()


# ---- HTTP: human only, opt-in -------------------------------------------------------------------------------------
@pytest.fixture
async def env(tmp_path):
    f, fsrv, base = await fake_client()
    owner = OwnerRecipeStore(tmp_path)
    engine = SimpleNamespace(recipes=lambda *a, **k: list(catalog.load_bundled()) + owner.list_valid())
    sess = SimpleNamespace(home=tmp_path, v6=SimpleNamespace(owner=owner, engine=engine))
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    rs.add_routes(app, sess)                                  # sets sess.v6.imports
    cm.add_routes(app, sess, fetch_base=base, allow_test_http=True)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.fake, c.owner, c.sess = f, owner, sess
        yield c
    await fsrv.close()


def test_server_fence_covers_community_but_not_info():
    for p in ("report", "settings", "recipes/submit", "recipes/check", "recipes/apply", "anything"):
        assert _UI_ONLY_V7.match(f"/api/v7/community/{p}")
    assert not _UI_ONLY_V7.match("/api/v7/community/info")


async def test_routes_are_human_only(env):
    for m, p in (("POST", "report"), ("PUT", "settings"), ("POST", "recipes/submit"), ("POST", "recipes/check"), ("POST", "recipes/apply")):
        url = f"/api/v7/community/{p}"
        assert (await env.request(m, url, json={})).status == 403                                            # no token
        assert (await env.request(m, url, json={}, headers={UI_HEADER: TOKEN})).status == 403                # no Origin
        assert (await env.request(m, url, json={}, headers={UI_HEADER: TOKEN, "Origin": "http://x", "Authorization": "Bearer a"})).status == 403
    assert env.fake.hits == []                                                                               # nothing fetched
    r = await env.get("/api/v7/community/info")
    assert r.status == 200 and (await r.json())["community_updates"] is False


async def test_http_report_roundtrip(env):
    r = await env.post("/api/v7/community/report", json=report_input(), headers=UI)
    assert r.status == 200
    j = await r.json()
    assert VIN not in json.dumps(j) and "SER123456" not in json.dumps(j) and j["issue"]["url"].startswith(cm.ISSUE_BASE)
    assert "report" not in j


async def test_optin_default_off_and_never_fetches_when_off(env):
    for p in ("check", "apply"):
        r = await env.post(f"/api/v7/community/recipes/{p}", json={}, headers=UI)
        assert r.status == 403
    assert env.fake.hits == []
    assert (await env.put("/api/v7/community/settings", json={"community_updates": "yes"}, headers=UI)).status == 400
    assert not (Path(env.sess.home) / "community.json").exists()


async def test_optin_flow_import_is_onbevestigd_and_never_runs(env):
    good = pack_bytes(base_recipe("eigen_gem_one"))
    env.fake.files["index.json"] = json.dumps({"schema": 1, "packs": [{"path": "a/g.autocan-recipes.json"}]}).encode()
    env.fake.files["a/g.autocan-recipes.json"] = good
    r = await env.put("/api/v7/community/settings", json={"community_updates": True}, headers=UI)
    assert r.status == 200 and (await r.json())["community_updates"] is True
    assert (await (await env.get("/api/v7/community/info")).json())["community_updates"] is True
    r = await env.post("/api/v7/community/recipes/check", json={}, headers=UI)
    assert r.status == 200
    j = await r.json()
    rec0 = j["packs"][0]["recipes"][0]
    assert rec0 == {"id": "eigen_gem_one", "name_nl": rec0["name_nl"], "what_nl": rec0["what_nl"], "change": "new", "sha256": rec0["sha256"]}
    assert env.sess.v6.imports.list() == []                                                                  # check stores nothing
    r = await env.post("/api/v7/community/recipes/apply", json={"expect": {"eigen_gem_one": "0" * 64}}, headers=UI)   # changed since check
    assert r.status == 200 and (await r.json())["imported"] == [] and (await r.json())["skipped"] == ["eigen_gem_one"]
    assert env.sess.v6.imports.list() == []
    r = await env.post("/api/v7/community/recipes/apply", json={"expect": {"eigen_gem_one": rec0["sha256"]}}, headers=UI)
    assert r.status == 200
    assert (await r.json())["imported"] == [{"id": "eigen_gem_one", "status": "onbevestigd"}]
    (row,) = env.sess.v6.imports.list()
    assert row["status"] == "onbevestigd" and row["runnable"] is False
    assert env.owner.get("eigen_gem_one") is None                                                            # not in the catalogue
    j = await (await env.post("/api/v7/community/recipes/check", json={}, headers=UI)).json()
    assert j["packs"][0]["recipes"][0]["change"] == "unchanged"
    j = await (await env.post("/api/v7/community/recipes/apply", json={}, headers=UI)).json()
    assert j["imported"] == []
    assert (await env.put("/api/v7/community/settings", json={"community_updates": False}, headers=UI)).status == 200
    assert (await env.post("/api/v7/community/recipes/check", json={}, headers=UI)).status == 403


async def test_http_submit(env):
    env.owner.add_confirmed(base_recipe())
    r = await env.post("/api/v7/community/recipes/submit", json={"ids": ["eigen_lamp_test"], "make": "Fiat"}, headers=UI)
    assert r.status == 200
    j = await r.json()
    assert j["repo_path"].startswith("community/recipes/fiat/") and j["pack"]["format"] == rs.FORMAT
    assert (await env.post("/api/v7/community/recipes/submit", json={"ids": ["nope_nope"]}, headers=UI)).status == 404
    assert (await env.post("/api/v7/community/recipes/submit", json={"ids": []}, headers=UI)).status == 400


# ---- repo files -----------------------------------------------------------------------------------------------------
def test_repo_templates_exist_and_parse():
    import re
    root = Path(__file__).resolve().parents[2]
    for n in ("test-report", "recipe-submission", "bug", "feature"):
        txt = (root / ".github/ISSUE_TEMPLATE" / f"{n}.yml").read_text("utf-8")
        assert re.search(r"^name: .+", txt, re.M) and re.search(r"^body:", txt, re.M)
        ids = re.findall(r"^\s+id: (\w+)", txt, re.M)
        assert ids and len(ids) == len(set(ids))
    tr = (root / ".github/ISSUE_TEMPLATE/test-report.yml").read_text("utf-8")
    ids = set(re.findall(r"^\s+id: (\w+)", tr, re.M))
    q = parse_qs(urlsplit(cm.build_report(report_input(), [])["issue"]["url"]).query)
    assert set(q) - {"template", "title"} <= ids              # every prefilled param is a real form field
    assert "        - Does not work" in tr                    # dropdown option the URL prefills
    assert "VIN" in (root / ".github/pull_request_template.md").read_text("utf-8")
    assert json.loads((root / "community/recipes/index.json").read_text())["schema"] == 1
    assert (root / "community/recipes/.gitkeep").exists() and (root / "community/recipes/README.md").exists()


def test_nrc_free_text_after_a_valid_code_is_redacted():
    vin = "ZARFAEBN6K7612345"
    rep = cm.build_report({"recipe": "x", "result": "werkt_niet", "nrc": f"0x33 {vin}"})
    assert vin not in str(rep)


def test_count_says_what_was_really_removed():
    text = "sha 89465f42465f935a63ac97c0cc8b318a6b6cd0c17a1d862780dbe0b210fd738b versie 1.2.3.400 abcdefghijklmnopq"
    assert cm.redact(text, []) == (text, {})


def test_https_works_with_a_python_that_brings_no_certificates(monkeypatch):
    """python.org's Python on a Mac (and an app packed with it) knows no certificate authority until someone runs an extra installer."""
    import ssl
    from autocan.service import community as c
    empty = lambda *a, **k: ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)   # noqa: E731
    monkeypatch.setattr(c.ssl, "create_default_context", empty)
    ctx = c.tls_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    if any(Path(p).is_file() for p in c.CA_FILES):
        assert ctx.cert_store_stats()["x509_ca"] > 50
    else:
        assert ctx.cert_store_stats()["x509_ca"] == 0
