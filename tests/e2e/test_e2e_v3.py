"""AutoCAN v3 end to end on the simulator: every module wired together through the real HTTP app.

Nothing here touched a real car. The proxi block below is FABRICATED (labelled TEST FIXTURE); the simulator's values are invented.
"""
from __future__ import annotations

import asyncio
import io
import json
import zipfile

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import make_app
from autocan.sim import VirtualCar
from autocan.sim.bus import SimBus
from autocan.sim.elm_emulator import ElmEmulator
from v2_helpers import car_of, connect, hold, sess, ui_headers, wait_for, wait_job


async def jok(r, status: int = 200):
    body = await r.json()
    assert r.status == status, body
    return body


async def scan(client, deep: bool = True) -> dict:
    job = await jok(await client.post("/api/scan", json={"deep": deep}))
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    return await (await client.get("/api/vehicle")).json()


# ---- profile + probe -> manufacturer values -------------------------------------------------------------------------------
async def test_profile_and_probe_give_manufacturer_values_on_the_signal_bus(client):
    await connect(client, v3=True)
    await scan(client)
    prof = await jok(await client.get("/api/vehicle/profile"))
    assert prof["make"] == "Alfa Romeo"
    assert [s["kind"] for s in prof["source_chain"]] == ["model_engine", "obdb_model", "obdb_make", "sae"]
    # before probing nothing claims to be available
    before = await jok(await client.get("/api/vehicle/values?limit=5000"))
    assert before["total"] > 0 and all(i["available"] is not True and i["value"] is None for i in before["items"])

    own = [i["key"] for i in before["items"] if i["source"] != "obdb:Alfa-Romeo"]       # the model's own lists; the make list has over a thousand more
    job = await jok(await client.post("/api/vehicle/probe", json={"keys": own}))
    assert job["kind"] == "probe"
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    values = await jok(await client.get("/api/vehicle/values?available=1&limit=5000"))
    keys = {i["key"] for i in values["items"]}
    assert "mfr.giulia_atf_t" in keys and len(keys) >= 10
    # a value that answered is never called verified: nobody has checked the formula on a real car
    assert not any(i["confidence"] == "verified" for i in values["items"])

    await jok(await client.post("/api/vehicle/poll", json={"keys": ["mfr.giulia_atf_t"]}))
    sig = await wait_for(lambda: sess(client).bus.get("mfr.giulia_atf_t"), 10.0, "fabrikantwaarde op de SignalBus")
    assert sig.source == "mfr" and isinstance(sig.value, (int, float))
    fetched = await jok(await client.get("/api/signals"))
    assert "mfr.giulia_atf_t" in fetched["values"]
    await jok(await client.delete("/api/vehicle/poll"))
    await asyncio.sleep(0.1)
    assert not sess(client).vehicles.poller.running


# ---- automatic decoding + monitor -------------------------------------------------------------------------------------------
async def test_auto_decode_runs_with_the_monitor_and_labels_speed_and_rpm(client):
    await connect(client, v3=True)
    s = sess(client)
    assert (await jok(await client.get("/api/decode/status")))["running"] is False
    await jok(await client.post("/api/monitor/start", json={}))
    assert (await jok(await client.get("/api/decode/status")))["running"] is True
    await wait_for(lambda: "decode" in s._polls and s.live.running, 5.0, "referentiewaarden voor het ontcijferen")

    async def speed_found():
        msgs = await jok(await client.get("/api/decode/messages"))
        return any(f.get("matched_signal") == "speed" for m in msgs["items"] for f in m["fields"])
    await wait_for(speed_found, 90.0, "snelheidsveld gevonden door correlatie")
    summary = await jok(await client.get("/api/decode/summary"))
    assert "snelheid" in summary["can_read"] and "toerental" in summary["can_read"], summary["can_read"]
    assert summary["known"] + summary["found"] > 0 and summary["total"] >= summary["known"] + summary["found"]

    await jok(await client.post("/api/monitor/stop", json={}))
    assert (await jok(await client.get("/api/decode/status")))["running"] is False
    await wait_for(lambda: "decode" not in s._polls, 5.0, "referentie-polling stopt met de monitor")


