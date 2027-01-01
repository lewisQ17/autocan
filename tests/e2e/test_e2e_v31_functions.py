"""Function toggling end to end on the simulator: recipe bits, block search, human confirmation, both directions, restore,
and every refusal the safety rules demand. Simulator only; nothing here has touched a real car."""
from __future__ import annotations

import time

from autocan.functions.routes import FUNCTIONS_KEY
from v2_helpers import car_of, connect, sess, ui_headers, wait_job
from test_e2e_v3 import agent_token, call, set_level

FN = "alfa_mirror_autofold"       # byte 146, bit 5: a comfort recipe, not safety relevant


async def jok(resp):
    body = await resp.json()
    assert resp.status == 200, body
    return body


def hold_contact(car) -> None:
    """Ignition on, engine off, standing still: what the checklist asks for."""
    car.drive._phase_idx = -1
    car.drive._phase_t = -1e9
    car.state.speed_kmh = 0.0
    car.state.rpm = 0.0


async def _scan(client) -> dict:
    job = await jok(await client.post("/api/scan", json={"deep": True}))
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    return await jok(await client.get("/api/vehicle"))


def _ecu(v: dict, part: str) -> dict:
    return next(e for e in v["ecus"] if part.upper() in (e["name"] or "").upper())


async def _find(client, car) -> dict:
    """The one-tap search; a narrow range only keeps the test fast (the default range is 0100..EFFF)."""
    job = await jok(await client.post("/api/functions/scan", json={"from": car.proxi_did - 2, "to": car.proxi_did + 2}))
    job = await wait_job(client, job["id"])
    assert job["state"] == "done" and job["kind"] == "functions_scan", job
    return job["result"]


async def _confirm(client, block: dict, **extra):
    return await client.post("/api/functions/block/confirm", headers=ui_headers(client),
                             json={"ecu": block["ecu"], "did": block["did"], "confirm": True, **extra})


async def _ready(client, **options):
    await connect(client, proxi=True, **options)
    car = car_of(client)
    hold_contact(car)
    v = await _scan(client)
    await jok(await client.post("/api/vehicle/profile", json={"model": "Giulia"}))    # what the person picks; the VIN does not say
    return car, v


async def _item(client, fid: str = FN) -> dict:
    return next(i for i in (await jok(await client.get("/api/functions", headers=ui_headers(client))))["items"] if i["id"] == fid)


def _byte(car) -> int:
    return car.proxi[146]


# ---- the whole flow ---------------------------------------------------------------------------------------------------------
async def test_flow_off_scan_confirm_on_verified_restore_off(client):
    car, _v = await _ready(client, sgw="bypass")
    car.proxi[146] &= 0xDF                                    # function off in the block
    before = bytes(car.proxi)
    hdr = ui_headers(client)
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})

    item = await _item(client)
    assert item["state"] == "onbekend" and item["can_apply"] == "ja" and item["apply"]["stage"] == "zoek_blok"
    assert item["apply"]["button"] is False and "Zoek" in item["apply"]["why_not_nl"]

    # the scan finds the block, reads it, and says why; states are shown but still a guess
    res = await _find(client, car)
    assert res["state"] == "gevonden" and res["block"]["did"] == car.proxi_did and res["block"]["base"] == 0
    assert any("OUTPUT-SIT" in r for r in res["block"]["reasons_nl"])
    item = await _item(client)
    assert item["state"] == "uit" and "nog niet door jou bevestigd" in item["how_known"]
    assert item["apply"]["stage"] == "bevestig_blok" and item["apply"]["button"] is False

    # nothing can be written before a human confirmed; an agent cannot confirm
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=hdr)
    assert r.status == 403 and "Zoek mijn instellingen" in (await r.json())["error"]
    assert (await client.post("/api/functions/block/confirm", json={"ecu": res["block"]["ecu"], "did": res["block"]["did"], "confirm": True})).status == 403
    conf = await jok(await _confirm(client, res["block"]))
    assert conf["state"] == "bevestigd" and conf["block"]["base_source"] == "output_sit"
    item = await _item(client)
    assert item["apply"]["stage"] == "klaar" and item["apply"]["button"] is True

    # checklist: everything in plain words, with the Security Gateway state
    pre = await jok(await client.get(f"/api/functions/{FN}/preflight?want=aan", headers=ui_headers(client)))
    keys = {c["key"]: c for c in pre["checks"]}
    assert {"schrijven", "sgw", "stil", "motor", "contact", "lader", "blok"} <= set(keys) and pre["ok"] is True
    assert keys["sgw"]["state"] == "ok" and "bypass" in keys["sgw"]["detail_nl"]

    # on
    plan = await jok(await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=hdr))
    assert plan["mode"] == "autocan" and plan["plan"]["diff"][0]["byte"] == 146 and plan["after_steps"]
    assert car.proxi_writes == []
    res = await jok(await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True, "charger_connected": True}, headers=hdr))
    assert res["ok"] is True and res["verified"] is True and res["backup"]
    assert _byte(car) & 0x20 == 0x20 and len(car.proxi_writes) == 1
    item = await _item(client)
    assert item["state"] == "aan" and "uit het blok dat jij bevestigde" in item["how_known"]

    # one tap back: the backup restores the exact bytes, and the state follows
    res2 = await jok(await client.post(f"/api/coding/backups/{res['backup']}/restore", json={"confirm": True, "charger_connected": True}, headers=hdr))
    assert res2["ok"] is True and res2["verified"] is True and bytes(car.proxi) == before
    item = await _item(client)
    assert item["state"] == "uit"

    # and off, the other direction, through a plan
    await jok(await client.post("/api/coding/apply", json={"plan_id": (await jok(await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=hdr)))["plan_id"], "confirm": True, "charger_connected": True}, headers=hdr))
    assert (await _item(client))["state"] == "aan"
    off = await jok(await client.post(f"/api/functions/{FN}/plan", json={"want": "uit"}, headers=hdr))
    r = await jok(await client.post("/api/coding/apply", json={"plan_id": off["plan_id"], "confirm": True, "charger_connected": True}, headers=hdr))
    assert r["verified"] is True and _byte(car) & 0x20 == 0
    # the whole time, one byte changed only inside the mask
    for i, (a, b) in enumerate(zip(before, bytes(car.proxi))):
        assert a == b or i == 146


