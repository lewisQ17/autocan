"""v7 (docs/V7.md §4): the owner's own method plug-in, key file and checksum definitions over HTTP (/api/v7/owner*,
/api/tune/checksums/{find,owner}). Only the human in the app gets through (UI token + Origin); agents, MCP and scripts get 403.
A plug-in is copied into <home> under a name AutoCAN makes, pinned by sha256, and never imported until it is approved and its
bytes still match on load."""
from __future__ import annotations

import base64
import hashlib
import json
import zlib

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import CLIENT_HEADER, UI_TOKEN_KEY, make_app
from autocan.tune import checksum as ck
from autocan.tune import plugins as plg
from autocan.tune.model import EcuIdent
from autocan.tune.routes import TUNE_KEY
from tests.v7_checksum._img import SIZE, make_image, put


def plugin_src(marker) -> str:
    return f'''
open({str(marker)!r}, "w").write("geladen")
class P:
    name = "mijn-mm10"
    families = ("mm10ja",)
    def declares(self, ident, adapter_kind):
        return True
    async def read(self, uds, progress=None, *, enter=True, leave=True):
        return None
    async def write(self, uds, data, progress=None):
        return None
PLUGINS = [P()]
'''


KEY_SRC = "def security_key(seed, level):\n    return bytes(seed)\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return tmp_path / "home"


@pytest.fixture
async def client(home):
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield c
    for info in ck.plugins():                       # the checksum registry is global: leave no owner plug-in behind
        if getattr(ck.get(info["name"]), "owner", False):
            ck.unregister(info["name"])


def human(c):
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": f"http://{c.server.host}:{c.server.port}"}


def not_human(c):
    tok = c.server.app[UI_TOKEN_KEY]
    org = f"http://{c.server.host}:{c.server.port}"
    return ({}, {"Authorization": "Bearer x"}, {"X-AutoCAN-UI": tok, "Authorization": "Bearer x", "Origin": org},
            {CLIENT_HEADER: "mcp"}, {"X-AutoCAN-UI": tok, CLIENT_HEADER: "mcp", "Origin": org})


async def data(r, status=200):
    t = await r.text()
    assert r.status == status, (r.status, t[:500])
    return json.loads(t)


def own_file(tmp_path, text: str, name="methode.py"):
    p = tmp_path / name
    p.write_text(text)
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


async def test_agent_mcp_script_are_refused_everywhere(client, tmp_path):
    p, sha = own_file(tmp_path, plugin_src(tmp_path / "m"))
    body = {"name": "x", "path": str(p), "sha256": sha, "confirm": True}
    calls = [("GET", "/api/v7/owner", None), ("POST", "/api/v7/owner/methods", body), ("POST", "/api/v7/owner/key_files", body),
             ("POST", "/api/v7/owner/methods/x/approve", {"sha256": sha, "confirm": True}),
             ("DELETE", "/api/v7/owner/methods/x", None), ("POST", "/api/tune/checksums/find", {"image": "x"}),
             ("POST", "/api/tune/checksums/owner", {"image": "x", "confirm": True})]
    for h in not_human(client):
        for method, path, b in calls:
            r = await client.request(method, path, json=b, headers=h)
            assert r.status == 403, (method, path, h, await r.text())
    tok = client.server.app[UI_TOKEN_KEY]
    r = await client.post("/api/v7/owner/methods", json=body, headers={"X-AutoCAN-UI": tok})   # token without Origin
    assert r.status == 403
    assert not (tmp_path / "m").exists() and not plg.plugin_dir(client.server.app[TUNE_KEY].home).exists()


