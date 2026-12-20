"""v4.1 AI loop over HTTP with the simulator: an agent (no UI token) configures, logs, reads live, imports, queries,
compares, keeps a werkboek and proposes edits; only the human applies. Nothing here touches a real car."""
from __future__ import annotations

import asyncio
import json

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.agent import policy
from autocan.agent.tooldefs import BY_NAME, _LOG_COLUMNS
from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app
from autocan.sim.tune_ecu import SIM_FLASH_SIZE, sim_checksum_fix
from autocan.tune.datalog import COLUMN_KEYS
from autocan.tune.routes import TUNE_KEY

AGENT = {"Authorization": "Bearer agent-token"}
RPM = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 6000]
LOAD = [20, 40, 60, 80, 100]
DEF = {
    "format": "autocan-caldef", "version": 1, "name": "sim-ai", "family": "sim", "image_size": SIM_FLASH_SIZE,
    "tables": [
        {"name": "Koppelbegrenzer", "address": "0x100", "rows": 5, "cols": 8, "dtype": "u16", "scale": "X*0.1",
         "unit": "Nm", "category": "koppel", "role": "torque_limit",
         "x_axis": {"name": "Toerental", "unit": "rpm", "values": RPM},
         "y_axis": {"name": "Belasting", "unit": "%", "values": LOAD}},
        {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%"},
        {"name": "Ventilator", "address": "0x340", "rows": 1, "cols": 4, "dtype": "u8", "unit": "C", "category": "koeling"},
    ],
}
CSV = ("Time (s),Engine RPM (rpm),Accelerator Pedal (%),Boost (kPa)\n"
       + "".join(f"{i / 10:.1f},{2000 + i * 40 if 20 <= i <= 80 else 1500},{100 if 20 <= i <= 80 else 5},"
                 f"{80 if 20 <= i <= 80 else 10}\n" for i in range(100)))


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(h))
    (h / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return h


@pytest.fixture
async def client(home):
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield c


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


async def j(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:600])
    return json.loads(body) if body and resp.content_type == "application/json" else body


async def connect(c):
    await j(await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                               "options": {"tune_ecu": True, "parked": True}}))
    ad = c.server.app[SESSION_KEY].conn.adapter
    return next(e for e in ad.car.ecus if e.key == "TUNE")


def form(data: bytes, fname: str, **fields) -> aiohttp.FormData:
    f = aiohttp.FormData()
    f.add_field("file", data, filename=fname, content_type="application/octet-stream")
    for k, v in fields.items():
        f.add_field(k, v)
    return f


# ---- pins ----
def test_tool_columns_match_the_logger_and_tools_stay_safe():
    assert list(_LOG_COLUMNS) == list(COLUMN_KEYS)
    assert "applied" not in BY_NAME["tune_session_step"].schema["properties"]["kind"]["enum"]
    assert "role" not in BY_NAME["tune_log_import"].schema["properties"]
    for name in ("tune_log_config", "tune_log_import", "tune_log_note", "tune_propose_edits", "tune_session_create",
                 "tune_session_step"):
        assert BY_NAME[name].level == 2 and BY_NAME[name].route.method == "POST", name
    for name in ("tune_live_read", "tune_live_now", "tune_log_query", "tune_log_compare", "tune_proposals",
                 "tune_session_list", "tune_session_get", "tune_session_markdown"):
        assert BY_NAME[name].level == 1 and BY_NAME[name].route.method == "GET", name
    assert BY_NAME["tune_live_read"].schema["properties"]["wait"]["maximum"] <= 10
    assert BY_NAME["tune_propose_edits"].schema["properties"]["edits"]["items"]["required"][-1] == "reason"
    for path in ("/api/tune/logs/config", "/api/tune/logs/import", "/api/tune/edits/propose", "/api/tune/sessions",
                 "/api/tune/sessions/ts_000000000000/markdown", "/api/tune/logs/live"):
        assert not policy.TUNE_HUMAN_ONLY_PATH.match(path), path


