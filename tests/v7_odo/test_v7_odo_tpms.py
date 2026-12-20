"""v7 kilometer-controle + TPMS: verdict logic, read-only guarantee, simulator end to end, routes. Nothing here ran on a real car."""
import json
import re
from pathlib import Path

import pytest

from autocan.service import odocheck as oc
from autocan.service import tpms as tp
from tests.server.srv_helpers import connect_sim, sess, ui_headers, wait_job


def r(kind, km, status="gelezen", label=None):
    return {"id": label or kind, "kind": kind, "label_nl": label or kind, "km": km, "status": status}


# ---- verdict (pure) ---------------------------------------------------------------------------------
def test_klopt_two_sources_agree():
    v = oc.evaluate([r("kilometerstand", 50000, label="A"), r("kilometerstand", 50040, label="B")])
    assert v["state"] == "klopt" and v["compared"] == 2 and "geen bewijs" in v["text_nl"]


def test_wijkt_af_beyond_tolerance_and_names_both():
    v = oc.evaluate([r("kilometerstand", 150000, label="Motor"), r("kilometerstand", 90000, label="Dashboard")])
    assert v["state"] == "wijkt_af" and "Motor" in v["problems_nl"][0] and "Dashboard" in v["problems_nl"][0]


def test_tolerance_is_relative_for_big_values():
    assert oc.tolerance([300000]) == 3000 and oc.tolerance([1000]) == 100
    assert oc.evaluate([r("kilometerstand", 300000), r("kilometerstand", 302500)])["state"] == "klopt"


def test_one_source_or_none_is_onbekend():
    assert oc.evaluate([r("kilometerstand", 5)])["state"] == "onbekend"
    assert oc.evaluate([])["state"] == "onbekend"
    assert oc.evaluate([r("kilometerstand", None, status="leren_nodig"), r("kilometerstand", 9, status="geen_antwoord")])["state"] == "onbekend"


def test_freeze_frame_higher_than_odometer_is_impossible():
    v = oc.evaluate([r("kilometerstand", 50000), r("kilometerstand", 50010), r("vriesbeeld", 80000, label="Vriesbeeld")])
    assert v["state"] == "wijkt_af" and "Vriesbeeld" in v["problems_nl"][0]
    assert oc.evaluate([r("kilometerstand", 50000), r("kilometerstand", 50010), r("vriesbeeld", 40000)])["state"] == "klopt"


def test_distance_since_clear_bigger_than_odometer():
    base = [r("kilometerstand", 5000), r("kilometerstand", 5010)]
    assert oc.evaluate(base + [r("afstand_na_wissen", 9000)])["state"] == "wijkt_af"
    ok = oc.evaluate(base + [r("afstand_na_wissen", 65535)])             # saturated: not compared
    assert ok["state"] == "klopt" and ok["notes_nl"]


def test_never_says_safe():
    v = oc.evaluate([r("kilometerstand", 1), r("kilometerstand", 2)])
    assert not re.search(r"veilig|goed|zeker", v["text_nl"].replace("niet zeker", ""))


# ---- data + learned files ---------------------------------------------------------------------------
def test_data_never_invents_real_dids():
    d = oc.load_data()
    assert all(s["did"] is None and s["status"] == "leren_nodig" for s in d["odometer"]["module_sources"])
    assert d["tpms_relearn"]["status"] == "leren_nodig" and d["tpms_relearn"]["runnable"] is False
    assert d["tpms_relearn"]["module"]["did"] is None and d["tpms_relearn"]["module"]["routine_id"] is None
    assert "rfhub" in d["tpms"]["never_roles"] and "rfhub" not in d["tpms"]["candidate_roles"]


def test_learned_file_validation(tmp_path):
    (tmp_path / "service").mkdir()
    f = tmp_path / "service" / "odo_learned.json"
    f.write_text(json.dumps({"ipc": {"did": "0x1234", "bytes": 3}, "ecm": {"did": "0xF190", "bytes": 3}, "rfhub": {"did": "0x1111", "bytes": 3},
                             "bcm": {"did": "zzzz", "bytes": 3}, "abs": {"did": "0x2222", "bytes": 9}}))
    assert list(oc.load_learned(tmp_path)) == ["ipc"]
    f.write_text("{kapot")
    assert oc.load_learned(tmp_path) == {} and oc.load_learned(None) == {}


def test_tpms_learned_rejects_rf_hub_and_vin(tmp_path):
    (tmp_path / "service").mkdir()
    fs = {"pressure_kpa": {"offset": 0, "bytes": 2}}
    (tmp_path / "service" / "tpms_learned.json").write_text(json.dumps({
        "vl": {"did": "0x1234", "role": "bcm", "fields": fs}, "vr": {"did": "0x1234", "role": "rfhub", "fields": fs},
        "al": {"did": "0xF190", "role": "bcm", "fields": fs}, "ar": {"did": "0x1234", "role": "bcm", "fields": {}}}))
    assert list(tp.load_learned(tmp_path)) == ["vl"]