async def test_human_registers_lists_and_removes_method_without_importing(client, tmp_path):
    mgr = client.server.app[TUNE_KEY]
    marker = tmp_path / "imported"
    p, sha = own_file(tmp_path, plugin_src(marker))
    row = await data(await client.post("/api/v7/owner/methods", json={"name": "Mijn MM10 methode", "path": str(p),
                                                                      "sha256": sha.upper(), "confirm": True},
                                       headers=human(client)))
    assert row["approved"] is True and row["sha256"] == sha and row["name"] == "Mijn MM10 methode"
    stored = plg.plugin_dir(mgr.home) / row["file"]
    assert stored.read_bytes() == p.read_bytes() and (stored.stat().st_mode & 0o077) == 0
    lst = await data(await client.get("/api/v7/owner", headers=human(client)))
    assert [r["id"] for r in lst["methods"]] == [row["id"]] and "alle rechten" in lst["warning_nl"]
    assert not marker.exists()                                      # registering/listing never runs the code
    # approved + sha matches: the flasher's plug-in set loads it, for its own family only
    got = mgr._available_plugins()
    assert marker.exists() and any(x.name == "mijn-mm10" for x in got)
    assert plg.for_ident(EcuIdent(0x7E0, family="mm10ja"), "gvret", got).name == "mijn-mm10"
    assert plg.for_ident(EcuIdent(0x7E0, family="med17"), "gvret", got) is None
    # the stored file changes: it goes off by itself and is not executed again
    marker.unlink()
    stored.write_text(plugin_src(marker) + "\n# gewijzigd\n")
    assert all(x.name != "mijn-mm10" for x in mgr._available_plugins()) and not marker.exists()
    lst = await data(await client.get("/api/v7/owner", headers=human(client)))
    assert lst["methods"][0]["approved"] is False and lst["methods"][0]["state"] == "gewijzigd"
    # re-approve needs the new sha256
    r = await client.post(f"/api/v7/owner/methods/{row['id']}/approve", json={"sha256": sha, "confirm": True}, headers=human(client))
    assert r.status == 400 and "sha256" in await r.text()
    new = hashlib.sha256(stored.read_bytes()).hexdigest()
    ok = await data(await client.post(f"/api/v7/owner/methods/{row['id']}/approve", json={"sha256": new, "confirm": True},
                                      headers=human(client)))
    assert ok["approved"] is True
    await data(await client.delete(f"/api/v7/owner/methods/{row['id']}", headers=human(client)))
    assert not stored.exists()
    assert (await data(await client.get("/api/v7/owner", headers=human(client))))["methods"] == []


async def test_unapproved_dropped_file_is_never_imported(client, tmp_path):
    mgr = client.server.app[TUNE_KEY]
    marker = tmp_path / "imported"
    p, sha = own_file(tmp_path, KEY_SRC, "k.py")
    await data(await client.post("/api/v7/owner/key_files", json={"name": "sleutel", "path": str(p), "sha256": sha,
                                                                  "confirm": True}, headers=human(client)))
    d = plg.plugin_dir(mgr.home)
    (d / "binnengesmokkeld.py").write_text(plugin_src(marker))
    (d / "binnengesmokkeld.py").chmod(0o600)
    lst = await data(await client.get("/api/v7/owner", headers=human(client)))
    assert [(r["id"], r["approved"]) for r in lst["methods"]] == [("binnengesmokkeld", False)]
    assert lst["key_files"][0]["approved"] is True
    assert all(x.name != "mijn-mm10" for x in mgr._available_plugins())
    assert not marker.exists()
    await data(await client.get("/api/tune/plugins", headers=human(client)))
    assert not marker.exists()


@pytest.mark.parametrize("change,needle", [
    ({"sha256": "0" * 64}, "sha256 klopt niet"),
    ({"sha256": "abc"}, "64 tekens"),
    ({"confirm": False}, "Bevestig"),
    ({"name": ""}, "naam"),
    ({"path": "relatief/methode.py"}, "volledige pad"),
    ({"path": "/dev/zero"}, "gewoon bestand"),
])
async def test_bad_requests_are_refused_and_store_nothing(client, tmp_path, change, needle):
    p, sha = own_file(tmp_path, plugin_src(tmp_path / "m"))
    body = {"name": "x", "path": str(p), "sha256": sha, "confirm": True, **change}
    r = await client.post("/api/v7/owner/methods", json=body, headers=human(client))
    assert r.status in (400, 403) and needle in await r.text(), await r.text()
    assert not plg.plugin_dir(client.server.app[TUNE_KEY].home).exists() or \
        not list(plg.plugin_dir(client.server.app[TUNE_KEY].home).glob("*.py"))


async def test_oversize_syntax_and_traversal_refused(client, tmp_path):
    mgr = client.server.app[TUNE_KEY]
    big, sha = own_file(tmp_path, "x = 1\n" + "#" * (300 * 1024))
    r = await client.post("/api/v7/owner/methods", json={"name": "groot", "path": str(big), "sha256": sha, "confirm": True},
                          headers=human(client))
    assert r.status == 400 and "te groot" in await r.text()
    bad = b"def (:\n"
    r = await client.post("/api/v7/owner/methods", json={"name": "kapot", "content_b64": base64.b64encode(bad).decode(),
                                                         "sha256": hashlib.sha256(bad).hexdigest(), "confirm": True},
                          headers=human(client))
    assert r.status == 400 and "Python" in await r.text()
    # a name full of path parts becomes a plain file name inside <home>
    good = KEY_SRC.encode()
    row = await data(await client.post("/api/v7/owner/key_files", json={"name": "../../etc/passwd", "content_b64":
                                       base64.b64encode(good).decode(), "sha256": hashlib.sha256(good).hexdigest(),
                                       "confirm": True}, headers=human(client)))
    assert row["file"] == "etc_passwd.py" and (plg.plugin_dir(mgr.home) / "keys" / "etc_passwd.py").exists()
    assert mgr._state["plugin_digests"]["keys/etc_passwd.py"] == hashlib.sha256(good).hexdigest()
    for bad_id in ("..", "..%2F..%2Fsettings", "%2e%2e", "UPPER", "a" * 60):
        r = await client.delete(f"/api/v7/owner/key_files/{bad_id}", headers=human(client))
        assert r.status in (403, 404), (bad_id, r.status)
    r = await client.delete("/api/v7/owner/nope/x", headers=human(client))
    assert r.status == 404
    r = await client.post("/api/v7/owner/checksum_defs", json={"name": "x", "content_b64": "eA==", "sha256": "0" * 64,
                                                                "confirm": True}, headers=human(client))
    assert r.status == 404
    assert (mgr.home / "settings.json").exists()


