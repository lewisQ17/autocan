"""What the security review of V9 found: addresses that open something else, and questions on ids that are not diagnostic ids."""
import pytest

from autocan.core.model import AdapterError
from autocan.core.transport import check_port_address

from .test_app import app  # noqa: F401 - the running program


@pytest.mark.parametrize("address", ["spy:///dev/null?file=/tmp/x", "SPY://COM3?file=x", "alt:///dev/ttyUSB0?class=x", "hwgrep://0403", "socket://h:1?logging=debug",
                                     "rfc2217://host:99999999", "cp2110://x", "file:///etc/passwd"])
def test_a_port_address_cannot_open_something_else(address):
    with pytest.raises(AdapterError):
        check_port_address(address)


def test_ordinary_ports_stay():
    for a in ("/dev/ttyUSB0", "COM3", "/dev/cu.usbserial-1", "socket://192.168.4.1:2000", "rfc2217://mijn-pi:4000"):
        check_port_address(a)


@pytest.mark.parametrize("kind", ["kline", "elm327", "gvret"])
async def test_connecting_never_empties_a_file(app, tmp_path, kind):  # noqa: F811
    _s, _call, *_ = app
    f = tmp_path / "waardevol.json"
    f.write_text("waardevol")
    with pytest.raises(Exception):  # noqa: B017 - the kind of refusal differs per adapter
        await _s.connect({"kind": kind, "transport": "serial", "address": f"spy:///dev/bestaat-niet?file={f}"})
    assert f.read_text() == "waardevol"


@pytest.mark.parametrize("extra", [{"interface": "socketcand", "host": "93.184.216.34", "port": 80}, {"channel": "spy://x?file=y"}, {"url": "spy://x?file=y"},
                                   {"library": "/tmp/kwaad.so"}, {"dll": "x.dll"}, {"config_context": "x"}, {"serial": "/tmp/x"}])
async def test_extra_bus_options_cannot_change_what_is_opened(app, extra):  # noqa: F811
    s, *_ = app
    with pytest.raises(AdapterError):
        await s.connect({"kind": "pythoncan", "transport": "python-can", "address": "x", "options": {"interface": "virtual", "bus_kwargs": extra}})


async def test_tp20_waits_for_make_standstill_and_emergency_stop(app, monkeypatch):  # noqa: F811
    from autocan.core.model import Blocked
    from autocan.obdx import workshop
    s, _call, connect, _scan = app
    await connect(tp20=True)
    monkeypatch.setattr(s, "_is_simulation", lambda: False)

    async def nothing():
        return None
    monkeypatch.setattr(s, "_refresh_safety_signals", nothing)
    monkeypatch.setattr(s.guard, "is_dbc_critical_id", lambda _i: False)
    log = s.conn.adapter._extras.tp20[0].log
    s.vehicle = None
    with pytest.raises(Blocked, match="welk merk"):
        await workshop.find_tp20(s)
    s.vehicle = {"vin_info": {"manufacturer": "Volkswagen"}, "ecus": []}
    speed = [50.0]
    monkeypatch.setattr(s.guard, "known_speed", lambda: speed[0])
    with pytest.raises(Blocked, match="stilstand"):
        await workshop.find_tp20(s)
    speed[0] = 0.0
    monkeypatch.setattr(type(s.guard), "estop", property(lambda _g: True))
    with pytest.raises(Blocked, match="noodstop"):
        await workshop.find_tp20(s)
    assert not log


async def test_old_gm_modules_are_only_searched_by_a_person_at_standstill(app, monkeypatch):  # noqa: F811
    s, _call, connect, _scan = app
    await connect(gmlan=True)
    assert (await s._loose_gate(False)()) is not None                  # the simulator
    monkeypatch.setattr(s, "_is_simulation", lambda: False)

    async def nothing():
        return None
    monkeypatch.setattr(s, "_refresh_safety_signals", nothing)
    speed = [0.0]
    monkeypatch.setattr(s.guard, "known_speed", lambda: speed[0])
    monkeypatch.setattr(s.guard, "is_dbc_critical_id", lambda i: i == 0x243)
    assert await s._loose_gate(False)() is None                         # an agent
    ok = await s._loose_gate(True)()
    assert ok(0x241) and not ok(0x243)
    for v in (None, 30.0):
        speed[0] = v
        assert await s._loose_gate(True)() is None


async def test_the_network_cable_only_asks_one_module(app, monkeypatch):  # noqa: F811
    from autocan.core.model import Blocked
    from autocan.session import scan as scan_mod
    s, _call, connect, _scan = app
    await connect()
    monkeypatch.setattr(scan_mod, "is_doip", lambda _a: True)
    for group in (0xE400, 0xEFFF, 0x0E80, 0x0000):
        with pytest.raises(Blocked, match="één module"):
            await s.uds({"tx_id": group, "data": "22F190"}, human=True)
