"""Fixer round for the v4.1 AI loop: poller hand-back, quiet bus before writes, honest 'old' values, applied proposals,
lost-row count, signed recipes, CSV errors, no half-saved steps. Nothing here touches a real car."""
from __future__ import annotations

import asyncio
import json

import pytest

from autocan.functions.learn import LearnStore
from autocan.session.errors import BadRequest
from autocan.tune.datalog import TuneLogger
from autocan.tune.logimport import parse_csv
from autocan.tune.datalog import DatalogError
from autocan.tune.routes import TUNE_KEY
from autocan.server.app import SESSION_KEY

from test_ai_routes import AGENT, _setup_images, client, connect, home, j, ui  # noqa: F401

DID_CFG = {"columns": ["rpm"], "hz": 10, "dids": [{"name": "atf", "address": "7E1", "did": "1A2B", "expression": "A-40"}]}


async def test_log_that_ends_by_itself_gives_the_poller_back(client):
    await connect(client)
    mgr = client.server.app[TUNE_KEY]
    poller = client.server.app[SESSION_KEY].vehicles.poller
    await j(await client.post("/api/tune/logs/config", json=DID_CFG, headers=AGENT))
    await j(await client.post("/api/tune/logs/start", json={"name": "a"}, headers=AGENT))
    assert poller.running is True and mgr._poll_restore is not None
    mgr._logger._finish("vol")                          # the log ends by itself (MAX_ROWS), no stop_log
    await asyncio.sleep(0.2)
    assert poller.running is False and mgr._poll_restore is None


async def test_second_log_keeps_the_original_poller_selection(client):
    await connect(client)
    mgr = client.server.app[TUNE_KEY]
    await j(await client.post("/api/tune/logs/config", json=DID_CFG, headers=AGENT))
    await j(await client.post("/api/tune/logs/start", json={"name": "a"}, headers=AGENT))
    first = mgr._poll_restore
    assert first == {"was_running": False, "cmds": []}
    # simulate a lost hand-back: the hook did not run, the DIDs are still polled
    mgr._logger.on_finish = None
    mgr._logger._finish("onderbroken")
    assert mgr._poll_restore is first
    await j(await client.post("/api/tune/logs/start", json={"name": "b"}, headers=AGENT))
    assert mgr._poll_restore == {"was_running": False, "cmds": []}      # not the polluted list
    await j(await client.post("/api/tune/logs/stop", json={}, headers=AGENT))
    assert client.server.app[SESSION_KEY].vehicles.poller.running is False


async def test_quiet_for_write_stops_log_and_polling(client):
    await connect(client)
    mgr = client.server.app[TUNE_KEY]
    poller = client.server.app[SESSION_KEY].vehicles.poller
    await j(await client.post("/api/tune/logs/config", json=DID_CFG, headers=AGENT))
    await j(await client.post("/api/tune/logs/start", json={"name": "a"}, headers=AGENT))
    assert mgr._reading_active() is True
    await mgr._quiet_for_write()
    assert mgr._logger.active is False and poller.running is False and mgr._reading_active() is False


def test_lost_count_ignores_rows_of_earlier_logs(tmp_path):
    class Bus:
        def fresh(self, key, age, now=None):
            return 1.0
    lg = TuneLogger(Bus(), tmp_path, clock=lambda: 0.0)
    for n in (1, 2):
        lg.start(f"l{n}", 10, auto=False, columns=["rpm"])
        for i in range(5):
            lg.sample(now=0.1 * (i + 1))
        r = lg.live_read(0)
        assert r["lost"] == 0 and len(r["rows"]) == 5, n
        lg.stop()


async def test_apply_marks_proposal_and_old_comes_from_the_edited_image(client):
    img, def_id = await _setup_images(client)
    mgr = client.server.app[TUNE_KEY]
    edits = [{"table": "Koppelbegrenzer", "row": 0, "col": 0, "value": 290.0, "reason": "kleine stap"}]
    p1 = await j(await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "edits": edits},
                                   headers=AGENT))
    pid = p1["proposal"]["id"]
    out = await j(await client.post("/api/tune/apply", json={"image": img, "def": def_id, "edits": edits, "proposal": pid, "profile": "levensduur"},
                                    headers=ui(client)))
    new_id = out["image"]["id"]
    item = (await j(await client.get("/api/tune/proposals", headers=AGENT)))["items"][0]
    assert item["applied_image"] == new_id
    r = await client.post("/api/tune/apply", json={"image": img, "def": def_id, "edits": edits, "proposal": pid, "profile": "levensduur"},
                          headers=ui(client))
    assert r.status == 400 and "al toegepast" in (await r.json())["error"]
    r = await client.post("/api/tune/apply", json={"image": img, "def": def_id, "edits": edits, "proposal": "nope", "profile": "levensduur"},
                          headers=ui(client))
    assert r.status == 404
    assert len((await j(await client.get("/api/tune/images")))["items"]) == 2          # nothing extra was made
    # applied state survives a restart
    from autocan.tune.manager import TuneManager
    assert TuneManager(None, home=mgr.home).proposals[0]["applied_image"] == new_id
    # a new proposal on the EDITED image: 'old' is what that image holds, stock shown separately
    edits2 = [{"table": "Koppelbegrenzer", "row": 0, "col": 0, "value": 295.0, "reason": "nog een stap"}]
    p2 = await j(await client.post("/api/tune/edits/propose", json={"image": new_id, "def": def_id, "edits": edits2},
                                   headers=AGENT))
    e = p2["editset"]["edits"][0]
    assert e["old"] == 290.0 and e["stock_old"] == 300.0
    brief = next(x for x in (await j(await client.get("/api/tune/proposals", headers=AGENT)))["items"]
                 if x["id"] == p2["proposal"]["id"])
    assert brief["image"] == new_id and brief["stock"] == img and brief["applied_image"] is None
    # on the stock itself there is no separate stock value
    assert "stock_old" not in p1["editset"]["edits"][0]


