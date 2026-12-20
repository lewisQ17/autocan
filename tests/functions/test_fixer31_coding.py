"""v3.1 fixer: regression tests for the coding findings (revoked confirmation, restore gates, base contradictions, lost write replies).
All blocks are fabricated (tests/functions/func_fixtures.py)."""
import pytest

from autocan.core.model import Blocked, NoData
from autocan.session.coding import CodingManager
from autocan.session.errors import NotFound
from autocan.session.guard import Guard
from autocan.session.signals import SignalBus

from func_fixtures import fabricated_proxi
from test_bits_flow import DID, FN, VIN, Env, FakeJob, _flow_ready, item


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# ---- 1. a pending agent plan dies with the human confirmation it was made on -------------------------------------------
async def _agent_plan(env):
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=False)           # an agent (level 4) plans a comfort recipe
    assert plan["mode"] == "autocan" and plan["plan_id"]
    return plan["plan_id"]


async def test_forgetting_the_block_voids_a_pending_agent_plan(env):
    await _flow_ready(env)
    pid = await _agent_plan(env)
    before = env.data
    env.mgr.forget_block(human=True)
    assert env.mgr.block_status()["state"] == "geen"
    with pytest.raises((Blocked, NotFound)):
        await env.coding.apply(pid, True, True)
    assert env.data == before


async def test_apply_itself_rechecks_the_confirmation_when_the_plan_survived(env):
    """Even when nobody dropped the plan, apply must refuse once no confirmed block stands any more."""
    await _flow_ready(env)
    pid = await _agent_plan(env)
    before = env.data
    env.mgr._confirmed = None                                              # revoked without going through forget_block
    assert pid in env.coding._plans
    with pytest.raises(Blocked, match="bevestiging"):
        await env.coding.apply(pid, True, True)
    assert env.data == before and pid not in env.coding._plans


async def test_a_new_search_voids_a_pending_plan(env):
    await _flow_ready(env)
    pid = await _agent_plan(env)
    before = env.data
    await env.mgr.run_scan(FakeJob(), {"from": DID, "to": DID})
    with pytest.raises((Blocked, NotFound)):
        await env.coding.apply(pid, True, True)
    assert env.data == before


async def test_reconfirming_the_same_block_does_not_revive_an_old_plan(env):
    await _flow_ready(env)
    pid = await _agent_plan(env)
    before = env.data
    await env.confirm()                                                    # a fresh confirmation of the very same block
    with pytest.raises((Blocked, NotFound)):
        await env.coding.apply(pid, True, True)
    assert env.data == before


async def test_confirming_another_did_voids_a_pending_plan(env):
    await _flow_ready(env)
    pid = await _agent_plan(env)
    env.ad.dids[0x2024] = fabricated_proxi(0)
    await env.mgr.confirm_block({"ecu": "740", "did": 0x2024, "confirm": True}, human=True)
    with pytest.raises((Blocked, NotFound)):
        await env.coding.apply(pid, True, True)
    assert env.ad.dids[DID][146] == env.block[146]


async def test_a_valid_plan_still_applies(env):
    await _flow_ready(env)
    pid = await _agent_plan(env)
    res = await env.coding.apply(pid, True, True)
    assert res["verified"] is True and env.data[146] == 0x20


# ---- 2. restore has the same engine/SGW gates as every other write --------------------------------------------------------
async def test_restore_is_refused_while_the_engine_runs(env):
    await _flow_ready(env)
    original = env.data
    res = await env.coding.apply((await env.mgr.plan(FN, {"want": "aan"}, human=True))["plan_id"], True, True)
    changed = env.data
    assert changed != original
    env.bus.publish("rpm", 780.0, source="obd", t=env.clock())
    for agent in (False, True):
        with pytest.raises(Blocked, match="motor"):
            await env.coding.restore(res["backup"], True, True, agent=agent)
    assert env.data == changed                                             # nothing written
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock())
    assert (await env.coding.restore(res["backup"], True, True, agent=True))["verified"] is True and env.data == original


def test_the_guard_refuses_coding_while_the_engine_runs_but_unknown_rpm_does_not_refuse(tmp_path):
    from learn_fakes import Clock, FakeSettings
    clock, bus = Clock(), SignalBus()
    g = Guard(FakeSettings(allow_write=True), bus, [], tmp_path / "g.json", clock=clock)
    bcm = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "name": "Bodycomputer", "identification": [{"did": 0xF197, "value": "BODYCOMPUTER"}]}
    bus.publish("speed", 0.0, source="obd", t=clock())
    bus.publish("rpm", 0.0, source="obd", t=clock())  # v3.9: engine off must be known
    g.check_coding(bcm, 12.6, False)                                       # rpm unknown: the preflight warns, the guard cannot refuse
    bus.publish("rpm", 900.0, source="obd", t=clock())
    with pytest.raises(Blocked, match="motor"):
        g.check_coding(bcm, 12.6, True)
    clock.advance(30)                                                      # a stale reading counts as unknown again
    bus.publish("speed", 0.0, source="obd", t=clock())
    bus.publish("rpm", 0.0, source="obd", t=clock())  # v3.9: engine off must be known
    g.check_coding(bcm, 12.6, True)


