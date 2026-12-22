"""Help mee (docs/CONTRIBUTIONS.md), client side: nothing leaves without a yes, everything is shown first, and all of it can be taken back.
The receiver here is a fake one on this computer; no test touches the real network."""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, _UI_ONLY_V7, error_mw
from autocan.script.store import Stored
from autocan.service import contribute as ct
from autocan.session.errors import BadRequest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v7_share"))
from test_v7_share import base_recipe  # noqa: E402

TOKEN = "t-help"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}
VIN = "ZARFAEBN7J7123456"
P = "/api/v7/community/contribute"


class Receiver:
    def __init__(self):
        self.posts, self.deletes, self.status, self.reject = [], [], 200, set()

    async def post(self, r):
        body = await r.json()
        if self.status != 200:
            return web.json_response({"message": "x"}, status=self.status, headers={"Retry-After": "60"})
        self.posts.append((dict(r.headers), body))
        ids = [i["id"] for i in body["items"]]
        return web.json_response({"accepted": [i for i in ids if i not in self.reject], "rejected": [{"id": i, "reason": "no"} for i in ids if i in self.reject]})

    async def delete(self, r):
        self.deletes.append(r.headers.get("X-Contributor"))
        return web.json_response({"deleted": 3}, status=self.status)

    @property
    def items(self):
        return [i for _h, b in self.posts for i in b["items"]]


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def car(**kw):
    v = {"vin": VIN, "scanned_at": Clock.t + 5, "vin_info": {"manufacturer": "Alfa Romeo", "model": "Giulia", "model_year": 2018, "serial": "123456"},
         "ecus": [{"key": "bcm", "name": "Body", "tx_id": 0x18DA40F1, "extended": True, "identification": [
             {"did": 0xF190, "value": VIN}, {"did": 0xF18C, "value": "SER-998877"}, {"did": 0xF187, "value": "52105"}, {"did": 0x1234, "value": "owner-note"}]}]}
    v.update(kw)
    return v


@pytest.fixture
async def env(tmp_path, monkeypatch):
    rec = Receiver()
    srv_app = web.Application()
    srv_app.router.add_post("/v1/contributions", rec.post)
    srv_app.router.add_delete("/v1/contributions", rec.delete)
    srv = TestServer(srv_app, host="127.0.0.1")
    await srv.start_server()
    jobs = []
    sess = SimpleNamespace(home=tmp_path, vehicle=car(), sim=False, coding=SimpleNamespace(on_result=None), vehicles=None, scripts=None,
                           v6=SimpleNamespace(owner=None, engine=SimpleNamespace(history=lambda since=None, until=None: [j for j in jobs if j["started"] >= (since or 0)])))
    sess._is_simulation = lambda: sess.sim
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    monkeypatch.setattr(ct, "default_names", lambda: ["jansens"])
    c = ct.add_routes(app, sess, url=str(srv.make_url("/")).rstrip("/"), allow_test_http=True, clock=Clock())
    async with TestClient(TestServer(app, host="127.0.0.1")) as http:
        async def call(method, path="", body=None, status=200):
            r = await http.request(method, P + path, json=body, headers=UI)
            data = await r.json()
            assert r.status == status, data
            return data
        yield SimpleNamespace(http=http, call=call, rec=rec, sess=sess, c=c, jobs=jobs, home=tmp_path)
    c.close()
    await srv.close()


def run(rid="run_1", state="gelukt", **kw):
    return {"id": rid, "recipe_id": "giorgio_x", "state": state, "started": Clock.t + 10, "ended": Clock.t + 20, "module_name": "Body",
            "stop_reason_nl": None, "steps": [], "demo": False, **kw}


# ---- nothing without a yes -----------------------------------------------------------------------------------------
async def test_off_by_default_and_nothing_is_collected_or_sent(env):
    env.jobs.append(run())
    env.c.coding_result("bcm", 0x2F10, {"ok": True})
    env.c.collect()
    await env.c.flush()
    s = await env.call("GET")
    assert s["enabled"] is False and s["asked"] is False and s["waiting"] == [] and env.rec.posts == []
    assert not (env.home / "contribute.json").exists()                      # not even an identifier is made


async def test_yes_collects_only_what_happens_afterwards(env):
    env.jobs.append(run("run_old", started=Clock.t - 100, ended=Clock.t - 90))
    env.sess.vehicle = car(scanned_at=Clock.t - 50)
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    assert env.c.waiting() == []
    env.jobs.append(run("run_new"))
    env.sess.vehicle = car()
    env.c.collect()
    assert sorted(i["kind"] for i in env.c.waiting()) == ["car", "result"]
    env.c.collect()
    assert len(env.c.waiting()) == 2                                       # the same run and scan are taken once