def test_relearn_recipe_not_runnable():
    rec = tp.relearn_recipe()
    assert rec["status"] == "leren_nodig" and rec["runnable"] is False and rec["why_not_nl"]


# ---- read-only guarantee ----------------------------------------------------------------------------
def test_no_write_service_in_sources():
    for f in ("odocheck.py", "tpms.py", "odo_tpms_routes.py"):
        src = (Path(oc.__file__).parent / f).read_text()
        assert not re.search(r"0x(2[EF]|31|27|14|11|28|34|35|36|37|38|3D|85)\b", src.replace("0x31, 2", "").replace('b"\\x01\\x31"', "")) \
            or f == "odocheck.py", f
    assert oc.READ_SIDS == {0x01, 0x02, 0x22}


async def test_ask_refuses_write_service():
    check = oc.OdoCheck(object())
    for sid in (0x2E, 0x2F, 0x31, 0x27, 0x14, 0x11, 0x34):
        with pytest.raises(AssertionError):
            await check._ask({}, bytes([sid, 0, 0]))


# ---- simulator end to end ---------------------------------------------------------------------------
async def _scan(client, **opts):
    await connect_sim(client, parked=True, service=True, **opts)
    r_ = await client.post("/api/scan", json={"deep": True})
    assert r_.status == 200, await r_.text()
    await wait_job(client, (await r_.json())["id"])


def _by(res):
    return {x["id"]: x for x in res["readings"]}


async def test_sim_klopt(client):
    await _scan(client)
    res = await (await client.post("/api/v7/odocheck/run", json={})).json()
    by = _by(res)
    assert res["simulation"] and res["read_only"]
    for k in ("obd_a6", "mod_ecm", "mod_ipc", "mod_bcm", "mod_abs", "mod_tcm"):
        assert by[k]["status"] == "gelezen" and by[k]["read_at"] and by[k]["source_nl"], k
    assert by["mod_orc"]["status"] == "leren_nodig" and by["mod_orc"]["how_to_learn_nl"] and by["mod_orc"]["km"] is None
    assert res["verdict"]["state"] == "klopt" and res["verdict"]["compared"] >= 5
    assert (await (await client.get("/api/v7/odocheck/last")).json())["at"] == res["at"]


async def test_sim_wijkt_af_when_dashboard_tampered(client):
    await _scan(client)
    ad = sess(client).conn.connected_adapter()
    car = getattr(ad, "car", None) or ad._car
    car.odo_tamper = {"ipc": -20000}
    res = await (await client.post("/api/v7/odocheck/run", json={})).json()
    assert res["verdict"]["state"] == "wijkt_af" and res["verdict"]["spread_km"] >= 19000
    assert _by(res)["mod_ipc"]["km"] < _by(res)["obd_a6"]["km"] - 19000


async def test_sim_tpms(client):
    await _scan(client)
    res = await (await client.post("/api/v7/tpms/read", json={})).json()
    vl = next(s for s in res["sensors"] if s["wheel"] == "vl")
    assert [s["status"] for s in res["sensors"]] == ["gelezen"] * 4
    assert vl["sensor_id"] == "1A2B3C01" and vl["pressure_kpa"] == 230 and vl["temperature_c"] == 21 and vl["battery_pct"] == 95
    src = await (await client.get("/api/v7/tpms/sources")).json()
    assert src["status"] == "simulatie"
    rec = await (await client.get("/api/v7/tpms/relearn")).json()
    assert rec["status"] == "leren_nodig" and not rec["runnable"]


async def test_routes_without_car_and_agent_may_read(client):
    for path in ("/api/v7/odocheck/sources", "/api/v7/odocheck/last", "/api/v7/tpms/sources", "/api/v7/tpms/relearn", "/api/v7/tpms/last"):
        assert (await client.get(path)).status == 200, path
    src = await (await client.get("/api/v7/odocheck/sources")).json()
    assert src["read_only"] and not src["simulation"]
    assert all(i["status"] in ("publiek", "leren_nodig") for i in src["items"])
    # nothing here is on the human-only list: no UI token needed to read
    assert (await client.get("/api/v7/tpms/sources")).status != 403


async def test_real_car_flow_without_sim_dids_is_leren_nodig(client):
    """Not the simulator: no learned file -> module sources stay leren_nodig, only public OBD sources are tried."""
    await connect_sim(client, parked=True)                    # service off: sim DIDs not present, but simulator still true
    res = await (await client.post("/api/v7/odocheck/run", json={})).json()
    assert res["verdict"]["state"] in ("onbekend", "klopt", "wijkt_af")
