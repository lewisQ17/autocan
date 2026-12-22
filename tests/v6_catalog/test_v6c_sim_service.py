"""VirtualCar(service=True): 0x2F / 0x31 / 0x2E / 0x27 / 0x19 06 over raw UDS, and every bundled sim recipe step answered.
Simulation only: the ids are the simulator's own, not FCA numbers."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from autocan.service import catalog
from autocan.sim import VirtualCar
from autocan.sim import ecus as sim_ecus

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sim"))
from sim_helpers import Tester  # noqa: E402

ROLE_KEY = {"ecm": "ECM", "tcm": "TCM", "abs": "ABS", "eps": "EPS", "epb": "EPB", "bcm": "BCM", "ipc": "IPC", "rfhub": "RFHUB",
            "radar": "RADAR", "camera": "CAMERA"}


class Rig:
    def __init__(self, car: VirtualCar):
        self.car, self.t = car, Tester(car)
        self.addr = {d["key"]: (d["tx_id"], d["extended"]) for d in car.describe()}

    async def send(self, key: str, payload: str | bytes) -> bytes:
        tx, ext = self.addr[key]
        data = bytes.fromhex(payload) if isinstance(payload, str) else payload
        out = await self.t.request(tx, data, ext=ext, window=0.3)
        assert out, f"{key}: geen antwoord op {data.hex()}"
        return next(iter(out.values()))[-1]

    async def nrc(self, key: str, payload: str) -> int:
        r = await self.send(key, payload)
        assert r[0] == 0x7F, r.hex()
        return r[2]


async def make(**kw) -> Rig:
    kw.setdefault("parked", True)
    car = VirtualCar(broadcast=False, service=True, **kw)
    await car.start()
    car.service.time_scale = 0.02
    return Rig(car)


@pytest.fixture
async def rig():
    r = await make()
    yield r
    await r.car.stop()


@pytest.fixture
async def diesel():
    r = await make(diesel=True)
    yield r
    await r.car.stop()


# ---- defaults stay as before ---------------------------------------------------------------------------
async def test_without_the_service_option_nothing_changes():
    car = VirtualCar(broadcast=False, parked=True)
    await car.start()
    try:
        assert [e.key for e in car.ecus] == ["ECM", "TCM", "ABS", "EPS", "BCM", "IPC", "RADAR", "CAMERA"]
        t = Tester(car)
        out = await t.request(0x18DA60F1, bytes.fromhex("1003"), ext=True)
        out = await t.request(0x18DA60F1, bytes.fromhex("31010F01"), ext=True)
        assert next(iter(out.values()))[-1][:2] == b"\x7f\x31"
    finally:
        await car.stop()


async def test_service_option_adds_epb_and_rfhub_without_duplicates():
    for obdb in (False, True):
        car = VirtualCar(broadcast=False, service=True, obdb=obdb)
        keys = [e["key"] for e in car.describe()]
        assert keys.count("EPB") == 1 and keys.count("RFHUB") == 1
        assert len({(e["tx_id"], e["extended"]) for e in car.describe()}) == len(keys)
    epb = next(e for e in car.describe() if e["key"] == "EPB")
    assert epb["extended"] and epb["name"] == "Elektrische parkeerrem (simulatie)"
    assert VirtualCar.from_options({"service": True}).service_enabled


# ---- 0x2F ------------------------------------------------------------------------------------------------
async def test_io_control_needs_session_03(rig):
    assert await rig.nrc("IPC", "2FB10103" + "32") == 0x7F
    assert rig.car.service.io_active("IPC") == {}


async def test_io_control_round_trip_and_return_control(rig):
    assert (await rig.send("IPC", "1003"))[0] == 0x50
    r = await rig.send("IPC", "2FB1010332")
    assert r == bytes.fromhex("6FB1010332")
    assert rig.car.service.io_active("IPC") == {0xB101: b"\x32"}
    r = await rig.send("IPC", "2FB10100")
    assert r[0] == 0x6F and rig.car.service.io_active("IPC") == {}
    assert rig.car.service.last_requests("IPC")[0] == bytes.fromhex("2FB1010332")


async def test_io_errors(rig):
    await rig.send("IPC", "1003")
    assert await rig.nrc("IPC", "2FB9990100") == 0x31                  # unknown DID
    assert await rig.nrc("IPC", "2FB10109") == 0x31                    # bad control
    assert await rig.nrc("IPC", "2FB10103") == 0x13                    # state missing
    assert await rig.nrc("IPC", "2FB1010301FF") == 0x13                # too long
    assert await rig.nrc("IPC", "2FB1010365") == 0x31                  # 101 > 100
    assert await rig.nrc("IPC", "2F") == 0x13


async def test_io_refused_while_moving_and_with_wrong_engine_state(rig):
    for key in ("ABS", "ECM", "EPB"):
        await rig.send(key, "1003")
    rig.car.service.set_env(speed_kmh=30.0)
    assert await rig.nrc("ABS", "2FB3010301") == 0x22
    rig.car.service.set_env(speed_kmh=0.0, engine=True)
    assert await rig.nrc("ABS", "2FB3010301") == 0x22                  # pump test: engine must be off
    assert await rig.nrc("EPB", "2FB4010301") == 0x22
    rig.car.service.set_env(engine=False)
    assert await rig.nrc("ECM", "2FB2020301") == 0x22                  # injector cut: engine must run
    assert (await rig.send("ABS", "2FB3010301"))[0] == 0x6F
    rig.car.service.set_env(engine=True)
    assert (await rig.send("ECM", "2FB2020304"))[0] == 0x6F
    assert await rig.nrc("ECM", "2FB2020305") == 0x31                  # cylinder 5 does not exist
    assert rig.car.service.io_active("ECM") == {0xB202: b"\x04"}


async def test_return_control_is_always_allowed_even_when_moving(rig):
    await rig.send("ABS", "1003")
    await rig.send("ABS", "2FB3010301")
    rig.car.service.set_env(speed_kmh=50.0)
    assert (await rig.send("ABS", "2FB30100"))[0] == 0x6F
    assert rig.car.service.io_active("ABS") == {}


async def test_io_is_returned_when_the_session_ends(rig):
    await rig.send("IPC", "1003")
    await rig.send("IPC", "2FB1010332")
    assert rig.car.service.io_active("IPC")
    await rig.send("IPC", "1001")
    assert rig.car.service.io_active("IPC") == {}


async def test_io_is_released_after_the_s3_timeout(rig, monkeypatch):
    monkeypatch.setattr(sim_ecus, "S3_SERVER", 0.4)
    await rig.send("IPC", "1003")
    await rig.send("IPC", "2FB1010332")
    await asyncio.sleep(0.2)
    assert rig.car.service.io_active("IPC") == {0xB101: b"\x32"}
    await asyncio.sleep(0.5)
    assert rig.car.service.io_active("IPC") == {}
    assert rig.car.ecu("IPC").session == 1
    assert await rig.nrc("IPC", "2FB1010332") == 0x7F                  # session 01 again


async def test_tester_present_keeps_io_alive(rig, monkeypatch):
    monkeypatch.setattr(sim_ecus, "S3_SERVER", 0.5)
    await rig.send("IPC", "1003")
    await rig.send("IPC", "2FB1010332")
    for _ in range(4):
        await asyncio.sleep(0.25)
        rig.t.send(*[rig.addr["IPC"][0]], bytes([2, 0x3E, 0x80]), rig.addr["IPC"][1])
    await asyncio.sleep(0.05)
    assert rig.car.service.io_active("IPC")


# ---- 0x31 ------------------------------------------------------------------------------------------------
async def test_routine_start_result_stop(rig):
    await rig.send("IPC", "1003")
    assert await rig.nrc("IPC", "31030F01") == 0x24                    # result before start
    assert await rig.nrc("IPC", "31020F01") == 0x24                    # stop before start
    assert await rig.send("IPC", "31010F01") == bytes.fromhex("71010F01")
    assert rig.car.service.routine_state("IPC", 0x0F01) in ("running", "done")
    await asyncio.sleep(0.1)
    assert await rig.send("IPC", "31030F01") == bytes.fromhex("71030F0100")
    assert rig.car.service.routine_state("IPC", 0x0F01) == "done"
    assert rig.car.service.value("IPC", 0xB103) == b"\x3a\x98"
    assert await rig.send("IPC", "22B103") == bytes.fromhex("62B1033A98")


async def test_routine_busy_stop_and_double_start():
    r = await make()
    try:
        r.car.service.time_scale = 5.0
        await r.send("EPB", "1003")
        assert (await r.send("EPB", "31010F11"))[0] == 0x71
        assert r.car.service.routine_state("EPB", 0x0F11) == "running"
        assert await r.send("EPB", "31030F11") == bytes.fromhex("71030F1101")
        assert await r.nrc("EPB", "31010F11") == 0x24
        assert await r.send("EPB", "31020F11") == bytes.fromhex("71020F11")
        assert r.car.service.routine_state("EPB", 0x0F11) == "stopped"
        assert r.car.service.value("EPB", 0xB402) == b"\x00"             # stopped: no effect
    finally:
        await r.car.stop()


async def test_routine_errors(rig):
    assert await rig.nrc("EPB", "31010F11") == 0x7F                    # not in session 03
    await rig.send("EPB", "1003")
    assert await rig.nrc("EPB", "31010FFF") == 0x31
    assert await rig.nrc("EPB", "31090F11") == 0x12
    assert await rig.nrc("EPB", "3101") == 0x13
    assert await rig.nrc("EPB", "31010F1100") == 0x13                  # data where none expected
    rig.car.service.set_env(speed_kmh=12.0)
    assert await rig.nrc("EPB", "31010F11") == 0x22
    rig.car.service.set_env(speed_kmh=0.0, engine=True)
    assert await rig.nrc("EPB", "31010F11") == 0x22                    # EPB service wants engine off


async def test_sas_fails_when_the_wheels_are_not_straight(rig):
    await rig.send("EPS", "1003")
    rig.car.service.set_env(engine=True, steering_deg=15.0)
    assert (await rig.send("EPS", "31010F21"))[0] == 0x71
    await asyncio.sleep(0.2)
    assert await rig.send("EPS", "31030F21") == bytes.fromhex("71030F2102")
    assert rig.car.service.value("EPS", 0xB501) == b"\x00"
    rig.car.service.set_env(steering_deg=0.0)
    await rig.send("EPS", "31010F21")
    await asyncio.sleep(0.2)
    assert await rig.send("EPS", "31030F21") == bytes.fromhex("71030F2100")
    assert rig.car.service.value("EPS", 0xB501) == b"\x01"


@pytest.mark.parametrize("rid, did, env", [(0x0F52, 0xB303, "slope_deg"), (0x0F53, 0xB304, "brake_pct")])
async def test_brake_module_calibrations_refuse_a_wrong_situation(rig, rid, did, env):
    """Acceleration sensors need a level car, the brake pressure sensor a released pedal."""
    await rig.send("ABS", "1003")
    for value, result, learned in ((10.0, 0x02, b"\x00"), (0.0, 0x00, b"\x01")):
        rig.car.service.set_env(**{env: value})
        assert (await rig.send("ABS", f"3101{rid:04X}"))[0] == 0x71
        await asyncio.sleep(0.2)
        assert await rig.send("ABS", f"3103{rid:04X}") == bytes([0x71, 0x03, rid >> 8, rid & 0xFF, result])
        assert rig.car.service.value("ABS", did) == learned


async def test_abs_bleed_takes_a_wheel_number(rig):
    await rig.send("ABS", "1003")
    assert await rig.nrc("ABS", "31010F51") == 0x13
    assert await rig.nrc("ABS", "31010F5109") == 0x31
    for w in (1, 2, 3, 4):
        assert (await rig.send("ABS", f"31010F510{w}"))[0] == 0x71
        await asyncio.sleep(0.1)
    assert rig.car.service.value("ABS", 0xB302) == b"\x0f"


async def test_dpf_regeneration_only_on_the_diesel(rig, diesel):
    for r, ok in ((rig, False), (diesel, True)):
        await r.send("ECM", "1003")
        r.car.service.set_env(engine=True)
        resp = await r.send("ECM", "31010F41")
        assert (resp[0] == 0x71) is ok
        if not ok:
            assert resp[2] == 0x31
    assert diesel.car.service.value("ECM", 0xB204) == b"\x50"
    await asyncio.sleep(1.0)
    assert diesel.car.service.routine_state("ECM", 0x0F41) == "done"
    assert diesel.car.service.value("ECM", 0xB204) == b"\x05"
    assert await rig.nrc("ECM", "22B204") == 0x31                      # petrol car: no soot DID


# ---- 0x2E ------------------------------------------------------------------------------------------------
async def test_battery_registration_write_and_read_back(rig):
    assert await rig.nrc("BCM", "2EB002004601") == 0x7F                # session
    await rig.send("BCM", "1003")
    assert await rig.send("BCM", "22B002") == bytes.fromhex("62B002000000")
    assert await rig.send("BCM", "2EB002004601") == bytes.fromhex("6EB002")
    assert await rig.send("BCM", "22B002") == bytes.fromhex("62B002004601")
    assert await rig.nrc("BCM", "2EB0020046") == 0x13
    assert await rig.nrc("BCM", "2EB002000501") == 0x31                # 5 Ah is no car battery
    assert await rig.nrc("BCM", "2EB002004609") == 0x31                # unknown type
    assert await rig.nrc("BCM", "2EB003" + "01") == 0x22               # read-only DID: refused like every other write
    rig.car.service.set_env(speed_kmh=9.0)
    assert await rig.nrc("BCM", "2EB002004601") == 0x22


async def test_injector_codes_diesel_only_with_read_back(rig, diesel):
    code = "11223344556677"
    await diesel.send("ECM", "1003")
    assert await diesel.send("ECM", "2EB211" + code) == bytes.fromhex("6EB211")
    assert await diesel.send("ECM", "22B211") == bytes.fromhex("62B211" + code)
    assert await diesel.nrc("ECM", "2EB211" + code[:-2]) == 0x13
    diesel.car.service.set_env(engine=True)
    assert await diesel.nrc("ECM", "2EB212" + code) == 0x22            # engine must be off
    await rig.send("ECM", "1003")
    assert await rig.nrc("ECM", "2EB211" + code) == 0x31               # petrol: no injector codes


async def test_the_proxi_write_path_is_untouched():
    r = await make(proxi=True)
    try:
        await r.send("BCM", "1003")
        proxi_did = f"{r.car.proxi_did:04X}"
        data = bytes(r.car.proxi).hex()
        assert (await r.send("BCM", "2E" + proxi_did + data))[0] == 0x6E
        assert len(r.car.proxi_writes) == 1
        assert (await r.send("BCM", "2EB002004601"))[0] == 0x6E          # service DID on the same module
    finally:
        await r.car.stop()


# ---- 0x27 ------------------------------------------------------------------------------------------------
async def test_security_routine_needs_the_owners_key(rig, sim_key_fn):
    await rig.send("IPC", "1003")
    assert await rig.nrc("IPC", "31010FA1") == 0x33
    seed = (await rig.send("IPC", "2701"))[2:]
    assert len(seed) == 4
    assert await rig.nrc("IPC", "2702" + sim_key_fn(seed, 1).hex()) == 0x35      # the car has no key function of its own
    assert await rig.nrc("IPC", "31010FA1") == 0x33
    rig.car.service.set_security_key(sim_key_fn)
    seed = (await rig.send("IPC", "2701"))[2:]
    assert await rig.nrc("IPC", "2702" + b"\x00\x00\x00\x00\x01".hex()) == 0x35
    seed = (await rig.send("IPC", "2701"))[2:]
    assert await rig.send("IPC", "2702" + sim_key_fn(seed, 1).hex()) == b"\x67\x02"
    assert rig.car.service.unlocked("IPC")
    assert (await rig.send("IPC", "31010FA1"))[0] == 0x71
    await asyncio.sleep(0.1)
    assert await rig.send("IPC", "31030FA1") == bytes.fromhex("71030FA100")
    assert all(not q.hex().startswith("2702") or len(q) == 2 for q in rig.car.service.last_requests("IPC"))   # keys are never kept
    await rig.send("IPC", "1001")
    assert not rig.car.service.unlocked("IPC")


async def test_three_wrong_keys_lock_the_attempts(rig, sim_key_fn):
    rig.car.service.set_security_key(sim_key_fn)
    await rig.send("IPC", "1003")
    codes = []
    for _ in range(3):
        await rig.send("IPC", "2701")
        codes.append(await rig.nrc("IPC", "2702AABBCCDD01"))
    assert codes == [0x35, 0x35, 0x36]


async def test_bcm_security_with_bcm_lock_keeps_its_old_behaviour():
    r = await make(proxi=True, bcm_lock=True)
    try:
        await r.send("BCM", "1003")
        assert len((await r.send("BCM", "2701"))) == 6                   # seed from ecus.py, never accepts a key
        assert await r.nrc("BCM", "2702AABBCCDD") == 0x35
    finally:
        await r.car.stop()


# ---- 0x19 04 / 06 on more modules --------------------------------------------------------------------------
async def dtc_list(rig, key):
    r = await rig.send(key, "190208")
    assert r[:3] == bytes([0x59, 0x02, 0xFF])
    body = r[3:]
    return [(body[i:i + 3], body[i + 3]) for i in range(0, len(body), 4)]


@pytest.mark.parametrize("key", ["ABS", "EPS", "BCM", "IPC", "ECM"])
async def test_snapshot_and_extended_data_on_all_modules(rig, key):
    await rig.send(key, "1003")
    dtcs = await dtc_list(rig, key)
    assert dtcs, key
    dtc, status = dtcs[0]
    snap = await rig.send(key, "1904" + dtc.hex() + "01")
    assert snap[:2] == b"\x59\x04" and snap[2:5] == dtc and len(snap) > 6
    ext = await rig.send(key, "1906" + dtc.hex() + "FF")
    assert ext[:6] == b"\x59\x06" + dtc + bytes([status]) and ext[6] == 0x01 and ext[8] == 0x02 and len(ext) == 10
    one = await rig.send(key, "1906" + dtc.hex() + "02")
    assert one[6:] == b"\x02" + ext[9:10]
    assert await rig.nrc(key, "1906" + dtc.hex() + "05") == 0x31
    assert await rig.nrc(key, "1906FFFFFF01") == 0x31
    assert await rig.nrc(key, "190601") == 0x13


async def test_extended_data_still_works_behind_a_closed_gateway():
    r = await make(sgw="present")
    try:
        dtc, _ = (await dtc_list(r, "ABS"))[0]
        assert (await r.send("ABS", "1906" + dtc.hex() + "FF"))[0] == 0x59
    finally:
        await r.car.stop()


# ---- the security gateway ------------------------------------------------------------------------------------
async def test_a_closed_gateway_refuses_every_write_service():
    r = await make(sgw="present")
    try:
        for payload in ("2FB1010332", "31010F01", "2EB002004601", "2701"):
            assert await r.nrc("ECM", payload) == 0x33
        assert r.car.service.io_active("IPC") == {}
    finally:
        await r.car.stop()


async def test_bypass_and_absent_gateway_accept_the_services():
    r = await make(sgw="bypass")
    try:
        await r.send("IPC", "1003")
        assert (await r.send("IPC", "2FB1010332"))[0] == 0x6F
    finally:
        await r.car.stop()


# ---- every step of every sim recipe is answered ------------------------------------------------------------------
PARAM_DEFAULTS = {"code_1": "11223344556677", "code_2": "AABBCCDDEEFF00", "code_3": "0123456789ABCD",
                  "code_4": "FEDCBA98765432", "accu_hex": "004601", "cilinder": "02"}


def _param(value: str | None, params: dict[str, str]) -> str:
    if value and value.startswith("param:"):
        return params[value[6:]]
    return value or ""


async def run_recipe(rig: Rig, recipe: dict, key_fn) -> None:
    svc = rig.car.service
    key = ROLE_KEY[recipe["module"]["role"]]
    svc.set_env(reset=True, engine=recipe["preconditions"]["engine"] == "draait", speed_kmh=0.0, steering_deg=0.0)
    params = {p["name"]: PARAM_DEFAULTS.get(p["name"], p.get("default", "")) for p in recipe["params"]}
    touched: list[str] = []
    for st in recipe["steps"]:
        typ = st["type"]
        if typ == "session":
            assert (await rig.send(key, f"10{st['session']:02X}"))[0] == 0x50, st
        elif typ == "security":
            seed = (await rig.send(key, "2701"))[2:]
            assert (await rig.send(key, "2702" + key_fn(seed, st["level"]).hex())) == b"\x67\x02"
        elif typ == "routine":
            r = await rig.send(key, f"3101{st['_rid']:04X}{_param(st.get('data'), params)}".replace("3101", f"31{ {'start': 1, 'stop': 2, 'result': 3}[st['op']]:02X}"))
            assert r[0] == 0x71, (recipe["id"], st, r.hex())
        elif typ == "poll":
            for _ in range(200):
                r = await rig.send(key, f"3103{st['_rid']:04X}")
                assert r[0] == 0x71, (recipe["id"], r.hex())
                if r[-1:].hex() == st["until_hex"]:
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail(f"{recipe['id']}: poll bleef hangen")
        elif typ == "io":
            ctl = {"return_control": 0, "reset_to_default": 1, "freeze": 2, "short_term_adjust": 3}[st["control"]]
            r = await rig.send(key, f"2F{st['_did']:04X}{ctl:02X}{_param(st.get('state'), params)}")
            assert r[0] == 0x6F, (recipe["id"], st, r.hex())
            touched.append(key)
        elif typ == "write":
            r = await rig.send(key, f"2E{st['_did']:04X}{_param(st['data'], params)}")
            assert r[0] == 0x6E, (recipe["id"], st, r.hex())
    for v in recipe["verify"]:
        if v["type"] == "read_did":
            r = await rig.send(key, f"22{v['_did']:04X}")
            assert r[3:].hex().upper() == _param(v["expect"], params).upper(), (recipe["id"], v, r.hex())
        elif v["type"] == "routine_result":
            r = await rig.send(key, f"3103{v['_rid']:04X}")
            assert r[-1:].hex() == v["expect"], (recipe["id"], r.hex())
    assert svc.io_active(key) == {}, "every IO test ends with returnControl"
    await rig.send(key, "1001")


def _sim_items():
    return [i for i in catalog.load_bundled() if i["group"] == "sim_virtualcar"]


@pytest.mark.parametrize("recipe", _sim_items(), ids=lambda r: r["id"])
async def test_every_sim_recipe_runs_on_the_virtual_car(recipe, sim_key_fn):
    rig = await make(diesel=bool(recipe.get("diesel_only")))
    try:
        rig.car.service.set_security_key(sim_key_fn)
        await run_recipe(rig, recipe, sim_key_fn)
    finally:
        await rig.car.stop()
