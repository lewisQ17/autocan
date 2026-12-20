"""Fixes after the safety and correctness review of Tunen (docs/V4.md T1-T4, T8): one test per finding.

Over HTTP with the simulator where the route matters, directly on TuneManager where it does not. Nothing here touches a
real car; the images are the simulator's fake flash.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import zipfile
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import Busy
from autocan.server.app import SESSION_KEY, make_app
from autocan.session.errors import BadRequest
from autocan.sim.tune_ecu import SIM_FLASH_SIZE, sim_checksum_fix
from autocan.tune import plugins as plg
from autocan.tune.manager import DefStore, TuneManager
from autocan.tune.image import ImageStore
from autocan.tune.model import EcuIdent
from test_tune_routes import (DEF, SERIAL, _seed_tables, allow_write, charger, connect, form, import_def, j, ui,
                              wait_flash)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(h))
    (h / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return h


@pytest.fixture
async def client(home):
    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        yield c


def mgr_of(client) -> TuneManager:
    from autocan.tune.routes import TUNE_KEY
    return client.server.app[TUNE_KEY]


async def stock_setup(client):
    """Connect the simulator, read the backup (= stock), import the definition. Returns (ecu, stock_id, def_id)."""
    ecu = await connect(client)
    _seed_tables(ecu.flash)
    await j(await client.post("/api/tune/ident", json={}))
    await allow_write(client)
    charger(client)
    b = await j(await client.post("/api/tune/flash/backup", json={"charger_connected": True}, headers=ui(client)))
    return ecu, b["image"]["id"], await import_def(client)


async def import_third_party(client, data: bytes, name="derde.bin") -> dict:
    return await j(await client.post("/api/tune/images", data=form(data, name, attach_ident="true"), headers=ui(client)))


# ---- safety 1 + correctness 5: bytes outside every table cannot be exported or flashed ----------------------------------
async def test_export_and_flash_refuse_a_changed_byte_outside_the_definition(client):
    ecu, stock_id, def_id = await stock_setup(client)
    flash = bytearray(ecu.flash)
    flash[0x1800:0x1804] = b"\xde\xad\xbe\xef"                 # an unknown region (a third-party patch), checksum repaired
    img = await import_third_party(client, sim_checksum_fix(bytes(flash)))
    assert img["ecu_key"] and not img["stock"]
    r = await client.get(f"/api/tune/export/{img['id']}?def={def_id}", headers=ui(client))
    body = await r.json()
    assert r.status == 403 and "0x1800" in body["error"] and "geen enkele tabel" in body["error"]
    # the same goes for the flash policy (preflight lists it, start refuses it)
    pre = await j(await client.post("/api/tune/flash/preflight", json={"image": img["id"], "def": def_id,
                                                                      "charger_connected": True}, headers=ui(client)))
    assert pre["ok"] is False
    assert next(c for c in pre["checks"] if c["id"] == "policy")["ok"] is False
    assert any("0x1800" in p for p in pre["problems"])


async def test_export_derives_the_edits_of_a_third_party_table_change(client):
    ecu, stock_id, def_id = await stock_setup(client)
    flash = bytearray(ecu.flash)
    flash[0x100:0x102] = (3050).to_bytes(2, "big")             # first cell of "Koppelbegrenzer": 300.0 -> 305.0 Nm
    await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 600, "profile": "koppel", "confirm": True},
                             headers=ui(client)))
    img = await import_third_party(client, sim_checksum_fix(bytes(flash)))
    r = await client.get(f"/api/tune/export/{img['id']}?def={def_id}", headers=ui(client))
    assert r.status == 200, await r.text()
    man = json.loads(zipfile.ZipFile(io.BytesIO(await r.read())).read("manifest.json"))
    assert man["edits"] == [{"table": "Koppelbegrenzer", "row": 0, "col": 0, "value": pytest.approx(305.0), "reason": ""}]
    assert man["checked_against_stock"] is True and "afgeleid" in man["edits_source"]
    # the same third-party change under the zero-delta "standaard" profile is refused with a reason
    await j(await client.put("/api/tune/limits", json={"profile": "standaard", "confirm": True}, headers=ui(client)))
    r = await client.get(f"/api/tune/export/{img['id']}?def={def_id}", headers=ui(client))
    assert r.status == 403 and "grenzen" in (await r.json())["error"]


async def test_a_size_difference_is_refused_for_export(client):
    _ecu, _stock_id, def_id = await stock_setup(client)
    img = await import_third_party(client, b"\x00" * (SIM_FLASH_SIZE + 16), "groter.bin")
    r = await client.get(f"/api/tune/export/{img['id']}?def={def_id}", headers=ui(client))
    assert r.status == 400 and "bytes" in (await r.json())["error"]       # definition does not fit this size


async def test_own_edits_still_export_with_the_checksum_bytes_excused(client):
    _ecu, stock_id, def_id = await stock_setup(client)
    await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 600, "confirm": True}, headers=ui(client)))
    body = {"image": stock_id, "def": def_id, "profile": "koppel",
            "edits": [{"table": "Koppelbegrenzer", "row": 0, "col": 7, "value": 310.0}]}
    res = await j(await client.post("/api/tune/apply", json=body, headers=ui(client)))
    r = await client.get(f"/api/tune/export/{res['image']['id']}", headers=ui(client))
    assert r.status == 200, await r.text()
    man = json.loads(zipfile.ZipFile(io.BytesIO(await r.read())).read("manifest.json"))
    assert man["edits_source"] == "bewerkt in AutoCAN" and len(man["edits"]) == 1


# ---- safety 2: no traffic and no state loss while a write runs -------------------------------------------------------------
async def test_identify_log_start_and_plugins_refuse_while_a_write_runs(client):
    _ecu, _stock_id, _def_id = await stock_setup(client)
    mgr = mgr_of(client)
    job_before = mgr._flash_job()
    mgr._task = asyncio.get_running_loop().create_future()      # a write that has not finished
    try:
        r = await client.post("/api/tune/ident", json={"address": "7E1"})
        assert r.status == 409 and "schrijfactie" in (await r.json())["error"]
        r = await client.post("/api/tune/logs/start", json={"name": "x", "hz": 10})
        assert r.status == 409
        r = await client.put("/api/tune/plugins", json={"enabled": False}, headers=ui(client))
        assert r.status == 409
        assert mgr._job is job_before                              # the running job is never dropped
        r = await client.post("/api/tune/flash/abort", json={}, headers=ui(client))
        assert r.status == 200                                     # abort still finds the running job
    finally:
        mgr._task.cancel()
        mgr._task = None


async def test_identify_refuses_while_the_write_lock_is_held(client):
    await stock_setup(client)
    mgr = mgr_of(client)
    async with mgr._write_lock():
        r = await client.post("/api/tune/ident", json={})
        assert r.status == 409
    assert (await client.post("/api/tune/ident", json={})).status == 200


# ---- safety 3: human-only state is signed ---------------------------------------------------------------------------------
def test_state_file_is_signed_and_a_hand_edit_fails_closed(tmp_path):
    m = TuneManager(None, tmp_path)
    m.set_limits({"drivetrain_limit_nm": 450, "confirm": True, "profile": "koppel"}, human=True)
    state = tmp_path / "tune" / "manager.json"
    doc = json.loads(state.read_text())
    assert "mac" in doc and doc["drivetrain_limit_nm"] == 450
    again = TuneManager(None, tmp_path)
    assert again.limits().drivetrain_limit_nm == 450 and again.limits().profile == "koppel" and again.state_warning is None

    doc["drivetrain_limit_nm"] = 4000.0                         # lift the torque ceiling by hand
    doc["user_plugins"] = True                                  # and switch on code execution
    state.write_text(json.dumps(doc))
    hacked = TuneManager(None, tmp_path)
    assert hacked.limits().drivetrain_limit_nm is None and hacked.limits().profile == "standaard"
    assert hacked._state["user_plugins"] is False
    assert hacked.state_warning and "handtekening" in hacked.state_warning
    assert hacked.limits_json()["warning"] == hacked.state_warning

    state.write_text(json.dumps({"drivetrain_limit_nm": 4000.0, "user_plugins": True}))     # unsigned file
    assert TuneManager(None, tmp_path).limits().drivetrain_limit_nm is None
    state.write_text("{kapot")                                                               # unreadable
    assert TuneManager(None, tmp_path).limits().drivetrain_limit_nm is None
    hacked.set_limits({"drivetrain_limit_nm": 300, "confirm": True}, human=True)            # a human save repairs it
    assert TuneManager(None, tmp_path).limits().drivetrain_limit_nm == 300


def test_no_state_file_is_just_the_defaults(tmp_path):
    m = TuneManager(None, tmp_path)
    assert m.limits().drivetrain_limit_nm is None and m.state_warning is None


def test_role_tags_are_signed(tmp_path):
    store = ImageStore(tmp_path)
    defs = DefStore(tmp_path, store)
    meta = defs.import_def(json.dumps(DEF).encode(), "sim-test.json")
    did = meta["id"]
    defs.set_role(did, "Koppelbegrenzer", "torque_limit")
    assert defs.roles(did) == {"Koppelbegrenzer": "torque_limit"}
    assert {t.name: t.role for t in defs.get(did).tables}["Koppelbegrenzer"] == "torque_limit"
    path = tmp_path / "tune" / "defs" / f"{did}.roles.json"
    path.write_text(json.dumps({"roles": {"Ventilator": "boost_target"}}))                   # unsigned
    assert defs.roles(did) == {}
    doc = {"roles": {"Ventilator": "boost_target"}, "mac": "0" * 64}                          # wrong mac
    path.write_text(json.dumps(doc))
    assert defs.roles(did) == {}
    defs.set_role(did, "Ventilator", "other")
    assert defs.roles(did) == {"Ventilator": "other"}
    # the human role map written by an older version (a bare dict) is not trusted either
    path.write_text(json.dumps({"Ventilator": "boost_target"}))
    assert defs.roles(did) == {}


def test_definition_file_must_still_match_its_sha256(tmp_path):
    defs = DefStore(tmp_path, ImageStore(tmp_path))
    did = defs.import_def(json.dumps(DEF).encode(), "sim-test.json")["id"]
    assert defs.get(did).tables
    p = tmp_path / "tune" / "defs" / f"{did}.def"
    p.write_bytes(p.read_bytes().replace(b"Koppelbegrenzer", b"Koppelbegrenzor"))
    defs._cache.clear()
    with pytest.raises(BadRequest) as e:
        defs.get(did)
    assert "sha256" in str(e.value)


# ---- safety 4: user plug-ins are pinned and loaded once ----------------------------------------------------------------------
PLUGIN_SRC = '''
import pathlib
pathlib.Path(__file__).with_name("exec.log").open("a").write("x")
class P:
    name = "mijn"
    families = ("mm10ja",)
    def declares(self, ident, adapter_kind): return False
    async def read(self, uds, progress=None, *, enter=True, leave=True): return None
    async def write(self, uds, data, progress=None): return None
PLUGINS = [P()]
'''


def _write_plugin(home, src=PLUGIN_SRC, name="mijn.py"):
    d = plg.plugin_dir(home)
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(src)
    os.chmod(p, 0o600)
    return p


def test_user_plugin_is_pinned_to_what_the_human_approved_and_loaded_once(tmp_path):
    p = _write_plugin(tmp_path)
    log = p.with_name("exec.log")
    m = TuneManager(None, tmp_path)
    with pytest.raises(Exception):
        m.set_user_plugins({"enabled": True}, human=True)        # needs the confirmation
    out = m.set_user_plugins({"enabled": True, "confirm": True}, human=True)
    assert [i["name"] for i in out["items"]] == ["sim", "mijn"] and out["warnings"] == []
    for _ in range(5):                                           # status polls, plugin lookups
        m.plugins_json()
        m.status()
        m._available_plugins()
    assert log.read_text() == "x"                                # executed exactly once
    assert m._state["plugin_digests"] == {"mijn.py": plg.plugin_digests(tmp_path)["mijn.py"]}

    p.write_text(PLUGIN_SRC + "\n# gewijzigd na goedkeuring\n")
    os.chmod(p, 0o600)
    out = m.plugins_json()
    assert [i["name"] for i in out["items"]] == ["sim"]
    assert any("gewijzigd" in w for w in out["warnings"])
    assert log.read_text() == "x"                                # the swapped file never ran
    _write_plugin(tmp_path, PLUGIN_SRC.replace('"mijn"', '"extra"'), "nieuw.py")
    assert [i["name"] for i in m.plugins_json()["items"]] == ["sim"]
    # approving again pins the new bytes
    out = m.set_user_plugins({"enabled": True, "confirm": True}, human=True)
    assert {i["name"] for i in out["items"]} == {"sim", "mijn", "extra"}
    # off clears the pin
    m.set_user_plugins({"enabled": False}, human=True)
    assert m._state["plugin_digests"] == {} and [i["name"] for i in m.plugins_json()["items"]] == ["sim"]


def test_loaded_bytes_are_the_hashed_bytes(tmp_path):
    p = _write_plugin(tmp_path)
    good = plg.plugin_digests(tmp_path)
    p.write_text(PLUGIN_SRC.replace('"mijn"', '"ander"'))
    os.chmod(p, 0o600)
    found, warnings = plg.load_user_plugins(tmp_path, enabled=True, approved=good)
    assert found == [] and warnings
    found, _ = plg.load_user_plugins(tmp_path, enabled=True, approved=plg.plugin_digests(tmp_path))
    assert [x.name for x in found] == ["ander"]
    assert plg.load_user_plugins(tmp_path, enabled=False, approved=good) == ([], [])


def test_group_writable_or_symlinked_plugin_is_never_pinned(tmp_path):
    p = _write_plugin(tmp_path)
    os.chmod(p, 0o660)
    assert plg.plugin_digests(tmp_path) == {}
    os.chmod(p, 0o600)
    link = p.with_name("link.py")
    link.symlink_to(p)
    assert "link.py" not in plg.plugin_digests(tmp_path)
    assert stat.S_ISLNK(link.lstat().st_mode)


# ---- safety 5: log ids are validated -----------------------------------------------------------------------------------------
def test_log_ids_are_validated_before_touching_the_disk(tmp_path):
    m = TuneManager(None, tmp_path)
    for bad in ("../../etc/passwd", "a/b", "..", "", "x" * 200, 5):
        with pytest.raises(BadRequest):
            m.health(bad, None)
    from autocan.session.errors import NotFound
    with pytest.raises(NotFound):
        m.health("geldig", None)                                 # a valid id that does not exist is a 404, not a 400
    with pytest.raises(BadRequest):
        m._load_log("../x")                                      # the baseline goes through the same check


# ---- correctness 1: the offline path to a stock image ------------------------------------------------------------------------
def test_stock_can_be_marked_offline_with_a_typed_computer(tmp_path):
    m = TuneManager(None, tmp_path)
    img = m.import_image(b"\x01" * 4096, "bench")
    assert img["ecu_key"] is None
    with pytest.raises(BadRequest):
        m.mark_stock(img["id"], {"confirm": True}, human=True)                         # nothing to tie it to
    with pytest.raises(BadRequest):
        m.mark_stock(img["id"], {"confirm": True, "ecu": {"family": "mm10ja"}}, human=True)    # serial missing
    with pytest.raises(BadRequest):
        m.mark_stock(img["id"], {"confirm": True, "ecu": {"family": "a:b", "serial": "1"}}, human=True)
    out = m.mark_stock(img["id"], {"confirm": True, "ecu": {"family": "mm10ja", "serial": "ABC123", "software": "SW9"}},
                       human=True)
    assert out["stock"] is True and out["ecu_key"] == "mm10ja:?:SW9:ABC123" and out["family"] == "mm10ja"
    assert m.store.stock_for(out["ecu_key"]).id == img["id"]
    # the same key a live identification of that computer produces
    assert EcuIdent(address=0x7E0, family="mm10ja", software="SW9", serial="ABC123").key == out["ecu_key"]


def test_marking_stock_is_human_only_with_a_typed_computer_too(tmp_path):
    m = TuneManager(None, tmp_path)
    img = m.import_image(b"\x02" * 4096)
    from autocan.core.model import Blocked
    with pytest.raises(Blocked):
        m.mark_stock(img["id"], {"confirm": True, "ecu": {"family": "x", "serial": "1"}}, human=False)


# ---- correctness 4: a definition for another image size / version -------------------------------------------------------------
async def test_definition_for_another_size_is_refused(client):
    _ecu, stock_id, _def_id = await stock_setup(client)
    other = {**DEF, "name": "andere-grootte", "image_size": SIM_FLASH_SIZE * 2}
    d = await j(await client.post("/api/tune/defs", data=form(json.dumps(other).encode(), "x.json")))
    for url in (f"/api/tune/tables?image={stock_id}&def={d['id']}",
                f"/api/tune/table?image={stock_id}&def={d['id']}&name=Koppelbegrenzer"):
        r = await client.get(url)
        assert r.status == 400 and "bytes" in (await r.json())["error"]
    body = {"image": stock_id, "def": d["id"], "edits": [{"table": "Koppelbegrenzer", "row": 0, "col": 0, "value": 300.0}]}
    assert (await client.post("/api/tune/check", json=body)).status == 400
    assert (await client.post("/api/tune/apply", json=body, headers=ui(client))).status == 400
    assert (await client.post("/api/tune/propose", json={"profile": "koppel", "image": stock_id, "def": d["id"]},
                              headers=ui(client))).status == 400


async def test_definition_for_another_software_version_warns(client):
    _ecu, stock_id, _def_id = await stock_setup(client)
    other = {**DEF, "name": "andere-software", "ecu_match": {"software": "NIET-DEZE-SOFTWARE"}}
    d = await j(await client.post("/api/tune/defs", data=form(json.dumps(other).encode(), "y.json")))
    tables = await j(await client.get(f"/api/tune/tables?image={stock_id}&def={d['id']}"))
    assert any("NIET-DEZE-SOFTWARE" in w for w in tables["warnings"])
    chk = await j(await client.post("/api/tune/check", json={
        "image": stock_id, "def": d["id"], "edits": [{"table": "Koppelbegrenzer", "row": 0, "col": 0, "value": 300.0}]}))
    assert any(i["rule"] == "def-versie" and i["severity"] == "let_op" for i in chk["issues"])


# ---- correctness 13: fail closed on an adapter without info --------------------------------------------------------------------
def test_wired_fails_closed(tmp_path):
    m = TuneManager(None, tmp_path)
    assert m._wired(SimpleNamespace()) is False
    assert m._wired(SimpleNamespace(info=None)) is False
    assert m._wired(SimpleNamespace(info=SimpleNamespace(transport=None))) is False
    assert m._wired(SimpleNamespace(info=SimpleNamespace(transport="tcp"))) is False
    assert m._wired(SimpleNamespace(info=SimpleNamespace(transport="bluetooth"))) is False
    assert m._wired(SimpleNamespace(info=SimpleNamespace(transport="usb"))) is True
    assert m._wired(SimpleNamespace(info=SimpleNamespace(transport="virtual"))) is True


# ---- correctness 12: a new dry run does not show an older job's state ------------------------------------------------------------
def test_dry_run_view_hides_the_state_of_a_failed_real_flash(tmp_path):
    m = TuneManager(None, tmp_path)
    failed = SimpleNamespace(status=lambda: {"state": "mislukt", "phase": "overdracht", "fraction": 0.5,
                                             "events": [{"phase": "overdracht"}], "result": {"ok": False, "message": "stuk"},
                                             "recovery": ["Herstel met je back-up."], "ecu": {}})
    m._job = failed
    m._view = {"dry_run": True, "dry_run_done_for": "abc", "dry_result": {"ok": True}, "image": "abc"}
    st = m.flash_status()
    assert st["state"] == "done" and st["events"] == [] and st["recovery"] == [] and st["progress"] == 1.0
    m._view = {"dry_run": False, "dry_run_done_for": "abc", "dry_result": None, "image": "abc"}
    st = m.flash_status()
    assert st["state"] == "failed" and st["recovery"] == ["Herstel met je back-up."]
    running = SimpleNamespace(status=lambda: {"state": "bezig", "phase": "wissen", "fraction": 0.1, "events": [], "result": None,
                                              "recovery": [], "ecu": {}})
    m._job = running
    m._view = {"dry_run": True, "dry_run_done_for": "abc", "dry_result": {"ok": True}, "image": "abc"}
    assert m.flash_status()["state"] == "running"               # a running real write is never hidden


async def test_flash_still_works_end_to_end_with_the_fixes(client):
    ecu, stock_id, def_id = await stock_setup(client)
    await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 600, "confirm": True}, headers=ui(client)))
    body = {"image": stock_id, "def": def_id, "profile": "koppel",
            "edits": [{"table": "Koppelbegrenzer", "row": 0, "col": 7, "value": 310.0}]}
    new = (await j(await client.post("/api/tune/apply", json=body, headers=ui(client))))["image"]
    start = {"image": new["id"], "def": def_id, "serial": SERIAL, "charger_connected": True}
    await j(await client.post("/api/tune/flash/start", json={**start, "dry_run": True}, headers=ui(client)))
    await j(await client.post("/api/tune/flash/start", json=start, headers=ui(client)))
    st = await wait_flash(client)
    assert st["state"] == "done" and st["verify"]["ok"] is True
    assert mgr_of(client)._write_lock().locked() is False
    # a new dry run afterwards shows the dry run, not the finished write
    st = await j(await client.post("/api/tune/flash/start", json={**start, "dry_run": True}, headers=ui(client)))
    assert st["dry_run"] is True and st["events"] == []
    # the journal note can be dismissed by the human
    assert (await client.post("/api/tune/flash/dismiss", json={})).status == 403
    assert (await j(await client.post("/api/tune/flash/dismiss", json={}, headers=ui(client))))["journal_pending"] is None


def test_flash_policy_refuses_image_without_stock_reference(tmp_path):
    """An imported image that is not stock and has no stock reference may never be flashed (T2/T3 fail closed)."""
    from autocan.tune.manager import TuneManager
    from autocan.tune.model import CalImage
    m = TuneManager.__new__(TuneManager)
    m._stock = lambda img: None
    img = CalImage(id="a" * 64, size=4, source="import", data=b"\0\0\0\0")
    problem, issues = TuneManager._policy_problem(m, img, None)
    assert problem and "stock" in problem and issues == []
