import asyncio
import json

import pytest

from autocan.core.model import Blocked
from autocan.session.coding import CodingManager, explain_write_failure
from autocan.session.errors import BadRequest, NotFound
from autocan.session.guard import Guard
from autocan.session.sgw import SgwDetector
from autocan.session.signals import SignalBus
from autocan.core.model import NoData
from autocan.protocols.uds import UdsNegative
from learn_fakes import Clock, FakeAdapter, FakeSettings

DID = 0x2023


def block(base=0, b88=0xAC, b166=0x20):
    b = bytearray(0x80 | (i & 0x7F) for i in range(210))
    for i in (159, 166, 167, 177, 202, 108):
        b[i - base] = 0
    b[88 - base] = b88
    b[166 - base] = b166
    b[66 - base] = 0x55
    return bytes(b)


BCM = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0, "name": "Bodycomputer",
       "identification": [{"did": 0xF197, "name": "n", "value": "BODYCOMPUTER"}]}
ECM = {"key": "7e0", "tx_id": 0x7E0, "rx_id": 0x7E8, "extended": False, "bus": 0, "name": "Motor (ECM)",
       "identification": [{"did": 0xF197, "name": "n", "value": "ECM"}]}


class Env:
    def __init__(self, tmp, dids=None, **ad):
        self.clock = Clock()
        self.bus = SignalBus()
        self.settings = FakeSettings(allow_write=True, allow_send=True)
        self.guard = Guard(self.settings, self.bus, [], tmp / "g.json", clock=self.clock)
        self.ad = FakeAdapter(dids if dids is not None else {DID: block()}, **ad)
        self.sgw = SgwDetector(self.settings)
        self.vin = "ZARFAEBN7J7000000"
        self.battery = 12.6
        ecus = {"740": BCM, "7e0": ECM}

        def find(key):
            if key not in ecus:
                raise NotFound("weg")
            return ecus[key]
        self.mgr = CodingManager(self.guard, lambda: self.ad, tmp / "backups", find, lambda: self.vin, lambda: self.battery,
                                 self.sgw, clock=self.clock)
        self.tmp = tmp
        self.stopped()

    def stopped(self):
        self.bus.publish("speed", 0.0, source="obd", t=self.clock())
        self.bus.publish("rpm", 0.0, source="obd", t=self.clock())  # v3.9: engine off must be known

    def writes(self):
        return [p for p in self.ad.requests if p[0] == 0x2E]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


CHANGE = [{"byte": 166, "or": 0x8C}]


# ---- read / catalog ------------------------------------------------------------------------------
async def test_read_decodes_and_makes_backup(env):
    r = await env.mgr.read("740", DID)
    assert r["hex"] == block().hex() and r["candidate"]["zeker"] is False and r["candidate"]["index_base"] == 0
    states = {f["key"]: f["state"] for f in r["functions"]}
    assert states["filepiloot"] == "uit" and states["race_stand"] == "fabriek"
    assert env.mgr.backups()[0]["reason"] == "lezen"


async def test_catalog_unknown_before_read(env):
    assert {f["state"] for f in env.mgr.catalog()["functions"]} == {"onbekend"}


async def test_read_twice_makes_one_backup(env):
    await env.mgr.read("740", DID)
    await env.mgr.read("740", DID)
    assert len(env.mgr.backups()) == 1


async def test_reading_engine_ecu_is_allowed(env):
    env.ad.dids[0x100] = b"\x01"
    assert (await env.mgr.read("7e0", 0x100))["hex"] == "01"


# ---- plan ------------------------------------------------------------------------------------------
async def test_plan_diff_and_warnings(env):
    p = await env.mgr.plan("740", DID, CHANGE)
    assert p["diff"] == [{"byte": 166, "index": 166, "before": "20", "after": "ac", "name": p["diff"][0]["name"], "risk": "middel"}]
    text = " ".join(p["warnings"])
    assert "niet zeker" in text and "stand 2" in text and "dodehoek" in text
    assert any("uitlijning" in s for s in p["after_steps"])
    assert env.writes() == []


async def test_plan_keeps_other_bits(env):
    env.ad.dids[DID] = block(b166=0x60)
    p = await env.mgr.plan("740", DID, CHANGE)
    assert p["diff"][0]["after"] == "ec"     # bit 6 and bits 4-5 untouched


