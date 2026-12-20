import json
import math

import pytest

from autocan.core.model import Blocked
from autocan.session.guard import Guard, bundled_dbc_paths
from autocan.session.signals import SignalBus
from learn_fakes import Clock, FakeSettings

BODY = 737  # BODY_LIGHTS_SIM, sender BCM_SIM


@pytest.fixture
def env(tmp_path):
    clock = Clock()
    bus = SignalBus()
    settings = FakeSettings(allow_send=True, allow_write=True)
    guard = Guard(settings, bus, [], tmp_path / "guard.json", clock=clock)
    return guard, bus, settings, clock


def action(**kw):
    a = {"id": "a1", "name": "spiegels", "kind": "actie", "tested": True, "flags": [], "max_speed_kmh": 15.0,
         "frames": [{"id": BODY, "x": False, "bus": 1, "d": "0102", "delay_ms": 0}]}
    a.update(kw)
    return a


def speed(bus, clock, v=0.0, source="obd"):
    bus.publish("speed", v, "km/u", source, "Snelheid", t=clock())


def body_ecu(**kw):
    e = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "name": "Bodycomputer",
         "identification": [{"did": 0xF197, "name": "x", "value": "BODYCOMPUTER SIMULATIE"}]}
    e.update(kw)
    return e


# ---- rule 1 ----------------------------------------------------------------------------------
@pytest.mark.parametrize("arb", [222, 238, 252, 502, 1442, 270, 171, 0x1E36001E])
def test_dbc_critical_ids(env, arb):
    assert env[0].is_critical_id(arb, 0)
    assert env[0].is_critical_id(arb, 5)        # a critical id is critical on every bus


@pytest.mark.parametrize("arb", [0x7DF, 0x7E0, 0x7E8, 0x740, 0x18DA40F1, 0x18DB33F1, 0x73E])
def test_diagnostic_ranges_are_critical(env, arb):
    assert env[0].is_critical_id(arb, 1)


@pytest.mark.parametrize("arb", [737, 949, 1248, 1000, 1520, 0x123])
def test_body_ids_not_critical(env, arb):
    assert not env[0].is_critical_id(arb, 1)


@pytest.mark.parametrize("bad", [-1, 0x20000000, True, "x", None, 1.5])
def test_invalid_ids_fail_closed(env, bad):
    assert env[0].is_critical_id(bad, 0)


