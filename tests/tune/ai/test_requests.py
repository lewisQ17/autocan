"""v4.2 "AI vraagt, jij keurt goed" over HTTP with the simulator (docs/V4.md "v4.2"): an agent (no UI token) requests every
human-only tune action; only the human's approval (UI token) executes it, with exactly the stored parameters and after a fresh
check. Nothing here touches a real car or a real engine computer.
"""
from __future__ import annotations

from autocan.agent.loopback import LOOPBACK_SECRET
import asyncio
import io
import json
import time
import zipfile

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app
from autocan.sim.tune_ecu import SIM_FLASH_SIZE, SIM_IDENT, sim_checksum_fix
from autocan.tune.routes import TUNE_KEY

SERIAL = SIM_IDENT[0xF18C]
AGENT = {"Authorization": "Bearer agent-token"}
RPM = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 6000]
LOAD = [20, 40, 60, 80, 100]
DEF = {
    "format": "autocan-caldef", "version": 1, "name": "sim-req", "family": "sim", "image_size": SIM_FLASH_SIZE,
    "tables": [
        {"name": "Koppelbegrenzer", "address": "0x100", "rows": 5, "cols": 8, "dtype": "u16", "scale": "X*0.1",
         "unit": "Nm", "category": "koppel", "role": "torque_limit",
         "x_axis": {"name": "Toerental", "unit": "rpm", "values": RPM},
         "y_axis": {"name": "Belasting", "unit": "%", "values": LOAD}},
        {"name": "Laaddruk doel", "address": "0x200", "rows": 5, "cols": 8, "dtype": "u16", "scale": "X*0.1",
         "unit": "kPa", "category": "lucht_turbo", "role": "boost_target",
         "x_axis": {"name": "Toerental", "unit": "rpm", "values": RPM},
         "y_axis": {"name": "Belasting", "unit": "%", "values": LOAD}},
        {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%"},
        {"name": "Ventilator", "address": "0x340", "rows": 1, "cols": 4, "dtype": "u8", "unit": "C", "category": "koeling"},
    ],
}
WHY = "Meer koppel boven 4000 tpm; daarna een log ter vergelijking."


def _seed(flash: bytearray, bump: int = 0) -> None:
    for base, val in ((0x100, lambda r, c: 3000 + 100 * r + 10 * c), (0x200, lambda r, c: 1200 + 50 * r + 20 * c)):
        for r in range(5):
            for c in range(8):
                o = base + 2 * (r * 8 + c)
                flash[o:o + 2] = int(val(r, c)).to_bytes(2, "big")
    flash[0x300:0x304] = bytes([10, 12, 14, 16])
    flash[0x340:0x344] = bytes([90, 95, 100, 105 + bump])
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
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        yield c


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


async def j(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:800])
    return json.loads(body) if body and resp.content_type == "application/json" else body


def form(data: bytes, fname: str, **fields) -> aiohttp.FormData:
    f = aiohttp.FormData()
    f.add_field("file", data, filename=fname, content_type="application/octet-stream")
    for k, v in fields.items():
        f.add_field(k, v)
    return f


async def setup(c, *, limit=500) -> dict:
    """Simulator connected and identified, backup read by the human (= stock), definition imported, limit typed."""
    await j(await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                               "options": {"tune_ecu": True, "parked": True}}))
    ecu = next(e for e in c.server.app[SESSION_KEY].conn.adapter.car.ecus if e.key == "TUNE")
    _seed(ecu.flash)
    await j(await c.post("/api/tune/ident", json={}))
    await j(await c.put("/api/settings", json={"allow_write": True}, headers=ui(c)))
    c.server.app[SESSION_KEY]._battery_v = lambda: 13.6          # stands in for a measured charging voltage (T4)
    b = await j(await c.post("/api/tune/flash/backup", json={"charger_connected": True}, headers=ui(c)))
    d = await j(await c.post("/api/tune/defs", data=form(json.dumps(DEF).encode(), "sim-req.json")))
    if limit:
        await j(await c.put("/api/tune/limits", json={"drivetrain_limit_nm": limit, "confirm": True}, headers=ui(c)))
    sess = await j(await c.post("/api/tune/sessions", json={"goal": "meer koppel boven 4000 tpm"}, headers=AGENT))
    return {"ecu": ecu, "stock": b["image"]["id"], "def": d["id"], "session": sess["id"], "mgr": c.server.app[TUNE_KEY]}


