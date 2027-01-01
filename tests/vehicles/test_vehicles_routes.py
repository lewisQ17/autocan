"""The vehicles HTTP routes on a small app with a fake session (no server package needed)."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import AdapterError
from autocan.session.errors import BadRequest, NotFound
from autocan.session.jobs import JobRunner
from autocan.session.signals import SignalBus
from autocan.vehicles.packs import EXAMPLE
from autocan.vehicles.routes import add_routes
from vehicles_fakes import FakeAdapter
from vehicles_fakes import CARSCANNER, TORQUE

ATF = (0x7E1, bytes.fromhex("2204FE"))
TIRE = (0x740, bytes.fromhex("22A0A1"))


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except NotFound as e:
        return web.json_response({"error": str(e), "code": "bad_request"}, status=404)
    except BadRequest as e:
        return web.json_response({"error": str(e), "code": "bad_request"}, status=400)
    except AdapterError as e:
        return web.json_response({"error": str(e), "code": "internal"}, status=409)


def make_session(tmp_path, vehicle=None, sgw=None):
    ad = FakeAdapter({ATF: bytes.fromhex("6204FE5A"), TIRE: bytes.fromhex("62A0A1202830")})
    s = SimpleNamespace(home=tmp_path, bus=SignalBus(), vehicle=vehicle, adapter=ad,
                        conn=SimpleNamespace(connected_adapter=lambda: ad),
                        sgw=SimpleNamespace(status=lambda: sgw or {"effective": "onbekend"}),
                        jobs=JobRunner(lambda j: None), agg=SimpleNamespace(table=lambda: []), mark_state=lambda: None)
    return s


@pytest.fixture
async def env(tmp_path):
    s = make_session(tmp_path, {"vin": "ZARFAEEN5J7612345", "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}, "ecus": []})
    app = web.Application(middlewares=[errors])
    mgr = add_routes(app, s)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.sess, c.mgr = s, mgr
        yield c


async def jget(c, path, **kw):
    r = await c.get(path, **kw)
    return r.status, await r.json()


async def wait_job(c, job_id):
    for _ in range(300):
        j = c.mgr.jobs.get(job_id)
        if j.state != "running":
            return j
        await asyncio.sleep(0.02)
    raise AssertionError("job stuck")


async def test_profile_contract_shape(env):
    st, p = await jget(env, "/api/vehicle/profile")
    assert st == 200 and p["make"] == "Alfa Romeo" and p["year"] == 2018
    assert {"make", "model", "year", "engine", "source_chain", "dbc", "notes"} <= set(p)
    assert [c["kind"] for c in p["source_chain"]] == ["obdb_model", "obdb_make", "sae"] and p["source_chain"][0]["commands"] == 78
    assert any("model" in n.lower() for n in p["notes"]) and "Tonale" in p["models_without_data"]


async def test_user_can_state_the_car_and_the_choice_survives(env):
    r = await env.post("/api/vehicle/profile", json={"model": "Giulia", "engine": "2.0 turbo", "year": 2019})
    p = await r.json()
    assert r.status == 200 and p["model"] == "Giulia" and p["year"] == 2019 and p["engine_status"] == "bevestigd"
    assert (await (await env.post("/api/vehicle/profile", json={"year": 1800})).json())["code"] == "bad_request"
    r = await env.post("/api/vehicle/profile", json={"model": ""})
    # clearing the choice falls back to what the chassisnummer documents (ZARFAE... is a Giulia), never to a guess
    cleared = await r.json()
    assert cleared["model"] == "Giulia" and cleared["model_source"] == "chassisnummer"
    assert json.loads((env.sess.home / "vehicles" / "choice.json").read_text())["engine"] == "2.0 turbo"


async def test_values_before_a_probe_are_unknown_not_available(env):
    st, v = await jget(env, "/api/vehicle/values")
    assert st == 200 and v["probed"] is False and v["total"] > 0
    item = next(i for i in v["items"] if i["key"] == "mfr.giulia_atf_t")
    assert {"key", "label_nl", "label_en", "ecu", "unit", "value", "group", "source", "confidence", "available"} <= set(item)
    assert item["available"] is None and item["value"] is None and item["label_nl"] == "Temperatuur versnellingsbakolie"
    assert item["group"] == "Versnellingsbak" and item["source"].startswith("obdb:Alfa-Romeo") and item["confidence"] == "uncertain"
    assert v["truncated"] and not any(i["source"] == "obdb:Alfa-Romeo" for i in v["items"][:80])      # what belongs to the model comes first
    _st, v = await jget(env, "/api/vehicle/values?limit=5000")
    tire = next(i for i in v["items"] if i["key"] == "mfr.alfaromeo_tp_fl_ac")
    assert tire["label_nl"].startswith("Bandenspanning") and tire["label_translated"]


async def test_probe_then_values_then_poll_end_to_end(env):
    _st, v = await jget(env, "/api/vehicle/values?limit=5000")
    keys = [i["key"] for i in v["items"] if i["source"] != "obdb:Alfa-Romeo"][:20]        # not the thousand of the make list: that takes minutes
    r = await env.post("/api/vehicle/probe", json={"keys": [*keys, "mfr.giulia_atf_t", "mfr.alfaromeo_tp_fl_ac"]})
    job = await r.json()
    assert r.status == 200 and job["kind"] == "probe"
    j = await wait_job(env, job["id"])
    assert j.state == "done" and j.progress == 1.0
    sent = env.sess.adapter.sent
    assert sent and all(q.payload[0] in (0x01, 0x21, 0x22) for q in sent)
    st, v = await jget(env, "/api/vehicle/values?available=1")
    keys = {i["key"]: i for i in v["items"]}
    assert set(keys) >= {"mfr.giulia_atf_t", "mfr.alfaromeo_tp_fl_ac"} and all(i["available"] for i in v["items"])
    # transmission formulas are engine dependent and the engine is unconfirmed: the car answered, yet the value stays "uncertain"
    assert keys["mfr.giulia_atf_t"]["confidence"] == "uncertain"
    # the year only comes from VIN position 10 of a European VIN (not always a model year): still "uncertain" until the user picks it
    assert keys["mfr.alfaromeo_tp_fl_ac"]["confidence"] == "uncertain"
    await env.post("/api/vehicle/profile", json={"year": 2018})
    st, v2 = await jget(env, "/api/vehicle/values?available=1")
    # tyre pressure has no engine dependence and the year is chosen: a plausible answer lifts it to "answered" (formula still unchecked)
    assert {i["key"]: i for i in v2["items"]}["mfr.alfaromeo_tp_fl_ac"]["confidence"] == "answered"
    st, pr = await jget(env, "/api/vehicle/probe")
    assert pr["result"]["counts"]["antwoordt"] == 2
    r = await env.post("/api/vehicle/poll", json={"all_available": True})
    assert (await r.json())["running"] is True
    for _ in range(100):
        if env.sess.bus.get("mfr.giulia_atf_t"):
            break
        await asyncio.sleep(0.02)
    assert env.sess.bus.get("mfr.giulia_atf_t").value == pytest.approx(50.0)
    st, v = await jget(env, "/api/vehicle/values?q=transmission")
    atf = next(i for i in v["items"] if i["key"] == "mfr.giulia_atf_t")
    assert atf["value"] == pytest.approx(50.0) and atf["unit"] == "°C" and v["polling"] is True
    r = await env.delete("/api/vehicle/poll")
    assert (await r.json())["running"] is False


async def test_probe_lifts_confidence_only_where_nothing_doubts_the_formula(env):
    """An answer inside the signal's range makes it "answered"; an engine-dependent formula with an unconfirmed engine (or an unknown
    year) stays "uncertain" because a wrong formula also gives a normal-looking number."""
    mgr = env.mgr
    await env.post("/api/vehicle/profile", json={"make": "Jeep", "model": "Wrangler", "year": 2019})
    prof = mgr.profile()
    eng = next((c, s) for c, s in prof.signals() if c.layer == "obdb_model" and s.path.startswith("Engine"))
    tire = next((c, s) for c, s in prof.signals() if c.layer == "obdb_model" and s.path.startswith("Tires"))

    def fake_probe():
        return {"t": 0, "complete": True, "counts": {}, "commands": {
            c.key: {"state": "antwoordt", "signals": {s.id: {"state": "ok", "value": 1, "unit": ""}}} for c, s in (eng, tire)}}

    def conf(sig):
        mgr._probe, mgr._probe_vin = fake_probe(), mgr.facts().vin
        return next(i for i in mgr.values(limit=5000)["items"] if i["key"] == sig.key)

    assert conf(eng[1])["confidence"] == "uncertain" and conf(eng[1])["available"] is True      # answered, engine not confirmed
    assert conf(tire[1])["confidence"] == "answered"
    await env.post("/api/vehicle/profile", json={"engine": "3.6 V6"})
    prof = mgr.profile()
    eng = next((c, s) for c, s in prof.signals() if c.key == eng[0].key and s.id == eng[1].id)
    tire = next((c, s) for c, s in prof.signals() if c.key == tire[0].key and s.id == tire[1].id)
    assert conf(eng[1])["confidence"] == "answered"                                            # engine stated: nothing doubts it any more
    await env.post("/api/vehicle/profile", json={"year": None, "engine": "3.6 V6"})
    mgr.facts()
    mgr._choice.pop("year", None)
    mgr.invalidate()
    env.sess.vehicle = {"vin": "ZARFAEEN5J7612345", "vin_info": {"manufacturer": "Jeep"}, "ecus": []}
    prof = mgr.profile()
    t2 = next((c, s) for c, s in prof.signals() if c.key == tire[0].key and s.id == tire[1].id)
    mgr._probe, mgr._probe_vin = {"t": 0, "complete": True, "counts": {}, "commands": {
        t2[0].key: {"state": "antwoordt", "signals": {t2[1].id: {"state": "ok", "value": 1, "unit": ""}}}}}, mgr.facts().vin
    item = next(i for i in mgr.values(limit=5000)["items"] if i["key"] == t2[1].key)
    assert item["confidence"] == "uncertain"                                                   # no model year: doubt stays


async def test_poll_needs_keys_and_rejects_unknown_ones(env):
    r = await env.post("/api/vehicle/poll", json={})
    assert r.status == 400 and "keys" in (await r.json())["error"]
    r = await env.post("/api/vehicle/poll", json={"keys": ["mfr.does_not_exist"]})
    assert r.status == 400 and "Onbekende" in (await r.json())["error"]


async def test_custom_pid_crud_and_import(env):
    r = await env.post("/api/custom-pids", json={"name": "ATF eigen", "header": "7E1", "command": "2204FE", "expression": "A-40", "unit": "°C"})
    assert r.status == 200 and (await r.json())["added"][0]["id"] == "atf_eigen"
    bad = await env.post("/api/custom-pids", json={"name": "x", "header": "7E1", "command": "2E0001", "expression": "A"})
    assert bad.status == 400
    fd = FormData()
    fd.add_field("file", TORQUE, filename="torque.csv", content_type="text/csv")
    r = await env.post("/api/custom-pids/import", data=fd)
    res = await r.json()
    assert r.status == 200 and res["format"] == "torque-csv" and res["added"] == 2 and len(res["skipped"]) == 4
    fd = FormData()
    fd.add_field("file", CARSCANNER, filename="custompids.csv")
    assert (await (await env.post("/api/custom-pids/import", data=fd)).json())["added"] == 2
    st, lst = await jget(env, "/api/custom-pids")
    assert len(lst["pids"]) == 5
    # custom PIDs appear in the profile as the import layer and in the values list
    st, p = await jget(env, "/api/vehicle/profile")
    assert "import" in [c["kind"] for c in p["source_chain"]]
    st, v = await jget(env, "/api/vehicle/values?q=atf")
    own = [i for i in v["items"] if i["key"] == "mfr.cp_atf_eigen"]
    assert own and own[0]["confidence"] == "unverified" and own[0]["group"] == "Eigen formule"
    assert (await env.delete("/api/custom-pids/atf_eigen")).status == 200
    assert (await env.delete("/api/custom-pids?id=nope")).status == 404
    assert (await env.delete("/api/custom-pids")).status == 400
    fd = FormData()
    fd.add_field("file", b"nonsense", filename="x.csv")
    assert (await env.post("/api/custom-pids/import", data=fd)).status == 400
    assert (await env.post("/api/custom-pids/import", json={})).status == 400          # not multipart


async def test_pack_upload_list_delete_and_via_import(env):
    fd = FormData()
    fd.add_field("file", EXAMPLE.read_bytes(), filename="pack.json")
    r = await env.post("/api/packs/upload", data=fd)
    s = await r.json()
    assert r.status == 200 and s["id"] == "voorbeeld-alfa-giulia" and s["counts"]["pids"] == 2
    st, lst = await jget(env, "/api/packs")
    assert lst["packs"][0]["matches"] == "ja"                        # ZARFAE... is documented as a Giulia (chassisnummer)
    await env.post("/api/vehicle/profile", json={"model": "Stelvio"})  # a human choice wins over the chassisnummer
    assert (await jget(env, "/api/packs"))[1]["packs"][0]["matches"] != "ja"
    await env.post("/api/vehicle/profile", json={"model": "Giulia"})
    assert (await jget(env, "/api/packs"))[1]["packs"][0]["matches"] == "ja"
    bad = json.loads(EXAMPLE.read_text())
    bad["pids"][0].pop("source")
    assert (await env.post("/api/packs/upload", json=bad)).status == 400
    assert (await env.delete("/api/packs/voorbeeld-alfa-giulia")).status == 200
    assert (await env.delete("/api/packs/voorbeeld-alfa-giulia")).status == 404
    fd = FormData()
    fd.add_field("file", EXAMPLE.read_bytes(), filename="pack.json")
    assert (await (await env.post("/api/custom-pids/import", data=fd)).json())["pack"] == "voorbeeld-alfa-giulia"
    st, ex = await jget(env, "/api/packs/example")
    assert ex["id"] == "voorbeeld-alfa-giulia"


async def test_first_the_model_and_the_long_make_list_only_on_request(env):
    job = await (await env.post("/api/vehicle/probe", json={})).json()
    await wait_job(env, job["id"])
    _st, pr = await jget(env, "/api/vehicle/probe")
    own = pr["result"]
    assert own["make_left"] > 1000 and len(own["commands"]) < 100 and "7E1.7E9.2204FE" in own["commands"]
    assert (await env.post("/api/vehicle/probe", json={"part": "alles"})).status == 400
    general = [c for c in env.mgr.profile().commands if c.layer == "obdb_make"]
    env.mgr.profile().commands[:] = [c for c in env.mgr.profile().commands if c.layer != "obdb_make"] + general[:5]       # five are enough to see it work
    job = await (await env.post("/api/vehicle/probe", json={"part": "merk"})).json()
    await wait_job(env, job["id"])
    both = env.mgr.probe_result()
    assert both["make_left"] == 0 and set(own["commands"]) < set(both["commands"]) and both["counts"]["antwoordt"] >= 1     # the first answers stay


async def test_attribution_endpoint(env):
    st, a = await jget(env, "/api/attribution")
    ids = {s["id"]: s for s in a["sources"]}
    assert st == 200 and ids["obdb"]["license"] == "CC-BY-SA-4.0" and ids["opendbc"]["license"] == "MIT"
    assert ids["obdex"]["license"] == "CC0-1.0" and ids["wal33d"]["license"] == "MIT" and "changes_nl" in ids["obdb"]
    assert a["used_for_this_car"][0]["repo"] == "Alfa-Romeo-Giulia" and a["used_for_this_car"][0]["url"] == "https://github.com/OBDb/Alfa-Romeo-Giulia"
    st, full = await jget(env, "/api/attribution?full=1")
    assert len(full["obdb_repos"]) > 500 and all(r["url"].startswith("https://github.com/OBDb/") for r in full["obdb_repos"])


async def test_models_dbc_and_dtc_endpoints(env):
    st, m = await jget(env, "/api/vehicle/models")
    alfa = next(x for x in m["makes"] if x["key"] == "alfaromeo")
    assert st == 200 and "Tonale" in alfa["models_without_data"] and alfa["has_make_set"]
    st, d = await jget(env, "/api/vehicle/dbc")
    assert any(x["name"] == "fca_giorgio.dbc" for x in d["dbc"])
    r = await env.get("/api/vehicle/dbc/fca_giorgio.dbc")
    assert r.status == 200 and "BO_ 222 EPS_1" in await r.text()
    assert (await env.get("/api/vehicle/dbc/..%2Fx.dbc")).status == 404
    st, j = await jget(env, "/api/kb/dtc-pack/P1031?make=Chrysler")
    assert "HO2S" in j["title_en"] and j["pack"]["make_specific"]["chrysler"]


async def test_bad_input_everywhere_is_a_dutch_400(env):
    for path, body in (("/api/vehicle/probe", {"keys": "nope"}), ("/api/vehicle/profile", {"engine": 5}), ("/api/custom-pids", {"name": 5}),
                       ("/api/packs/upload", {"id": "x"})):
        r = await env.post(path, json=body)
        assert r.status == 400 and (await r.json())["error"]
    r = await env.post("/api/vehicle/probe", data="x=1", headers={"Content-Type": "text/plain"})
    assert r.status in (400, 415)


async def test_probe_job_is_exclusive(env):
    env.sess.adapter.delay = 0.05
    r1 = await env.post("/api/vehicle/probe", json={})
    from autocan.core.model import Busy
    with pytest.raises(Busy):
        env.mgr.start_probe({})
    await env.mgr.jobs.cancel((await r1.json())["id"])
    assert env.mgr.jobs.get((await r1.json())["id"]).state == "cancelled"


async def test_shutdown_stops_the_poller(env):
    await env.mgr.poller.start(env.mgr.select_commands({"keys": ["mfr.giulia_atf_t"]}))
    task = env.mgr.poller._task
    await env.mgr.shutdown()
    assert task.done() and not env.mgr.poller.running


async def test_values_separates_the_standard_obd_values_from_the_extra_ones(env):
    """Mode-01 commands show the same value as the normal OBD list: they are flagged and not counted in the 'extra' numbers
    every screen quotes (one count, no 1976 / 500 / 496 mix)."""
    mgr = env.mgr
    await env.post("/api/vehicle/profile", json={"make": "Jeep", "model": "Wrangler", "year": 2019})
    prof = mgr.profile()
    res = mgr.values(limit=1)
    items = mgr.values(limit=5000)["items"]
    assert res["total"] == len(items) > 1 and len(mgr.values(limit=1)["items"]) == 1
    assert res["extra_total"] == sum(1 for i in items if not i["standard"]) and res["extra_total"] <= res["total"]
    assert all(i["standard"] == (next(c for c, s in prof.signals() if c.key == i["command"]).service == 1) for i in items)
    assert res["extra_answered"] == 0 and res["probed"] is False
