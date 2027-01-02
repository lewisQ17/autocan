"""Learning a setting on a make AutoCAN has no codes for, putting it on and back, and giving it to somebody else: on the simulated Golf."""
import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.functions import own
from autocan.functions.learn import clean_where, part_family, setting_changes, setting_state
from autocan.server.app import UI_TOKEN_KEY, make_app

BCM = 0x70E


@pytest.fixture
async def golf(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AUTOCAN_EIGEN", "0")
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}')
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        s = c.server.app_session = next(v for v in c.server.app.values() if type(v).__name__ == "Session")
        head = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": f"http://{c.server.host}:{c.server.port}"}

        async def call(path, body=None, method=None, headers=head, want=200):
            r = await c.request(method or ("GET" if body is None else "POST"), path, json=body, headers=headers)
            d = await r.json()
            assert r.status == want, (path, r.status, d)
            return d

        async def job(d):
            for _ in range(600):
                j = await call(f"/api/jobs/{d['id']}")
                if j["state"] not in ("running", "queued"):
                    return j
                await asyncio.sleep(0.05)
            raise AssertionError("taak hangt")
        await call("/api/connect", {"kind": "simulator", "transport": "virtual", "address": "golf", "options": {"car": "golf", "alles": True, "v3": True, "parked": True, "charger": True}})
        scan = await job(await call("/api/scan", {"deep": True}))
        assert scan["state"] == "done", scan
        ecu = next((e for e in s.vehicle["ecus"] if e["tx_id"] == BCM), None)
        assert ecu, (s.vehicle.get("vin"), [(hex(e["tx_id"]), hex(e["rx_id"])) for e in s.vehicle["ecus"]], scan)
        yield s, call, job, ecu


def block(s):
    """The settings block inside the simulated car: what the menu of the car would change."""
    car = s.conn.connected_adapter()
    while not hasattr(car, "ecus"):
        car = getattr(car, "car", None) or getattr(car, "_car", None) or getattr(car, "bus", None) or car._bus
    ecus = car.ecus.values() if isinstance(car.ecus, dict) else car.ecus
    return next(e for e in ecus if e.key == "BCM").spec.settings[0x0600]


