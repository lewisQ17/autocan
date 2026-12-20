"""Regression tests: coding write link failures, restore re-validation, backup authenticity, proxi length."""
import hashlib
import json

import pytest

from autocan.core.model import AdapterError, BusError, Blocked, NotConnected
from autocan.kb import coding_giulia as cat
from autocan.session.didscan import locate_proxi_candidates
from test_learn_coding import DID, Env, block, planned


# ---- a link failure around the write -----------------------------------------------------------------------
@pytest.mark.parametrize("exc", [BusError("bus weg"), NotConnected("adapter weg"), AdapterError("Onverwacht antwoord")])
async def test_link_failure_during_write_returns_a_result_with_restore_advice(tmp_path, exc):
    env = Env(tmp_path)
    real = env.ad.request

    async def flaky(req):
        if req.payload[0] == 0x2E:
            raise exc
        return await real(req)
    env.ad.request = flaky
    r = await env.mgr.apply(await planned(env), True)
    assert r["ok"] is False and r["stage"] == "schrijven" and r["backup"]
    assert "back-up" in r["explain"] or "ongewijzigd" in r["explain"]
    assert r["written"] is False                                    # the read-back proved nothing changed
    assert env.ad.requests[-1] == b"\x10\x01"                      # session left


async def test_link_failure_with_unreadable_block_says_possibly_changed(tmp_path):
    env = Env(tmp_path)
    real = env.ad.request
    calls = {"n": 0}

    async def flaky(req):
        if req.payload[0] == 0x2E:
            calls["w"] = True
        if calls.get("w") and req.payload[0] == 0x22:
            raise BusError("bus weg")
        if req.payload[0] == 0x2E:
            raise BusError("bus weg")
        return await real(req)
    env.ad.request = flaky
    r = await env.mgr.apply(await planned(env), True)
    assert r["ok"] is False and r["written"] is None and "mogelijk veranderd" in r["explain"]


async def test_link_failure_before_the_write_says_nothing_changed(tmp_path):
    env = Env(tmp_path)
    real = env.ad.request

    async def flaky(req):
        if req.payload[0] == 0x10 and req.payload[1] == 0x03:
            raise BusError("bus weg")
        return await real(req)
    env.ad.request = flaky
    r = await env.mgr.apply(await planned(env), True)
    assert r["ok"] is False and r["written"] is False and "niets gewijzigd" in r["explain"].lower()
    assert env.writes() == []


# ---- restore re-applies the plan-time rules ----------------------------------------------------------------
def _forge(env, **changes):
    path = next((env.tmp / "backups" / env.vin).glob("*.json"))
    data = json.loads(path.read_text())
    data.update(changes)
    if "hex" in changes:
        data["sha256"] = hashlib.sha256(bytes.fromhex(data["hex"])).hexdigest()    # attacker recomputes the checksum
    path.write_text(json.dumps(data))
    return data



async def test_edited_backup_is_refused(tmp_path):
    env = Env(tmp_path)
    await env.mgr.read("740", DID)
    bid = env.mgr.backups()[0]["id"]
    forged = bytes([0x5A] * 210).hex()
    _forge(env, hex=forged)
    with pytest.raises(AdapterError, match="aangepast"):
        await env.mgr.restore(bid, True)
    assert env.writes() == []


async def test_forged_backup_cannot_target_the_identification_dids(tmp_path):
    env = Env(tmp_path, dids={0xF190: bytes(17), DID: block()})
    # a genuine backup of the VIN DID (the read path creates it) is still not restorable: identification, not config
    await env.mgr.read("740", 0xF190)
    bid = next(b["id"] for b in env.mgr.backups() if b["did"] == 0xF190)
    env.ad.dids[0xF190] = b"\x41" * 17
    with pytest.raises(Blocked, match="identificatie"):
        await env.mgr.restore(bid, True)
    assert env.writes() == []


async def test_restore_refuses_bytes_outside_the_catalog(tmp_path):
    env = Env(tmp_path)
    await env.mgr.read("740", DID)
    bid = env.mgr.backups()[0]["id"]
    # the module changed byte 66 (forbidden) since the backup: restoring would write it back
    cur = bytearray(block())
    cur[66] = 0x11
    env.ad.dids[DID] = bytes(cur)
    with pytest.raises(Blocked, match="catalogus"):
        await env.mgr.restore(bid, True)
    assert env.writes() == []


async def test_a_genuine_restore_still_works(tmp_path):
    env = Env(tmp_path)
    await env.mgr.apply(await planned(env), True)
    env.stopped()
    r = await env.mgr.restore(env.mgr.backups()[0]["id"], True)
    assert r["ok"] and env.ad.dids[DID] == block()


# ---- proxi length (off by one for 0-based numbering) -------------------------------------------------------
def test_202_byte_block_is_not_long_enough_when_counting_from_zero():
    b = bytearray(0x80 | (i & 0x7F) for i in range(202))
    b[88] = 0xAC                                           # race value at index 88 -> numbering from 0
    info = cat.score_block(bytes(b))
    assert info["index_base"] == 0 and info["length_ok"] is False
    assert any("vanaf 0" in e for e in info["evidence"])
    assert locate_proxi_candidates([{"did": 1, "value": bytes(b).hex(), "length": 202}]) == []


def test_202_byte_block_counting_from_one_is_long_enough():
    b = bytearray(0x80 | (i & 0x7F) for i in range(202))
    b[87] = 0xAC                                           # index 87 -> numbering from 1
    info = cat.score_block(bytes(b))
    assert info["index_base"] == 1 and info["length_ok"] is True
    assert len(locate_proxi_candidates([{"did": 1, "value": bytes(b).hex(), "length": 202}])) == 1


def test_203_byte_block_counting_from_zero_is_long_enough():
    b = bytearray(0x80 | (i & 0x7F) for i in range(203))
    b[88] = 0xAC
    assert cat.score_block(bytes(b))["length_ok"] is True
