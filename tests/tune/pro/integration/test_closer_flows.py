"""Closer round (2026-12-16, docs/V5.md): flows the audit found missing, through the real app on the simulator.
Signals end to end, agent names in every author field, the simulator checksum plug-in in report/fix/request, axis edits
through the agent editor tools and the human's approval, module keys without case. Nothing touches a real car."""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ai"))
from test_requests import DEF, _seed, approve, client, form, home, j, setup, ui  # noqa: E402,F401

from autocan.server.app import SESSION_KEY  # noqa: E402
from autocan.tune.routes import TUNE_KEY  # noqa: E402


async def agent(c, level: int = 2, name: str = "claude-tuner") -> dict:
    svc = c.server.app[SESSION_KEY].agent
    svc.set_level(level)
    return {"Authorization": f"Bearer {svc.create_token(name)['token']}"}


async def tool(c, hdr, name, args, status="uitgevoerd") -> dict:
    r = await c.post("/api/agent/call", json={"tool": name, "args": args}, headers=hdr)
    res = await r.json()
    assert res["status"] == status, res
    return res


async def scanned(c, deep: bool = False, **opts):
    await j(await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                               "options": opts}))
    job = await j(await c.post("/api/scan", json={"deep": deep}))
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        st = await j(await c.get(f"/api/jobs/{job['id']}"))
        if st["state"] != "running":
            break
        await asyncio.sleep(0.1)
    assert st["state"] == "done", st
    return c.server.app[SESSION_KEY]


# ---- gap 6: record -> analyse -> proposal -> request_confirm -> approve -> confirmed (+ log_dids) ----------------------
async def test_signals_end_to_end_on_the_simulator(client):
    c = client
    s = await scanned(c)
    car = s.conn.adapter.car
    for _ in range(15):                     # skip ignition-on + idle: the recording sees the car pull away and shift
        car.drive.step(1.0)
    real_step = car.drive.step
    # Slow motion (simulation only): at 2 reads/s the polled reference may be up to ~0.3 s old; at full speed the
    # simulated 8-speed shifts move rpm faster than that, which blurs the match the analysis has to find.
    car.drive.step = lambda dt: real_step(dt * 0.3)
    ecm = next(e for e in s.vehicle["ecus"] if e.get("tx_id") == 0x7E0)
    rec = await j(await c.post("/api/tune/pro/discover/record/start", json={
        "ecu": ecm["key"].upper(), "dids": ["F40C"], "per_did_hz": 2, "refs": ["rpm", "speed"], "max_seconds": 60},
        headers=ui(c)))
    assert rec["status"]["started_by"] == "mens"
    await asyncio.sleep(22)                 # 2 reads/s: >= 40 samples, the minimum for any proposal (discover.grade)
    stop = await j(await c.post("/api/tune/pro/discover/record/stop", headers=ui(c)))
    assert stop["status"]["stopped_reason"] == "Opname gestopt door jou."
    trace = json.loads((s.home / "tune" / "pro" / "discover" / "traces" / f"{stop['id']}.json").read_text()) \
        if (s.home / "tune" / "pro" / "discover").exists() else None
    if trace is not None:
        assert sum(v is not None for v in trace["refs"]["rpm"]) >= 10            # the reference signals were polled
    res = await j(await c.post("/api/tune/pro/discover/analyse", json={"trace": stop["id"], "min_samples": 30},
                               headers=ui(c)))
    props = [p for p in res["proposals"] if p["did"] == "F40C" and p["matches"] == "rpm"]
    assert props, res
    pid = props[0]["id"]
    assert props[0]["confidence"] in ("laag", "middel", "hoog") and abs(props[0]["evidence"]["r"]) > 0.95
    hdr = await agent(c)
    req = await tool(c, hdr, "tune_signals_request_confirm", {"id": pid, "name": "toerental_ecm",
                                                              "reason": "F40C volgt het toerental 1 op 1 (r>0,99)."})
    rid = req["data"]["request"]["id"] if "request" in req["data"] else req["data"]["id"]
    assert req["data"]["by"] == "agent:claude-tuner"
    await j(await c.post(f"/api/tune/pro/discover/requests/{rid}/approve",
                         json={"confirm": True, "accept_low": props[0]["confidence"] == "laag"}, headers=ui(c)))
    conf = await j(await c.get("/api/tune/pro/discover/confirmed"))
    assert [i["name"] for i in conf["items"]] == ["toerental_ecm"] and len(conf["log_dids"]) == 1
    read = await tool(c, hdr, "tune_signals_confirmed", {})
    assert read["data"]["items"][0]["name"] == "toerental_ecm"


