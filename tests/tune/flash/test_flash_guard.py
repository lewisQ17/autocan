"""Guard.check_tune_write: every guard-side T4 condition refuses on its own (docs/V4.md T4/T5)."""
import pytest

from autocan.core.model import Blocked
from autocan.session.guard import TUNE_MIN_BATTERY_V
from flash_helpers import Clock, make_guard

ECU = {"tx_id": 0x18DA5AF1, "extended": True, "name": "MOTORREGELING"}
OK = dict(battery_v=13.2, charger_confirmed=True, wired=True, backup_ok=True)


def _check(guard, ecu=ECU, **over):
    kw = {**OK, **over}
    guard.check_tune_write(ecu, kw["battery_v"], kw["charger_confirmed"], kw["wired"], kw["backup_ok"])


def test_all_conditions_met_passes_even_for_engine_names(tmp_path):
    g, _, _ = make_guard(tmp_path)
    _check(g)
    _check(g, ecu={"tx_id": 0x7E0, "rx_id": 0x7E8, "name": "ECM ENGINE"})   # T5: the only door for an ECM
    assert g.tune_write_problems(ECU, 13.2, True, True, True) == []


def test_check_coding_still_refuses_engine(tmp_path):
    g, _, _ = make_guard(tmp_path)
    with pytest.raises(Blocked):
        g.check_coding({"tx_id": 0x7E0, "rx_id": 0x7E8, "name": "ECM"}, 13.2, True)


@pytest.mark.parametrize("case,over,needle", [
    ("lader_niet_bevestigd", {"charger_confirmed": False}, "lader"),
    ("lader_truthy_geen_true", {"charger_confirmed": 1}, "lader"),
    ("kabel", {"wired": False}, "kabel"),
    ("backup", {"backup_ok": False}, "back-up"),
    ("accu_onbekend", {"battery_v": None}, "niet gekend"),
    ("accu_nan", {"battery_v": float("nan")}, "niet gekend"),
    ("accu_bool", {"battery_v": True}, "niet gekend"),
    ("accu_laag", {"battery_v": TUNE_MIN_BATTERY_V - 0.1}, "12,6"),
])
def test_each_argument_condition_refuses(tmp_path, case, over, needle):
    g, _, _ = make_guard(tmp_path)
    with pytest.raises(Blocked) as ei:
        _check(g, **over)
    assert needle in str(ei.value)
    assert len(ei.value.problems) == 1


def test_battery_threshold_inclusive(tmp_path):
    g, _, _ = make_guard(tmp_path)
    _check(g, battery_v=TUNE_MIN_BATTERY_V)
    with pytest.raises(Blocked):
        _check(g, battery_v=12.5)


def test_charger_does_not_replace_unknown_voltage(tmp_path):
    g, _, _ = make_guard(tmp_path)
    with pytest.raises(Blocked):
        _check(g, battery_v=None, charger_confirmed=True)


def test_allow_write_off(tmp_path):
    g, _, _ = make_guard(tmp_path, allow_write=False)
    with pytest.raises(Blocked, match="Schrijven staat uit"):
        _check(g)


def test_allow_write_must_be_true_exactly(tmp_path):
    g, _, settings = make_guard(tmp_path)
    settings["allow_write"] = "true"
    with pytest.raises(Blocked):
        _check(g)


def test_estop(tmp_path):
    g, _, _ = make_guard(tmp_path)
    g.trip_estop("test")
    with pytest.raises(Blocked, match="noodstop"):
        _check(g)


@pytest.mark.parametrize("speed,needle", [(None, "snelheid is niet gekend"), (3.0, "stilstand")])
def test_speed(tmp_path, speed, needle):
    g, _, _ = make_guard(tmp_path, speed=speed)
    with pytest.raises(Blocked, match=needle):
        _check(g)


def test_stale_speed_is_unknown(tmp_path):
    clock = Clock()
    g, _, _ = make_guard(tmp_path, clock=clock)
    clock.t += 10
    with pytest.raises(Blocked) as ei:
        _check(g)
    assert any("snelheid" in p for p in ei.value.problems)


def test_learned_speed_does_not_count(tmp_path):
    clock = Clock()
    g, bus, _ = make_guard(tmp_path, speed=None, clock=clock)
    bus.publish("speed", 0.0, "km/h", "geleerd", t=clock())
    with pytest.raises(Blocked, match="snelheid"):
        _check(g)


@pytest.mark.parametrize("rpm,needle", [(None, "toerental is niet gekend"), (800.0, "motor uit")])
def test_rpm(tmp_path, rpm, needle):
    g, _, _ = make_guard(tmp_path, rpm=rpm)
    with pytest.raises(Blocked, match=needle):
        _check(g)


def test_rpm_limit_inclusive(tmp_path):
    g, _, _ = make_guard(tmp_path, rpm=50.0)
    _check(g)


@pytest.mark.parametrize("ecu", [{"tx_id": 0x7DF}, {"tx_id": 0x18DB33F1, "extended": True}, {}, None,
                                 {"tx_id": True}, {"tx_id": "7E0"}])
def test_bad_or_functional_address(tmp_path, ecu):
    g, _, _ = make_guard(tmp_path)
    with pytest.raises(Blocked):
        _check(g, ecu=ecu)


def test_all_problems_listed(tmp_path):
    g, _, _ = make_guard(tmp_path, allow_write=False, speed=None, rpm=None)
    g.trip_estop("x")
    probs = g.tune_write_problems(None, None, False, False, False)
    assert len(probs) == 9
    assert all(isinstance(p, str) and p for p in probs)