async def koppel_proposal(c, s) -> str:
    p = await j(await c.post("/api/tune/propose", json={"profile": "koppel", "image": s["stock"], "def": s["def"]},
                             headers=AGENT))
    assert p["editset"]["edits"] and not any(i["severity"] == "blok" for i in p["issues"])
    return p["proposal"]["id"]


async def request(c, kind, params, *, session=None, status=200, reason=WHY):
    body = {"kind": kind, "params": params, "reason": reason, "agent": "claude"}
    if session:
        body["session"] = session
    return await j(await c.post("/api/tune/requests", json=body, headers={**AGENT, "X-Agent-Loopback": LOOPBACK_SECRET}), status)


async def approve(c, rid, status=200, headers=None, **extra):
    return await j(await c.post(f"/api/tune/requests/{rid}/approve", json={"confirm": True, **extra},
                                headers=headers if headers is not None else ui(c)), status)


async def wait_flash(c, timeout=30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = await j(await c.get("/api/tune/flash/status"))
        if st["state"] != "running":
            return st
        await asyncio.sleep(0.05)
    raise AssertionError("flash did not finish")


# ---------------------------------------------------------------------------------------------------------------------
async def test_apply_request_needs_the_human_and_runs_once(client):
    s = await setup(client)
    pid = await koppel_proposal(client, s)
    images_before = len((await j(await client.get("/api/tune/images")))["items"])
    r = (await request(client, "apply", {"proposal": pid}, session=s["session"]))["request"]
    assert r["state"] == "wacht" and r["agent"] == "agent:claude" and r["reason"] == WHY
    assert r["params"]["proposal"] == pid and r["params"]["image"] == s["stock"] and r["params"]["edits"]
    assert r["check"]["stock"] == s["stock"] and r["check"]["diff"] and r["check"]["limits"]["drivetrain_limit_nm"] == 500
    assert r["expires"] - r["created"] == pytest.approx(24 * 3600)
    lst = await j(await client.get("/api/tune/requests", headers=AGENT))
    assert lst["open"] == 1 and lst["trusted"] is True

    # nothing happened yet; an agent (or anything without the UI token) cannot approve or reject
    assert len((await j(await client.get("/api/tune/images")))["items"]) == images_before
    await approve(client, r["id"], 403, headers=AGENT)
    await approve(client, r["id"], 403, headers={**ui(client), **AGENT})
    await j(await client.post(f"/api/tune/requests/{r['id']}/reject", json={}, headers=AGENT), 403)
    with pytest.raises(Exception, match="mens"):
        await s["mgr"].requests.approve(r["id"], {"confirm": True}, human=False)
    await j(await client.post(f"/api/tune/requests/{r['id']}/approve", json={}, headers=ui(client)), 400)  # no confirm

    done = await approve(client, r["id"])
    assert done["state"] == "uitgevoerd" and done["decided_by"] == "mens"
    new = done["result"]["image"]
    assert new["parent"] == s["stock"] and new["source"] == "edited"
    assert len((await j(await client.get("/api/tune/images")))["items"]) == images_before + 1
    props = (await j(await client.get("/api/tune/proposals")))["items"]
    assert next(p for p in props if p["id"] == pid)["applied_image"] == new["id"]
    # one-shot: a replay of the same approval is refused and creates nothing
    await approve(client, r["id"], 403)
    assert len((await j(await client.get("/api/tune/images")))["items"]) == images_before + 1
    st = await j(await client.get(f"/api/tune/requests/{r['id']}", headers=AGENT))
    assert st["state"] == "uitgevoerd" and st["recheck"]["stock"] == s["stock"]
    # full audit: werkboek (agent's request + human's approval) and the agent log
    steps = (await j(await client.get(f"/api/tune/sessions/{s['session']}")))["steps"]
    assert [(x["kind"], x["author"]) for x in steps][-2:] == [("proposal", "agent:claude"), ("applied", "mens")]
    log = client.server.app[SESSION_KEY].agent.activity(20)
    assert {e.get("outcome") for e in log if e.get("request_id") == r["id"]} >= {"verzoek", "uitgevoerd"}


async def test_export_mark_stock_limits_and_roles_requests(client, home):
    s = await setup(client)
    pid = await koppel_proposal(client, s)
    new = (await approve(client, (await request(client, "apply", {"proposal": pid}))["request"]["id"]))["result"]["image"]

    # export -> zip with manifest, written for the human
    r = (await request(client, "export", {"image": new["id"], "def": s["def"]}))["request"]
    assert r["check"]["stock"] == s["stock"]
    res = (await approve(client, r["id"]))["result"]
    z = zipfile.ZipFile(io.BytesIO((home / "tune" / "exports" / res["file"]).read_bytes()))
    man = json.loads(z.read("manifest.json"))
    assert man["stock_sha256"] == s["stock"] and man["edited_sha256"] == new["id"]

    # set_limits: the human retypes the value
    r = (await request(client, "set_limits", {"drivetrain_limit_nm": 450}))["request"]
    assert r["needs"] == ["confirm", "drivetrain_limit_nm"]
    await approve(client, r["id"], 400)
    await approve(client, r["id"], 400, drivetrain_limit_nm=451)
    assert (await approve(client, r["id"], drivetrain_limit_nm=450))["result"]["limits"]["drivetrain_limit_nm"] == 450
    assert (await j(await client.get("/api/tune/status")))["limits"]["drivetrain_limit_nm"] == 450

    # set_roles; a forbidden table is refused when asked
    await request(client, "set_roles", {"def": s["def"], "roles": {"EGR doel": "torque_limit"}}, status=403)
    r = (await request(client, "set_roles", {"def": s["def"], "roles": {"Ventilator": None, "Laaddruk doel": "boost_target"}}))
    r = r["request"]
    assert {d["table"] for d in r["check"]["diff"]} == {"Ventilator", "Laaddruk doel"}
    roles = (await approve(client, r["id"]))["result"]["roles"]
    assert roles["Laaddruk doel"] == "boost_target" and "Ventilator" in roles

    # mark_stock of an image imported without a computer: the typed ecu comes with the request
    other = bytearray(s["ecu"].flash)
    _seed(other, bump=3)
    img = await j(await client.post("/api/tune/images", data=form(bytes(other), "ander.bin")))
    await request(client, "mark_stock", {"image": new["id"]}, status=400)                  # an edited image never
    r = (await request(client, "mark_stock", {"image": img["id"], "ecu": {"family": "sim", "serial": "ANDER-1"}}))["request"]
    out = (await approve(client, r["id"]))["result"]["image"]
    assert out["stock"] is True and out["ecu_key"].startswith("sim:") and out["ecu_key"].endswith("ANDER-1")


async def test_refusals_at_request_time(client):
    s = await setup(client)
    egr = {"image": s["stock"], "def": s["def"], "edits": [{"table": "EGR doel", "row": 0, "col": 0, "value": 0,
                                                             "reason": "EGR dicht"}]}
    err = await request(client, "apply", egr, status=403)
    assert "verboden" in err["error"]
    for params in ({"image": s["stock"], "charger_connected": True}, {"image": s["stock"], "serial": SERIAL},
                   {"image": s["stock"], "confirm": True}):
        await request(client, "flash", params, status=400)                                  # T4 parts never from an agent
    await request(client, "plugins", {"enabled": True}, status=403)                         # never requestable
    await request(client, "delete_image", {"image": s["stock"]}, status=403)
    await request(client, "nope", {}, status=400)
    await request(client, "export", {"image": s["stock"]}, status=400, reason="kort")       # a reason is required
    # a torque raise without a typed ceiling is refused when asked (T3)
    s["mgr"]._state["drivetrain_limit_nm"] = None
    raise_ = {"image": s["stock"], "def": s["def"], "profile": "koppel",
              "edits": [{"table": "Koppelbegrenzer", "row": 0, "col": 7, "value": 310.0, "reason": "iets meer koppel"}]}
    await request(client, "apply", raise_, status=403)
    assert (await j(await client.get("/api/tune/requests")))["open"] == 0


async def test_recheck_blocks_when_limits_or_stock_changed(client):
    s = await setup(client)
    pid = await koppel_proposal(client, s)
    r = (await request(client, "apply", {"proposal": pid}))["request"]
    # the human lowers the torque ceiling after the request: approval re-checks and refuses, once and for all
    await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 1, "confirm": True}, headers=ui(client)))
    await approve(client, r["id"], 403)
    st = await j(await client.get(f"/api/tune/requests/{r['id']}"))
    assert st["state"] == "mislukt" and "Hercontrole" in st["error"]
    await approve(client, r["id"], 403)

    # stock changed: an export request made against the old stock image is not executed
    await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 500, "confirm": True}, headers=ui(client)))
    pid = await koppel_proposal(client, s)
    new = (await approve(client, (await request(client, "apply", {"proposal": pid}))["request"]["id"]))["result"]["image"]
    r = (await request(client, "export", {"image": new["id"], "def": s["def"]}))["request"]
    other = bytearray(s["ecu"].flash)
    _seed(other, bump=5)
    img = await j(await client.post("/api/tune/images", data=form(bytes(other), "ander.bin", attach_ident="true"),
                                    headers=ui(client)))
    await j(await client.post(f"/api/tune/images/{img['id']}/stock", json={"confirm": True}, headers=ui(client)))
    err = await approve(client, r["id"], 403)
    st = await j(await client.get(f"/api/tune/requests/{r['id']}"))
    assert st["state"] == "mislukt" and ("stock" in st["error"].lower() or "verschilt" in st["error"]), (err, st["error"])


