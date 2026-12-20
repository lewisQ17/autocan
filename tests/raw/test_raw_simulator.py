
import pytest

from autocan.adapters.simulator import SimulatorAdapter
from autocan.core.model import CanFrame, DiagRequest
from autocan.protocols.obd import Obd

try:
    from autocan.sim.car import VirtualCar  # noqa: F401
    HAVE_SIM = True
except Exception:  # SIM is written in parallel; skip until it imports
    HAVE_SIM = False

pytestmark = pytest.mark.skipif(not HAVE_SIM, reason="autocan.sim.VirtualCar not available yet")


async def test_simulator_buses_obd_and_monitor():
    a = SimulatorAdapter("giulia", {"seed": 3})
    info = await a.connect()
    try:
        assert [(b.name, b.bitrate) for b in info.buses] == [("OBD 6/14", 500_000), ("OBD 3/11", 125_000),
                                                             ("OBD 12/13", 500_000)]
        assert info.transport == "virtual" and not any(b.listen_only for b in info.buses)
        got: list[CanFrame] = []
        await a.start_monitor(got.append)
        res = await a.request(DiagRequest(b"\x01\x00"))
        assert res and all(r.payload[:2] == b"\x41\x00" for r in res)
        vin = await Obd(a).vin()
        assert vin and len(vin) == 17
        assert any(not f.rx and f.arb_id == 0x7DF for f in got)
        assert any(f.rx and 0x7E8 <= f.arb_id <= 0x7EF for f in got)
    finally:
        await a.close()
    await a.connect()          # reconnect cycle
    assert a.connected
    await a.close()


async def test_simulator_29bit_auto_detect():
    a = SimulatorAdapter("giulia", {"extended": True, "broadcast": False})
    await a.connect()
    try:
        res = await a.request(DiagRequest(b"\x01\x00", timeout=0.3))
        assert res and all(r.rx_id >> 8 == 0x18DAF1 for r in res)
        assert a.addressing(0) is True
    finally:
        await a.close()
