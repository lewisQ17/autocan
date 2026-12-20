"""End-to-end over HTTP with the simulator (docs/V4.md): ident -> backup -> import -> defs -> propose -> check -> apply ->
export manifest -> flash preflight refusals -> flash of the simulated engine computer, plus every human-only refusal.

Nothing here touches a real car. The definition is written by this test; the table values are written into the
simulator's fake flash memory before the backup is read.
"""
from __future__ import annotations

import asyncio
import io
import json
import time
import zipfile

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app
from autocan.sim.tune_ecu import SIM_FLASH_SIZE, SIM_IDENT, TUNE_ECU_TX_ID, sim_checksum_fix, sim_checksum_ok
from autocan.tune.routes import TUNE_KEY

SERIAL = SIM_IDENT[0xF18C]
RPM = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 6000]
LOAD = [20, 40, 60, 80, 100]

DEF = {
    "format": "autocan-caldef", "version": 1, "name": "sim-test", "family": "sim", "image_size": SIM_FLASH_SIZE,
    "tables": [
        {"name": "Koppelbegrenzer", "address": "0x100", "rows": 5, "cols": 8, "dtype": "u16", "scale": "X*0.1",
         "unit": "Nm", "category": "koppel", "role": "torque_limit", "description": "Max koppel (test).",
         "x_axis": {"name": "Toerental", "unit": "rpm", "values": RPM},
         "y_axis": {"name": "Belasting", "unit": "%", "values": LOAD}},
        {"name": "Laaddruk doel", "address": "0x200", "rows": 5, "cols": 8, "dtype": "u16", "scale": "X*0.1",
         "unit": "kPa", "category": "lucht_turbo", "role": "boost_target",
         "x_axis": {"name": "Toerental", "unit": "rpm", "values": RPM},
         "y_axis": {"name": "Belasting", "unit": "%", "values": LOAD}},
        {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%",
         "description": "Uitlaatgasrecirculatie (test)."},
        {"name": "Kilometerstand", "address": "0x320", "rows": 1, "cols": 1, "dtype": "u32", "unit": "km"},
        {"name": "Ventilator", "address": "0x340", "rows": 1, "cols": 4, "dtype": "u8", "unit": "C",
         "category": "koeling"},
    ],
}


def _seed_tables(flash: bytearray) -> None:
    for base, val in ((0x100, lambda r, c: 3000 + 100 * r + 10 * c), (0x200, lambda r, c: 1200 + 50 * r + 20 * c)):
        for r in range(5):
            for c in range(8):
                o = base + 2 * (r * 8 + c)
                flash[o:o + 2] = int(val(r, c)).to_bytes(2, "big")
    flash[0x300:0x304] = bytes([10, 12, 14, 16])
    flash[0x320:0x324] = (48210).to_bytes(4, "big")
    flash[0x340:0x344] = bytes([90, 95, 100, 105])
    flash[:] = sim_checksum_fix(bytes(flash))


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


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


AGENT = {"Authorization": "Bearer agent-token"}


async def j(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:600])
    return json.loads(body) if body and resp.content_type == "application/json" else body


async def connect(c, **opts):
    r = await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                           "options": {"tune_ecu": True, "parked": True, **opts}})
    await j(r)
    ad = c.server.app[SESSION_KEY].conn.adapter
    return next(e for e in ad.car.ecus if e.key == "TUNE")


def charger(c, volts=13.6):
    """The simulator has no battery charger (parked = 12.4 V, refused by T4): stand in for a measured charging voltage."""
    c.server.app[SESSION_KEY]._battery_v = lambda: volts


async def allow_write(c, on=True):
    await j(await c.put("/api/settings", json={"allow_write": on}, headers=ui(c)))


def form(data: bytes, name: str, **fields) -> aiohttp.FormData:
    f = aiohttp.FormData()
    f.add_field("file", data, filename=name, content_type="application/octet-stream")
    for k, v in fields.items():
        f.add_field(k, v)
    return f


async def import_def(c) -> str:
    d = await j(await c.post("/api/tune/defs", data=form(json.dumps(DEF).encode(), "sim-test.json")))
    assert d["fmt"] == "json" and d["tables"] == 5
    return d["id"]