async def test_expired_and_tampered_requests_are_refused(client, home):
    s = await setup(client)
    r1 = (await request(client, "set_limits", {"drivetrain_limit_nm": 400}))["request"]
    r2 = (await request(client, "set_limits", {"drivetrain_limit_nm": 420}))["request"]
    mgr = s["mgr"]
    real = mgr._clock
    mgr._clock = lambda: real() + 25 * 3600
    st = await j(await client.get(f"/api/tune/requests/{r1['id']}"))
    assert st["state"] == "verlopen"
    await approve(client, r1["id"], 403, drivetrain_limit_nm=400)
    mgr._clock = real
    assert (await j(await client.get("/api/tune/status")))["limits"]["drivetrain_limit_nm"] == 500

    # tampering: the file is changed outside AutoCAN (the agent "edits" its own request): nothing runs
    path = home / "tune" / "requests.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for it in doc["items"]:
        if it["id"] == r2["id"]:
            it["params"]["drivetrain_limit_nm"] = 4999.0
    path.write_text(json.dumps(doc), encoding="utf-8")
    err = await approve(client, r2["id"], 403, drivetrain_limit_nm=4999)
    assert "buiten AutoCAN gewijzigd" in err["error"]
    lst = await j(await client.get("/api/tune/requests"))
    assert lst["trusted"] is False and lst["warning"]
    assert (await j(await client.get("/api/tune/status")))["limits"]["drivetrain_limit_nm"] == 500