async def test_no_is_remembered_and_yes_must_be_a_real_yes(env):
    assert (await env.call("PUT", "", {"enabled": False}))["asked"] is True
    for v in ("yes", 1, None):
        await env.call("PUT", "", {"enabled": v}, status=400)
    assert env.c.status()["enabled"] is False


async def test_simulated_car_is_never_shared(env):
    await env.call("PUT", "", {"enabled": True})
    env.sess.sim = True
    env.jobs.append(run(demo=True))
    env.c.coding_result("bcm", 0x2F10, {"ok": True})
    env.c.collect()
    assert env.c.waiting() == []


# ---- what an item holds --------------------------------------------------------------------------------------------
async def test_car_item_has_part_numbers_but_never_vin_or_serial(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    it = env.c.waiting()[0]
    assert it["car"] == {"make": "Alfa Romeo", "model": "Giulia", "year": "2018", "engine": ""}
    assert it["data"]["modules"] == [{"name": "Body", "address": "0x18DA40F1", "ident": [{"did": "0xF187", "value": "52105"}]}]
    raw = json.dumps(env.c.waiting())
    for secret in (VIN, "123456", "SER-998877", "owner-note", "0xF190", "0xF18C"):
        assert secret not in raw


@pytest.mark.parametrize("state,reason,outcome,nrc", [
    ("gelukt", None, "ok", ""), ("niet_gelukt", "ECU weigert dienst 31: beveiligd (NRC 33).", "refused", "33"),
    ("fout", "Verbinding weg.", "failed", ""), ("gestopt", "Gestopt.", None, ""), ("niet_te_controleren", None, None, "")])
async def test_run_outcomes(env, state, reason, outcome, nrc):
    await env.call("PUT", "", {"enabled": True})
    env.sess.vehicle = {}
    env.jobs.append(run(state=state, stop_reason_nl=reason))
    env.c.collect()
    got = [i["data"] for i in env.c.waiting()]
    assert got == ([] if outcome is None else [{"what": "giorgio_x", "outcome": outcome, "nrc": nrc, "module": "Body"}])


async def test_coding_result_names_the_block_not_its_contents(env):
    await env.call("PUT", "", {"enabled": True})
    env.sess.vehicle = car(scanned_at=None)
    env.sess.coding.on_result("bcm", 0x2F10, {"ok": False, "nrc": 0x33, "explain": VIN, "_block": b"\x01\x02"})
    assert [i["data"] for i in env.c.waiting()] == [{"what": "coding.2f10", "outcome": "refused", "nrc": "33", "module": "Body"}]
    assert VIN not in json.dumps(env.c.waiting())


async def test_internal_error_is_kept_once_without_paths_or_values(env):
    await env.call("PUT", "", {"enabled": True})
    log = logging.getLogger("autocan.test")
    for _ in range(3):
        try:
            raise ValueError(f"seed 4F2A {VIN} for jansens at /Users/jansens/x.py")
        except ValueError:
            log.exception("kapot")
    errs = [i for i in env.c.waiting() if i["kind"] == "error"]
    assert len(errs) == 1
    raw = json.dumps(errs)
    assert "ValueError" in raw and VIN not in raw and "jansens" not in raw and "/Users" not in raw
    assert "4F2A" not in raw                                               # never the message: it can hold anything the car said


# ---- by hand -------------------------------------------------------------------------------------------------------
async def test_preview_shows_exactly_what_is_queued(env):
    body = {"kind": "idea", "data": {"text": f"My car {VIN} mail me a@b.be"}}
    pre = await env.call("POST", "/preview", body)
    assert VIN not in pre["item"]["data"]["text"] and "a@b.be" not in pre["item"]["data"]["text"] and pre["redactions"]
    assert env.c.waiting() == []
    await env.call("POST", "/add", body, status=403)                        # not confirmed
    await env.call("POST", "/add", {**body, "confirm": True})
    assert env.c.waiting()[0]["data"] == pre["item"]["data"]


async def test_a_single_item_by_hand_does_not_switch_automatic_on(env):
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "Support my Golf"}, "confirm": True})
    await env.call("POST", "/send")
    assert [i["kind"] for i in env.rec.items] == ["idea"]
    env.jobs.append(run())
    env.c.collect()
    assert env.c.waiting() == [] and env.c.status()["enabled"] is False