async def test_checksum_find_save_owner_definition_used_by_report(client):
    mgr = client.server.app[TUNE_KEY]
    ids = []
    for seed in (1, 2, 3):
        b = make_image(seed)
        put(b, SIZE - 4, zlib.crc32(bytes(b[:SIZE - 4])), 4, "be")
        ids.append(mgr.import_image(bytes(b), f"eigen {seed}")["id"])
    res = await data(await client.post("/api/tune/checksums/find", json={"image": ids[0], "images": ids[1:], "budget_s": 60},
                                       headers=human(client)))
    h = next(x for x in res["hypotheses"] if x["algorithm_id"] == "crc32" and x["start"] == 0 and x["end"] == SIZE - 4)
    assert h["algorithm"] == "CRC-32 (IEEE/zlib)" and h["order"] == "big-endian" and h["matches"] == 3 and h["sterk"]
    assert res["complete"] is True and "note_nl" in res
    r = await client.post("/api/tune/checksums/owner", json={"image": ids[0], "hypothesis": h, "name": "Mijn CRC"},
                          headers=human(client))
    assert r.status == 403                                          # no confirm
    r = await client.post("/api/tune/checksums/owner", json={"image": ids[0], "hypothesis": h, "name": "Mijn CRC",
                                                             "confirm": True}, headers=human(client))
    assert r.status == 400 and "familie" in await r.text()          # a plain import has no family: the owner names it
    bad = {**h, "end": SIZE - 8}
    r = await client.post("/api/tune/checksums/owner", json={"image": ids[0], "images": ids[1:], "hypothesis": bad,
                                                             "name": "Fout", "family": "mm10ja", "confirm": True},
                          headers=human(client))
    assert r.status == 400 and "klopt niet" in await r.text()
    row = await data(await client.post("/api/tune/checksums/owner", json={"image": ids[0], "images": ids[1:], "hypothesis": h,
                                                                          "name": "Mijn CRC", "family": "mm10ja",
                                                                          "confirm": True}, headers=human(client)))
    assert row["approved"] is True and row["family"] == "mm10ja" and len(row["sha256"]) == 64
    assert getattr(ck.for_family("mm10ja"), "owner", False) is True
    lst = await data(await client.get("/api/v7/owner", headers=human(client)))
    assert [c["name"] for c in lst["checksum_defs"]] == ["Mijn CRC"]
    rep = await data(await client.post("/api/tune/checksums/report", json={"image": ids[1], "family": "mm10ja"},
                                       headers=human(client)))
    assert rep["ok"] is True and rep["plugin"].startswith("eigen-")
    # a restart loads it again from the signed pin; a changed file is not loaded
    from autocan.tune.manager import TuneManager
    path = mgr.home / "tune" / "checksums" / row["file"]
    TuneManager(None, home=mgr.home)
    assert getattr(ck.for_family("mm10ja"), "owner", False) is True
    path.write_text(path.read_text().replace('"note"', '"note" ', 1))
    m2 = TuneManager(None, home=mgr.home)
    assert ck.for_family("mm10ja") is None and m2.owner_checksum_errors
    await data(await client.delete(f"/api/v7/owner/checksum_defs/{row['id']}", headers=human(client)))
    assert not path.exists() and ck.for_family("mm10ja") is None


async def test_checksum_find_bad_input(client):
    r = await client.post("/api/tune/checksums/find", json={"image": "nope", "budget_s": 5}, headers=human(client))
    assert r.status == 400
    mgr = client.server.app[TUNE_KEY]
    i = mgr.import_image(bytes(make_image(1)), "x")["id"]
    r = await client.post("/api/tune/checksums/find", json={"image": i, "images": ["x"] * 20}, headers=human(client))
    assert r.status == 400
