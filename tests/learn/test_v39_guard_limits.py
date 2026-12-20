"""v3.9 hard limits in the guard and helpers: no brick, no flat battery (docs/ARCHITECTURE.md safety policy)."""
import json

import pytest

from autocan.core.model import Blocked
from autocan.session.guard import Guard
from autocan.session.settings import Settings
from autocan.session.signals import SignalBus
from autocan.vehicles.addressing import resolve_obdb
from autocan.vehicles import commands as veh_commands
from autocan.vehicles.commands import Command, build_request, is_diag_tx
from learn_fakes import Clock, FakeSettings


def body_ecu(**kw):
    e = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "name": "Bodycomputer",
         "identification": [{"did": 0xF197, "name": "x", "value": "BODYCOMPUTER SIMULATIE"}]}
    e.update(kw)
    return e


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    bus = SignalBus()
    settings = FakeSettings(allow_send=True, allow_write=True)
    rates = {0: 500_000, 1: 125_000}
    guard = Guard(settings, bus, [], tmp_path / "guard.json", clock=clock, bus_bitrate=rates.get)
    return guard, bus, settings, clock


def parked(bus, clock, speed=0.0, rpm=0.0):
    bus.publish("speed", speed, "km/u", "obd", "Snelheid", t=clock())
    bus.publish("rpm", rpm, "tpm", "obd", "Toerental", t=clock())


# ---- coding preconditions -------------------------------------------------------------------
def test_unknown_rpm_refuses_coding(env):
    g, bus, _, clock = env
    bus.publish("speed", 0.0, "km/u", "obd", "Snelheid", t=clock())
    with pytest.raises(Blocked, match="toerental is niet gekend"):
        g.check_coding(body_ecu(), 12.6, False)


def test_running_engine_refuses_coding(env):
    g, bus, _, clock = env
    parked(bus, clock, rpm=780)
    with pytest.raises(Blocked, match="motor"):
        g.check_coding(body_ecu(), 12.6, False)


def test_charger_box_does_not_override_measured_low_voltage(env):
    g, bus, _, clock = env
    parked(bus, clock)
    with pytest.raises(Blocked, match="lader"):
        g.check_coding(body_ecu(), 11.4, True)


def test_charger_box_still_covers_unknown_voltage(env):
    g, bus, _, clock = env
    parked(bus, clock)
    g.check_coding(body_ecu(), None, True)
    g.check_coding(body_ecu(), 13.6, True)


def test_healthy_parked_car_codes(env):
    g, bus, _, clock = env
    parked(bus, clock)
    g.check_coding(body_ecu(), 12.6, False)


# ---- raw frames -------------------------------------------------------------------------------
def test_raw_send_only_on_comfort_bus(env):
    g, bus, _, clock = env
    parked(bus, clock)
    with pytest.raises(Blocked, match="comfortbus"):
        g.check_raw_send(0x3C0, 0)                  # 500 kbit/s bus
    g.check_raw_send(0x3C0, 1)                      # 125 kbit/s bus


def test_raw_send_needs_known_low_speed(env):
    g, bus, _, clock = env
    with pytest.raises(Blocked, match="niet gekend"):
        g.check_raw_send(0x3C0, 1)
    parked(bus, clock, speed=80)
    with pytest.raises(Blocked, match="limiet"):
        g.check_raw_send(0x3C0, 1)


def test_raw_send_rate_limited(env):
    g, bus, _, clock = env
    parked(bus, clock)
    g.check_raw_send(0x3C0, 1)
    g.check_raw_send(0x3C0, 1)
    with pytest.raises(Blocked, match="Te snel"):
        g.check_raw_send(0x3C1, 1)
    clock.advance(1.1)
    parked(bus, clock)
    g.check_raw_send(0x3C0, 1)


@pytest.mark.parametrize("arb", [0x7E0, 0x18DA40F1, 238, 502])
def test_raw_send_never_on_critical_or_diagnostic_ids(env, arb):
    g, bus, _, clock = env
    parked(bus, clock)
    with pytest.raises(Blocked, match="rijkritisch"):
        g.check_raw_send(arb, 1)


def test_raw_send_refused_during_estop_and_without_allow_send(env):
    g, bus, settings, clock = env
    parked(bus, clock)
    settings["allow_send"] = False
    with pytest.raises(Blocked, match="Zenden staat uit"):
        g.check_raw_send(0x3C0, 1)
    settings["allow_send"] = True
    g.trip_estop("test")
    with pytest.raises(Blocked, match="noodstop"):
        g.check_raw_send(0x3C0, 1)