async def test_plan_warns_when_stand_is_not_2(env):
    env.ad.dids[DID] = block(b166=0x10)
    assert "stand 1" in " ".join((await env.mgr.plan("740", DID, CHANGE))["warnings"])


async def test_plan_refuses_unknown_numbering(env):
    env.ad.dids[DID] = block(b88=0x11)
    with pytest.raises(Blocked, match="vanaf 0 of vanaf 1"):
        await env.mgr.plan("740", DID, CHANGE)
    p = await env.mgr.plan("740", DID, CHANGE, index_base=1)
    assert p["index_base"] == 1 and p["diff"][0]["index"] == 165
    assert "bevestigt" in " ".join(p["warnings"])


async def test_plan_uses_inferred_one_based(env):
    env.ad.dids[DID] = block(base=1)
    p = await env.mgr.plan("740", DID, CHANGE)
    assert p["index_base"] == 1 and p["diff"][0]["index"] == 165


@pytest.mark.parametrize("change,match", [
    ({"byte": 66, "or": 1}, "Byte 66"),
    ({"byte": 10, "or": 1}, "catalogus"),
    ({"byte": 108, "or": 1}, "Afstandsstart"),
    ({"byte": 166, "or": 0x10}, "alleen bits"),
    ({"byte": 166, "and": 0xBF}, "alleen bits"),
    ({"byte": 88, "value": 0x11}, "catalogus"),
    ({"byte": 88, "or": 0x40}, "volledige"),
])
async def test_plan_is_bound_to_catalog(env, change, match):
    with pytest.raises(Blocked, match=match):
        await env.mgr.plan("740", DID, [change])


async def test_undo_within_mask_allowed(env):
    env.ad.dids[DID] = block(b166=0xAC)
    p = await env.mgr.plan("740", DID, [{"byte": 166, "and": 0x73}])
    assert p["diff"][0]["after"] == "20"


@pytest.mark.parametrize("change", [{"byte": "166", "or": 1}, {"byte": 166}, {"byte": 166, "or": 1, "and": 2}, {"byte": 166, "or": 300}])
async def test_plan_validates_changes(env, change):
    with pytest.raises(BadRequest):
        await env.mgr.plan("740", DID, [change])


async def test_plan_refuses_ecm(env):
    with pytest.raises(Blocked, match="alleen-lezen"):
        await env.mgr.plan("7e0", DID, CHANGE)


async def test_plan_refuses_identification_did(env):
    with pytest.raises(Blocked, match="identificatie"):
        await env.mgr.plan("740", 0xF190, CHANGE)


# ---- apply ------------------------------------------------------------------------------------------
async def planned(env, changes=CHANGE):
    return (await env.mgr.plan("740", DID, changes))["plan_id"]