async def test_lock_and_part(env):
    await env.call("POST", "/add", {"kind": "lock", "confirm": True, "data": {"module": "Radio", "address": "0x18DA40F1", "service": "0x27", "id": "",
                                                                             "level": "0x01", "nrc": "33", "want": "Turn on the camera"}})
    part = {"what": "script", "name": "Warm seats", "about": "Turns them on below 5 C", "text": "when temp < 5\n", "own_work": True}
    await env.call("POST", "/add", {"kind": "part", "confirm": True, "data": part})
    assert [i["kind"] for i in env.c.waiting()] == ["lock", "part"] and env.c.waiting()[1]["data"] == part
    await env.call("POST", "/add", {"kind": "part", "confirm": True, "data": {**part, "own_work": False}}, status=400)


@pytest.mark.parametrize("text", ["def security_key(seed, level):\n    return seed", "-----BEGIN RSA PRIVATE KEY-----\nabc", "x = {'security_key': f}"])
async def test_key_material_is_refused(env, text):
    r = await env.call("POST", "/add", {"kind": "part", "confirm": True, "data": {"what": "method", "name": "m", "about": "", "text": text, "own_work": True}}, status=403)
    assert "sleutel" in r["error"].lower() or "key" in r["error"].lower()
    assert env.c.waiting() == []


@pytest.mark.parametrize("kind,data", [("seed", {}), ("idea", {"text": ""}), ("idea", {"text": "x", "vin": VIN}), ("idea", "x"), ("result", {"what": "x"}),
                                       ("part", {"what": "firmware", "name": "x", "about": "", "text": "x", "own_work": True}),
                                       ("part", {"what": "script", "name": "x", "about": "", "text": "x" * (ct.MAX_PART + 1), "own_work": True})])
async def test_bad_items_are_refused(env, kind, data):
    await env.call("POST", "/add", {"kind": kind, "data": data, "confirm": True}, status=400)


async def test_building_blocks_are_listed_without_keys(env):
    from autocan.tune.plugins import plugin_dir
    d = plugin_dir(env.home)
    (d / "keys").mkdir(parents=True)
    (d / "keys" / "mine.py").write_text("def security_key(seed, level): return seed")
    (d / "my_method.py").write_text("NAME = 'x'\n")
    (env.home / "dbc").mkdir()
    (env.home / "dbc" / "golf.dbc").write_text('VERSION ""\n')
    env.sess.vehicles = SimpleNamespace(packs=SimpleNamespace(all=lambda: [{"id": "golf", "name": "Golf 7"}]))
    env.sess.scripts = SimpleNamespace(store=SimpleNamespace(all=lambda: [Stored("warm", "when x\n", True)]))
    parts = (await env.call("GET", "/parts"))["parts"]
    assert sorted((p["what"], p["name"]) for p in parts) == [("carpack", "Golf 7"), ("dbc", "golf"), ("method", "my_method"), ("script", "warm")]
    assert "security_key" not in json.dumps(parts)


async def test_recipe_is_cleaned_and_still_passes_the_import_check(env):
    from autocan.service.recipe_share import check_pack, export_pack
    clean = export_pack([base_recipe("eigen_help_one")])
    pre = await env.call("POST", "/preview", {"kind": "recipe", "data": {"pack": clean}})
    got = pre["item"]["data"]["pack"]
    assert [e["recipe"] for e in got["recipes"]] == [e["recipe"] for e in clean["recipes"]] and pre["redactions"] == {}
    assert ".0" not in json.dumps([e["recipe"]["preconditions"] for e in got["recipes"]])     # a receiver writes 12.0 as 12
    rec = base_recipe("eigen_help_two")
    rec["explain_nl"] += " Voor de auto van jansens, mail a@b.be."
    pre = await env.call("POST", "/preview", {"kind": "recipe", "data": {"pack": export_pack([rec])}})
    raw = json.dumps(pre["item"])
    assert "jansens" not in raw and "a@b.be" not in raw and pre["redactions"]
    assert [x["id"] for x in check_pack(pre["item"]["data"]["pack"])] == ["eigen_help_two"]
    rec["explain_nl"] += f" {VIN}"
    await env.call("POST", "/preview", {"kind": "recipe", "data": {"pack": export_pack([rec])}}, status=400)