async def test_after_wipe_is_inverted_as_the_source_says(client):
    car, _v = await _ready(client, sgw="bypass")
    car.proxi[126] |= 0x20                                    # bit 5 set = uit for this recipe
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    res = await _find(client, car)
    await jok(await _confirm(client, res["block"]))
    assert (await _item(client, "alfa_after_wipe"))["state"] == "uit"
    hdr = ui_headers(client)
    plan = await jok(await client.post("/api/functions/alfa_after_wipe/plan", json={"want": "aan"}, headers=hdr))
    await jok(await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True, "charger_connected": True}, headers=hdr))
    assert car.proxi[126] & 0x20 == 0                          # aan = bit 5 cleared
    assert (await _item(client, "alfa_after_wipe"))["state"] == "aan"


# ---- refusals with a Dutch reason -------------------------------------------------------------------------------------------
async def test_refused_under_security_gateway(client):
    car, _v = await _ready(client, sgw="present")
    await client.put("/api/settings", json={"allow_write": True})
    res = await _find(client, car)                               # reading is allowed even then
    await jok(await _confirm(client, res["block"]))
    item = await _item(client)
    assert item["apply"]["stage"] == "sgw" and item["apply"]["button"] is False
    assert any("security gateway" in n.lower() for n in item["apply"]["needs_nl"])
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=ui_headers(client))
    err = (await r.json())["error"]
    assert r.status == 403 and "Security Gateway" in err and "aanmelding" in err.lower()
    assert car.proxi_writes == []


async def test_refused_without_allow_write(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"sgw": "bypass"})
    res = await _find(client, car)
    await jok(await _confirm(client, res["block"]))
    pre = await jok(await client.get(f"/api/functions/{FN}/preflight", headers=ui_headers(client)))
    assert next(c for c in pre["checks"] if c["key"] == "schrijven")["state"] == "nee" and pre["ok"] is False
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=ui_headers(client))
    assert r.status == 403 and "Schrijven staat uit" in (await r.json())["error"]
    assert car.proxi_writes == []


async def _no_refresh(*_a, **_k):
    return None


async def test_refused_with_unknown_speed(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    res = await _find(client, car)
    await jok(await _confirm(client, res["block"]))
    s = sess(client)
    plan = await jok(await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=ui_headers(client)))
    # speed goes unknown between plan and apply: the guard refuses at the moment it matters
    s._refresh_safety_signals = _no_refresh
    s.bus.clear()
    r = await client.post("/api/coding/apply", json={"plan_id": plan["plan_id"], "confirm": True, "charger_connected": True}, headers=ui_headers(client))
    assert r.status == 403 and "snelheid is niet gekend" in (await r.json())["error"]
    # and at plan time too
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=ui_headers(client))
    assert r.status == 403 and "snelheid is niet gekend" in (await r.json())["error"]
    assert car.proxi_writes == []


async def test_refused_while_engine_runs(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    res = await _find(client, car)
    await jok(await _confirm(client, res["block"]))
    s = sess(client)
    mgr = client.server.app[FUNCTIONS_KEY]
    mgr._refresh = _no_refresh                                 # the sim's engine stays off in this test: state a running one
    s.bus.publish("speed", 0.0, "km/u", "obd", "", time.time())
    s.bus.publish("rpm", 2200.0, "tpm", "obd", "", time.time())
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=ui_headers(client))
    assert r.status == 403 and "motor uit" in (await r.json())["error"].lower()
    assert car.proxi_writes == []


async def test_refused_on_engine_module(client):
    car, v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    ecm = _ecu(v, "motor")["key"]
    r = await _confirm(client, {"ecu": ecm, "did": car.proxi_did})
    assert r.status == 403 and "alleen-lezen" in (await r.json())["error"]
    # even with a confirmed block, a plan cannot be pointed at another module
    res = await _find(client, car)
    await jok(await _confirm(client, res["block"]))
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan", "ecu": ecm}, headers=ui_headers(client))
    assert r.status == 403 and "bevestigde" in (await r.json())["error"]
    assert car.proxi_writes == []


