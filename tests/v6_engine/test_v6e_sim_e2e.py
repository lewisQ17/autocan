"""End to end on the simulator: every sim_only recipe with status 'klaar' runs through the real app as the human would
(preflight -> start -> answer ask steps -> end) and always ends with the module put back. Needs the catalogue (package b)
and the simulator support for 0x2F/0x31/0x2E; skips without the catalogue. Nothing here is tested on a real car."""
import asyncio

import pytest

pytest.importorskip("autocan.service.catalog")

from tests.server.srv_helpers import connect_sim, sess, ui_headers, wait_job  # noqa: E402


async def _setup(client):
    await connect_sim(client, parked=True, service=True, diesel=True)
    r = await client.put("/api/settings", json={"allow_write": True, "sgw": "bypass"})
    assert r.status == 200, await r.text()
    r = await client.post("/api/scan", json={"deep": True})          # full scan: modules + fuel type (PID 51)
    assert r.status == 200, await r.text()
    job = await r.json()
    await wait_job(client, job["id"])


def _sample(p: dict) -> str:
    """A value that fits the parameter's pattern (test data for the simulator only)."""
    import re
    for k in ("default", "example"):
        if p.get(k):
            return str(p[k])
    pat = str(p.get("pattern") or "")
    m = re.fullmatch(r"\^\[0-9A-F\]\{(\d+)\}\$", pat)
    if m:
        return "A" * int(m.group(1))
    m = re.fullmatch(r"\^0\[(\d)-\d\]\$", pat)
    if m:
        return "0" + m.group(1)
    return "00"


async def _run(client, item, ecu_key):
    h = ui_headers(client)
    params = {p["name"]: _sample(p) for p in item.get("params") or []}
    r = await client.post("/api/v6/runs/preflight", json={"recipe_id": item["id"], "ecu_key": ecu_key, "params": params},
                          headers=h)
    assert r.status == 200, await r.text()
    pf = await r.json()
    if not pf["ok"]:
        return {"preflight": pf["summary_nl"]}
    r = await client.post("/api/v6/runs", json={"recipe_id": item["id"], "ecu_key": ecu_key, "params": params,
                                                "run_token": pf["run_token"],
                                                "confirm": {"approve": True, "onbevestigd_ok": True}}, headers=h)
    assert r.status == 200, await r.text()
    job = await r.json()
    for _ in range(3000):
        j = await (await client.get(f"/api/v6/runs/{job['id']}")).json()
        if j["state"] == "wacht_op_mens" and j["ask"]:
            r = await client.post(f"/api/v6/runs/{job['id']}/answer", json={"step_id": j["ask"]["step_id"], "answer": "ok"},
                                  headers=h)
            assert r.status == 200, await r.text()
        elif j["state"] not in ("loopt", "wacht_op_mens"):
            return j
        await asyncio.sleep(0.05)
    raise AssertionError(f"{item['id']} liep niet af")


def _facts(s, item) -> None:
    """The simulated car's service environment for this recipe (standing still, engine as the recipe asks) and the same
    facts on the signal bus, refreshed the way the real session refreshes them before and during a run."""
    import time
    car = s.conn.connected_adapter().car
    running = (item.get("preconditions") or {}).get("engine") == "draait"
    car.service.set_env(speed_kmh=0, engine=running)
    # a test-only key function stands in for the owner's approved key file; the simulator checks with the same function
    key_fn = lambda seed, level: bytes(b ^ 0x5A for b in seed)  # noqa: E731
    car.service.set_security_key(key_fn)
    s.v6.engine._key_loader = lambda _recipe: key_fn

    async def refresh() -> None:
        now = time.time()
        s.bus.publish("speed", 0, "km/u", "obd", "Snelheid", now)
        s.bus.publish("rpm", 800 if running else 0, "rpm", "obd", "Toerental", now)
        s.bus.publish("systeem.accu", 12.6, "V", "systeem", "Accu", now)
    s._refresh_safety_signals = refresh


async def test_every_sim_recipe_runs_and_cleans_up(client):
    await _setup(client)
    s = sess(client)
    items = [r for r in s.v6.engine.recipes() if r.get("sim_only") and r.get("status") == "klaar"]
    if not items:
        pytest.skip("geen sim-recepten in de catalogus")
    problems = {}
    for item in items:
        ecus = [e for e in (s.vehicle or {}).get("ecus") or [] if s.v6.engine.module_matches(item, e)]
        if not ecus:
            problems[item["id"]] = "geen passende module in de simulator"
            continue
        _facts(s, item)
        res = await _run(client, item, ecus[0]["key"])
        if "preflight" in res:
            problems[item["id"]] = "preflight: " + res["preflight"]
            continue
        if res["state"] not in ("gelukt", "niet_te_controleren") or not res["cleanup"]["done"]:
            problems[item["id"]] = f"{res['state']}: {res.get('stop_reason_nl')} / {res['cleanup']}"
    assert not problems, problems
    assert not (s.home / "service" / "inflight.json").exists()
