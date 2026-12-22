"""The whole filepiloot flow over HTTP against the virtual Giulia: search, confirm, look at the other modules, code, align. The virtual
steering refuses lane assistance on 3, as a real 2024 Giulia did."""
import asyncio

import pytest
from srv_helpers import connect_sim, sess, ui_headers, wait_job

SMALL_DID = 0x0120        # low number, so the search is short; invented


def car(client):
    return sess(client).conn.connected_adapter().car


async def post(client, path, body=None, human=True, status=200):
    r = await client.post(path, json=body or {}, headers=ui_headers(client) if human else {})
    assert r.status == status, await r.text()
    return await r.json()


async def ready(client, **opts):
    await connect_sim(client, proxi=True, parked=True, proxi_did=SMALL_DID, **opts)
    r = await client.put("/api/settings", json={"allow_write": True, "allow_send": True, "sgw": "bypass"})
    assert r.status == 200, await r.text()
    job = await wait_job(client, (await post(client, "/api/functions/scan"))["id"])
    assert job["state"] == "done", job
    b = job["result"]["block"]
    await post(client, "/api/functions/block/confirm", {"ecu": b["ecu"], "did": b["did"], "confirm": True, "index_base": b["base"]})


async def survey(client):
    job = await wait_job(client, (await post(client, "/api/functions/align/survey"))["id"])
    assert job["state"] == "done", job
    return job["result"]


async def switch(client, want="aan"):
    plan = await post(client, "/api/functions/alfa_filepiloot/plan", {"want": want, "safety_confirm": True})
    return await post(client, "/api/coding/apply", {"plan_id": plan["plan_id"], "confirm": True})


async def align(client, st):
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    return await wait_job(client, (await post(client, "/api/functions/align/apply",
                                              {"confirm": True, "confirm_text": "afstemmen", "modules": keys}))["id"])


async def test_filepiloot_from_search_to_aligned(client):
    await ready(client)
    pre = await (await client.get("/api/functions/alfa_filepiloot/preflight", headers=ui_headers(client))).json()
    assert next(c for c in pre["checks"] if c["key"] == "afstemmen")["state"] == "onbekend"
    fns = (await (await client.get("/api/functions", headers=ui_headers(client))).json())["items"]
    assert next(f for f in fns if f["id"] == "alfa_filepiloot")["apply"]["block_known"] is True       # nothing left to type in
    plan = await post(client, "/api/functions/alfa_filepiloot/plan", {"want": "aan", "safety_confirm": True})
    assert "Kijk eerst de andere modules na" in plan["warnings_nl"][0]
    st = await survey(client)
    assert st["ready"] is True and st["verdict"] == "gelijk", st
    plan = await post(client, "/api/functions/alfa_filepiloot/plan", {"want": "aan", "safety_confirm": True})
    assert not any("Kijk eerst" in w for w in plan["warnings_nl"])
    pre = await (await client.get("/api/functions/alfa_filepiloot/preflight", headers=ui_headers(client))).json()
    assert next(c for c in pre["checks"] if c["key"] == "afstemmen")["state"] == "ok"
    before = {k: bytes(v) for k, v in car(client).proxi_copies.items()}
    assert (await switch(client))["ok"] is True
    assert {k: bytes(v) for k, v in car(client).proxi_copies.items()} == before
    st = await survey(client)
    assert st["verdict"] == "afstemmen"
    job = await align(client, st)
    assert job["state"] == "done" and job["result"]["ok"] is True, job
    c = car(client)
    assert all(v == c.proxi for v in c.proxi_copies.values()) and c.proxi[166] & 0x8C == 0x8C
    assert (await (await client.get("/api/functions/align")).json())["last_run"]["ok"] is True


async def test_steering_refusal_in_the_virtual_car_puts_all_back(client):
    await ready(client)
    c = car(client)
    c.ecu("EPS").refuse_proxi = True
    old = bytes(c.proxi)
    assert (await switch(client))["ok"] is True
    job = await align(client, await survey(client))
    r = job["result"]
    assert r["ok"] is False and r["failed"]["reason_hex"] and r["rolled_back"] is True, r
    assert bytes(c.proxi) == old and all(bytes(v) == old for v in c.proxi_copies.values())


async def test_stop_finishes_the_module_it_is_writing(client):
    await ready(client)
    assert (await switch(client))["ok"] is True
    st = await survey(client)
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    job = await post(client, "/api/functions/align/apply", {"confirm": True, "confirm_text": "afstemmen", "modules": keys})
    c = car(client)
    for _ in range(400):
        if any(v == c.proxi for v in c.proxi_copies.values()):
            break
        await asyncio.sleep(0.01)
    await post(client, f"/api/jobs/{job['id']}/cancel")
    job = await wait_job(client, job["id"])
    r = (await (await client.get("/api/functions/align")).json())["last_run"]
    assert r["ok"] is False and 1 <= len(r["done"]) < len(keys) and "gestopt" in r["explain"].lower()
    same = [k for k, v in c.proxi_copies.items() if v == c.proxi]
    assert len(same) == len(r["done"])                        # no module is left half known
    assert (await align(client, await survey(client)))["result"]["ok"] is True


@pytest.mark.parametrize("headers", [{}, {"X-AutoCAN-UI": "fout", "Origin": "http://127.0.0.1"}])
async def test_only_the_app_itself_may_align(client, headers):
    r = await client.post("/api/functions/align/apply", json={"confirm": True, "confirm_text": "afstemmen", "modules": []}, headers=headers)
    assert r.status in (401, 403)


async def test_agent_policy_knows_the_route_is_human_only():
    from autocan.agent.policy import V7_HUMAN_ONLY_PATH
    assert V7_HUMAN_ONLY_PATH.match("/api/functions/align/apply") and not V7_HUMAN_ONLY_PATH.match("/api/functions/align")


async def test_a_blocking_gateway_is_named_before_anything_is_written(client):
    await ready(client)
    assert (await switch(client))["ok"] is True
    st = await survey(client)
    car(client).set_sgw("present")
    job = await align(client, st)
    assert job["state"] == "error" or job["result"]["ok"] is False
    assert all(bytes(v) != bytes(car(client).proxi) for v in car(client).proxi_copies.values())


async def test_disconnecting_during_the_way_back_is_refused_so_nothing_is_left_half_done(client, monkeypatch):
    from autocan.sim import ecus as sim_ecus
    await ready(client)
    c = car(client)
    old = bytes(c.proxi)
    assert (await switch(client))["ok"]
    st = await survey(client)
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    real, n = sim_ecus.SimEcu._uds_write_proxi, []

    async def write(self, p):
        n.append(self.key)
        if len(n) == len(keys):
            return bytes([0x7F, 0x2E, 0x31])
        return await real(self, p)
    monkeypatch.setattr(sim_ecus.SimEcu, "_uds_write_proxi", write)
    job = await post(client, "/api/functions/align/apply", {"confirm": True, "confirm_text": "afstemmen", "modules": keys})
    seen = set()
    while (await (await client.get(f"/api/jobs/{job['id']}")).json())["state"] == "running":
        if len(n) >= len(keys):
            r = await client.post("/api/disconnect", json={})
            seen.add(r.status)
            if r.status == 200:
                break
        await asyncio.sleep(0.005)
    job = await wait_job(client, job["id"])
    assert job["result"]["rolled_back"] is True, job
    assert seen - {200} and bytes(c.proxi) == old and all(bytes(v) == old for v in c.proxi_copies.values())