async def test_flash_request_runs_only_after_human_serial_and_charger(client):
    s = await setup(client)
    mgr, ecu = s["mgr"], s["ecu"]
    pid = await koppel_proposal(client, s)
    new = (await approve(client, (await request(client, "apply", {"proposal": pid}))["request"]["id"]))["result"]["image"]
    before = bytes(ecu.flash)

    # the agent's own read-only checks: nothing reaches the computer, nothing counts as the human's dry-run
    job = mgr._flash_job()

    def no_bus():
        raise AssertionError("an agent check opened a UDS connection")
    real_factory, job._uds_factory = job._uds_factory, no_bus
    pre = await j(await client.post("/api/tune/checks/preflight", json={"image": new["id"], "def": s["def"]}, headers=AGENT))
    checks = {c["id"]: c["ok"] for c in pre["checks"]}
    assert checks["human"] is False and checks["charger"] is False and checks["backup"] is True and checks["policy"] is True
    dry = await j(await client.post("/api/tune/checks/dry_run", json={"image": new["id"], "def": s["def"]}, headers=AGENT))
    assert dry["ok"] is True and dry["counts_for_flash"] is False and dry["size"] == SIM_FLASH_SIZE
    assert job._dry_runs == {} and mgr._view.get("dry_run_done_for") is None
    job._uds_factory = real_factory
    assert bytes(ecu.flash) == before
    await j(await client.post("/api/tune/flash/start", json={"image": new["id"], "def": s["def"], "serial": SERIAL,
                                                            "charger_connected": True}, headers=AGENT), 403)

    r = (await request(client, "flash", {"image": new["id"], "def": s["def"]}, session=s["session"]))["request"]
    assert r["needs"] == ["confirm", "charger_connected", "serial"]
    await approve(client, r["id"], 403, headers=AGENT, serial=SERIAL, charger_connected=True)
    await approve(client, r["id"], 400, serial=SERIAL)                                     # no charger confirmation
    await approve(client, r["id"], 400, charger_connected=True)                            # no typed serial
    err = await approve(client, r["id"], 403, serial="VERKEERD", charger_connected=True)
    assert any("serienummer" in p for p in err.get("problems", [err["error"]]))
    assert (await j(await client.get(f"/api/tune/requests/{r['id']}")))["state"] == "wacht"   # T4 problem: fix and retry
    assert bytes(ecu.flash) == before

    done = await approve(client, r["id"], serial=SERIAL, charger_connected=True)
    assert done["state"] == "uitgevoerd"
    st = await wait_flash(client)
    assert st["state"] == "done" and st["verify"]["ok"] is True
    img = mgr.store.get(new["id"])
    assert bytes(ecu.flash) == img.data
    await approve(client, r["id"], 403, serial=SERIAL, charger_connected=True)              # one-shot
    steps = (await j(await client.get(f"/api/tune/sessions/{s['session']}")))["steps"]
    assert steps[-1]["kind"] == "applied" and steps[-1]["author"] == "mens"