# ---- gap 11 + gap 10 -------------------------------------------------------------------------------------------------
async def test_agent_cannot_stop_a_human_recording_and_keys_ignore_case(client):
    c = client
    s = await scanned(c, deep=True)
    body = next(e for e in s.vehicle["ecus"] if e.get("tx_id") not in (0x7E0, None) and not s.guard.is_critical_module(e))
    await j(await c.post("/api/tune/pro/discover/record/start", json={
        "ecu": body["key"].swapcase(), "dids": ["F190"], "per_did_hz": 1, "max_seconds": 30}, headers=ui(c)))
    hdr = await agent(c)
    refused = await tool(c, hdr, "tune_signals_record_stop", {}, status="geweigerd")
    assert "mens" in json.dumps(refused)
    st = await tool(c, hdr, "tune_signals_record_status", {})
    assert st["data"]["active"] is True and st["data"]["started_by"] == "mens"
    await j(await c.post("/api/tune/pro/discover/record/stop", headers=ui(c)))
    miss = await j(await c.post("/api/tune/pro/discover/record/start", json={"ecu": "nope", "dids": ["F190"]},
                                headers=ui(c)), 404)
    assert "Bekende modules" in miss["error"]
    # an agent's own recording on a non-critical module: its name is in the stop reason
    await tool(c, hdr, "tune_signals_record_start", {"ecu": body["key"], "dids": ["F190"], "per_did_hz": 1})
    out = await tool(c, hdr, "tune_signals_record_stop", {})
    assert out["data"]["status"]["stopped_reason"] == "Opname gestopt door agent:claude-tuner."
    ecm = next(e for e in s.vehicle["ecus"] if e.get("tx_id") == 0x7E0)
    crit = await tool(c, hdr, "tune_signals_probe", {"ecu": ecm["key"], "dids": ["F40C"]}, status="geweigerd")
    assert "Tunen > Signalen" in json.dumps(crit, ensure_ascii=False)


# ---- gap 4: the token name in every author field ---------------------------------------------------------------------
async def test_agent_token_name_is_the_author_everywhere(client):
    c = client
    s = await setup(c)
    hdr = await agent(c)
    sess = await tool(c, hdr, "tune_session_create", {"goal": "meer koppel boven 4000 tpm"})
    sid = sess["data"]["id"]
    await tool(c, hdr, "tune_session_step", {"id": sid, "kind": "note", "text": "Eerst een stock-log."})
    p = await tool(c, hdr, "tune_propose_edits", {"image": s["stock"], "def": s["def"], "session": sid, "edits": [
        {"table": "Koppelbegrenzer", "row": 4, "col": 7, "value": 380.0, "reason": "boven 4000 tpm iets meer"}]})
    assert p["data"]["editset"]["author"] == "agent:claude-tuner"
    cfg = await tool(c, hdr, "tune_log_config", {"columns": ["rpm", "speed"]})
    assert "claude-tuner" in json.dumps(cfg["data"])
    book = await j(await c.get(f"/api/tune/sessions/{sid}"))
    authors = {st["author"] for st in book["steps"]}
    assert book.get("author", "agent:claude-tuner") == "agent:claude-tuner"
    assert "agent:onbekend" not in authors and "agent:claude-tuner" in authors


