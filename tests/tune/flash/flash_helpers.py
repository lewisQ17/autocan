"""Shared helpers for the FLASH tests (simulator only; nothing here touches a real car)."""
from __future__ import annotations

from autocan.adapters.simulator import SimulatorAdapter
from autocan.protocols.uds import Uds
from autocan.session.guard import Guard
from autocan.session.signals import SignalBus
from autocan.sim.tune_ecu import SIM_IDENT, TUNE_ECU_TX_ID, sim_checksum_fix, sim_checksum_ok

SERIAL = SIM_IDENT[0xF18C]
NOW = 1000.0


class FakeSettings(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class Clock:
    def __init__(self, t: float = NOW):
        self.t = t

    def __call__(self) -> float:
        return self.t


class LocalSimChecksum:
    """Test-side checksum plug-in for the sim family (same contract as tune/checksum.py "sim")."""
    name = "sim-test"
    families = ("sim",)

    def verify(self, data: bytes) -> bool:
        return sim_checksum_ok(bytes(data))

    def fix(self, data: bytes) -> bytes:
        return sim_checksum_fix(bytes(data))


def make_guard(tmp_path, *, allow_write=True, speed=0.0, rpm=0.0, clock=None):
    clock = clock or Clock()
    bus = SignalBus()
    if speed is not None:
        bus.publish("speed", speed, "km/h", "obd", t=clock())
    if rpm is not None:
        bus.publish("rpm", rpm, "rpm", "obd", t=clock())
    settings = FakeSettings(allow_write=allow_write, allow_send=False)
    return Guard(settings, bus, [], tmp_path / "g.json", clock=clock), bus, settings


async def sim_adapter(**opts) -> SimulatorAdapter:
    a = SimulatorAdapter("giulia", {"tune_ecu": True, "parked": True, "broadcast": False, "seed": 1, **opts})
    await a.connect()
    return a


def uds_for(adapter) -> Uds:
    return Uds(adapter, TUNE_ECU_TX_ID, extended=True)


def tune_ecu(adapter):
    return next(e for e in adapter.car.ecus if e.key == "TUNE")
