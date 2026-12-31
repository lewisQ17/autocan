"""The script Rig of tests/script, plus fakes for reading the car and sending."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

from autocan.script import ActionPort, ScriptEngine
from autocan.script.store import ScriptStore

_spec = importlib.util.spec_from_file_location("script_helpers_v8", Path(__file__).parent.parent / "script" / "helpers.py")
_h = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_h)


class Car(_h.Rig):
    def __init__(self, directory=None):
        super().__init__(store=ScriptStore(directory))
        self.said, self.frames, self.asked = [], [], []
        self.answers = {"uds": b"\x62\xf1\x90AB", "obd": 88.0, "dtcs": ["P0420"]}
        port = ActionPort(lookup=self.learned.get, send=self._send, names=lambda: list(self.learned),
                          read_pid=self._read_pid, uds=self._uds, obd=self._obd, dtcs=self._dtcs,
                          send_frame=self._frame, say=lambda text, script: self.said.append(text))
        self.engine = ScriptEngine(self.bus, port, self._notify, self._record, self.guard, clock=self.clock,
                                   store=ScriptStore(directory))
        self.engine._attach()

    async def _uds(self, tx, rx, req):
        self.asked.append(("uds", tx, rx, req))
        return self.answers["uds"]

    async def _obd(self, name):
        self.asked.append(("obd", name))
        return self.answers["obd"]

    async def _dtcs(self):
        return self.answers["dtcs"]

    async def _frame(self, sid, digest, arb, data, bus, ext, answer):
        self.frames.append((arb, data, bus, ext, answer))

    async def run(self, seconds=0.5, step=0.1):
        for _ in range(int(round(seconds / step)) or 1):
            self.engine.tick()
            for _ in range(4):
                await asyncio.sleep(0)
            self.clock.t += step

    def texts(self):
        return [n[1] for n in self.notes]

    def logged(self, kind):
        return [e["text"] for e in self.engine.log_entries(500) if e["kind"] == kind]