async def test_new_connection_forgets_what_was_decoded_on_the_previous_car(client):
    await connect(client, v3=True)
    await jok(await client.post("/api/monitor/start", json={}))
    await wait_for(lambda: sess(client).decode.status()["ids"] > 0, 8.0, "berichten gezien")
    await jok(await client.post("/api/disconnect", json={}))
    await connect(client, v3=True)
    st = await jok(await client.get("/api/decode/status"))
    assert st["ids"] == 0 and st["running"] is False


# ---- changed feed -> action -> guard ---------------------------------------------------------------------------------------
async def press_and_capture_action(client, name: str = "spiegels_omlaag") -> dict:
    car = car_of(client)
    hold(car, "stand")
    await jok(await client.post("/api/monitor/start", json={}))
    await asyncio.sleep(6.5)            # the first seconds of a message are not news (decode/engine.py)

    async def press_seen():
        car.body.press_mirror("links", "omlaag", 0.45)
        await asyncio.sleep(0.5)
        changed = await jok(await client.get("/api/decode/changed"))
        return [c for c in changed["items"] if c["bus"] == 1 and c["id"] == 960]
    seen = await wait_for(press_seen, 20.0, "spiegelknop in de lijst met veranderingen")
    assert seen[0]["desc"]
    item = await client.post("/api/decode/action", json={"bus": 1, "id": 960, "name": name, "window_s": 2.0})
    res = await jok(item)
    assert res["test_nodig"] is True and res["action"]["kind"] == "actie" and res["action"]["tested"] is False
    return res["action"]


async def test_seen_change_becomes_an_action_that_must_pass_the_guard_and_a_human(client):
    await connect(client, v3=True)
    action = await press_and_capture_action(client)
    car = car_of(client)
    hdr = ui_headers(client)
    url = f"/api/learned/{action['id']}/test"
    await jok(await client.post(url, json={"confirm": True}), 403)       # no UI token: an agent or script cannot test it
    await jok(await client.post(url, json={"confirm": True}, headers=hdr), 403)          # allow_send is still off
    await client.put("/api/settings", json={"allow_send": True})
    await jok(await client.post(url, json={"confirm": False}, headers=hdr), 403)         # a human must confirm
    moved_before = list(car.body.mirror_target["L"])
    done = await jok(await client.post(url, json={"confirm": True}, headers=hdr))
    assert done["tested"] is True and car.body.mirror_target["L"] != moved_before


# ---- library -----------------------------------------------------------------------------------------------------------------
async def test_library_script_installs_off_and_runs_when_a_human_enables_it(client):
    await connect(client, alles=True)
    library = await jok(await client.get("/api/scripts/library"))
    assert len(library["items"]) >= 40
    candidate = next(i for i in library["items"] if i["compatible"] == "ja" and not i["needs_actions"])
    installed = await jok(await client.post(f"/api/scripts/library/{candidate['id']}/install", json={}))
    sid = installed["script"]["id"]
    script = await jok(await client.get(f"/api/scripts/{sid}"))
    assert script["enabled"] is False
    dry = await jok(await client.post(f"/api/scripts/{sid}/dry-run", json={}))
    assert "fouten" not in dry or not dry["fouten"]
    await jok(await client.post(f"/api/scripts/{sid}/enable", json={}))
    await wait_for(lambda: sess(client).scripts.status()["running"] and sid in sess(client).scripts.status()["enabled"], 5.0, "script draait")
    listed = await jok(await client.get("/api/scripts"))
    assert next(i for i in listed["items"] if i["id"] == sid)["running"] is True
    await jok(await client.post(f"/api/scripts/{sid}/disable", json={}))


# ---- agent door --------------------------------------------------------------------------------------------------------------
SCRIPT = 'script "Koud"\nals koelvloeistof < 60\n  melding "Rustig aan"\n'


async def agent_token(client) -> tuple[str, dict]:
    created = await jok(await client.post("/api/agent/tokens", json={"name": "test"}, headers=ui_headers(client)))
    return created["token"], {"Authorization": f"Bearer {created['token']}"}


async def set_level(client, level: int) -> None:
    await jok(await client.put("/api/agent/level", json={"level": level}, headers=ui_headers(client)))


async def call(client, bearer: dict, tool: str, args: dict | None = None):
    r = await client.post("/api/agent/call", json={"tool": tool, "args": args or {}}, headers=bearer)
    return r.status, await r.json()


