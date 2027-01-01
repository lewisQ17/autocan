"""Parts in files of other areas; skipped as long as the lead has not put them in."""
import inspect

import pytest

from autocan.core.model import Blocked
from autocan.session.core import Session
from autocan.session.guard import Guard
from autocan.vehicles import commands

from .test_app import app  # noqa: F401 - fixture


@pytest.mark.skipif("allow_ext" not in inspect.getsource(commands), reason="patch voor vehicles/commands.py nog niet toegepast")
async def test_bundled_command_with_an_address_byte_reads_the_right_module(sim):
    raw = {"commands": [{"hdr": "6F1", "rax": rax, "eax": eax, "cmd": {"22": "F187"}, "freq": 1,
                         "signals": [{"id": "x", "name": "x", "fmt": {"len": 8, "max": 255, "unit": "scalar"}}]}
                        for rax, eax in (("612", "12"), ("660", "60"))]}
    cmds = commands.commands_from_signalset(raw, year=None, source="t", layer="obdb_model")
    assert len({c.key for c in cmds}) == 2 and not any(c.unsupported for c in cmds)
    ad = await sim(ext_module=True)
    got = [(await ad.request(commands.build_request(c)))[0].payload[3:] for c in cmds]
    assert got == [b"6T000012", b"6T000060"]


@pytest.mark.skipif("on_cable" not in inspect.getsource(Session.uds), reason="patch voor session/core.py nog niet toegepast")
async def test_console_reads_a_module_over_the_network_cable_and_writes_nothing(app):  # noqa: F811
    from autocan.sim.car import VirtualCar
    from autocan.v9.networks.sim import DoipGateway
    s, *_ = app
    gw = DoipGateway(VirtualCar(broadcast=False))
    port = await gw.start()
    try:
        await s.connect({"kind": "doip", "transport": "tcp", "address": f"127.0.0.1:{port}"})
        r = await s.uds({"tx_id": 0x1010, "data": "22F190"})
        assert r["ok"] and bytes.fromhex(r["data"])[3:].decode() == gw.car.vin
        s.settings.update({"allow_write": True})
        with pytest.raises(Blocked):
            await s.uds({"tx_id": 0x1010, "data": "14FFFFFF"}, human=True)
    finally:
        await s.disconnect()
        gw.stop()


@pytest.mark.skipif("address_ext" not in inspect.getsource(Guard.is_critical_module), reason="patch voor session/guard.py nog niet toegepast")
async def test_unknown_kind_of_address_counts_as_critical(app):  # noqa: F811
    s, *_ = app
    for extra in ({"address_ext": 0x29}, {"protocol": "gmlan"}, {"source": "doip"}):
        assert s.guard.is_critical_module({"tx_id": 0x6F1, "rx_id": 0x629, "name": "Module", **extra})
    assert not s.guard.is_critical_module({"tx_id": 0x745, "rx_id": 0x765, "name": "Module"})
