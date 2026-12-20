"""The whole 'teach the car a button, then a script uses it' chain, on the simulator only."""
from __future__ import annotations

import asyncio

from v2_helpers import car_of, connect, go_reverse, hold, sess, ui_headers, wait_for


async def _learn(client, name: str, press, bus: int = 1, windows: int = 3, release=None, hold_s: float = 0.45) -> tuple[str, dict]:
    r = await client.post("/api/learn/start", json={"name": name, "kind": "knop", "bus": bus})
    assert r.status == 200, await r.text()
    sess_j = await r.json()
    assert sess_j["id"] and (await (await client.get("/api/state")).json())["monitor"]["running"]
    sid = sess_j["id"]
    for _ in range(windows):
        await client.post(f"/api/learn/{sid}/mark", json={"phase": "rust"})
        if release:
            release()
        await asyncio.sleep(hold_s)
        await client.post(f"/api/learn/{sid}/mark", json={"phase": "actie"})
        press()
        await asyncio.sleep(hold_s)
    r = await client.post(f"/api/learn/{sid}/finish", json={})
    assert r.status == 200, await r.text()
    return sid, await r.json()


async def _save(client, sid: str, candidates: list, arb_id: int, name: str) -> dict:
    idx = next(i for i, c in enumerate(candidates) if c["id"] == arb_id)
    return await client.post(f"/api/learn/{sid}/save", json={"index": idx, "name": name, "as": "actie", "max_speed_kmh": 10})


async def _make_mirror_action(client) -> dict:
    car = car_of(client)
    hold(car, "stand")
    sid, res = await _learn(client, "spiegel omlaag", lambda: car.body.press_mirror("links", "omlaag", hold_s=0.4))
    found = [c for c in res["candidates"] if c["id"] == 960]
    assert found and found[0]["actie_mogelijk"] and found[0]["bus"] == 1, res["candidates"][:3]
    r = await _save(client, sid, res["candidates"], 960, "spiegels_omlaag")
    assert r.status == 200, await r.text()
    item = await r.json()
    assert item["kind"] == "actie" and item["tested"] is False and item["slug"] == "spiegels_omlaag"
    return item


SCRIPT = 'script "Spiegels achteruit"\nals achteruit en snelheid < 15\n  doe spiegels_omlaag\n  melding "Spiegels omlaag"\n'