async def test_agent_level_decides_what_a_token_can_do(client):
    await connect(client, alles=True)
    _, bearer = await agent_token(client)
    assert (await jok(await client.get("/api/agent/status")))["level"] == 1

    # level 1 reads, but saving a script only makes a proposal; nothing is stored
    status, res = await call(client, bearer, "get_state")
    assert status == 200 and res["ok"] is True
    status, res = await call(client, bearer, "save_script", {"name": "Koud", "text": SCRIPT})
    assert status == 202 and res["status"] == "voorstel"
    assert (await jok(await client.get("/api/scripts")))["items"] == []
    proposals = await jok(await client.get("/api/agent/proposals"))
    assert len(proposals["items"]) == 1 and proposals["items"][0]["state"] == "wacht"

    # level 2 saves, and the script stays off
    await set_level(client, 2)
    status, res = await call(client, bearer, "save_script", {"name": "Koud 2", "text": SCRIPT})
    assert status == 200, res
    items = (await jok(await client.get("/api/scripts")))["items"]
    assert len(items) == 1 and items[0]["enabled"] is False

    # an agent can never change the level or approve its own proposal, by any route
    r = await client.put("/api/agent/level", json={"level": 4}, headers=bearer)
    assert r.status == 403
    r = await client.put("/api/agent/level", json={"level": 4}, headers={**bearer, **ui_headers(client)})
    assert r.status == 403                                                    # bearer + stolen UI token: still no
    status, _res = await call(client, bearer, "set_level", {"level": 4})
    assert status in (400, 403)
    pid = proposals["items"][0]["id"]
    r = await client.post(f"/api/agent/proposals/{pid}/approve", json={"confirm": True}, headers=bearer)
    assert r.status == 403
    assert (await jok(await client.get("/api/agent/status")))["level"] == 2
    log = await jok(await client.get("/api/agent/log?n=50"))
    assert {e["tool"] for e in log["items"] if e["kind"] == "aanroep"} >= {"get_state", "save_script"}

    # the MCP marker reaches only the call routes
    r = await client.post("/api/agent/call", json={"tool": "get_state", "args": {}}, headers={**bearer, "X-AutoCAN-Client": "mcp"})
    assert r.status == 200
    r = await client.get("/api/state", headers={"X-AutoCAN-Client": "mcp"})
    assert r.status == 403


async def test_level_3_action_still_obeys_the_guard(client):
    await connect(client, v3=True)
    action = await press_and_capture_action(client, "spiegels_links")
    _, bearer = await agent_token(client)
    await set_level(client, 3)
    await client.put("/api/settings", json={"allow_send": True})
    car = car_of(client)
    hold(car, "stand")

    # untested: the Guard refuses, level 3 or not
    status, res = await call(client, bearer, "send_learned_action", {"id": action["id"]})
    assert status == 403 and res["status"] == "geweigerd"
    # a human tested it once
    await jok(await client.post(f"/api/learned/{action['id']}/test", json={"confirm": True}, headers=ui_headers(client)))
    status, res = await call(client, bearer, "send_learned_action", {"id": action["id"]})
    assert status == 200 and res["ok"] is True, res
    # too fast: the speed gate holds for an agent exactly as for a human
    hold(car, "cruise")
    car.state.speed_kmh = 100.0
    await asyncio.sleep(0.4)
    status, res = await call(client, bearer, "send_learned_action", {"id": action["id"]})
    assert status == 403 and res["status"] == "geweigerd", res
    # the noodstop holds too (and pressing it is a level-1 tool: it only reduces what can happen)
    hold(car, "stand")
    car.state.speed_kmh = 0.0
    await asyncio.sleep(0.3)
    status, _res = await call(client, bearer, "press_estop")
    assert status == 200
    status, res = await call(client, bearer, "send_learned_action", {"id": action["id"]})
    assert status == 403 and res["status"] == "geweigerd"


# ---- functions -----------------------------------------------------------------------------------------------------------------
def fabricated_dump() -> str:
    """TEST FIXTURE: invented bytes, not from a real car. Layout from the recipes: OUTPUT-SIT at byte 12, numbering base 0."""
    data = bytearray(210)
    data[12:22] = b"OUTPUT-SIT"
    data[58] = 0x12
    return data.hex(" ")