async def test_request_through_the_agent_door_records_the_token_name(client):
    s = await setup(client)
    svc = client.server.app[SESSION_KEY].agent
    svc.set_level(2)
    tok = svc.create_token("claude-tuner")["token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    res = await j(await client.post("/api/agent/call", json={"tool": "tune_request_action", "args": {
        "kind": "set_limits", "params": {"drivetrain_limit_nm": 480}, "reason": "Uit de fiche van de 8HP: 480 Nm."}},
        headers=hdr))
    assert res["status"] == "uitgevoerd", res
    req = res["data"]["request"]
    assert req["agent"] == "agent:claude-tuner" and req["state"] == "wacht"
    # the agent cannot smuggle a different name or the human's fields through the tool
    bad = await client.post("/api/agent/call", json={"tool": "tune_request_action", "args": {
        "kind": "set_limits", "params": {"drivetrain_limit_nm": 480}, "reason": "Uit de fiche van de 8HP: 480 Nm.",
        "agent": "mens"}}, headers=hdr)
    assert (await bad.json())["status"] == "ongeldig"
    st = await j(await client.post("/api/agent/call", json={"tool": "tune_request_status", "args": {"id": req["id"]}},
                                   headers=hdr))
    assert st["status"] == "uitgevoerd" and st["data"]["state"] == "wacht"
    assert (await approve(client, req["id"], drivetrain_limit_nm=480))["state"] == "uitgevoerd"
    assert s["mgr"].limits_json()["drivetrain_limit_nm"] == 480


async def test_nothing_needs_an_agent(client):
    """No regression: every human path keeps working without any request or agent."""
    s = await setup(client, limit=0)
    await j(await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 500, "confirm": True}, headers=ui(client)))
    p = await j(await client.post("/api/tune/propose", json={"profile": "koppel", "image": s["stock"], "def": s["def"]},
                                  headers=ui(client)))
    body = {"image": s["stock"], "def": s["def"], "profile": "koppel",
            "edits": [{k: e[k] for k in ("table", "row", "col", "value", "reason")} for e in p["editset"]["edits"]]}
    new = (await j(await client.post("/api/tune/apply", json=body, headers=ui(client))))["image"]
    r = await client.get(f"/api/tune/export/{new['id']}?def={s['def']}", headers={"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY]})
    assert r.status == 200 and r.content_type == "application/zip"
    assert (await j(await client.get("/api/tune/requests")))["items"] == []


async def test_agent_name_only_from_loopback_and_mark_stock_replace_refused(client):
    s = await setup(client)
    body = {"kind": "set_limits", "params": {"drivetrain_limit_nm": 480}, "reason": WHY, "agent": "claude"}
    r = await j(await client.post("/api/tune/requests", json=body, headers=AGENT))
    assert r["request"]["agent"] != "agent:claude"                       # a body name without the loopback marker is ignored
    r = await j(await client.post("/api/tune/requests", json=body, headers={**AGENT, "X-Agent-Loopback": "1"}))
    assert r["request"]["agent"] != "agent:claude"                       # a guessed marker is not the per-process secret
    r = await j(await client.post("/api/tune/requests", json=body, headers={**AGENT, "X-Agent-Loopback": LOOPBACK_SECRET}))
    assert r["request"]["agent"] == "agent:claude"
    # replacing an existing, different stock image is never requestable
    other = bytearray(s["ecu"].flash)
    _seed(other, bump=3)
    img = await j(await client.post("/api/tune/images", data=form(bytes(other), "ander.bin")))
    key = s["mgr"].ident.key                                              # the stock image's own ECU key
    ident = s["mgr"].ident
    res = await request(client, "mark_stock", {"image": img["id"], "ecu": {"family": ident.family, "hardware": ident.hardware,
                                                                           "software": ident.software, "serial": ident.serial}},
                        status=400)
    assert key
    assert "stock" in str(res).lower()