# ---- heavy read jobs stay off critical modules -------------------------------------------------
@pytest.mark.parametrize("ecu", [
    {"tx_id": 0x7E0, "rx_id": 0x7E8, "name": "ECU 7E0"},
    {"tx_id": 0x7DF, "name": "functioneel"},
    {"tx_id": 0x18DA10F1, "extended": True, "name": "x"},
    {"tx_id": 0x760, "rx_id": 0x768, "name": "ABS/ESC"},
    {"tx_id": 0x761, "rx_id": 0x769, "name": "x", "identification": [{"did": 0xF197, "value": "AIRBAG ORC"}]},
    {"tx_id": None, "name": "zonder adres"},
])
def test_critical_modules(env, ecu):
    assert env[0].is_critical_module(ecu)


def test_body_and_unnamed_modules_are_not_critical(env):
    assert not env[0].is_critical_module(body_ecu())
    assert not env[0].is_critical_module({"tx_id": 0x744, "rx_id": 0x74C, "name": "Module 744"})


# ---- manufacturer values / custom PIDs only to diagnostic ids --------------------------------
@pytest.mark.parametrize("tx,ext,ok", [(0x7E0, False, True), (0x7DF, False, True), (0x6F0, False, False),
                                       (0x123, False, False), (0x18DA10F1, True, True), (0x18DB33F1, True, True), (0x14DA11F1, True, True),
                                       (0x0CFE6CEE, True, False)])
def test_is_diag_tx(tx, ext, ok):
    assert is_diag_tx(tx, ext) is ok


def test_command_on_ordinary_id_is_never_built():
    addr = resolve_obdb("123")                      # an 11-bit id that is not diagnostic
    cmd = Command(key="123..2201", service=0x22, pid=b"\x01\x02", address=addr, hdr="123")
    assert cmd.unsupported and "buiten de diagnose-adressen" in cmd.unsupported
    with pytest.raises(ValueError):
        build_request(cmd)


def test_command_on_diag_id_still_builds():
    cmd = Command(key="7E0..2201", service=0x22, pid=b"\x01\x02", address=resolve_obdb("7E0"), hdr="7E0")
    assert cmd.unsupported is None
    assert build_request(cmd).tx_id == 0x7E0


# ---- permissions are for one sitting -----------------------------------------------------------
def test_send_write_permissions_are_never_stored(tmp_path):
    p = tmp_path / "settings.json"
    s = Settings(p)
    s.update({"allow_send": True, "allow_write": True, "units": "imperial"})
    assert s.get("allow_write") is True                 # on for this sitting
    stored = json.loads(p.read_text())
    assert stored["allow_send"] is False and stored["allow_write"] is False
    assert stored["units"] == "imperial"
    p.write_text(json.dumps({"allow_send": True, "allow_write": True}))   # an old file that still has them on
    again = Settings(p)
    assert again.get("allow_send") is False and again.get("allow_write") is False


def test_oem_diagnostic_bands_still_work_for_imports():
    # PSA/Stellantis 6B4 and VAG 1DD0xxxx are real manufacturer diagnostic addresses (WiCAN imports, OBDb)
    for hdr in ("6B4", "1DD01635"):
        cmd = Command(key=f"{hdr}..2201", service=0x22, pid=b"\x01\x02", address=resolve_obdb(hdr), hdr=hdr, layer="import")
        assert cmd.unsupported is None, cmd.unsupported
        build_request(cmd)


def test_bundled_obdb_keeps_its_oem_headers():
    cmd = Command(key="241..2201", service=0x22, pid=b"\x01\x02", address=resolve_obdb("241"), hdr="241", layer="obdb_make")
    assert cmd.unsupported is None


def test_critical_dbc_id_is_never_asked(env):
    g = env[0]
    veh_commands.set_critical_check(g.is_dbc_critical_id)
    try:
        # 0x1F6 = LKA_COMMAND (sender CAMERA) in fca_giorgio.dbc: even a trusted bundled source may not ask there
        cmd = Command(key="1F6..2201", service=0x22, pid=b"\x01\x02", address=resolve_obdb("1F6", "1FE"), hdr="1F6", layer="obdb_make")
        assert g.is_dbc_critical_id(0x1F6)
        with pytest.raises(ValueError, match="rijkritisch"):
            build_request(cmd)
    finally:
        veh_commands.set_critical_check(None)


def test_uploaded_pack_headers_are_not_trusted():
    # a pack can be uploaded by anyone: its headers get the same floor as imports (security review 2026-11-16)
    cmd = Command(key="123..2201", service=0x22, pid=b"\x01\x02", address=resolve_obdb("123"), hdr="123", layer="pack")
    assert cmd.unsupported and "buiten de diagnose-adressen" in cmd.unsupported