# ---- logger config + live ----
async def test_agent_log_config_refuses_unsafe_dids(client):
    base = {"columns": ["rpm", "boost"], "hz": 5}
    for did in ({"name": "atf", "address": "7DF", "did": "1234", "expression": "A"},          # functional address
                {"name": "atf", "address": "18DB33F1", "did": "1234", "expression": "A"},
                {"name": "atf", "address": "7E0", "did": "1234", "expression": "A", "service": "2E"},
                {"name": "atf", "address": "7E0", "did": "1234"},                              # no formula: never invented
                {"name": "rpm", "address": "7E0", "did": "1234", "expression": "A"}):           # clashes with a column
        r = await client.post("/api/tune/logs/config", json={**base, "dids": [did]}, headers=AGENT)
        assert r.status == 400, did
    for bad in ({"hz": 50}, {"hz": 0.5}, {"columns": ["nope"]}, {"extra": {"X": "mfr.a"}},
                {"dids": [{}] * 9}):
        r = await client.post("/api/tune/logs/config", json=bad, headers=AGENT)
        assert r.status == 400, bad
    cfg = await j(await client.post("/api/tune/logs/config", json={**base, "dids": [
        {"name": "atf", "address": "7E1", "did": "1A2B", "expression": "A-40", "unit": "°C", "source": "mijn bron"}]},
        headers=AGENT))
    assert cfg["dids"][0]["key"].startswith("mfr.") and cfg["dids"][0]["did"] == "1A2B"
    assert cfg["extra"]["atf"] == cfg["dids"][0]["key"] and "entry" not in cfg["dids"][0]
    assert (await j(await client.get("/api/tune/logs/config")))["hz"] == 5


async def test_live_loop_with_configured_columns(client):
    await connect(client)
    mgr = client.server.app[TUNE_KEY]
    sess = client.server.app[SESSION_KEY]
    await j(await client.post("/api/tune/logs/config", json={"columns": ["rpm", "speed", "klop"], "hz": 10, "dids": [
        {"name": "atf", "address": "7E1", "did": "1A2B", "expression": "A-40", "unit": "°C"}]}, headers=AGENT))
    poller = sess.vehicles.poller
    st = await j(await client.post("/api/tune/logs/start", json={"name": "agent rit"}, headers=AGENT))
    assert st["status"]["active"] is True and st["status"]["hz"] == 10
    assert poller.running is True and any(k.startswith("mfr.tune_atf") for k in poller.status()["keys"])
    live = await j(await client.get("/api/tune/logs/live", params={"since": 0, "wait": 2}, headers=AGENT))
    assert live["active"] is True and live["columns"] == ["rpm", "speed", "klop", "atf"] and live["rows"]
    assert live["units"]["atf"] == "°C" and live["row_format"][0] == "t"
    cur = live["cursor"]
    nxt = await j(await client.get("/api/tune/logs/live", params={"since": cur, "wait": 2}, headers=AGENT))
    assert nxt["cursor"] > cur and all(True for _ in nxt["rows"])
    now = await j(await client.get("/api/tune/logs/now", headers=AGENT))
    assert now["active"] is True and set(now["values"]) == {"rpm", "speed", "klop", "atf"}
    r = await client.get("/api/tune/logs/live", params={"since": "x"})
    assert r.status == 400
    stop = await j(await client.post("/api/tune/logs/stop", json={}, headers=AGENT))
    assert stop["id"] == st["id"] and poller.running is False           # the poller is put back as it was
    meta = json.loads((mgr.home / "tune" / "logs" / f"{st['id']}.json").read_text())
    assert meta["context"]["dids"][0]["did"] == "1A2B" and meta["columns"]["atf"]["unit"] == "°C"


