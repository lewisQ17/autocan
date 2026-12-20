"""ScriptEngine against the real Guard and LearnedStore: `doe` only reaches the bus through those rules."""
import pytest

from autocan.core.model import Blocked
from autocan.script import ActionPort, ScriptEngine
from autocan.script.store import ScriptStore
from autocan.session.guard import Guard
from autocan.session.learned import LearnedStore
from autocan.session.signals import SignalBus

from helpers import FakeClock

pytestmark = pytest.mark.asyncio

ID_BODY = 0x3F0   # an id that must not be on the critical list; asserted below
SCRIPT = 'als achteruit\n  doe spiegel\n'


class Env:
    def __init__(self, tmp_path, allow_send=True):
        self.clock = FakeClock()
        self.bus = SignalBus()
        self.settings = {"allow_send": allow_send}
        self.guard = Guard(self.settings, self.bus, [], tmp_path / "estop.json", clock=self.clock)
        assert not self.guard.is_critical_id(ID_BODY, 0)
        self.store = LearnedStore(tmp_path / "learned.json", self.bus, self.guard, clock=self.clock)
        self.frames = []
        self.store.set_sender(self._frame)
        self.action = self.store.add_action("spiegel", [{"id": ID_BODY, "bus": 0, "x": False, "d": "0102"}], [], 30)
        self.notes = []
        self.engine = ScriptEngine(self.bus, ActionPort(self.store.lookup, self.store.send, self.store.names),
                                   lambda *a: self.notes.append(a), lambda *a: None, self.guard, clock=self.clock,
                                   store=ScriptStore(None))
        self.engine._attach()

    async def _frame(self, frame):
        self.frames.append(frame)

    def speed(self, v):
        self.bus.publish("speed", v, source="obd", t=self.clock.t)

    def reverse(self, v):
        self.bus.publish("afgeleid.achteruit", v, t=self.clock.t)

    async def tested(self):
        self.speed(0)
        await self.store.test_action("spiegel", True, self._frame)
        self.frames.clear()

    async def step(self, dt=0.1):
        import asyncio
        self.clock.t += dt
        self.engine.tick()
        for _ in range(6):
            await asyncio.sleep(0)

    async def fire(self):
        self.engine.enable(self.engine.create(SCRIPT)["id"])
        self.speed(0)
        self.reverse(False)
        await self.step()
        self.speed(0)
        self.reverse(True)
        await self.step()
        await self.step()


async def test_tested_action_at_low_speed_is_sent_once(tmp_path):
    e = Env(tmp_path)
    await e.tested()
    await e.fire()
    assert [f.arb_id for f in e.frames] == [ID_BODY]
    assert e.frames[0].rx is False


async def test_untested_action_is_refused(tmp_path):
    e = Env(tmp_path)
    await e.fire()
    assert e.frames == []
    assert any("nog niet getest" in x["text"] for x in e.engine.log_entries())


async def test_allow_send_off_is_refused(tmp_path):
    e = Env(tmp_path, allow_send=False)
    e.settings["allow_send"] = True
    await e.tested()
    e.settings["allow_send"] = False
    await e.fire()
    assert e.frames == []
    assert any("Zenden staat uit" in x["text"] for x in e.engine.log_entries())


async def test_speed_too_high_is_refused(tmp_path):
    e = Env(tmp_path)
    await e.tested()
    e.engine.enable(e.engine.create(SCRIPT)["id"])
    e.speed(50)
    e.reverse(False)
    await e.step()
    e.speed(50)
    e.reverse(True)
    await e.step()
    await e.step()
    assert e.frames == []
    assert any("geweigerd" in x["text"] for x in e.engine.log_entries())


async def test_unknown_speed_is_refused(tmp_path):
    e = Env(tmp_path)
    await e.tested()
    e.engine.enable(e.engine.create(SCRIPT)["id"])
    e.reverse(False)
    await e.step()
    e.clock.t += 20         # speed sample from tested() is far too old now
    e.reverse(True)
    await e.step()
    await e.step()
    assert e.frames == []
    assert any("niet gekend" in x["text"] for x in e.engine.log_entries())


async def test_estop_through_engine_persists_in_guard_and_blocks(tmp_path):
    e = Env(tmp_path)
    await e.tested()
    e.engine.estop("test")
    assert e.guard.estop
    await e.fire()
    assert e.frames == []
    fresh = Guard(e.settings, e.bus, [], tmp_path / "estop.json", clock=e.clock)
    assert fresh.estop is True
    with pytest.raises(Blocked):
        e.engine.release_estop(confirm=False)
    e.engine.release_estop(confirm=True)
    assert not e.guard.estop


async def test_engine_check_and_store_send_count_once_against_guard_rate(tmp_path):
    """Guard allows 2 sends/s per action. Engine check + store send must count as one send, not two."""
    e = Env(tmp_path)
    await e.tested()
    e.clock.t += 2          # rate window of the human test has passed
    e.engine.enable(e.engine.create('bij start rit\n  doe spiegel\n  doe spiegel\n')["id"])
    e.speed(0)
    e.engine.trip_started()
    for _ in range(4):
        e.speed(0)
        await e.step(0.01)
    assert len(e.frames) == 2
    assert not any(x["kind"] == "geweigerd" for x in e.engine.log_entries())
