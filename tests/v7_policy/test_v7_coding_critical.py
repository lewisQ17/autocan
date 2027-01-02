"""v7 (docs/V7.md §2): coding a drive-critical module (engine, gearbox, ABS/ESC, EPB, steering, airbag, radar, camera) is
possible for a HUMAN only: backup first, read-back, way back, stationary + known speed 0, engine off, wired adapter, battery
>= 12.2 V or a charger, noodstop off, and a second confirmation that names the module as rijkritisch. Agents never. VIN,
identification DIDs and immobilizer/keys/gateway modules stay refused."""
import json

import pytest

from autocan.core.model import Blocked
from autocan.session.coding import CodingManager
from autocan.session.errors import BadRequest, NotFound
from autocan.session.guard import Guard
from autocan.session.sgw import SgwDetector
from autocan.session.signals import SignalBus
from tests.learn.learn_fakes import Clock, FakeAdapter, FakeSettings

DID = 0x0510
ECM = {"key": "7e0", "tx_id": 0x7E0, "rx_id": 0x7E8, "extended": False, "bus": 0, "name": "Motor (ECM)",
       "identification": [{"did": 0xF197, "name": "n", "value": "ECM MM10JA"}]}
ABS = {"key": "abs", "tx_id": 0x18DA28F1, "rx_id": 0x18DAF128, "extended": True, "bus": 0, "name": "ABS",
       "identification": [{"did": 0xF197, "name": "n", "value": "ABS ESC MODULE"}]}
BCM = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0, "name": "Bodycomputer",
       "identification": [{"did": 0xF197, "name": "n", "value": "BODYCOMPUTER"}]}
RFH = {"key": "rfh", "tx_id": 0x18DAC7F1, "rx_id": 0x18DAF1C7, "extended": True, "bus": 0, "name": "RF HUB",
       "identification": [{"did": 0xF197, "name": "n", "value": "RF HUB"}]}
IMMO = {"key": "immo", "tx_id": 0x18DAC8F1, "rx_id": 0x18DAF1C8, "extended": True, "bus": 0, "name": "Immobilizer",
        "identification": [{"did": 0xF197, "name": "n", "value": "IMMOBILIZER"}]}
SGW = {"key": "sgw", "tx_id": 0x18DAC9F1, "rx_id": 0x18DAF1C9, "extended": True, "bus": 0, "name": "Gateway",
       "identification": [{"did": 0xF197, "name": "n", "value": "SECURITY GATEWAY"}]}
VIN = "ZARFAEBN7J7000000"


class Env:
    def __init__(self, tmp):
        self.clock = Clock()
        self.bus = SignalBus()
        self.settings = FakeSettings(allow_write=True, allow_send=True)
        self.guard = Guard(self.settings, self.bus, [], tmp / "g.json", clock=self.clock)
        self.ad = FakeAdapter({DID: bytes([0x01, 0x02, 0x03, 0x04]), 0xF190: VIN.encode(),
                               0x0600: b"\x00" + VIN.encode() + b"\x00"})
        self.battery = 12.6
        ecus = {e["key"]: e for e in (ECM, ABS, BCM, RFH, IMMO, SGW)}

        def find(key):
            if key not in ecus:
                raise NotFound("weg")
            return ecus[key]
        self.mgr = CodingManager(self.guard, lambda: self.ad, tmp / "backups", find, lambda: VIN, lambda: self.battery,
                                 SgwDetector(self.settings), clock=self.clock)
        self.tmp = tmp
        self.stopped()

    def stopped(self, speed=0.0, rpm=0.0):
        self.bus.publish("speed", speed, source="obd", t=self.clock())
        self.bus.publish("rpm", rpm, source="obd", t=self.clock())

    def writes(self):
        return [p for p in self.ad.requests if p[0] == 0x2E]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


CH = [{"index": 1, "value": 0x22}]


async def _plan(env, key="7e0", did=DID, changes=CH):
    return await env.mgr.plan_critical(key, did, changes, human=True)


# ---- allowed path ----------------------------------------------------------------------------------------------------------
async def test_human_codes_the_engine_module_with_backup_readback_and_journal(env):
    p = await _plan(env)
    assert p["critical"]["module_nl"] == "Motor (ECM)" and "rijkritisch" in p["critical"]["confirm_nl"]
    assert p["diff"] == [{"index": 1, "before": "02", "after": "22"}]
    assert env.writes() == []
    r = await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)
    assert r["ok"] and r["verified"] and r["backup"]
    assert env.ad.dids[DID] == bytes([0x01, 0x22, 0x03, 0x04])
    log = env.mgr.critical_log()
    assert log and log[-1]["module"] == "Motor (ECM)" and log[-1]["ok"] is True and log[-1]["backup"] == r["backup"]
    # the way back: the human restores the backup
    back = await env.mgr.restore(r["backup"], True, False, human=True, critical_confirm="motor (ecm)", wired=True)
    assert back["ok"] and env.ad.dids[DID] == bytes([0x01, 0x02, 0x03, 0x04])


