"""Fakes for script tests. FakeClock drives time; `Rig.settle()` lets spawned tasks finish between ticks."""
from __future__ import annotations

import asyncio

from autocan.core.model import Blocked
from autocan.script import ActionPort, ScriptEngine
from autocan.script.names import canonical
from autocan.script.store import ScriptStore
from autocan.session.signals import SignalBus


class FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeGuard:
    def __init__(self):
        self.estop = False
        self.reason = None
        self.block = None
        self.checked = []

    def check_action_send(self, action):
        self.checked.append(action["name"])
        if self.estop:
            raise Blocked("Noodstop actief.")
        if self.block:
            raise Blocked(self.block)

    def trip_estop(self, reason):
        self.estop = True
        self.reason = reason

    def release_estop(self):
        self.estop = False


class Rig:
    def __init__(self, store=None, actions=None):
        self.clock = FakeClock()
        self.bus = SignalBus()
        self.guard = FakeGuard()
        self.notes = []
        self.records = []
        self.sent = []
        self.reads = []
        self.learned = {"spiegels_omlaag": {"name": "spiegels_omlaag", "max_speed_kmh": 30},
                        "spiegels_terug": {"name": "spiegels_terug", "max_speed_kmh": 30}}
        port = ActionPort(lookup=self.learned.get, send=self._send, names=lambda: list(self.learned),
                          read_pid=self._read_pid) if actions is None else actions
        self.engine = ScriptEngine(self.bus, port, self._notify, self._record, self.guard, clock=self.clock,
                                   store=store or ScriptStore(None))
        self.engine._attach()

    async def _send(self, action):
        self.sent.append(action["name"])

    async def _read_pid(self, pid):
        self.reads.append(pid)

    def _notify(self, level, text, script):
        self.notes.append((level, text, script))

    def _record(self, op, note):
        self.records.append((op, note))

    def add(self, text, enabled=True):
        info = self.engine.create(text)
        if enabled:
            self.engine.enable(info["id"])
        return info["id"]

    def set(self, key, value):
        self.bus.publish(canonical(key), value, t=self.clock.t)

    async def settle(self):
        for _ in range(4):
            await asyncio.sleep(0)

    async def step(self, dt=0.1, n=1):
        """Advance the fake clock n ticks of dt seconds and let tasks run."""
        for _ in range(n):
            self.clock.t += dt
            self.engine.tick()
            await self.settle()

    def texts(self):
        return [n[1] for n in self.notes]