async def learn(s, call, job, ecu):
    own.RANGES["snel"] = (0x05F0, 0x0610)                            # the real range takes minutes
    s.didscan._pace, s.didscan._sweep_gap = 0, 0
    j = await job(await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": "before", "how": "snel"}))
    assert j["state"] == "done", j
    assert (await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": "keep"}))["before"] >= 1
    block(s)[4] |= 0x20                                              # somebody changes one thing in the menu of the car
    j = await job(await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": "after"}))
    row, = j["result"]["changed"]
    assert row["did"] == 0x0600 and row["same_length"]
    return (await call("/api/functions/learned", {"name": "Spiegels inklappen", "before": row["before"], "after": row["after"],
                                                 "where": {"ecu": ecu["key"], "did": row["did"]}}))["recipe"]


async def test_learn_put_back_put_on_and_restore(golf):
    s, call, job, ecu = golf
    r = await learn(s, call, job, ecu)
    assert r["changes"][0]["byte_no"] == 4
    assert r["where"]["tx_id"] == BCM and r["where"]["did"] == 0x0600 and r["can_apply"] == "ja"
    url = f"/api/functions/learned/{r['id']}"
    assert (await call(url + "/state", {}))["state"] == "na"
    await call(url + "/plan", {"want": "na"}, want=400)               # already so
    plan = await call(url + "/plan", {"want": "voor"})
    assert [(d["index"], d["before"], d["after"]) for d in plan["diff"]] == [(4, "20", "00")]
    go = {"plan_id": plan["plan_id"], "confirm": True, "critical_confirm": plan["critical"]["module_nl"]}
    await call("/api/coding/critical/apply", go, want=403)            # writing is off until the person switches it on
    await call("/api/settings", {"allow_write": True}, "PUT")
    await call("/api/coding/critical/apply", {**go, "critical_confirm": "iets anders"}, want=403)
    done = await call("/api/coding/critical/apply", go)
    assert done["ok"] and done["verified"] and block(s)[4] == 0
    assert next(b for b in (await call("/api/coding/backups"))["items"] if b["id"] == done["backup_id"])["critical"] is True
    await call(f"/api/coding/backups/{done['backup_id']}/restore", {"confirm": True}, want=403)      # the way back asks the same as the way in
    back = await call("/api/coding/critical/restore", {"backup_id": done["backup_id"], "confirm": True, "critical_confirm": ecu["name"]})
    assert back["ok"] and block(s)[4] == 0x20


async def test_only_a_person_and_only_what_is_recognised(golf):
    s, call, job, ecu = golf
    r = await learn(s, call, job, ecu)
    url = f"/api/functions/learned/{r['id']}"
    for h in ({}, {"Authorization": "Bearer x"}):
        await call(url + "/plan", {"want": "voor"}, headers=h, want=403)
        await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": "before"}, headers=h, want=403)
    block(s)[:] = block(s)[:-1]                                       # another software version: the block is shorter
    assert (await call(url + "/state", {}))["state"] == "anders"
    await call(url + "/plan", {"want": "voor"}, want=403)


async def test_somebody_else_gets_it_and_can_use_it_on_the_same_model_only(golf):
    s, call, job, ecu = golf
    r = await learn(s, call, job, ecu)
    share = (await call("/api/functions/learned/export"))
    assert "vin" not in json.dumps(share).lower()
    await call(f"/api/functions/learned/{r['id']}", method="DELETE")
    assert (await call("/api/functions/learned/import", share))["added"]
    got = (await call("/api/functions/learned"))["items"][0]
    assert got["where"] == r["where"] and got["can_apply"] == "ja" and got["fits"] == "zelfde_model"
    plan = await call(f"/api/functions/learned/{got['id']}/plan", {"want": "voor"})
    assert "andere auto" in plan["warnings"][0]
    share["recipes"][0]["car"]["model"] = "Polo"
    share["recipes"][0]["name"] = "Van een Polo"
    await call("/api/functions/learned/import", share)
    polo = next(x for x in (await call("/api/functions/learned"))["items"] if x["name"] == "Van een Polo")
    assert polo["can_apply"] == "nee"
    await call(f"/api/functions/learned/{polo['id']}/plan", {"want": "voor"}, want=403)


@pytest.mark.parametrize("name,did,module", [("Kilometerstand aanpassen", 0x0600, BCM), ("Iets", 0x6001, 0x714), ("Iets", 0x2B01, 0x713)])
async def test_never_the_odometer_the_dashboard_or_the_brakes(golf, name, did, module):
    s, call, job, _ = golf
    ecu = next(e for e in s.vehicle["ecus"] if e["tx_id"] == module)
    now = (await s.coding.read_only(ecu["key"], did))
    other = bytes([now[0] ^ 1]) + now[1:]
    r = (await call("/api/functions/learned", {"name": name, "before": other.hex(), "after": now.hex(), "where": {"ecu": ecu["key"], "did": did}}))["recipe"]
    await call(f"/api/functions/learned/{r['id']}/plan", {"want": "voor"}, want=403)
    if module == 0x714:
        await call("/api/coding/critical/plan", {"ecu": ecu["key"], "did": did, "changes": [{"index": 0, "value": 1}]}, want=403)


def test_where_and_state_are_strict():
    ok = {"module": "BCM", "tx_id": 0x70E, "rx_id": 0x778, "did": 0x0600}
    assert clean_where(ok)["did"] == 0x0600
    for bad in ({"did": 0xF190}, {"did": 0}, {"tx_id": 0x70E0}, {"tx_id": True}, {"rx_id": None}, {"did": "0600"}):
        assert clean_where(ok | bad) is None
    ch = [{"index0": 1, "before": "00", "after": "20"}, {"index0": 2, "before": "0F", "after": "0E"}]
    assert setting_state(ch, bytes([9, 0x00, 0x0F]), 3) == "voor" and setting_state(ch, bytes([9, 0x21, 0x0E]), 3) == "na"
    assert setting_state(ch, bytes([9, 0x20, 0x0F]), 3) == "anders" and setting_state(ch, bytes([9, 0]), None) == "anders"
    assert setting_changes(ch, "na") == [{"index": 1, "mask": 0x20, "value": 0x20}, {"index": 2, "mask": 1, "value": 0}]


async def test_another_car_in_between_is_noticed(golf):
    s, call, job, ecu = golf
    own.RANGES["snel"] = (0x05F8, 0x0602)
    s.didscan._pace, s.didscan._sweep_gap = 0, 0
    await job(await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": "before", "how": "snel"}))
    await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": "keep"})
    s.vehicle["vin"] = "WVWZZZAUZKW000002"
    for step in ("after", "keep"):
        d = await call("/api/functions/learned/hunt", {"ecu": ecu["key"], "step": step}, want=400)
        assert "Begin opnieuw" in json.dumps(d)


async def test_a_draft_an_edited_file_and_a_damaged_one_are_never_put_on(golf, tmp_path):
    s, call, job, ecu = golf
    now = (await s.coding.read_only(ecu["key"], 0x0600)).hex()
    draft = {"name": "Van een agent", "before": now, "after": now[:-2] + "55", "where": {"ecu": ecu["key"], "did": 0x0600}}
    r = (await call("/api/functions/learned", draft, headers={}))["recipe"]
    assert r["can_apply"] == "nee" and "where" not in r
    r = await learn(s, call, job, ecu)
    path = next((tmp_path / "home").rglob(f"{r['id']}.json"))
    good = json.loads(path.read_text())
    path.write_text(json.dumps({**good, "changes": [{**good["changes"][0], "after": "FF"}]}))
    assert next(x for x in (await call("/api/functions/learned"))["items"] if x["id"] == r["id"])["can_apply"] == "nee"
    await call(f"/api/functions/learned/{r['id']}/plan", {"want": "voor"}, want=403)
    for bad in ({"dumps": 5}, {"car": 5}, {"car": {"make": 5, "model": "Golf"}}, {"changes": [5]}, {"provenance": None}, {"where": "x"}):
        path.write_text(json.dumps({**good, **bad}))
        assert r["id"] not in [x["id"] for x in (await call("/api/functions/learned"))["items"]], bad
        await call(f"/api/functions/learned/{r['id']}/state", {}, want=404)


@pytest.mark.parametrize("change", [{"length": None}, {"rx_id": 0x716}, {"part": "3G0937086"}, {"part": None, "year": 1999}, {"other_bits": True}, {"module": "Radio"}])
async def test_what_somebody_else_learned_has_to_fit_this_computer(golf, change):
    s, call, job, ecu = golf
    r = await learn(s, call, job, ecu)
    share = await call("/api/functions/learned/export")
    await call(f"/api/functions/learned/{r['id']}", method="DELETE")
    it = share["recipes"][0]
    it["name"] = "Van iemand anders"
    if "length" in change:
        it["dumps"]["length"] = None
    if "part" in change:
        it["where"]["part"] = change["part"]
    if "year" in change:
        it["car"]["year"] = change["year"]
    if "other_bits" in change:                                        # the same bit, in a byte that holds something else in this car
        it["changes"][0].update(before="41", after="61")
    it["where"].update({k: v for k, v in change.items() if k in ("rx_id", "module")})
    await call("/api/functions/learned/import", share)
    got = (await call("/api/functions/learned"))["items"]
    for x in got:
        d = await call(f"/api/functions/learned/{x['id']}/plan", {"want": "voor"}, want=400 if "rx_id" in change else 403)
        assert d


def test_part_family():
    assert part_family("5Q0 937 084 AB") == part_family("5Q0937084C") == "5Q0937084" and part_family(None) == part_family("AB") == ""