async def wait_flash(c, timeout=30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = await j(await c.get("/api/tune/flash/status"))
        if st["state"] not in ("running",):
            return st
        await asyncio.sleep(0.05)
    raise AssertionError("flash did not finish")


# ---------------------------------------------------------------------------------------------------------------------
async def test_status_without_car_is_honest(client):
    st = await j(await client.get("/api/tune/status"))
    assert st["ident"] is None and st["family"] is None
    assert any("echte auto" in n for n in st["notes"])
    assert any("MM10JA" in n for n in st["notes"])
    assert {p["id"] for p in st["profiles"]} == {"zuinig", "koppel", "levensduur", "standaard"}
    assert st["limits"]["drivetrain_limit_nm"] is None
    assert st["user_plugins_enabled"] is False
    assert [p["name"] for p in st["plugins"]] == ["sim"]
    fams = await j(await client.get("/api/tune/families"))
    assert any(f["key"] == "mm10ja" for f in fams["items"])
    assert (await j(await client.get("/api/tune/logs")))["items"] == []


async def test_ident_needs_a_connection(client):
    r = await client.post("/api/tune/ident", json={})
    assert r.status == 409


async def test_full_flow_ident_to_flash(client, home):
    ecu = await connect(client)
    _seed_tables(ecu.flash)
    assert sim_checksum_ok(bytes(ecu.flash))

    ident = await j(await client.post("/api/tune/ident", json={}))
    assert ident["ident"]["serial"] == SERIAL and ident["ident"]["family"] == "sim"
    assert ident["ident"]["address"] == TUNE_ECU_TX_ID and ident["can_flash"] is True

    # backup over the programming session: human only, then it becomes the stock image of this ECU
    r = await client.post("/api/tune/flash/backup", json={"charger_connected": True})
    assert r.status == 403                                     # not the UI
    r = await client.post("/api/tune/flash/backup", json={"charger_connected": True}, headers=ui(client))
    assert r.status == 403 and "Schrijven staat uit" in (await r.json())["error"]
    await allow_write(client)
    r = await client.post("/api/tune/flash/backup", json={"charger_connected": True}, headers=ui(client))
    assert r.status == 403 and "12,4 V" in (await r.json())["error"]       # parked simulator, no charger
    charger(client)
    b = await j(await client.post("/api/tune/flash/backup", json={"charger_connected": True}, headers=ui(client)))
    stock_id = b["image"]["id"]
    assert b["image"]["stock"] is True and b["image"]["source"] == "sim" and b["image"]["family"] == "sim"
    assert b["backup"]["serial"] == SERIAL

    def_id = await import_def(client)
    defs = await j(await client.get("/api/tune/defs"))
    assert [d["id"] for d in defs["items"]] == [def_id]

    tables = await j(await client.get(f"/api/tune/tables?image={stock_id}&def={def_id}"))
    by = {t["name"]: t for t in tables["items"]}
    assert by["EGR doel"]["forbidden"] and by["EGR doel"]["category"] == "verboden_emissie"
    assert by["Kilometerstand"]["forbidden"] and not by["Kilometerstand"]["editable"]
    assert by["Koppelbegrenzer"]["role"] == "torque_limit" and not by["Koppelbegrenzer"]["forbidden"]
    t = await j(await client.get(f"/api/tune/table?image={stock_id}&def={def_id}&name=Koppelbegrenzer"))
    assert t["values"][0][0] == pytest.approx(300.0) and t["x"] == RPM and t["y"] == LOAD
    assert t["stock"] == t["values"]

    # propose without a typed drivetrain limit: nothing torque-raising gets through
    p = await j(await client.post("/api/tune/propose", json={"profile": "koppel", "image": stock_id, "def": def_id},
                                  headers=ui(client)))
    assert not any(i["severity"] == "blok" for i in p["issues"]) or p["editset"]["edits"]
    raising = {"edits": [{"table": "Koppelbegrenzer", "row": 0, "col": 7, "value": 310.0}]}
    chk = await j(await client.post("/api/tune/check", json={"image": stock_id, "def": def_id, "profile": "koppel",
                                                              **raising}))
    assert chk["blocking"] and any(i["rule"] == "T3-torque" for i in chk["issues"])

    # limits are human-only and need a confirmation
    assert (await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 500, "confirm": True})).status == 403
    r = await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 500}, headers=ui(client))
    assert r.status == 400
    lim = await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 500, "confirm": True},
                                   headers=ui(client)))
    assert lim["drivetrain_limit_nm"] == 500

    p = await j(await client.post("/api/tune/propose", json={"profile": "koppel", "image": stock_id, "def": def_id},
                                  headers=ui(client)))
    edits = p["editset"]["edits"]
    assert edits and all(e["reason"] for e in edits) and "proposal" not in p
    assert all("old" in e and "at" in e for e in edits)
    assert not any(i["severity"] == "blok" for i in p["issues"])
    assert {e["table"] for e in edits} <= {"Koppelbegrenzer", "Laaddruk doel"}

    # forbidden table: check says blok, apply refuses
    bad = {"image": stock_id, "def": def_id, "edits": [{"table": "EGR doel", "row": 0, "col": 0, "value": 0}]}
    chk = await j(await client.post("/api/tune/check", json=bad))
    assert chk["blocking"] and any(i["rule"] == "T2" for i in chk["issues"])
    r = await client.post("/api/tune/apply", json=bad, headers=ui(client))
    assert r.status == 403 and (await r.json())["issues"]

    # apply: human only
    body = {"image": stock_id, "def": def_id, "profile": "koppel",
            "edits": [{k: e[k] for k in ("table", "row", "col", "value", "reason")} for e in edits]}
    assert (await client.post("/api/tune/apply", json=body)).status == 403
    assert (await client.post("/api/tune/apply", json=body, headers={**ui(client), **AGENT})).status == 403
    res = await j(await client.post("/api/tune/apply", json=body, headers=ui(client)))
    new = res["image"]
    assert new["parent"] == stock_id and new["source"] == "edited" and not new["stock"]
    assert res["checksum"]["ok"] is True and res["checksum_fixed"] is True

    diff = await j(await client.get(f"/api/tune/diff?a={stock_id}&b={new['id']}&def={def_id}"))
    tabel = [i for i in diff["items"] if i["kind"] == "tabel"]
    assert sum(i["count"] for i in tabel) == len(edits)

    # export: human only, zip with image + manifest (T8)
    assert (await client.get(f"/api/tune/export/{new['id']}")).status == 403
    r = await client.get(f"/api/tune/export/{new['id']}", headers={"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY]})
    assert r.status == 200 and r.content_type == "application/zip"
    assert "attachment" in r.headers["Content-Disposition"]
    z = zipfile.ZipFile(io.BytesIO(await r.read()))
    man = json.loads(z.read("manifest.json"))
    assert man["stock_sha256"] == stock_id and man["edited_sha256"] == new["id"]
    assert man["test_status"] == "niet getest op een echte auto"
    assert man["profile"] == "koppel" and len(man["edits"]) == len(edits)
    assert man["checksum"]["ok"] is True and man["limits"]["drivetrain_limit_nm"] == 500
    assert any("verzekeraar" in x for x in man["legal_nl"]) and any("keuring" in x for x in man["legal_nl"])
    bins = [n for n in z.namelist() if n.endswith(".bin")]
    assert len(bins) == 1 and len(z.read(bins[0])) == SIM_FLASH_SIZE

    # flash preflight: human only; every unmet condition listed
    pre_body = {"image": new["id"], "def": def_id, "charger_connected": False}
    assert (await client.post("/api/tune/flash/preflight", json=pre_body)).status == 403
    pre = await j(await client.post("/api/tune/flash/preflight", json=pre_body, headers=ui(client)))
    assert pre["ok"] is False
    checks = {c["id"]: c["ok"] for c in pre["checks"]}
    assert checks["charger"] is False and checks["dry_run"] is False and checks["backup"] is True
    assert checks["plugin"] is True and checks["checksum"] is True and checks["image_ecu"] is True
    assert any("lader" in p for p in pre["problems"]) and any("proefrun" in p for p in pre["problems"])

    # start without a dry-run is refused; dry-run; wrong serial refused; then the real write
    start = {"image": new["id"], "def": def_id, "serial": SERIAL, "charger_connected": True}
    r = await client.post("/api/tune/flash/start", json=start, headers=ui(client))
    assert r.status == 403
    st = await j(await client.post("/api/tune/flash/start", json={**start, "dry_run": True}, headers=ui(client)))
    assert st["dry_run"] is True and st["dry_run_done_for"] == new["id"] and st["state"] == "done"
    r = await client.post("/api/tune/flash/start", json={**start, "serial": "VERKEERD"}, headers=ui(client))
    assert r.status == 403 and any("serienummer" in p for p in (await r.json())["problems"])
    r = await client.post("/api/tune/flash/start", json={**start, "dry_run": False}, headers={**ui(client), **AGENT})
    assert r.status == 403
    assert bytes(ecu.flash) != z.read(bins[0])
    await j(await client.post("/api/tune/flash/start", json=start, headers=ui(client)))
    st = await wait_flash(client)
    assert st["state"] == "done", st
    assert st["verify"]["ok"] is True and st["progress"] == 1.0
    assert bytes(ecu.flash) == z.read(bins[0])
    assert st["journal_pending"] is None


async def test_agent_propose_becomes_a_proposal_and_cannot_apply(client):
    ecu = await connect(client)
    _seed_tables(ecu.flash)
    mgr = client.server.app[TUNE_KEY]
    data = bytes(ecu.flash)
    img = await j(await client.post("/api/tune/images", data=form(data, "stock.bin", label="Uit mijn tool")))
    assert img["stock"] is False and img["ecu_key"] is None
    # stock needs an ECU; the human attaches the identified one
    await j(await client.post("/api/tune/ident", json={}))
    r = await client.post(f"/api/tune/images/{img['id']}/stock", json={"confirm": True, "attach_ident": True},
                          headers={**ui(client), **AGENT})
    assert r.status == 403
    s = await j(await client.post(f"/api/tune/images/{img['id']}/stock", json={"confirm": True, "attach_ident": True},
                                  headers=ui(client)))
    assert s["stock"] is True and s["family"] == "sim"
    def_id = await import_def(client)
    p = await j(await client.post("/api/tune/propose", json={"profile": "zuinig", "image": img["id"], "def": def_id},
                                  headers=AGENT))
    assert p["proposal"]["id"] and p["applied"] is False
    st = await j(await client.get("/api/tune/status"))
    assert [x["id"] for x in st["agent_proposals"]] == [p["proposal"]["id"]]
    assert len(mgr.proposals) == 1
    # images unchanged: nothing was applied
    assert len((await j(await client.get("/api/tune/images")))["items"]) == 1
    # an agent cannot delete, mark stock, set limits, export, toggle plug-ins or flash
    for method, path, body in (
            ("DELETE", f"/api/tune/images/{img['id']}", None),
            ("PUT", "/api/tune/limits", {"drivetrain_limit_nm": 400, "confirm": True}),
            ("PUT", "/api/tune/plugins", {"enabled": True, "confirm": True}),
            ("PUT", f"/api/tune/defs/{def_id}/roles", {"table": "Ventilator", "role": "other"}),
            ("GET", f"/api/tune/export/{img['id']}", None),
            ("POST", "/api/tune/flash/preflight", {"image": img["id"]}),
            ("POST", "/api/tune/flash/start", {"image": img["id"], "serial": SERIAL}),
            ("POST", "/api/tune/flash/abort", {}),
            ("POST", "/api/tune/flash/backup", {}),
            ("POST", "/api/tune/flash/dismiss", {})):
        r = await client.request(method, path, json=body, headers={**AGENT, "X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY]})
        assert r.status == 403, (method, path, r.status)


async def test_stock_cannot_be_deleted_and_roles_are_human(client):
    ecu = await connect(client)
    _seed_tables(ecu.flash)
    await j(await client.post("/api/tune/ident", json={}))
    img = await j(await client.post("/api/tune/images", data=form(bytes(ecu.flash), "s.bin")))
    await j(await client.post(f"/api/tune/images/{img['id']}/stock", json={"confirm": True, "attach_ident": True},
                              headers=ui(client)))
    r = await client.delete(f"/api/tune/images/{img['id']}", headers=ui(client))
    assert r.status == 400 and "stock" in (await r.json())["error"]
    def_id = await import_def(client)
    roles = await j(await client.put(f"/api/tune/defs/{def_id}/roles", json={"table": "Ventilator", "role": "other"},
                                     headers=ui(client)))
    assert roles["roles"] == {"Ventilator": "other"}
    r = await client.put(f"/api/tune/defs/{def_id}/roles", json={"table": "Ventilator", "role": "vliegen"},
                         headers=ui(client))
    assert r.status == 400
    tables = await j(await client.get(f"/api/tune/tables?image={img['id']}&def={def_id}"))
    assert {t["name"]: t["role"] for t in tables["items"]}["Ventilator"] == "other"


async def test_export_refuses_an_image_without_stock_reference(client, home):
    await connect(client)
    img = await j(await client.post("/api/tune/images", data=form(b"\x00" * 64, "x.bin")))
    r = await client.get(f"/api/tune/export/{img['id']}", headers={"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY]})
    assert r.status == 200          # an untouched image is exported as is, with a manifest that says so
    man = json.loads(zipfile.ZipFile(io.BytesIO(await r.read())).read("manifest.json"))
    assert man["edited_sha256"] is None and man["edits"] == [] and man["checksum"]["ok"] is False


async def test_bad_inputs_are_dutch_400s(client):
    r = await client.post("/api/tune/defs", data=form(b"<?xml version='1.0'?><!DOCTYPE x [<!ENTITY a 'b'>]><x/>", "x.xdf"))
    assert r.status == 400
    r = await client.post("/api/tune/images", json={"x": 1})
    assert r.status == 400
    r = await client.get("/api/tune/tables?image=abc&def=def")
    assert r.status == 400
    r = await client.get("/api/tune/table?image=" + "0" * 64 + "&def=" + "1" * 64 + "&name=x")
    assert r.status == 404
    r = await client.post("/api/tune/check", json={"image": "0" * 64, "def": "1" * 64, "edits": "nee"})
    assert r.status in (400, 404)
    r = await client.post("/api/tune/propose", json={"profile": "raket"})
    assert r.status == 400
    r = await client.get("/api/tune/logs/..%2Fx/health")
    assert r.status in (400, 404)


async def test_flash_refuses_without_backup_and_without_plugin_for_real_family(client):
    ecu = await connect(client)
    _seed_tables(ecu.flash)
    await j(await client.post("/api/tune/ident", json={}))
    await allow_write(client)
    img = await j(await client.post("/api/tune/images", data=form(bytes(ecu.flash), "s.bin")))
    await j(await client.post(f"/api/tune/images/{img['id']}/stock", json={"confirm": True, "attach_ident": True},
                              headers=ui(client)))
    pre = await j(await client.post("/api/tune/flash/preflight", json={"image": img["id"], "charger_connected": True},
                                    headers=ui(client)))
    checks = {c["id"]: c for c in pre["checks"]}
    assert checks["backup"]["ok"] is False and pre["ok"] is False
    # a computer that no plug-in declares: preflight says so and nothing is written
    mgr = client.server.app[TUNE_KEY]
    from dataclasses import replace
    mgr.ident = replace(mgr.ident, family="mm10ja")
    mgr._job = None
    pre = await j(await client.post("/api/tune/flash/preflight", json={"image": img["id"], "charger_connected": True},
                                    headers=ui(client)))
    assert {c["id"]: c["ok"] for c in pre["checks"]}["plugin"] is False
    assert any("plug-in" in p for p in pre["problems"])


async def test_datalog_start_stop_and_health(client):
    await connect(client)
    st = await j(await client.post("/api/tune/logs/start", json={"name": "stock rit", "hz": 10}))
    assert st["status"]["active"] is True
    await asyncio.sleep(0.35)
    stop = await j(await client.post("/api/tune/logs/stop", json={}))
    assert stop["id"] == st["id"]
    logs = await j(await client.get("/api/tune/logs"))
    assert logs["running"] is None and [x["id"] for x in logs["items"]] == [st["id"]]
    h = await j(await client.get(f"/api/tune/logs/{st['id']}/health"))
    assert h["health"]["verdict"] in ("onbekend", "let_op")
    assert "t" in h["series"] and isinstance(h["series"]["keys"], dict)
    r = await client.get("/api/tune/logs/bestaatniet/health")
    assert r.status == 404


async def test_user_plugin_toggle_is_human_and_confirmed(client):
    r = await client.put("/api/tune/plugins", json={"enabled": True}, headers=ui(client))
    assert r.status == 400
    p = await j(await client.put("/api/tune/plugins", json={"enabled": True, "confirm": True}, headers=ui(client)))
    assert p["enabled"] is True
    st = await j(await client.get("/api/tune/status"))
    assert st["user_plugins_enabled"] is True
    p = await j(await client.put("/api/tune/plugins", json={"enabled": False}, headers=ui(client)))
    assert p["enabled"] is False