# ---- gap 9: the simulator's own checksum plug-in in report, fix request and approval ---------------------------------
async def test_sim_checksum_plugin_reports_and_a_fix_request_is_approved(client):
    c = client
    s = await setup(c)
    hdr = await agent(c)
    ok = await tool(c, hdr, "tune_checksum_report", {"image": s["stock"], "plugin": "sim"})
    assert ok["data"]["ok"] is True and ok["data"]["plugin"] == "sim" and ok["data"]["can_fix"] is True
    bad = bytearray(s["mgr"]._image(s["stock"]).data)
    bad[0x400] ^= 0xFF                                                            # a byte inside a CRC region
    img = (await j(await c.post("/api/tune/images", data=form(bytes(bad), "kapot.bin"))))["id"]
    rep = await tool(c, hdr, "tune_checksum_report", {"image": img, "plugin": "sim"})
    assert rep["data"]["ok"] is False and any(not ch["ok"] for ch in rep["data"]["checks"])
    req = await tool(c, hdr, "tune_request_action", {"kind": "checksum_fix", "params": {"image": img, "plugin": "sim"},
                                                     "reason": "De CRC van het gebied klopt niet meer."})
    rid = req["data"]["request"]["id"]
    done = await approve(c, rid)
    assert done["state"] == "uitgevoerd"
    new = done["result"]["image"]["id"]
    after = await j(await c.post("/api/tune/checksums/report", json={"image": new, "plugin": "sim"}))
    assert after["ok"] is True and new != img
    assert s["mgr"]._image(img).data == bytes(bad)                               # the original stays as it was


# ---- gap 3 + gap 7: axis edit through the agent's editor tools, applied only after the human confirms the axis -------
AXIS_DEF = {**DEF, "name": "sim-as", "tables": [
    {**DEF["tables"][0], "x_axis": {"name": "Toerental", "unit": "rpm", "address": "0x080", "count": 8, "dtype": "u16"}},
    *DEF["tables"][1:]]}


async def test_agent_editor_tools_and_axis_request_need_the_humans_axis_confirmation(client, monkeypatch):
    import test_requests as tr
    c = client
    rpm = [1000, 1500, 2000, 2500, 3000, 4000, 5000, 6000]
    orig = tr._seed

    def seed_with_axis(flash, bump=0):            # the ECU's flash carries the rpm axis, so the backup (= stock) has it
        for i, v in enumerate(rpm):
            flash[0x80 + 2 * i:0x82 + 2 * i] = v.to_bytes(2, "big")
        orig(flash, bump)
    monkeypatch.setattr(tr, "_seed", seed_with_axis)
    s = await setup(c)
    m = s["mgr"]
    stock = m._image(s["stock"])
    d = await j(await c.post("/api/tune/defs", data=form(json.dumps(AXIS_DEF).encode(), "sim-as.json")))
    hdr = await agent(c)
    sess = (await tool(c, hdr, "tune_editor_start", {"image": stock.id, "def": d["id"], "tables": ["Koppelbegrenzer"]}))["data"]
    await tool(c, hdr, "tune_editor_op", {"id": sess["id"], "table": "Koppelbegrenzer", "op": "add_pct",
                                          "sel": {"r0": 4, "c0": 7, "r1": 4, "c1": 7}, "params": {"value": 2}})
    await tool(c, hdr, "tune_editor_axis", {"id": sess["id"], "table": "Koppelbegrenzer", "axis": "x", "index": 7,
                                            "value": 6800})
    es = (await tool(c, hdr, "tune_editor_editset", {"id": sess["id"]}))["data"]
    assert es["count"] == 1 and es["axis_count"] == 1
    prop = (await tool(c, hdr, "tune_editor_propose", {"id": sess["id"], "reason": "laatste punt verder uit",
                                                      "profile": "koppel"}))["data"]
    assert prop["axis_needs_confirm"] is True and prop["editset"]["author"] == "agent:claude-tuner"
    req = (await tool(c, hdr, "tune_request_action", {"kind": "apply", "params": {"proposal": prop["proposal"]["id"]},
                                                      "reason": "As tot 6800 tpm, daarna een log."}))["data"]["request"]
    assert req["needs"] == ["confirm", "confirm_axis"]
    await approve(c, req["id"], status=400)                                      # confirm alone is not enough
    done = await approve(c, req["id"], confirm_axis=True)
    assert done["state"] == "uitgevoerd"
    new = m._image(done["result"]["image"]["id"])
    assert int.from_bytes(new.data[0x8E:0x90], "big") == 6800
