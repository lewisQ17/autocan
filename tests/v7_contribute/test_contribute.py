"""Help mee (docs/CONTRIBUTIONS.md), in AutoCAN: it keeps a list on this computer and makes the text of a GitHub issue. It sends nothing itself."""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, _UI_ONLY_V7, error_mw
from autocan.script.store import Stored
from autocan.service import contribute as ct
from autocan.service.community import REPO

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v7_share"))
from test_v7_share import base_recipe  # noqa: E402

TOKEN = "t-help"
UI = {UI_HEADER: TOKEN, "Origin": "http://127.0.0.1"}
VIN = "ZARFAEBN7J7123456"
P = "/api/v7/community/contribute"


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
    jobs = []
    sess = SimpleNamespace(home=tmp_path, vehicle=car(), sim=False, coding=SimpleNamespace(on_result=None), vehicles=None, scripts=None,
                           v6=SimpleNamespace(owner=None, engine=SimpleNamespace(history=lambda since=None, until=None: [j for j in jobs if j["started"] >= (since or 0)])))
    sess._is_simulation = lambda: sess.sim
    app = web.Application(middlewares=[error_mw])
    app[UI_TOKEN_KEY] = TOKEN
    monkeypatch.setattr(ct, "default_names", lambda: ["jansens"])
    c = ct.add_routes(app, sess, clock=Clock())
    async with TestClient(TestServer(app, host="127.0.0.1")) as http:
        async def call(method, path="", body=None, status=200):
            r = await http.request(method, P + path, json=body, headers=UI)
            data = await r.json()
            assert r.status == status, data
            return data
        yield SimpleNamespace(http=http, call=call, sess=sess, c=c, jobs=jobs, home=tmp_path)
    c.close()


def run(rid="run_1", state="gelukt", **kw):
    return {"id": rid, "recipe_id": "giorgio_x", "state": state, "started": Clock.t + 10, "ended": Clock.t + 20, "module_name": "Body",
            "stop_reason_nl": None, "steps": [], "demo": False, **kw}


# ---- nothing without a yes -----------------------------------------------------------------------------------------
async def test_off_by_default_and_nothing_is_collected(env):
    env.jobs.append(run())
    env.c.coding_result("bcm", 0x2F10, {"ok": True})
    env.c.collect()
    s = await env.call("GET")
    assert s["enabled"] is False and s["asked"] is False and s["waiting"] == []
    assert not (env.home / "contribute.json").exists()                      # nothing is kept either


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
    assert [i["kind"] for i in env.c.waiting()] == ["idea"]
    env.jobs.append(run())
    env.c.collect()
    assert len(env.c.waiting()) == 1 and env.c.status()["enabled"] is False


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


# ---- the GitHub issue ------------------------------------------------------------------------------------------------
def issue(post):
    u = urlsplit(post["url"])
    return f"{u.scheme}://{u.netloc}{u.path}", {k: v[0] for k, v in parse_qs(u.query).items()}


async def idea(env, text="Support my Golf"):
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": text}, "confirm": True})