async def test_nothing_rides_along_with_a_recipe(env):
    from autocan.service.recipe_share import export_pack, recipe_sha256
    for where in ("pack", "entry", "recipe", "key", "status"):
        pack = export_pack([base_recipe("eigen_help_three")], author="Jan Jansens")
        e = pack["recipes"][0]
        if where == "status":
            e["status"] = f"klaar {VIN}"
        elif where == "key":
            e["recipe"]["module"][f"x {VIN}"] = 1
        else:
            {"pack": pack, "entry": e, "recipe": e["recipe"]}[where]["note"] = "Dorpsstraat 1"
        e["sha256"] = recipe_sha256(e["recipe"])                           # a correct checksum does not make it welcome
        r = await env.http.post(P + "/preview", json={"kind": "recipe", "data": {"pack": pack}}, headers=UI)
        raw = await r.text()
        assert "Dorpsstraat" not in raw and VIN not in raw and "Jansens" not in raw, where


# ---- sending, waiting, taking back ---------------------------------------------------------------------------------
async def test_send_uses_a_random_number_and_nothing_personal(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await env.c.flush()
    headers, body = env.rec.posts[0]
    assert body["schema"] == 1 and len(body["contributor"]) == 64
    assert headers["User-Agent"] == "AutoCAN" and "Cookie" not in headers and "Accept-Language" not in headers
    assert env.c.waiting() == [] and env.c.status()["sent"] == 1
    await env.c.flush()
    assert len(env.rec.posts) == 1                                         # nothing waiting = no request at all


async def test_what_is_removed_or_switched_off_during_sending_does_not_go_after_all(env, monkeypatch):
    monkeypatch.setattr(ct, "MAX_BATCH", 1)
    await env.call("PUT", "", {"enabled": True})
    for t in "ab":
        await env.call("POST", "/add", {"kind": "idea", "data": {"text": t}, "confirm": True})
    env.c.collect()                                                        # third in line: the automatic car item
    first, second = (i["id"] for i in env.c.waiting()[:2])
    real, seen = ct.request, []

    def slow(method, url, body, headers=None, **kw):
        if not seen:
            seen.append(1)
            env.c.remove(second)
            env.c.set_enabled(False)
            with pytest.raises(BadRequest):                                # this one is on its way: say so, do not pretend
                env.c.remove(first)
        return real(method, url, body, headers, **kw)
    monkeypatch.setattr(ct, "request", slow)
    await env.c.flush()
    assert [i["data"] for i in env.rec.items] == [{"text": "a"}]


async def test_waiting_item_can_be_removed_before_it_goes(env):
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "a"}, "confirm": True})
    await env.call("DELETE", f"/{env.c.waiting()[0]['id']}")
    await env.call("POST", "/send")
    assert env.rec.posts == []


async def test_automatic_items_wait_so_they_can_be_seen_first(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await env.c.tick()
    assert env.rec.posts == [] and len(env.c.waiting()) == 1
    env.c._clock.t += ct.HOLD_S + 1
    await env.c.tick()
    env.c._clock.t = Clock.t
    assert len(env.rec.posts) == 1


async def test_failed_send_keeps_items_and_backs_off(env):
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "a"}, "confirm": True})
    env.rec.status = 429
    r = await env.call("POST", "/send")
    assert r["last_error"] and len(r["waiting"]) == 1
    env.rec.status = 200
    env.rec.reject = {env.c.waiting()[0]["id"]}
    r = await env.call("POST", "/send")
    assert r["waiting"] == [] and r["refused"] == 1 and r["sent"] == 0      # refused for good: not tried forever, and said


async def test_receiver_gone_stops_automatic_sending(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    env.rec.status = 410
    await env.c.flush()
    s = env.c.status()
    assert s["enabled"] is False and s["closed"] is True and s["waiting"] == []


async def test_erase_deletes_there_and_here_and_stops(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await env.c.flush()
    who = env.rec.posts[0][1]["contributor"]
    r = await env.call("POST", "/erase", {"confirm": True})
    assert env.rec.deletes == [who] and r["deleted"] == 3
    s = env.c.status()
    assert s["enabled"] is False and s["waiting"] == [] and s["sent"] == 0
    assert who not in (env.home / "contribute.json").read_text()


async def test_erase_that_fails_keeps_the_number_so_it_can_be_tried_again(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await env.c.flush()
    env.rec.status = 500
    await env.call("POST", "/erase", {"confirm": True}, status=400)
    env.rec.status = 200
    await env.call("POST", "/erase", {"confirm": True})
    assert env.rec.deletes[0] == env.rec.deletes[1]


async def test_switching_off_drops_waiting_automatic_items(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "a"}, "confirm": True})
    await env.call("PUT", "", {"enabled": False})
    assert [i["kind"] for i in env.c.waiting()] == ["idea"]


async def test_state_survives_a_restart_and_a_damaged_file_means_off(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    again = ct.Contributor(env.sess, url="https://x.example", clock=Clock())
    assert again.status()["enabled"] is True and len(again.waiting()) == 1
    (env.home / "contribute.json").write_text("{broken")
    assert ct.Contributor(env.sess, url="https://x.example", clock=Clock()).status()["enabled"] is False


async def test_queue_is_bounded(env, monkeypatch):
    monkeypatch.setattr(ct, "MAX_WAITING", 3)
    for i in range(3):
        await env.call("POST", "/add", {"kind": "idea", "data": {"text": str(i)}, "confirm": True})
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "4"}, "confirm": True}, status=403)
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    assert len(env.c.waiting()) == 3


