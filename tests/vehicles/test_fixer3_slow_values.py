"""v3 fixer: a value that is read every 30 s or 10 min stays current until its next read is overdue (values, alerts, bus.fresh)."""
from autocan.extras.alerts import UserAlerts
from autocan.session.signals import SignalBus
from autocan.vehicles.commands import Command, Signal
from autocan.vehicles.expr import compile_expr
from autocan.vehicles.poller import MfrPoller


def cmd(freq):
    return Command("7E0.7E8.221234", 0x22, b"\x12\x34", None, "7E0", "7E8", freq,
                   [Signal(id="odo", name="odo", expr=compile_expr("A"), unit="km")], "import", "test")


def test_poller_marks_slow_values_with_a_longer_life_but_not_fast_ones():
    bus = SignalBus()
    p = MfrPoller(lambda: None, bus)
    slow, fast = cmd(30.0), cmd(1.0)
    fast.signals[0].id = "fast"
    p._publish(slow, b"\x62\x12\x34\x05")
    p._publish(fast, b"\x62\x12\x34\x05")
    assert bus.ttl(slow.signals[0].key) == 65.0
    assert bus.ttl(fast.signals[0].key) == 0.0
    t = bus.get(slow.signals[0].key).t
    assert bus.fresh(slow.signals[0].key, now=t + 40) == 5.0          # 40 s old, read every 30 s: still current
    assert bus.fresh(slow.signals[0].key, now=t + 70) is None         # next read is long overdue: unknown again
    assert bus.fresh(fast.signals[0].key, now=bus.get(fast.signals[0].key).t + 40) is None


def test_alerts_do_not_drop_a_slowly_polled_value(tmp_path):
    bus = SignalBus()
    now = 1_000_000.0
    bus.publish("mfr.odo", 5.0, "km", "mfr", "odo", now)
    bus.set_ttl("mfr.odo", 65.0)
    al = UserAlerts(tmp_path, bus, lambda *_a: None)
    assert al._val("mfr.odo", now + 40) == 5.0
    assert al._val("mfr.odo", now + 70) is None
    bus.publish("coolant_temp", 90.0, "C", "obd", "x", now)
    assert al._val("coolant_temp", now + 40) is None                    # normal values keep the 10 s rule