async def test_the_issue_holds_what_was_shown_and_opens_in_this_repository(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await idea(env)
    post = await env.call("POST", "/post")
    where, q = issue(post)
    assert where == f"https://github.com/{REPO}/issues/new" and q["template"] == "contribution.yml" and "Alfa Romeo Giulia" in q["title"]
    assert post["complete"] is True and len(post["url"]) <= 6000 and q["data"] == post["text"]
    d = json.loads(post["text"])
    assert d["autocan_contribution"] == ct.SCHEMA and set(d) == {"autocan_contribution", "app", "items"}
    assert [(i["kind"], i["data"]) for i in d["items"]] == [(i["kind"], i["data"]) for i in env.c.waiting()]
    assert all(set(i) == {"kind", "day", "car", "data"} for i in d["items"])       # no number that ties posts together
    assert len(env.c.waiting()) == 2 and env.c.status()["shared"] == 0              # opening GitHub is not the same as posting


async def test_only_a_person_says_that_it_was_posted(env):
    await idea(env, "a")
    post = await env.call("POST", "/post")
    await idea(env, "b")
    s = await env.call("POST", "/posted", {"ids": post["ids"]})
    assert [w["data"]["text"] for w in s["waiting"]] == ["b"] and s["shared"] == 1
    await env.call("POST", "/posted", {"ids": "x"}, status=400)
    await env.call("POST", "/post", {})
    await env.call("POST", "/posted", {"ids": [w["id"] for w in s["waiting"]]})
    await env.call("POST", "/post", {}, status=400)                                 # nothing waiting


async def test_a_long_text_does_not_go_in_the_address_and_is_copied(env):
    part = {"what": "script", "name": "Long", "about": "", "text": "when temp < 5\n" * 900, "own_work": True}
    await env.call("POST", "/add", {"kind": "part", "confirm": True, "data": part})
    post = await env.call("POST", "/post")
    _, q = issue(post)
    assert post["complete"] is False and "data" not in q and len(post["url"]) < 500
    assert json.loads(post["text"])["items"][0]["data"]["text"][:2] == ["when temp < 5", "when temp < 5"]     # one line per line: readable on GitHub


async def test_one_issue_never_gets_larger_than_github_takes(env):
    part = {"what": "script", "name": "Big", "about": "", "text": "x = 1  # " + "y" * 30000, "own_work": True}
    for _ in range(3):
        await env.call("POST", "/add", {"kind": "part", "confirm": True, "data": part})
    post = await env.call("POST", "/post")
    assert len(post["ids"]) == 1 and len(post["text"]) <= ct.MAX_POST and post["left"] == 2
    r = await env.http.post(P + "/add", json={"kind": "part", "confirm": True, "data": {**part, "text": "z" * (ct.MAX_POST + 1)}}, headers=UI)
    assert r.status == 403 and "pull request" in (await r.json())["error"]


async def test_hidden_characters_are_visible_in_the_text(env):
    await idea(env, "a\u202eb \u00e9")
    assert "\\u202e" in (await env.call("POST", "/post"))["text"]


async def test_text_pushed_out_of_sight_is_refused_before_it_is_posted(env):
    """The same rule as at approval, so nobody posts something that is refused afterwards."""
    data = {"what": "script", "name": "x", "about": "", "text": "x = 1" + " " * 60 + "y = 2\n", "own_work": True}
    r = await env.call("POST", "/add", {"kind": "part", "confirm": True, "data": data}, status=400)
    assert "spaties" in r["error"] or "spaces" in r["error"]
    assert env.c.waiting() == []


def test_there_is_no_address_to_send_to():
    src = Path(ct.__file__).read_text("utf-8")
    assert not any(x in src for x in ("urllib.request", "urlopen", "opener", "http_get", "socket"))


async def test_waiting_item_can_be_removed(env):
    await idea(env)
    await env.call("DELETE", f"/{env.c.waiting()[0]['id']}")
    assert env.c.waiting() == []


async def test_switching_off_drops_waiting_automatic_items(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "a"}, "confirm": True})
    await env.call("PUT", "", {"enabled": False})
    assert [i["kind"] for i in env.c.waiting()] == ["idea"]


async def test_state_survives_a_restart_and_a_damaged_file_means_off(env):
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    again = ct.Contributor(env.sess, clock=Clock())
    assert again.status()["enabled"] is True and len(again.waiting()) == 1
    (env.home / "contribute.json").write_text("{broken")
    assert ct.Contributor(env.sess, clock=Clock()).status()["enabled"] is False


async def test_queue_is_bounded(env, monkeypatch):
    monkeypatch.setattr(ct, "MAX_WAITING", 3)
    for i in range(3):
        await env.call("POST", "/add", {"kind": "idea", "data": {"text": str(i)}, "confirm": True})
    await env.call("POST", "/add", {"kind": "idea", "data": {"text": "4"}, "confirm": True}, status=403)
    await env.call("PUT", "", {"enabled": True})
    env.c.collect()
    assert len(env.c.waiting()) == 3


# ---- only a human --------------------------------------------------------------------------------------------------
async def test_only_a_human_in_the_app(env):
    for m, p in (("GET", ""), ("PUT", ""), ("GET", "/parts"), ("POST", "/preview"), ("POST", "/add"), ("POST", "/post"), ("POST", "/posted"), ("DELETE", "/abc")):
        assert _UI_ONLY_V7.match(P + p)
        assert (await env.http.request(m, P + p, json={} if m != "GET" else None)).status == 403


# ---- in the real app -----------------------------------------------------------------------------------------------
async def test_wired_into_the_real_app(tmp_path, monkeypatch):
    from autocan.functions.routes import FUNCTIONS_KEY
    from autocan.server.app import SESSION_KEY, make_app
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    app = make_app()
    sess = app[SESSION_KEY]
    learn = app[FUNCTIONS_KEY].learn
    monkeypatch.setattr(learn, "export", lambda ids=None: {"format": "f", "version": 1, "recipes": [{"id": "r1", "name": "Camera on"}]})
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        h = {UI_HEADER: app[UI_TOKEN_KEY], "Origin": f"http://127.0.0.1:{c.port}"}
        r = await c.get(P, headers=h)
        assert r.status == 200 and (await r.json())["enabled"] is False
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
    c = ct.Contributor(SimpleNamespace(home=tmp_path), functions=lambda: SimpleNamespace(learn=mine))
    (p,) = [x for x in c.parts() if x["what"] == "setting"]
    item, _ = c.build("part", {**p, "about": "", "own_work": True})
    got = theirs.import_json(item["data"]["text"], human=True)
    assert len(theirs.export()["recipes"]) == 1, got
    assert theirs.export()["recipes"][0]["id"] == ex["recipes"][0]["id"]
    assert theirs.export()["recipes"][0]["origin"] != ex["recipes"][0]["origin"]          # "from somebody else, not verified"
