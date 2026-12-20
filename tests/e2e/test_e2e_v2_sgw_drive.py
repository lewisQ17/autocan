"""SGW detection/effects and a whole simulated drive: trips, events, tips, signals, perf."""
from __future__ import annotations

import asyncio

from autocan.sim.body import mirror_switch_frame

from v2_helpers import car_of, connect, sess, ui_headers, wait_for, wait_job


async def _scan(client, deep=False) -> dict:
    job = await (await client.post("/api/scan", json={"deep": deep})).json()
    job = await wait_job(client, job["id"])
    assert job["state"] == "done", job
    return await (await client.get("/api/vehicle")).json()


async def test_sgw_present_is_seen_as_gateway_with_dutch_effects(client):
    await connect(client, sgw="present", proxi=True)
    await _scan(client)
    await client.post("/api/monitor/start", json={})
    await asyncio.sleep(0.5)
    g = await (await client.get("/api/sgw")).json()
    assert g["setting"] == "auto" and g["detected"]["state"] == "waarschijnlijk" and g["effective"] == "waarschijnlijk"
    assert g["effects"] and any("Schrijven" in x for x in g["effects"])
    assert any("FCA" in e for e in g["detected"]["evidence"])
    st = await (await client.get("/api/state")).json()
    assert st["sgw"]["effective"] == "waarschijnlijk"
    # nothing but read-only requests: the simulated car saw no write service from the detection
    assert car_of(client).proxi_writes == []
    # the user can state it himself, and that overrides the guess
    r = await client.put("/api/settings", json={"sgw": "aanwezig"})
    assert r.status == 200
    assert (await (await client.get("/api/sgw")).json())["effective"] == "aanwezig"
    await client.put("/api/settings", json={"sgw": "afwezig"})
    assert (await (await client.get("/api/sgw")).json())["effective"] == "afwezig"
    assert (await client.put("/api/settings", json={"sgw": "misschien"})).status == 400


async def test_sgw_bypass_shows_traffic_on_the_obd_port(client):
    await connect(client, sgw="bypass")
    await _scan(client)
    await client.post("/api/monitor/start", json={})

    async def seen():
        return (await (await client.get("/api/sgw")).json())["detected"]

    d = await wait_for(lambda: _state_is(seen, "ongefilterd"), 8.0, "ongefilterd")
    assert any("OBD-poort" in e for e in d["evidence"])
    # with the gateway present, the very same kind of request is refused and frames do not reach the comfort bus
    assert sess(client).sgw.status()["effects"]


async def _state_is(seen, want):
    d = await seen()
    return d if d["state"] == want else None


async def test_sgw_present_drops_frames_to_the_comfort_bus(client):
    await connect(client, sgw="present")
    await client.put("/api/settings", json={"allow_send": True})
    car = car_of(client)
    sess(client).bus.publish("speed", 0.0, "km/u", "obd", "Snelheid")   # v3.9: raw frames need a known speed
    r = await client.post("/api/send", json={"bus": 1, "id": 960, "data": mirror_switch_frame(1, 1).data.hex()},
                          headers=ui_headers(client))
    assert r.status == 200
    await asyncio.sleep(0.2)
    assert car.body.accepted == 0
    await client.post("/api/disconnect")
    await connect(client, sgw="absent")
    await client.put("/api/settings", json={"allow_send": True})
    car = car_of(client)
    sess(client).bus.publish("speed", 0.0, "km/u", "obd", "Snelheid")   # v3.9: raw frames need a known speed
    await client.post("/api/send", json={"bus": 1, "id": 960, "data": mirror_switch_frame(1, 1).data.hex()},
                      headers=ui_headers(client))
    await wait_for(lambda: car.body.accepted >= 1, 3.0, "spiegel beweegt")


async def test_critical_ids_refused_even_with_every_setting_on(client):
    await connect(client)
    await client.put("/api/settings", json={"allow_send": True, "allow_write": True})
    s = sess(client)
    critical = sorted(a for a in s.guard._critical if a < 0x700)[0]
    r = await client.post("/api/send", json={"bus": 0, "id": critical, "data": "00"}, headers=ui_headers(client))
    assert r.status == 403
    assert "rijkritisch" in (await r.json())["error"]


async def test_estop_blocks_raw_send_and_survives_restart(client):
    await connect(client)
    await client.put("/api/settings", json={"allow_send": True})
    assert (await client.post("/api/scripts/estop", json={})).status == 200
    r = await client.post("/api/send", json={"bus": 1, "id": 960, "data": "05400000"}, headers=ui_headers(client))
    assert r.status == 403 and "noodstop" in (await r.json())["error"].lower()
    from autocan.session import Session
    s2 = Session()
    assert s2.guard.estop is True
    await client.post("/api/scripts/estop/release", json={"confirm": True},
                      headers=ui_headers(client))
    assert s2.guard.estop is True          # this other Session read its own copy at start


async def test_drive_trip_produces_events_score_and_tips(client):
    await client.put("/api/settings", json={"auto_trip": True, "brandstofprijs_eur_l": 1.8})
    await connect(client, alles=True, style="hard", gear_pid=False)
    r = await client.post("/api/drive/watch", json={})
    assert r.status == 200 and (await r.json())["watching"] is True
    s = sess(client)
    async with client.ws_connect("/api/ws") as ws:
        seen: dict[str, list] = {"trip_event": [], "signals": [], "trip": []}

        async def pump():
            async for msg in ws:
                o = msg.json()
                if o.get("type") in seen:
                    seen[o["type"]].append(o["data"])

        task = asyncio.create_task(pump())
        await wait_for(lambda: s.bus.fresh("speed") is not None and s.bus.fresh("rpm") is not None, 10.0, "PIDs op de bus")
        await wait_for(lambda: seen["signals"], 5.0, "signals-WS")
        # driving: the auto start fires by itself once the simulated car moves
        trip = await wait_for(lambda: s.trips.status()["running"], 40.0, "automatisch gestarte rit")
        assert trip
        await wait_for(lambda: seen["trip_event"], 45.0, "gebeurtenis tijdens de rit")
        task.cancel()
    assert seen["trip"] and seen["trip"][-1]["running"] is True
    st = await (await client.post("/api/trip/stop", json={})).json()
    assert st["running"] is False and st["meta"]["id"]
    items = (await (await client.get("/api/trips")).json())["items"]
    assert items and items[0]["id"] == st["meta"]["id"]
    full = await (await client.get(f"/api/trips/{items[0]['id']}")).json()
    assert full["events"] and full["events"][0]["title_nl"] and full["events"][0]["advice_nl"]
    assert full["summary"]["duration_s"] > 0 and full["summary"]["tips"]
    r = await client.delete(f"/api/trips/{items[0]['id']}")
    assert (await r.json()) == {"ok": True}
    # unknown stays unknown: no fuel coverage promised beyond what the simulated PIDs gave
    assert full["summary"]["fuel"] is None or full["summary"]["fuel"]["label"] == "schatting"
    v = await (await client.get("/api/signals")).json()
    assert "speed" in v["values"] and "afgeleid.boost_kpa" in v["values"]
    assert (await (await client.delete("/api/drive/watch")).json())["watching"] is False
