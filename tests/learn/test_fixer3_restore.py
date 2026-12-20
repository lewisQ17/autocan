"""v3 fixer: an agent's restore may not rewrite safety-relevant catalog bytes (policy.check_coding_changes on the diff)."""
import pytest

from autocan.core.model import Blocked
from test_learn_coding import DID, Env, block, planned


async def test_agent_restore_cannot_change_a_catalog_byte(tmp_path):
    env = Env(tmp_path)
    await env.mgr.apply(await planned(env), True)            # human apply: byte 166 changes, backup holds the old block
    env.stopped()
    changed = env.ad.dids[DID]
    assert changed != block()
    with pytest.raises(Blocked, match="vrijgegeven|niet"):
        await env.mgr.restore(env.mgr.backups()[0]["id"], True, agent=True)
    assert env.ad.dids[DID] == changed                       # nothing written
    r = await env.mgr.restore(env.mgr.backups()[0]["id"], True)  # the human can still restore
    assert r["ok"] and env.ad.dids[DID] == block()


async def test_agent_restore_of_an_identical_block_is_a_harmless_noop(tmp_path):
    env = Env(tmp_path)
    await env.mgr.read("740", DID)
    r = await env.mgr.restore(env.mgr.backups()[0]["id"], True, agent=True)
    assert r["ok"] and r["written"] is False