def test_every_non_body_sender_in_bundled_dbcs_is_critical(env):
    import re
    for p in bundled_dbc_paths():
        for raw, _name, sender in re.findall(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*\d+\s+(\w+)", p.read_text("latin-1"), re.M):
            if sender in ("ENGINE", "ABS", "EPS", "CAMERA", "RADAR", "ECM", "TCM", "XXX"):
                assert env[0].is_critical_id(int(raw) & 0x1FFFFFFF, 0), raw


def test_unreadable_dbc_makes_everything_critical(tmp_path):
    g = Guard(FakeSettings(), SignalBus(), [tmp_path / "missing.dbc"], tmp_path / "g.json")
    assert g.is_critical_id(0x123, 1)


def test_critical_id_in_action_refused_with_all_settings_on(env):
    g, bus, _, clock = env
    speed(bus, clock)
    with pytest.raises(Blocked, match="rijkritisch"):
        g.check_action_send(action(frames=[{"id": 238, "x": False, "bus": 0, "d": "00", "delay_ms": 0}]))


def test_diag_frame_in_action_refused(env):
    g, bus, _, clock = env
    speed(bus, clock)
    with pytest.raises(Blocked):
        g.check_action_send(action(frames=[{"id": 0x740, "x": False, "bus": 0, "d": "2e0100", "delay_ms": 0}]))


def test_one_bad_frame_among_good_refused(env):
    g, bus, _, clock = env
    speed(bus, clock)
    good = {"id": BODY, "x": False, "bus": 1, "d": "00", "delay_ms": 0}
    with pytest.raises(Blocked):
        g.check_action_send(action(frames=[good, {"id": 252, "x": False, "bus": 1, "d": "00", "delay_ms": 0}]))


# ---- rules 3, 4 --------------------------------------------------------------------------------
def test_ok_action_passes(env):
    g, bus, _, clock = env
    speed(bus, clock, 10)
    g.check_action_send(action())


def test_untested_refused_but_test_fire_allowed(env):
    g, bus, _, clock = env
    speed(bus, clock)
    with pytest.raises(Blocked, match="getest"):
        g.check_action_send(action(tested=False))
    g.check_action_send(action(tested=False), test_fire=True)


@pytest.mark.parametrize("flag", ["teller", "checksum", "checksum_verdacht", "onvoldoende_data"])
def test_counter_and_checksum_refused_even_on_test_fire(env, flag):
    g, bus, _, clock = env
    speed(bus, clock)
    with pytest.raises(Blocked):
        g.check_action_send(action(flags=[flag]), test_fire=True)


def test_missing_flags_refused(env):
    g, bus, _, clock = env
    speed(bus, clock)
    a = action()
    del a["flags"]
    with pytest.raises(Blocked):
        g.check_action_send(a)


@pytest.mark.parametrize("bad", [None, "x", {}, {"kind": "signaal"}, {"kind": "actie"}])
def test_malformed_actions_refused(env, bad):
    g, bus, _, clock = env
    speed(bus, clock)
    with pytest.raises(Blocked):
        g.check_action_send(bad)


@pytest.mark.parametrize("frame", [
    {"id": 0x123, "x": False, "bus": 1, "d": "zz"},
    {"id": 0x123, "x": False, "bus": 1, "d": "00" * 9},
    {"id": 0x900, "x": False, "bus": 1, "d": "00"},
    {"id": True, "x": False, "bus": 1, "d": "00"},
    {"x": False, "bus": 1, "d": "00"},
])
def test_malformed_frames_refused(env, frame):
    g, bus, _, clock = env
    speed(bus, clock)
    with pytest.raises(Blocked):
        g.check_action_send(action(frames=[frame]))


# ---- rule 5 ------------------------------------------------------------------------------------
def test_speed_unknown_refused(env):
    with pytest.raises(Blocked, match="niet gekend"):
        env[0].check_action_send(action())


def test_stale_speed_refused(env):
    g, bus, _, clock = env
    speed(bus, clock)
    clock.advance(2.5)
    with pytest.raises(Blocked, match="niet gekend"):
        g.check_action_send(action())


@pytest.mark.parametrize("v", [math.nan, math.inf, -1, True, "12", None])
def test_nonsense_speed_refused(env, v):
    g, bus, _, clock = env
    bus.publish("speed", v, t=clock(), source="obd")
    with pytest.raises(Blocked):
        g.check_action_send(action())


def test_learned_signal_cannot_vouch_for_speed(env):
    g, bus, _, clock = env
    speed(bus, clock, 0, source="geleerd")
    with pytest.raises(Blocked, match="niet gekend"):
        g.check_action_send(action())


def test_over_limit_refused_and_limit_inclusive(env):
    g, bus, _, clock = env
    speed(bus, clock, 15)
    g.check_action_send(action())
    speed(bus, clock, 15.5)
    with pytest.raises(Blocked, match="limiet"):
        g.check_action_send(action())


def test_cap_30_applies_to_higher_limit(env):
    g, bus, _, clock = env
    speed(bus, clock, 31)
    with pytest.raises(Blocked, match="30"):
        g.check_action_send(action(max_speed_kmh=200))


# ---- rule 6 ------------------------------------------------------------------------------------
def test_rate_limit_two_per_second(env):
    g, bus, _, clock = env
    speed(bus, clock)
    g.check_action_send(action())
    g.check_action_send(action())
    with pytest.raises(Blocked, match="te snel"):
        g.check_action_send(action())
    clock.advance(1.01)
    speed(bus, clock)
    g.check_action_send(action())


def test_refused_attempt_does_not_use_rate_budget(env):
    g, bus, _, clock = env
    speed(bus, clock, 99)
    for _ in range(3):
        with pytest.raises(Blocked, match="limiet"):
            g.check_action_send(action())
    speed(bus, clock, 0)
    g.check_action_send(action())
    g.check_action_send(action())


def test_rate_limit_is_per_action(env):
    g, bus, _, clock = env
    speed(bus, clock)
    for i in ("a", "b", "c"):
        g.check_action_send(action(id=i))


def test_max_frames(env):
    g, bus, _, clock = env
    speed(bus, clock)
    f = {"id": BODY, "x": False, "bus": 1, "d": "00", "delay_ms": 0}
    g.check_action_send(action(frames=[f] * 20))
    with pytest.raises(Blocked, match="maximum"):
        g.check_action_send(action(id="b", frames=[f] * 21))


# ---- rule 7 ------------------------------------------------------------------------------------
def test_allow_send_off_refused(env):
    g, bus, settings, clock = env
    speed(bus, clock)
    settings["allow_send"] = False
    with pytest.raises(Blocked, match="Zenden"):
        g.check_action_send(action())


def test_settings_without_key_count_as_off(tmp_path):
    class Strict:
        def get(self, key):
            raise KeyError(key)
    bus = SignalBus()
    g = Guard(Strict(), bus, [], tmp_path / "g.json")
    bus.publish("speed", 0, source="obd")
    bus.publish("rpm", 0.0, source="obd")  # engine off: known (v3.9: unknown rpm refuses)
    with pytest.raises(Blocked, match="Zenden"):
        g.check_action_send(action())


def test_estop_blocks_and_persists_across_restart(env, tmp_path):
    g, bus, settings, clock = env
    speed(bus, clock)
    g.trip_estop("test")
    assert g.estop
    with pytest.raises(Blocked, match="noodstop"):
        g.check_action_send(action())
    with pytest.raises(Blocked, match="noodstop"):
        g.check_coding(body_ecu(), 12.6, False)
    g2 = Guard(settings, bus, [], tmp_path / "guard.json", clock=clock)
    assert g2.estop and g2.estop_status()["reason"] == "test"
    with pytest.raises(Blocked, match="noodstop"):
        g2.check_action_send(action())
    g2.release_estop()
    g3 = Guard(settings, bus, [], tmp_path / "guard.json", clock=clock)
    assert not g3.estop
    g3.check_action_send(action())


@pytest.mark.parametrize("content", ["{niet json", "[]", '{"estop": "nee"}', ""])
def test_corrupt_estop_file_fails_closed(tmp_path, content):
    p = tmp_path / "g.json"
    p.write_text(content)
    assert Guard(FakeSettings(), SignalBus(), [], p).estop


def test_estop_active_when_disk_write_fails(tmp_path, monkeypatch):
    g = Guard(FakeSettings(), SignalBus(), [], tmp_path / "g.json")
    monkeypatch.setattr(g, "_persist_estop", lambda: (_ for _ in ()).throw(OSError("vol")))
    g.trip_estop("x")
    assert g.estop


def test_release_failure_keeps_estop_on(tmp_path, monkeypatch):
    from autocan.core.model import AdapterError
    g = Guard(FakeSettings(), SignalBus(), [], tmp_path / "g.json")
    g.trip_estop("x")
    monkeypatch.setattr(g, "_persist_estop", lambda: (_ for _ in ()).throw(OSError("vol")))
    with pytest.raises(AdapterError):
        g.release_estop()
    assert g.estop


def test_estop_file_format(tmp_path):
    p = tmp_path / "sub" / "g.json"
    g = Guard(FakeSettings(), SignalBus(), [], p)
    g.trip_estop("waarom")
    assert json.loads(p.read_text())["estop"] is True


# ---- rules 2, 5, 9: coding -----------------------------------------------------------------------
def coding_ready(env):
    g, bus, _, clock = env
    speed(bus, clock, 0)
    bus.publish("rpm", 0.0, "tpm", "obd", "Toerental", t=clock())   # v3.9: an unknown engine speed refuses coding
    return g


@pytest.mark.parametrize("name", ["BODYCOMPUTER SIMULATIE", "BCM", "Body Computer", "INSTRUMENTENPANEEL", "IPC", "UCONNECT RADIO",
                                  "HVAC", "DEUR BESTUURDER", "SEAT MODULE"])
def test_body_modules_allowed(env, name):
    coding_ready(env).check_coding(body_ecu(identification=[{"did": 0xF197, "value": name}], name=name), 12.6, False)


@pytest.mark.parametrize("name", ["ECM", "ENGINE CONTROL", "MOTORREGELING", "TCM", "ABS", "ESC MODULE", "EPS", "STUURBEKRACHTIGING",
                                  "AIRBAG", "ORC", "RADAR", "DASM", "CAMERA", "HALF", "SECURITY GATEWAY", "ACC RADAR"])
def test_ecm_and_friends_refused(env, name):
    with pytest.raises(Blocked):
        coding_ready(env).check_coding(body_ecu(identification=[{"did": 0xF197, "value": name}], name=name), 12.6, False)


def test_deny_wins_when_display_name_disagrees(env):
    with pytest.raises(Blocked):
        coding_ready(env).check_coding(body_ecu(name="ABS/ESC"), 12.6, False)


@pytest.mark.parametrize("tx", [0x7E0, 0x7E1, 0x18DA10F1, 0x18DA18F1])
def test_engine_addresses_refused_even_if_named_body(env, tx):
    with pytest.raises(Blocked):
        coding_ready(env).check_coding(body_ecu(tx_id=tx, rx_id=None, extended=tx > 0x7FF), 12.6, False)


@pytest.mark.parametrize("tx", [0x7DF, 0x18DB33F1])
def test_functional_refused(env, tx):
    with pytest.raises(Blocked, match="functioneel"):
        coding_ready(env).check_coding(body_ecu(tx_id=tx, extended=tx > 0x7FF), 12.6, False)


def test_no_f197_refused(env):
    with pytest.raises(Blocked, match="F197"):
        coding_ready(env).check_coding(body_ecu(identification=[]), 12.6, False)


def test_unlisted_name_refused(env):
    with pytest.raises(Blocked, match="lijst"):
        coding_ready(env).check_coding(body_ecu(identification=[{"did": 0xF197, "value": "ONBEKEND"}], name="X"), 12.6, False)


def test_coding_requires_allow_write(env):
    g = coding_ready(env)
    env[2]["allow_write"] = False
    with pytest.raises(Blocked, match="Schrijven"):
        g.check_coding(body_ecu(), 12.6, False)


def test_coding_speed_unknown_and_moving(env):
    g, bus, _, clock = env
    with pytest.raises(Blocked, match="niet gekend"):
        g.check_coding(body_ecu(), 12.6, False)
    speed(bus, clock, 0.5)
    with pytest.raises(Blocked, match="stilstand"):
        g.check_coding(body_ecu(), 12.6, False)


@pytest.mark.parametrize("v", [None, math.nan, True])
def test_battery_unknown_refused(env, v):
    with pytest.raises(Blocked, match="niet gekend"):
        coding_ready(env).check_coding(body_ecu(), v, False)


def test_battery_low_refused_charger_ok(env):
    g = coding_ready(env)
    with pytest.raises(Blocked, match="12,2"):
        g.check_coding(body_ecu(), 12.1, False)
    g.check_coding(body_ecu(), 12.2, False)
    g.check_coding(body_ecu(), None, True)