async def test_refused_with_unproven_index_base_then_the_human_chooses(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    car.proxi[12:22] = b"\x11" * 10                              # no OUTPUT-SIT anchor: byte 88 alone does not prove the numbering
    res = await _find(client, car)
    # still found (length, byte 88), but no anchor: the human must choose the numbering
    block = res["block"]
    assert block is not None and block["base_source"] is None and block["needs_base_choice"] is True
    conf = await jok(await _confirm(client, block))
    assert conf["block"]["base"] is None
    item = await _item(client)
    assert item["apply"]["stage"] == "nummering" and item["apply"]["button"] is False
    r = await client.post(f"/api/functions/{FN}/plan", json={"want": "aan"}, headers=ui_headers(client))
    assert r.status == 403 and "niet bewezen" in (await r.json())["error"]
    assert car.proxi_writes == []
    # now the human says it
    conf = await jok(await _confirm(client, block, index_base=0))
    assert conf["block"]["base"] == 0 and conf["block"]["base_source"] == "mens"
    item = await _item(client)
    assert item["apply"]["button"] is True


async def test_anchor_at_another_place_is_no_proof_and_conflict_is_refused(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    res = await _find(client, car)
    r = await _confirm(client, res["block"], index_base=1)         # anchor says 0, human says 1: refused
    assert r.status == 403 and "OUTPUT-SIT" in (await r.json())["error"]


async def test_body_computer_only(client):
    car, v = await _ready(client, sgw="bypass")
    s = sess(client)
    s.vehicle = {**s.vehicle, "ecus": [e for e in v["ecus"] if "BODY" not in (e["name"] or "").upper()]}    # no body computer known
    r = await client.post("/api/functions/scan", json={"from": car.proxi_did - 1, "to": car.proxi_did + 1})
    job = await wait_job(client, (await r.json())["id"])
    # the job runs the deep scan to find it (one tap), then still only scans that one module
    assert job["state"] == "done" and job["result"]["block"]["ecu_name"] == _ecu(v, "bodycomputer")["name"]


async def test_scan_is_read_only(client):
    car, _v = await _ready(client, sgw="bypass")
    await _find(client, car)
    assert car.proxi_writes == [] and bytes(car.proxi) == bytes(car.proxi_original)


# ---- agents ----------------------------------------------------------------------------------------------------------------
async def test_agent_level_4_can_toggle_a_comfort_recipe_on_the_human_confirmed_block(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    res = await _find(client, car)
    block = res["block"]
    _token, bearer = await agent_token(client)
    await jok(await client.put("/api/agent/level", json={"level": 4, "share_vin": True}, headers=ui_headers(client)))  # backup ids contain the VIN

    # no human confirmation yet: refused
    st, body = await call(client, bearer, "plan_function", {"id": FN, "want": "aan"})
    assert st == 403 and "Zoek mijn instellingen" in str(body)

    # a confirmation cannot come from an agent
    r = await client.post("/api/functions/block/confirm", json={"ecu": block["ecu"], "did": block["did"], "confirm": True}, headers=bearer)
    assert r.status == 403

    await jok(await _confirm(client, block))
    # the agent cannot choose the numbering or point at another module
    st, body = await call(client, bearer, "plan_function", {"id": FN, "want": "aan", "index_base": 1})
    assert st == 403
    st, body = await call(client, bearer, "plan_function", {"id": FN, "want": "aan"})
    assert st == 200 and body["data"]["mode"] == "autocan", body
    plan_id = body["data"]["plan_id"]
    # the voltage rule stays strict for an agent: a charger cannot be claimed
    sess(client).bus.publish("ecu_voltage", 12.8, "V", "obd", "", time.time())
    st, body = await call(client, bearer, "apply_coding", {"plan_id": plan_id, "confirm": True})
    assert st == 200, body
    assert body["data"]["verified"] is True and car.proxi[146] & 0x20 == 0x20
    backup = body["data"]["backup"]

    # agent can restore this recipe byte, and the block returns
    st, body = await call(client, bearer, "restore_coding_backup", {"id": backup, "confirm": True})
    assert st == 200, body
    assert body["data"]["ok"] is True and bytes(car.proxi) == bytes(car.proxi_original)


async def test_agent_never_gets_safety_item_or_catalog_byte(client):
    car, _v = await _ready(client, sgw="bypass")
    await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    res = await _find(client, car)
    await jok(await _confirm(client, res["block"]))
    _token, bearer = await agent_token(client)
    await set_level(client, 4)
    st, body = await call(client, bearer, "plan_function", {"id": "alfa_filepiloot", "want": "aan"})
    assert st == 403 and "agent" in str(body).lower()
    st, _body = await call(client, bearer, "plan_coding", {"ecu": res["block"]["ecu"], "did": f"{car.proxi_did:04x}", "changes": [{"byte": 146, "or": 0x20}]})
    assert st == 403                                    # raw coding stays catalog-only and closed for agents
    assert car.proxi_writes == []