async def test_full_session_refuses_before_storing(client):
    img, def_id = await _setup_images(client)
    mgr = client.server.app[TUNE_KEY]
    s = await j(await client.post("/api/tune/sessions", json={"goal": "test"}, headers=AGENT))
    import autocan.tune.sessions as ses
    old = ses.MAX_STEPS
    ses.MAX_STEPS = 0
    try:
        r = await client.post("/api/tune/edits/propose", json={"image": img, "def": def_id, "session": s["id"], "edits": [
            {"table": "Ventilator", "row": 0, "col": 1, "value": 93, "reason": "t"}]}, headers=AGENT)
        assert r.status == 400 and mgr.proposals == []
        r = await client.post("/api/tune/logs/import", json={"csv": "t,rpm\n0,1\n1,2\n2,3\n", "session": s["id"]},
                              headers=AGENT)
        assert r.status == 400
        assert not list((mgr.home / "tune" / "logs").glob("*import*")) if (mgr.home / "tune" / "logs").exists() else True
    finally:
        ses.MAX_STEPS = old


async def test_agent_notes_and_config_are_marked_agent(client):
    await connect(client)
    cfg = await j(await client.post("/api/tune/logs/config", json={"columns": ["rpm"]}, headers=AGENT))
    assert str(cfg.get("by", "")).startswith("agent:")


async def test_human_reimport_replaces_previous_import(client):
    csv = "t,Engine RPM (rpm)\n0,1000\n1,1100\n2,1200\n"
    a = await j(await client.post("/api/tune/logs/import", json={"csv": csv, "name": "x"}, headers=ui(client)))
    b = await j(await client.post("/api/tune/logs/import", json={"csv": csv, "name": "x", "replace": a["id"]},
                                  headers=ui(client)))
    ids = [x["id"] for x in (await j(await client.get("/api/tune/logs")))["items"]]
    assert b["id"] in ids and a["id"] not in ids
    # an agent cannot delete anything this way
    c = await j(await client.post("/api/tune/logs/import", json={"csv": csv, "name": "x", "replace": b["id"]}, headers=AGENT))
    ids = [x["id"] for x in (await j(await client.get("/api/tune/logs")))["items"]]
    assert b["id"] in ids and c["id"] in ids


def test_oversized_csv_field_is_a_clean_error():
    with pytest.raises(DatalogError, match="CSV"):
        parse_csv("t,x\n0," + "9" * 200_000 + "\n1,2\n2,3\n")


# ---- learned recipes ----
VIN = "ZAR12345678901234"
B = "00 11 22 33 44 55 66 77 88 99"
A = "00 11 22 33 44 55 66 77 88 98"


def _store(tmp_path):
    return LearnStore(tmp_path, clock=lambda: 1_800_000_000.0, vin=lambda: VIN)


def test_recipe_edited_outside_autocan_is_not_confirmed(tmp_path):
    st = _store(tmp_path)
    rid = st.store({"name": "Testinstelling aan", "before": B, "after": A}, human=True)["recipe"]["id"]
    assert st.get(rid)["human_confirmed"] is True and "mac" not in st.get(rid)
    p = tmp_path / "functions" / "learned" / f"{rid}.json"
    raw = json.loads(p.read_text())
    assert "mac" in raw
    raw["note"] = "aangepast"
    p.write_text(json.dumps(raw))
    got = st.get(rid)
    assert got["human_confirmed"] is False and got["status"] == "concept" and "handtekening" in got["warning_nl"]
    raw.pop("mac")
    raw["human_confirmed"], raw["status"] = True, "bevestigd door de eigenaar"
    p.write_text(json.dumps(raw))
    assert st.get(rid)["human_confirmed"] is False
    # an unsigned 'confirmed' file does not shield itself from being replaced by a concept, and a corrupt one is replaced
    p.write_text("{kapot")
    assert st.store({"name": "Testinstelling aan", "before": B, "after": A})["stored"] is True


def test_imported_recipe_has_no_byte_number(tmp_path):
    st = _store(tmp_path)
    rid = st.store({"name": "Testinstelling aan", "before": B, "after": A}, human=True)["recipe"]["id"]
    exp = st.export([rid])
    other = _store(tmp_path / "ander")
    other.import_json(exp, human=True)
    rec = other.list()["recipes"][0] if "recipes" in other.list() else other.list()["items"][0]
    assert all(c["byte_no"] is None for c in rec["changes"]) and rec["changes"][0]["index0"] == 9