async def test_mask_change_keeps_other_bits(env):
    p = await _plan(env, changes=[{"index": 0, "mask": 0xF0, "value": 0x50}])
    assert p["diff"][0]["after"] == "51"


async def test_charger_stands_in_for_unknown_battery(env):
    env.battery = None
    p = await _plan(env, key="abs")
    r = await env.mgr.apply(p["plan_id"], True, True, human=True, critical_confirm="ABS", wired=True)
    assert r["ok"]


# ---- refused paths -----------------------------------------------------------------------------------------------------------
async def test_agent_cannot_plan_or_apply(env):
    with pytest.raises(Blocked, match="voorstel"):
        await env.mgr.plan_critical("7e0", DID, CH, human=False)
    p = await _plan(env)
    with pytest.raises(Blocked):
        await env.mgr.apply(p["plan_id"], True, False)                      # the agent tool path: no human flag
    with pytest.raises(Blocked):
        await env.mgr.apply(p["plan_id"], True, False, human=False, critical_confirm="Motor (ECM)", wired=True)
    assert env.writes() == []


async def test_old_plan_path_still_refuses_critical(env):
    with pytest.raises(Blocked, match="alleen-lezen|rijkritisch"):
        await env.mgr.plan("7e0", DID, [{"byte": 166, "or": 0x8C}])


@pytest.mark.parametrize("confirm", [None, "", "ABS", True, "Motor"])
async def test_missing_or_wrong_second_confirmation(env, confirm):
    p = await _plan(env)
    with pytest.raises(Blocked, match="rijkritisch"):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm=confirm, wired=True)
    assert env.writes() == []


async def test_first_confirmation_needed(env):
    p = await _plan(env)
    with pytest.raises(Blocked):
        await env.mgr.apply(p["plan_id"], False, False, human=True, critical_confirm="Motor (ECM)", wired=True)


async def test_low_battery_refused(env):
    env.battery = 12.1
    p = await _plan(env)
    with pytest.raises(Blocked, match="accu"):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)
    assert env.writes() == []


@pytest.mark.parametrize("speed,rpm,needle", [(12.0, 0.0, "stilstand"), (0.0, 800.0, "motor")])
async def test_moving_or_engine_running_refused(env, speed, rpm, needle):
    p = await _plan(env)
    env.stopped(speed, rpm)
    with pytest.raises(Blocked, match=needle):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)
    assert env.writes() == []


async def test_unknown_speed_refused(env):
    p = await _plan(env)
    env.clock.t += 60
    with pytest.raises(Blocked, match="snelheid"):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)


@pytest.mark.parametrize("wired", [False, None])
async def test_wireless_or_unknown_adapter_refused(env, wired):
    p = await _plan(env)
    with pytest.raises(Blocked, match="kabel"):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=wired)


async def test_estop_and_write_switch(env):
    p = await _plan(env)
    env.guard.trip_estop("test")
    with pytest.raises(Blocked, match="noodstop"):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)
    env.guard.release_estop()
    env.settings["allow_write"] = False
    with pytest.raises(Blocked, match="Schrijven"):
        await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)


@pytest.mark.parametrize("key", ["rfh", "immo", "sgw"])
async def test_keys_immobilizer_gateway_never(env, key):
    with pytest.raises(Blocked):
        await env.mgr.plan_critical(key, DID, CH, human=True)


async def test_body_module_of_the_catalogue_car_uses_the_normal_coding_path(env):
    with pytest.raises(Blocked, match="Scan je auto eerst"):                 # not known yet: nobody can say which rules hold
        await env.mgr.plan_critical("740", DID, CH, human=True)
    env.mgr._make, env.mgr._model = lambda: "Alfa Romeo", lambda: "Giulia"
    with pytest.raises(Blocked, match="carrosserie|gewone"):
        await env.mgr.plan_critical("740", DID, CH, human=True)


async def test_body_module_of_another_make_has_the_same_strict_way_in_and_back(env):
    env.mgr._make, env.mgr._model = lambda: "Volkswagen", lambda: "Golf"
    with pytest.raises(Blocked):
        await env.mgr.plan_critical("740", DID, CH)                  # not a person
    p = await _plan(env, key="740")
    assert "rijkritisch" not in p["critical"]["confirm_nl"] and p["critical"]["own"]
    for kw in ({"critical_confirm": "Bodycomputer", "wired": None}, {"critical_confirm": "x", "wired": True}):
        with pytest.raises(Blocked):
            await env.mgr.apply(p["plan_id"], True, False, human=True, **kw)
    assert env.writes() == []
    r = await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="bodycomputer", wired=True)
    assert r["ok"] and env.ad.dids[DID] == bytes([0x01, 0x22, 0x03, 0x04])
    with pytest.raises(Blocked):
        await env.mgr.restore(r["backup"], True, False, agent=True)
    with pytest.raises(Blocked):
        await env.mgr.restore(r["backup"], True, False)
    back = await env.mgr.restore(r["backup"], True, False, human=True, critical_confirm="Bodycomputer", wired=True)
    assert back["ok"] and env.ad.dids[DID] == bytes([0x01, 0x02, 0x03, 0x04])


