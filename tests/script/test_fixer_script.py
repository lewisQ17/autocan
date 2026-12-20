"""Regression tests for review findings in the script engine/store (timeout of slow actions, delete order)."""
import asyncio

import pytest

from autocan.script import limits as L
from autocan.script.errors import ScriptNotFound
from autocan.script.store import ScriptStore
from helpers import Rig


async def test_a_slow_multi_frame_action_is_not_cut_off_by_the_base_timeout(monkeypatch):
    monkeypatch.setattr(L, "ACTION_TIMEOUT", 0.05)
    r = Rig()
    r.learned["traag"] = {"name": "traag", "max_speed_kmh": 30,
                          "frames": [{"delay_ms": 100}, {"delay_ms": 100}]}     # needs 0.2 s, base timeout is 0.05 s
    done = []

    async def send(action):
        await asyncio.sleep(0.15)
        done.append(action["name"])
    r.engine.actions.send = send
    r.add('als snelheid < 5\n  doe traag\n  melding "klaar"\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step()
    await asyncio.sleep(0.25)
    await r.step()
    assert done == ["traag"] and r.texts() == ["klaar"]
    assert not any("antwoord" in w["msg"] for w in r.engine.status()["warnings"])


async def test_delete_stops_the_runtime_even_when_the_disk_refuses(tmp_path):
    store = ScriptStore(tmp_path / "scripts")
    r = Rig(store=store)
    sid = r.add('elke 1s\n  melding "tik"\n')
    assert sid in r.engine._runtimes
    # a directory where the state file's tmp name must go makes every state save fail with an OSError
    (tmp_path / "scripts" / "_state.json.tmp").mkdir()
    with pytest.raises(Exception):
        r.engine.delete(sid)
    assert sid not in r.engine._runtimes                  # no longer firing, whatever the disk did
    with pytest.raises(ScriptNotFound):
        r.engine.delete(sid)
    r.notes.clear()
    await r.step(dt=1.2)
    await r.step(dt=1.2)
    assert r.texts() == []


def test_delete_unknown_script_raises_not_found():
    r = Rig()
    with pytest.raises(ScriptNotFound):
        r.engine.delete("bestaat_niet")