async def test_apply_backs_up_writes_verifies(env):
    pid = await planned(env)
    r = await env.mgr.apply(pid, True)
    assert r["ok"] and r["verified"] and r["written"]
    assert env.ad.dids[DID][166] == 0xAC
    files = list((env.tmp / "backups" / env.vin).glob("*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text())["hex"] == block().hex()
    assert r["backup"] and any("uitlijning" in s for s in r["after_steps"])
    assert env.ad.requests[-1] == b"\x10\x01"
    assert b"\x10\x03" in env.ad.requests


@pytest.mark.parametrize("bad", [None, False, "true", 1])
async def test_apply_needs_literal_confirm(env, bad):
    pid = await planned(env)
    with pytest.raises(Blocked, match="Bevestig"):
        await env.mgr.apply(pid, bad)
    assert env.writes() == []


async def test_apply_is_single_use_and_expires(env):
    pid = await planned(env)
    await env.mgr.apply(pid, True)
    with pytest.raises(NotFound):
        await env.mgr.apply(pid, True)
    pid2 = await planned(env, [{"byte": 159, "or": 0xC0}])
    env.clock.advance(1000)
    env.stopped()
    with pytest.raises(NotFound):
        await env.mgr.apply(pid2, True)


async def test_apply_refuses_when_block_changed(env):
    pid = await planned(env)
    env.ad.dids[DID] = block(b166=0x21)
    with pytest.raises(Blocked, match="veranderd"):
        await env.mgr.apply(pid, True)
    assert env.writes() == []


async def test_noop_plan_cannot_be_applied(env):
    env.ad.dids[DID] = block(b166=0xAC)
    p = await env.mgr.plan("740", DID, CHANGE)
    assert p["diff"] == []
    with pytest.raises(BadRequest, match="niets"):
        await env.mgr.apply(p["plan_id"], True)


# ---- adversarial guard paths ----------------------------------------------------------------------
async def test_ecm_coding_refused_at_every_entry(env):
    with pytest.raises(Blocked):
        await env.mgr.plan("7e0", DID, CHANGE)
    pid = await planned(env)
    env.mgr._plans[pid]["ecu_key"] = "7e0"       # a tampered plan still meets the guard
    with pytest.raises(Blocked, match="alleen-lezen"):
        await env.mgr.apply(pid, True)
    assert env.writes() == []


async def test_forged_ecu_dict_not_accepted(env):
    with pytest.raises(BadRequest):
        await env.mgr.read(dict(BCM), DID)


async def test_allow_write_off(env):
    pid = await planned(env)
    env.settings["allow_write"] = False
    with pytest.raises(Blocked, match="Schrijven"):
        await env.mgr.apply(pid, True)
    assert env.writes() == []


async def test_speed_unknown_or_moving(env):
    pid = await planned(env)
    env.clock.advance(5)
    with pytest.raises(Blocked, match="niet gekend"):
        await env.mgr.apply(pid, True)
    env.bus.publish("speed", 3.0, source="obd", t=env.clock())
    with pytest.raises(Blocked, match="stilstand"):
        await env.mgr.apply(pid, True)
    assert env.writes() == []


async def test_battery_rules(env):
    pid = await planned(env)
    env.battery = None
    with pytest.raises(Blocked, match="niet gekend"):
        await env.mgr.apply(pid, True)
    env.battery = 11.8
    with pytest.raises(Blocked, match="12,2"):
        await env.mgr.apply(pid, True, charger_connected="ja")
    assert env.writes() == []
    # v3.9: the charger box only stands in for an UNKNOWN voltage; a measured low one means the charger is not working
    with pytest.raises(Blocked, match="lader"):
        await env.mgr.apply(pid, True, charger_connected=True)
    env.battery = None
    assert (await env.mgr.apply(pid, True, charger_connected=True))["ok"]


async def test_estop_blocks_apply_and_restore(env):
    pid = await planned(env)
    await env.mgr.apply(pid, True)
    bid = env.mgr.backups()[0]["id"]
    env.guard.trip_estop("x")
    with pytest.raises(Blocked, match="noodstop"):
        await env.mgr.restore(bid, True)


async def test_no_backup_means_no_write(env, monkeypatch):
    pid = await planned(env)
    import autocan.session.coding as mod
    monkeypatch.setattr(mod.os, "fsync", lambda _f: (_ for _ in ()).throw(OSError("vol")))
    from autocan.core.model import AdapterError
    with pytest.raises(AdapterError, match="back-up"):
        await env.mgr.apply(pid, True)
    assert env.writes() == []


async def test_guard_rechecked_right_before_write(env, monkeypatch):
    pid = await planned(env)
    real = env.ad.request

    async def stop_during_session(req):
        if req.payload[0] == 0x10 and req.payload[1] == 3:
            env.guard.trip_estop("tijdens")
        return await real(req)
    monkeypatch.setattr(env.ad, "request", stop_during_session)
    with pytest.raises(Blocked, match="noodstop"):
        await env.mgr.apply(pid, True)
    assert env.writes() == []
    assert env.ad.requests[-1] == b"\x10\x01"


# ---- refusals ----------------------------------------------------------------------------------------
# without a Security Gateway the advice names no brand's tool (the car's make is not assumed to be an Alfa): "the program of your make"
@pytest.mark.parametrize("err,nrc,word", [(0x33, 0x33, "diagnoseprogramma"), (0x22, 0x22, "omstandigheden"), ("silent", None, "antwoordde niet"),
                                          (0x31, 0x31, "diagnoseprogramma")])
async def test_write_refused_explained_in_dutch(tmp_path, err, nrc, word):
    env = Env(tmp_path, write_error=err)
    r = await env.mgr.apply(await planned(env), True)
    assert r["ok"] is False and r["nrc"] == nrc and word in r["explain"] and r["backup"]
    if err == "silent":
        # v3.9: no answer is not "no" (a module may still be committing): unknown, with the advice to read it again
        assert r["written"] is None and "ongewijzigd" in r["explain"]
    else:
        assert r["written"] is False and "niets gewijzigd" in r["explain"]
    assert "AlfaOBD" not in r["explain"] or env.sgw.status()["effective"] in ("aanwezig", "waarschijnlijk")
    assert env.ad.requests[-1] == b"\x10\x01"


async def test_nrc33_mentions_sgw_when_expected(tmp_path):
    env = Env(tmp_path, write_error=0x33)
    env.settings["sgw"] = "aanwezig"
    r = await env.mgr.apply(await planned(env), True)
    assert "SGW-bypass" in r["explain"] and "Multiecuscan" in r["explain"]
    assert any("NRC 33" in e for e in env.sgw.status()["detected"]["evidence"])


def test_explanations_without_sgw():
    assert "SGW" not in explain_write_failure(UdsNegative(0x2E, 0x33), "afwezig")["explain"]
    assert "SecurityAccess" in explain_write_failure(UdsNegative(0x2E, 0x33))["explain"]
    assert explain_write_failure(NoData("x"))["nrc"] is None


async def test_verify_mismatch_reported_with_restore_path(tmp_path):
    env = Env(tmp_path, corrupt_write=True)
    r = await env.mgr.apply(await planned(env), True)
    assert r["ok"] is False and r["written"] is True and r["verified"] is False
    assert "back-up terug" in r["explain"] and r["backup"]


async def test_cancel_during_write_leaves_session(env, monkeypatch):
    pid = await planned(env)
    real = env.ad.request
    started = asyncio.Event()

    async def slow(req):
        if req.payload[0] == 0x2E:
            started.set()
            await asyncio.sleep(10)
        return await real(req)
    monkeypatch.setattr(env.ad, "request", slow)
    t = asyncio.create_task(env.mgr.apply(pid, True))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    await asyncio.sleep(0.01)
    assert env.ad.requests[-1] == b"\x10\x01"


# ---- restore -------------------------------------------------------------------------------------------
async def test_restore_roundtrip(env):
    await env.mgr.apply(await planned(env), True)
    assert env.ad.dids[DID] != block()
    bid = env.mgr.backups()[0]["id"]
    env.stopped()
    r = await env.mgr.restore(bid, True)
    assert r["ok"] and r["verified"] and env.ad.dids[DID] == block() and r["restored_from"] == bid
    assert any(b["reason"] == "voor terugzetten" for b in env.mgr.backups())


async def test_restore_needs_confirm(env):
    await env.mgr.read("740", DID)
    with pytest.raises(Blocked, match="Bevestig"):
        await env.mgr.restore(env.mgr.backups()[0]["id"], False)


async def test_restore_nothing_to_do(env):
    await env.mgr.read("740", DID)
    r = await env.mgr.restore(env.mgr.backups()[0]["id"], True)
    assert r["ok"] and r["written"] is False and env.writes() == []


async def test_restore_other_car_refused(env):
    await env.mgr.read("740", DID)
    bid = env.mgr.backups()[0]["id"]
    env.vin = "ZARFAEBN7J7999999"
    with pytest.raises(Blocked, match="andere auto"):
        await env.mgr.restore(bid, True)


async def test_restore_damaged_backup_refused(env):
    await env.mgr.read("740", DID)
    item = env.mgr.backups()[0]
    path = next((env.tmp / "backups" / env.vin).glob("*.json"))
    data = json.loads(path.read_text())
    data["hex"] = "00" + data["hex"][2:]
    path.write_text(json.dumps(data))
    from autocan.core.model import AdapterError
    with pytest.raises(AdapterError, match="beschadigd"):
        await env.mgr.restore(item["id"], True)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "a__../b", "", None, 5, "x__y"])
async def test_restore_bad_ids(env, bad):
    with pytest.raises(NotFound):
        await env.mgr.restore(bad, True)


async def test_unknown_vin_goes_to_onbekend(env):
    env.vin = None
    await env.mgr.read("740", DID)
    assert (env.tmp / "backups" / "onbekend").is_dir()