# ---- only a human, only https --------------------------------------------------------------------------------------
async def test_only_a_human_in_the_app(env):
    for m, p in (("GET", ""), ("PUT", ""), ("GET", "/parts"), ("POST", "/preview"), ("POST", "/add"), ("POST", "/send"), ("POST", "/erase"), ("DELETE", "/abc")):
        assert _UI_ONLY_V7.match(P + p)
        assert (await env.http.request(m, P + p, json={} if m != "GET" else None)).status == 403


def test_no_receiver_means_not_available_and_plain_http_is_refused(tmp_path):
    sess = SimpleNamespace(home=tmp_path, vehicle={}, coding=None, v6=None, _is_simulation=lambda: False)
    c = ct.Contributor(sess, url="")
    assert c.status()["available"] is False
    with pytest.raises(BadRequest):
        c.set_enabled(True)
    with pytest.raises(BadRequest):
        ct.request("POST", "http://example.com/v1/contributions", b"{}")


# ---- in the real app -----------------------------------------------------------------------------------------------
async def test_wired_into_the_real_app(tmp_path, monkeypatch):
    from autocan.functions.routes import FUNCTIONS_KEY
    from autocan.server.app import SESSION_KEY, make_app
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    monkeypatch.setenv("AUTOCAN_CONTRIBUTE_URL", "https://receiver.invalid")
    app = make_app()
    sess = app[SESSION_KEY]
    learn = app[FUNCTIONS_KEY].learn
    monkeypatch.setattr(learn, "export", lambda ids=None: {"format": "f", "version": 1, "recipes": [{"id": "r1", "name": "Camera on"}]})
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        h = {UI_HEADER: app[UI_TOKEN_KEY], "Origin": f"http://127.0.0.1:{c.port}"}
        r = await c.get(P, headers=h)
        assert r.status == 200 and (await r.json())["available"] is True
        assert (await c.get(P)).status == 403
        parts = (await (await c.get(P + "/parts", headers=h)).json())["parts"]
        assert ("setting", "Camera on") in [(p["what"], p["name"]) for p in parts]
        assert (await c.put(P, json={"enabled": True}, headers=h)).status == 200
        sess.coding._after_write("bcm", 0x2F10, {"ok": True, "written": True, "_block": b"\x01"})
        monkeypatch.setattr(app[FUNCTIONS_KEY], "confirmed_did", lambda: 0x2F10)
        sess.vehicle = car(scanned_at=4e9)
        got = (await (await c.get(P, headers=h)).json())["waiting"]
        assert [(w["kind"], w["data"].get("what") or w["data"]["settings_did"]) for w in got] == [("result", "coding.2f10"), ("car", "0x2F10")]
    assert not any(type(x).__name__ == "_ErrorTap" for x in logging.getLogger("autocan").handlers)


async def test_a_learned_setting_travels_from_one_owner_to_the_next(tmp_path):
    """learn -> share -> what the preview shows -> another AutoCAN reads it in."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))
    from test_proxi_learn import mk, pair
    mine, theirs = mk(tmp_path / "ik"), mk(tmp_path / "ander")
    before, after = pair()
    mine.store({"name": "Testinstelling aan", "before": before, "after": after, "make": "Alfa Romeo", "model": "Giulia"}, human=True)
    ex = mine.export()
    c = ct.Contributor(SimpleNamespace(home=tmp_path), url="", functions=lambda: SimpleNamespace(learn=mine))
    (p,) = [x for x in c.parts() if x["what"] == "setting"]
    item, _ = c.build("part", {**p, "about": "", "own_work": True})
    got = theirs.import_json(item["data"]["text"], human=True)
    assert len(theirs.export()["recipes"]) == 1, got
    assert theirs.export()["recipes"][0]["id"] == ex["recipes"][0]["id"]
    assert theirs.export()["recipes"][0]["origin"] != ex["recipes"][0]["origin"]          # "from somebody else, not verified"