@pytest.mark.parametrize("did", [0xF190, 0xF18C, 0xF1A0, 0xF187])
async def test_vin_serial_and_identification_dids_never(env, did):
    env.ad.dids[did] = b"\x00" * 17
    with pytest.raises(Blocked):
        await env.mgr.plan_critical("7e0", did, CH, human=True)


async def test_block_holding_the_vin_cannot_change_the_vin(env):
    with pytest.raises(Blocked, match="chassisnummer|VIN"):
        await env.mgr.plan_critical("7e0", 0x0600, [{"index": 3, "value": 0x41}], human=True)
    # a byte outside the VIN text in the same block is fine
    p = await env.mgr.plan_critical("7e0", 0x0600, [{"index": 0, "value": 0x01}], human=True)
    assert p["diff"][0]["index"] == 0


async def test_writing_a_new_vin_like_text_refused(env):
    env.ad.dids[0x0700] = b"\x00" * 20
    changes = [{"index": i + 1, "value": c} for i, c in enumerate(b"WVWZZZ1JZXW000001")]
    with pytest.raises(Blocked, match="chassisnummer|VIN"):
        await env.mgr.plan_critical("7e0", 0x0700, changes, human=True)


@pytest.mark.parametrize("changes", [[], "x", [{"index": 99, "value": 1}], [{"index": 0, "value": 300}],
                                     [{"index": 0}], [{"index": True, "value": 1}]])
async def test_bad_changes(env, changes):
    with pytest.raises((BadRequest, Blocked)):
        await env.mgr.plan_critical("7e0", DID, changes, human=True)


async def test_critical_restore_by_agent_refused(env):
    p = await _plan(env)
    r = await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Motor (ECM)", wired=True)
    with pytest.raises(Blocked):
        await env.mgr.restore(r["backup"], True, False, agent=True)
    with pytest.raises(Blocked, match="rijkritisch"):
        await env.mgr.restore(r["backup"], True, False, human=True, critical_confirm=None, wired=True)
    assert env.ad.dids[DID] == bytes([0x01, 0x22, 0x03, 0x04])


async def test_guard_api(env):
    assert env.guard.is_critical_coding_module(ECM) and env.guard.is_critical_coding_module(ABS)
    assert not env.guard.is_critical_coding_module(BCM)
    with pytest.raises(Blocked):
        env.guard.check_module_allowed(ECM)                                  # default unchanged
    env.guard.check_module_allowed(ECM, critical_human=True)
    for e in (RFH, IMMO, SGW):
        with pytest.raises(Blocked):
            env.guard.check_module_allowed(e, critical_human=True)
    with pytest.raises(Blocked, match="kabel"):
        env.guard.check_coding(ECM, 12.6, False, critical_human=True, wired=False)
    env.guard.check_coding(ECM, 12.6, False, critical_human=True, wired=True)
    with pytest.raises(Blocked):
        env.guard.check_coding(ECM, 12.6, False)


@pytest.mark.parametrize("name", ["KOMBI BODY", "BODYCOMPUTER INSTRUMENT CLUSTER"])
async def test_a_box_that_is_also_the_dashboard_is_never_written(env, monkeypatch, name):
    env.mgr._make, env.mgr._model = lambda: "Volkswagen", lambda: "Golf"
    monkeypatch.setitem(BCM["identification"][0], "value", name)
    with pytest.raises(Blocked):
        await env.mgr.plan_critical("740", DID, CH, human=True)


async def test_undo_on_the_stelvio_stays_the_ordinary_one(env):
    env.mgr._make, env.mgr._model = lambda: "Alfa Romeo", lambda: "Stelvio"
    assert env.mgr._own_car() is False and env.mgr._own_restore(BCM, {}) is False
    with pytest.raises(Blocked, match="gewone"):
        await env.mgr.plan_critical("740", DID, CH, human=True)
    env.mgr._make, env.mgr._model = lambda: "Alfa Romeo", lambda: "Giulietta"
    assert env.mgr._own_car() is True and env.mgr._own_restore(BCM, {}) is True and env.mgr._own_restore(BCM, {"index_base": 0}) is False


async def test_way_back_when_the_make_is_forgotten_says_what_to_do(env):
    env.mgr._make, env.mgr._model = lambda: "Volkswagen", lambda: "Golf"
    p = await _plan(env, key="740")
    r = await env.mgr.apply(p["plan_id"], True, False, human=True, critical_confirm="Bodycomputer", wired=True)
    env.mgr._make = lambda: None
    with pytest.raises(Blocked, match="Scan je auto eerst"):
        await env.mgr.restore(r["backup"], True, False, human=True, critical_confirm="Bodycomputer", wired=True)
    env.mgr._make = lambda: "Volkswagen"
    assert (await env.mgr.restore(r["backup"], True, False, human=True, critical_confirm="Bodycomputer", wired=True))["ok"]