async def test_a_catalog_write_is_refused_while_the_engine_runs(tmp_path):
    from test_learn_coding import DID as CDID, Env as CEnv, planned
    env = CEnv(tmp_path)
    plan_id = await planned(env)
    env.bus.publish("rpm", 900.0, source="obd", t=env.clock())
    with pytest.raises(Blocked, match="motor"):
        await env.mgr.apply(plan_id, True)
    assert env.writes() == [] and env.ad.dids[CDID]


async def test_restore_is_refused_with_a_security_gateway(tmp_path):
    from test_learn_coding import DID as CDID, Env as CEnv, planned
    env = CEnv(tmp_path)
    await env.mgr.apply(await planned(env), True)
    env.stopped()
    changed = env.ad.dids[CDID]
    env.settings["sgw"] = "aanwezig"                                       # certain: chosen by the human
    for agent in (False, True):
        with pytest.raises(Blocked, match="Security Gateway"):
            await env.mgr.restore(env.mgr.backups()[0]["id"], True, agent=agent)
    assert env.ad.dids[CDID] == changed


async def test_a_likely_gateway_stops_an_agent_restore_but_not_the_humans_way_back(tmp_path):
    from test_learn_coding import DID as CDID, Env as CEnv, block, planned
    env = CEnv(tmp_path)
    await env.mgr.apply(await planned(env), True)
    env.stopped()
    env.sgw.observe_vehicle({"vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}, "ecus": []})
    assert env.sgw.status()["effective"] == "waarschijnlijk"
    changed = env.ad.dids[CDID]
    with pytest.raises(Blocked, match="Security Gateway"):
        await env.mgr.restore(env.mgr.backups()[0]["id"], True, agent=True)
    assert env.ad.dids[CDID] == changed
    assert (await env.mgr.restore(env.mgr.backups()[0]["id"], True))["ok"] and env.ad.dids[CDID] == block()


# ---- 3. an agent only restores the block a human confirmed ------------------------------------------------------------------
async def _second_block(env, mirror_on: bool):
    """A second DID of the body computer (fabricated), backed up by a plain read; the module then holds the mirror recipe bit set."""
    other = 0x2024
    env.ad.dids[other] = fabricated_proxi(0)
    rd = await env.coding.read("740", other)
    if mirror_on:
        b = bytearray(env.ad.dids[other])
        b[146] = 0x20
        env.ad.dids[other] = bytes(b)
    return other, rd["backup"]


async def test_an_agent_cannot_restore_a_block_that_is_not_the_confirmed_one(env):
    await _flow_ready(env)                                                 # the human confirmed DID 0x2023
    other, backup = await _second_block(env, mirror_on=True)
    changed = env.ad.dids[other]
    with pytest.raises(Blocked, match="bevestigde"):
        await env.coding.restore(backup, True, True, agent=True)
    assert env.ad.dids[other] == changed
    res = await env.coding.restore(backup, True, True, agent=False)        # a human can still put it back
    assert res["verified"] is True and env.ad.dids[other][146] == 0x00


async def test_an_agent_can_restore_the_confirmed_block_after_a_bad_write(env):
    await _flow_ready(env)
    original = env.data
    res = await env.coding.apply((await env.mgr.plan(FN, {"want": "aan"}, human=False))["plan_id"], True, True)
    assert (await env.coding.restore(res["backup"], True, True, agent=True))["verified"] is True and env.data == original


# ---- 4. unproven numbering: a position must be allowed under every candidate base -----------------------------------------
async def test_restore_with_unproven_numbering_needs_every_base_to_agree(tmp_path):
    env = Env(tmp_path, block=fabricated_proxi(0, output_sit=False, overrides={88: 0x00}))
    env.bus.publish("speed", 0.0, source="obd", t=env.clock())
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock())  # v3.9: engine off must be known
    rd = await env.coding.read("740", DID)                                 # a 'lezen' backup: no recorded index_base
    assert rd["candidate"]["index_base"] is None
    b = bytearray(env.data)
    b[145] ^= 0x20                                                         # position 145: byte 145 (unlisted) or byte 146 (mirror recipe)
    env.ad.dids[DID] = bytes(b)
    changed = env.data
    for agent in (True, False):
        with pytest.raises(Blocked, match="nummering|geen byte"):
            await env.coding.restore(rd["backup"], True, True, agent=agent)
    assert env.data == changed


def test_check_restore_diff_accepts_a_position_that_every_base_allows():
    # byte 58 (comfort windows, mask 02) and byte 59 are both unlisted under one base: position 58 under base 0 is byte 58, under 1 byte 59
    fields = {58: {"mask": 0x02, "name": "x", "safety_relevant": False}, 59: {"mask": 0x02, "name": "y", "safety_relevant": False}}
    a, b = bytearray(210), bytearray(210)
    b[58] = 0x02
    CodingManager._check_restore_diff(bytes(a), bytes(b), bit_fields=fields, bases=(0, 1))
    with pytest.raises(Blocked):
        CodingManager._check_restore_diff(bytes(a), bytes(b), bit_fields={58: fields[58]}, bases=(0, 1))


# ---- 5. a catalog plan may not contradict the block or overwrite a byte it does not know ----------------------------------
async def test_catalog_plan_refuses_a_base_that_contradicts_the_proof(env):
    for base in (1,):
        with pytest.raises(Blocked, match="tegenspraak|wijst naar"):
            await env.coding.plan("740", DID, [{"byte": 88, "value": 0xCC}], index_base=base)
    plan = await env.coding.plan("740", DID, [{"byte": 88, "value": 0xCC}])
    d, = plan["diff"]
    assert d["index"] == 88 and d["before"] == "ac" and d["after"] == "cc"
    plan = await env.coding.plan("740", DID, [{"byte": 88, "value": 0xCC}], index_base=0)      # the same as the proof: fine
    assert plan["index_base"] == 0


async def test_catalog_value_change_needs_a_known_current_value(tmp_path):
    env = Env(tmp_path, block=fabricated_proxi(0, output_sit=False, overrides={88: 0x40, 87: 0x11}))      # no proof, neither base shows a race value
    with pytest.raises(Blocked, match="catalogus"):
        await env.coding.plan("740", DID, [{"byte": 88, "value": 0xCC}], index_base=0)
    assert env.data == env.block                                           # read-only up to here


async def test_catalog_value_change_through_the_wrong_base_is_refused(tmp_path):
    """Byte 88's real race value sits at index 88 (base 0, proven by byte 88 itself): choosing 1 would overwrite index 87."""
    env = Env(tmp_path, block=fabricated_proxi(0, output_sit=False, overrides={87: 0x40}))
    with pytest.raises(Blocked, match="wijst naar"):
        await env.coding.plan("740", DID, [{"byte": 88, "value": 0xCC}], index_base=1)


# ---- 6. a write whose reply is lost must not leave the cache and the screen stale ------------------------------------------
class LossyAd:
    """Applies a 0x2E write to the module and then loses the reply."""

    def __init__(self, inner, unreadable_after=False):
        self.inner = inner
        self.dids = inner.dids
        self.lost = False
        self.unreadable_after = unreadable_after

    async def request(self, req):
        p = bytes(req.payload)
        if self.lost and self.unreadable_after and p[0] == 0x22:
            raise NoData("geen antwoord")
        out = await self.inner.request(req)
        if p[0] == 0x2E:
            self.lost = True
            raise NoData("antwoord verloren")
        return out


async def test_a_lost_write_reply_reports_what_was_read_back_and_refreshes_the_state(env):
    await _flow_ready(env)
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=True)
    env.ad = LossyAd(env.ad)
    assert item(env)["state"] == "uit"
    res = await env.coding.apply(plan["plan_id"], True, True)
    assert env.data[146] == 0x20                                           # the module did change
    assert res["ok"] is False and res["written"] is True and res["verified"] is False
    assert "toch veranderd" in res["explain"] or "veranderd" in res["explain"]
    assert "gateway" not in res["explain"].lower()                         # not blamed on a gateway when the block really changed
    assert env.mgr._confirmed["block"][146] == 0x20                        # the confirmed copy follows the module
    assert item(env)["state"] == "aan"                                     # and so does the function list
    assert env.coding._last_block is None


async def test_a_lost_reply_with_an_unreadable_module_drops_the_stale_confirmation(env):
    await _flow_ready(env)
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=True)
    env.ad = LossyAd(env.ad, unreadable_after=True)
    res = await env.coding.apply(plan["plan_id"], True, True)
    assert res["ok"] is False and res["written"] is None                   # unknown, not "no"
    assert env.mgr.block_status()["state"] != "bevestigd"                  # nothing may be written on a stale picture
    assert item(env)["apply"]["stage"] == "zoek_blok"                      # search and confirm again before anything is written


async def test_a_lost_reply_when_nothing_changed_says_unchanged_but_unsure(env):
    await _flow_ready(env)
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=True)
    env.ad.write_error = "silent"
    res = await env.coding.apply(plan["plan_id"], True, True)
    # v3.9: a lost reply is never reported as a sure "nothing written": the module may still commit; read it again later
    assert res["ok"] is False and res["written"] is None and "ongewijzigd" in res["explain"].lower()
    assert env.mgr._confirmed is not None                                  # the confirmation stays: the block is as it was