# ---- import / query / compare / notes ----
async def test_import_query_compare_and_notes(client):
    a = await j(await client.post("/api/tune/logs/import", json={"csv": CSV, "name": "logger A"}, headers=AGENT))
    assert a["rows"] == 100 and {m["column"] for m in a["mapping"]} >= {"t", "rpm", "pedal", "boost"}
    r = await client.post("/api/tune/logs/import", json={"csv": CSV, "role": "stock"}, headers=AGENT)
    assert r.status == 400                                              # only a human marks a baseline
    b = await j(await client.post("/api/tune/logs/import",
                                  data=form(CSV.replace(",80\n", ",85\n").encode(), "b.csv", name="logger B",
                                            role="stock", mapping=json.dumps({"Boost (kPa)": "boost"})),
                                  headers=ui(client)))
    assert b["rows"] == 100
    logs = {x["id"]: x for x in (await j(await client.get("/api/tune/logs")))["items"]}
    assert logs[b["id"]]["role"] == "stock" and logs[a["id"]]["source"] == "import"
    q = await j(await client.get(f"/api/tune/logs/{a['id']}/query",
                                 params={"columns": "rpm,boost", "where": "pedal>90", "max_points": 20}, headers=AGENT))
    assert q["matched"] == 61 and q["returned"] <= 20 and q["stats"]["boost"]["mean"] == 80
    r = await client.get(f"/api/tune/logs/{a['id']}/query", params={"where": "import os"})
    assert r.status == 400
    c = await j(await client.get("/api/tune/logs/compare", params={"a": a["id"], "b": b["id"]}, headers=AGENT))
    assert {x["delta"] for x in c["bins"] if x["column"] == "boost"} == {5.0}
    h = await j(await client.get(f"/api/tune/logs/{a['id']}/health", params={"baseline": b["id"]}))
    assert h["health"]["verdict"] in ("goed", "let_op", "stop", "onbekend")
    n = await j(await client.post(f"/api/tune/logs/{a['id']}/notes", json={"t": 2.0, "text": "begin trekker"},
                                  headers=AGENT))
    assert n["t"] == 2.0
    q2 = await j(await client.get(f"/api/tune/logs/{a['id']}/query", params={"t_from": 1, "t_to": 3}))
    assert [x["text"] for x in q2["annotations"]] == ["begin trekker"]
    assert (await client.post("/api/tune/logs/bestaatniet/notes", json={"t": 1, "text": "x"})).status == 404
    assert (await client.get("/api/tune/logs/compare", params={"a": a["id"], "b": "bestaatniet"})).status == 404
    r = await client.post("/api/tune/logs/import", json={"csv": "rpm\n1\n2\n3\n"}, headers=AGENT)
    assert r.status == 400 and "tijdkolom" in (await r.json())["error"]


# ---- werkboek + free-form proposals; only the human applies ----
async def _setup_images(client):
    ecu = await connect(client)
    for r in range(5):
        for c in range(8):
            o = 0x100 + 2 * (r * 8 + c)
            ecu.flash[o:o + 2] = (3000 + 100 * r + 10 * c).to_bytes(2, "big")
    ecu.flash[0x300:0x304] = bytes([10, 12, 14, 16])
    ecu.flash[0x340:0x344] = bytes([90, 95, 100, 105])
    ecu.flash[:] = sim_checksum_fix(bytes(ecu.flash))
    img = await j(await client.post("/api/tune/images", data=form(bytes(ecu.flash), "stock.bin")))
    await j(await client.post("/api/tune/ident", json={}))
    await j(await client.post(f"/api/tune/images/{img['id']}/stock", json={"confirm": True, "attach_ident": True},
                              headers=ui(client)))
    d = await j(await client.post("/api/tune/defs", data=form(json.dumps(DEF).encode(), "sim-ai.json")))
    return img["id"], d["id"]