async def test_learn_button_test_fire_and_script_moves_mirrors_only_when_allowed(client):
    await connect(client, alles=True)
    item = await _make_mirror_action(client)
    car = car_of(client)
    hdr = ui_headers(client)
    s = sess(client)

    # the test fire is for a human in the app: no UI header, no confirm, no allow_send -> no frame
    before = list(car.body.mirror_target["L"])
    assert (await client.post(f"/api/learned/{item['id']}/test", json={"confirm": True})).status == 403
    r = await client.post(f"/api/learned/{item['id']}/test", json={"confirm": False}, headers=hdr)
    assert r.status == 403 and "Bevestig" in (await r.json())["error"]
    r = await client.post(f"/api/learned/{item['id']}/test", json={"confirm": True}, headers=hdr)
    assert r.status == 403 and "Zenden staat uit" in (await r.json())["error"]
    assert car.body.mirror_target["L"] == before

    await client.put("/api/settings", json={"allow_send": True})
    await client.post("/api/live", json={"pids": [0x0D], "interval_ms": 100})     # the guard needs a fresh speed
    await wait_for(lambda: s.bus.fresh("speed", 1.5) == 0, 8.0, "snelheid gekend")
    # a script may only use it once it is tested: enabled before the human test, reverse does nothing
    r = await client.post("/api/scripts", json={"text": SCRIPT})
    assert r.status == 200, await r.text()
    sid = (await r.json())["id"]
    assert (await client.post(f"/api/scripts/{sid}/enable", json={})).status == 200
    await wait_for(lambda: s.bus.fresh("achteruit") is False, 10.0, "vooruit gezien")      # the script needs a real transition
    go_reverse(car)
    await wait_for(lambda: s.bus.fresh("achteruit") is True, 10.0, "achteruit gezien")
    await wait_for(lambda: _refusal(s, "nog niet getest"), 6.0, "weigering niet getest")
    assert car.body.mirror_target["L"] == before
    hold(car, "stand")
    await wait_for(lambda: s.bus.fresh("achteruit") is False, 5.0, "weer vooruit")

    # now the human test: exactly once, mirrors move
    accepted = car.body.accepted
    r = await client.post(f"/api/learned/{item['id']}/test", json={"confirm": True}, headers=hdr)
    assert r.status == 200 and (await r.json())["tested"] is True
    await wait_for(lambda: car.body.accepted > accepted, 3.0, "spiegel beweegt na test")
    assert car.body.mirror_target["L"] != before

    # script now fires on reverse
    moved = list(car.body.mirror_target["L"])
    go_reverse(car)
    await wait_for(lambda: car.body.mirror_target["L"] != moved, 8.0, "script beweegt spiegel")
    hold(car, "stand")
    await wait_for(lambda: s.bus.fresh("achteruit") is False, 6.0, "weer vooruit")

    # ---- allow_send off: the script is refused and tells why
    await asyncio.sleep(1.0)                    # the frames of the previous press have their own spacing
    await client.put("/api/settings", json={"allow_send": False})
    moved = list(car.body.mirror_target["L"])
    go_reverse(car)
    await wait_for(lambda: _refusal(s, "Zenden staat uit"), 8.0, "weigering allow_send")
    assert car.body.mirror_target["L"] == moved
    hold(car, "stand")
    await wait_for(lambda: s.bus.fresh("achteruit") is False, 6.0, "weer vooruit")

    # ---- unknown speed: stop all polling, the value goes stale, the guard refuses
    await client.put("/api/settings", json={"allow_send": True})
    await s.live.stop(notify=False)
    await asyncio.sleep(2.2)
    go_reverse(car)
    # the condition itself is unknown now, so nothing fires and the script says so
    await wait_for(lambda: any("snelheid" in w["msg"] for w in s.scripts.status()["warnings"]), 8.0, "waarschuwing onbekende snelheid")
    assert car.body.mirror_target["L"] == moved
    hold(car, "stand")
    await wait_for(lambda: s.bus.fresh("achteruit") is False, 6.0, "weer vooruit")

    # ---- noodstop: nothing fires, the release needs a human with confirm
    await client.post("/api/live", json={"pids": [0x0D], "interval_ms": 100})
    await wait_for(lambda: s.bus.fresh("speed", 1.5) == 0, 8.0, "snelheid gekend")
    r = await client.post("/api/scripts/estop", json={})
    assert r.status == 200 and (await r.json())["estop"] is True
    moved = list(car.body.mirror_target["L"])
    go_reverse(car)
    await asyncio.sleep(2.0)
    assert car.body.mirror_target["L"] == moved
    assert (await client.post(f"/api/scripts/{sid}/enable", json={})).status == 403
    assert (await client.post("/api/scripts/estop/release", json={"confirm": True})).status == 403
    r = await client.post("/api/scripts/estop/release", json={}, headers=hdr)
    assert r.status == 400
    r = await client.post("/api/scripts/estop/release", json={"confirm": True}, headers=hdr)
    assert r.status == 200 and (await r.json())["estop"] is False


def _refusal(s, text: str) -> bool:
    return any(e.get("kind") == "geweigerd" and text in e.get("text", "") for e in s.scripts.log_entries(50))


async def test_learned_action_with_counter_is_refused_and_never_replayed(client):
    await connect(client, alles=True)
    car = car_of(client)
    hold(car, "stand")

    def press():
        car.body.seat_drv = 1

    def release():
        car.body.seat_drv = 0

    sid, res = await _learn(client, "stoelverwarming", press, windows=4, release=release, hold_s=0.8)
    cands = [c for c in res["candidates"] if c["id"] == 976]
    assert cands and {"teller", "checksum"} & set(cands[0]["flags"]) and not cands[0]["actie_mogelijk"], cands
    r = await _save(client, sid, res["candidates"], 976, "stoel_aan")
    assert r.status == 403
    msg = (await r.json())["error"]
    assert "teller" in msg or "checksum" in msg
    assert (await (await client.get("/api/learned")).json())["items"] == []


async def test_action_refused_when_car_drives_too_fast(client):
    await connect(client, alles=True)
    item = await _make_mirror_action(client)
    car = car_of(client)
    s = sess(client)
    await client.put("/api/settings", json={"allow_send": True})
    hold(car, "cruise")
    car.state.speed_kmh = 60.0
    r = await client.post(f"/api/learned/{item['id']}/test", json={"confirm": True}, headers=ui_headers(client))
    assert r.status == 403 and "km/u" in (await r.json())["error"]
    assert not s.learned.lookup("spiegels_omlaag")["tested"]