async def test_functions_for_an_alfa_with_a_pasted_dump(client):
    listing = await jok(await client.get("/api/functions?make=Alfa%20Romeo&model=Giulia&year=2019"))
    assert listing["items"] and all(i["sources"] or i["source_note_nl"] for i in listing["items"])
    mirror = [i for i in listing["items"] if "spiegel" in i["name_nl"].lower() and "achteruit" in i["name_nl"].lower()]
    assert mirror and all(i["state"] == "onbekend" for i in mirror)            # no dump yet: unknown stays unknown
    assert all(i["state"] == "onbekend" for i in listing["items"])

    imported = await jok(await client.post("/api/functions/proxi/import", json={"hex": fabricated_dump()}))
    assert imported.get("length") == 210 or imported.get("bytes") == 210, imported
    after = await jok(await client.get("/api/functions?make=Alfa%20Romeo&model=Giulia&year=2019"))
    known = [i for i in after["items"] if i["state"] in ("aan", "uit")]
    assert known, "na een dump is van minstens één functie de stand bekend"
    assert all(i["how_known"] for i in known)
    safety = [i for i in after["items"] if i["safety_relevant"]]
    assert safety
    # safety items refuse a planner that is not the human UI
    r = await client.post(f"/api/functions/{safety[0]['id']}/plan", json={})
    assert r.status in (403, 400)


# ---- export ---------------------------------------------------------------------------------------------------------------------
async def test_export_zip_is_a_real_zip_without_secrets(client):
    await connect(client, alles=True)
    await scan(client)
    _token, bearer = await agent_token(client)
    await jok(await client.put("/api/integrations", json={"mqtt": {"enabled": False, "host": "broker.example", "password": "geheim-123"}},
                               headers=ui_headers(client)))
    catalog = await jok(await client.get("/api/export/catalog"))
    wanted = [i["id"] for i in catalog["items"] if i["available"]]
    assert "dtcs" in wanted or "foutcodes" in wanted or wanted
    out = await jok(await client.post("/api/export", json={"what": wanted, "format": "csv"}))
    assert out["file"].endswith(".zip")
    r = await client.get(out["download"])
    assert r.status == 200
    blob = await r.read()
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = z.namelist()
        assert names and z.testzip() is None
        text = b"".join(z.read(n) for n in names).lower()
    for secret in (b"geheim-123", bearer["Authorization"].split()[1].encode().lower(), b"lan_devices"):
        assert secret not in text, secret


# ---- doctor -----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
async def clone_elm():
    car = VirtualCar(seed=1)
    bus = SimBus(car)
    elm = ElmEmulator(bus, port=0, clone="kloon_halve_set")
    await car.start()
    port = await elm.start()
    try:
        yield port
    finally:
        await elm.stop()
        await car.stop()


async def test_doctor_sees_a_clone_and_says_what_that_means(client, clone_elm):
    r = await client.post("/api/connect", json={"kind": "elm327", "transport": "tcp", "address": f"127.0.0.1:{clone_elm}"})
    assert r.status == 200, await r.text()
    job = await jok(await client.post("/api/doctor/run", json={}))
    assert job["kind"] == "doctor"
    job = await wait_job(client, job["id"], 90.0)
    assert job["state"] == "done", job
    result = job["result"]
    assert result["authenticity"]["verdict"] in ("kloon", "mogelijk_kloon"), result["authenticity"]
    assert result["stages"] and all(s["detail_nl"] is not None or s["state"] == "overgeslagen" for s in result["stages"])
    assert result["impact"]


# ---- settings mirrors ------------------------------------------------------------------------------------------------------------
async def test_settings_mirror_agent_level_and_refuse_changing_it(client):
    st = await jok(await client.get("/api/settings"))
    assert st["agent_level"] == 1 and st["mode"] == "eenvoudig" and st["integrations"] == {"mqtt": False, "http": False, "influx": False}
    r = await client.put("/api/settings", json={"agent_level": 4})
    assert r.status == 403
    r = await client.put("/api/settings", json={"agent_level": 1, "mode": "expert"})     # a UI sending the mirror back is harmless
    assert r.status == 200 and (await r.json())["mode"] == "expert"
    r = await client.put("/api/settings", json={"mode": "halfslachtig"})
    assert r.status == 400
    assert (await jok(await client.get("/api/agent/status")))["level"] == 1
    assert "ai_provider" not in st