async def test_werkboek_and_free_proposal_human_applies(client):
    img, def_id = await _setup_images(client)
    mgr = client.server.app[TUNE_KEY]
    s = await j(await client.post("/api/tune/sessions", json={"goal": "minder koppel onderaan, langer leven"}, headers=AGENT))
    assert s["author"].startswith("agent:") and s["ecu_key"] and s["ecu_key"].startswith("sim:")
    sid = s["id"]
    # forbidden table: refused at proposal time, with the reason
    r = await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "session": sid, "edits": [
        {"table": "EGR doel", "row": 0, "col": 0, "value": 0, "reason": "uit"}]}, headers=AGENT)
    assert r.status == 403 and "verboden" in (await r.json())["error"]
    r = await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "edits": [
        {"table": "Ventilator", "row": 0, "col": 0, "value": 88}]}, headers=AGENT)
    assert r.status == 400 and "reden" in (await r.json())["error"]
    r = await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "edits": [
        {"table": "Bestaat niet", "row": 0, "col": 0, "value": 1, "reason": "x"}]}, headers=AGENT)
    assert r.status == 400
    edits = [{"table": "Koppelbegrenzer", "row": 0, "col": 0, "value": 290.0, "reason": "3 % minder koppel bij 1000 tpm"}]
    p = await j(await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "session": sid,
                                                                   "profile": "levensduur", "edits": edits,
                                                                   "note": "kleine stap"}, headers=AGENT))
    assert p["applied"] is False and p["blocking"] is False, p["issues"]
    assert p["editset"]["edits"][0]["old"] == 300.0 and p["session_step"]["kind"] == "proposal"
    assert "Toerental 1000" in p["editset"]["edits"][0]["at"]
    pid = p["proposal"]["id"]
    props = await j(await client.get("/api/tune/proposals", headers=AGENT))
    assert props["items"][0]["id"] == pid and props["items"][0]["kind"] == "vrij"
    assert len((await j(await client.get("/api/tune/images")))["items"]) == 1          # nothing applied
    # the agent can never apply, nor write an 'applied' step
    assert (await client.post("/api/tune/apply", json={"image": img, "def": def_id, "edits": edits},
                              headers=AGENT)).status == 403
    r = await client.post(f"/api/tune/sessions/{sid}/steps", json={"kind": "applied", "ref": img, "text": "x"},
                          headers=AGENT)
    assert r.status == 400
    await j(await client.post(f"/api/tune/sessions/{sid}/steps",
                              json={"kind": "verdict", "verdict": "onbekend", "text": "nog niet gemeten"}, headers=AGENT))
    # the human applies exactly that diff, linked to the werkboek
    out = await j(await client.post("/api/tune/apply", json={"image": img, "def": def_id, "edits": edits, "session": sid,
                                                             "proposal": pid, "profile": "levensduur"},
                                    headers=ui(client)))
    assert out["session_step"]["kind"] == "applied" and out["session_step"]["author"] == "mens"
    got = await j(await client.get(f"/api/tune/sessions/{sid}", headers=AGENT))
    assert [x["kind"] for x in got["steps"]] == ["proposal", "verdict", "applied"] and got["trusted"] is True
    md = await j(await client.get(f"/api/tune/sessions/{sid}/markdown", headers=AGENT))
    assert md.startswith("# Werkboek") and pid in md
    assert (await j(await client.get("/api/tune/sessions")))["items"][0]["steps"] == 3
    # proposals survive a restart (signed file); an edited file is ignored
    from autocan.tune.manager import TuneManager
    assert [x["id"] for x in TuneManager(None, home=mgr.home).proposals] == [pid]
    pf = mgr.home / "tune" / "proposals.json"
    raw = json.loads(pf.read_text())
    raw["items"][0]["author"] = "mens"
    pf.write_text(json.dumps(raw))
    assert TuneManager(None, home=mgr.home).proposals == []


async def test_unknown_session_is_refused_before_storing(client):
    img, def_id = await _setup_images(client)
    mgr = client.server.app[TUNE_KEY]
    r = await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "session": "ts_000000000000",
                                                           "edits": [{"table": "Ventilator", "row": 0, "col": 1,
                                                                      "value": 93, "reason": "test"}]}, headers=AGENT)
    assert r.status == 404 and mgr.proposals == []
    assert (await client.get("/api/tune/sessions/..%2Fx")).status in (400, 404)


async def test_agent_tools_reach_the_routes_over_the_loopback(client):
    """The agent door end to end: tune_log_import and tune_log_query through ToolRegistry + Loopback."""
    from autocan.agent.api import SessionApi
    from autocan.agent.loopback import Loopback
    from autocan.agent.tools import ToolRegistry
    lb = Loopback(port=client.server.port)
    try:
        reg = ToolRegistry(SessionApi(client.server.app[SESSION_KEY], http=lb))
        imp = await reg.execute("tune_log_import", {"csv": CSV, "name": "via tool"})
        q = await reg.execute("tune_log_query", {"id": imp["id"], "columns": "rpm", "where": "pedal>90", "max_points": 5})
        assert q["matched"] == 61 and q["returned"] <= 5
        s = await reg.execute("tune_session_create", {"goal": "test via tool"})
        st = await reg.execute("tune_session_step", {"id": s["id"], "kind": "log", "ref": imp["id"], "text": "ingelezen"})
        assert st["author"].startswith("agent:")
        live = await reg.execute("tune_live_read", {"since": 0, "wait": 0})
        assert live["active"] is False
    finally:
        await lb.close()
