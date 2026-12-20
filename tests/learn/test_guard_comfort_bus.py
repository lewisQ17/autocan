"""Learned actions may only leave on a known slow (comfort) bus: unknown ids on fast buses are not proof of safety."""
import pytest

from autocan.core.model import Blocked
from autocan.session.guard import Guard
from autocan.session.signals import SignalBus


class S:
    def get(self, key, default=None):
        return {"allow_send": True}.get(key, default)


def action(bus):
    return {"kind": "actie", "id": "a1", "name": "spiegels", "tested": True, "flags": [], "max_speed_kmh": 15,
            "frames": [{"id": 0x3C0, "bus": bus, "x": False, "d": "01", "delay_ms": 0}]}


def guard(tmp_path, rates):
    bus = SignalBus()
    bus.publish("speed", 5, "km/u")
    return Guard(S(), bus, [], tmp_path / "g.json", bus_bitrate=rates.get)


def test_unknown_id_on_fast_bus_refused(tmp_path):
    with pytest.raises(Blocked, match="comfortbus"):
        guard(tmp_path, {0: 500_000}).check_action_send(action(0), test_fire=True)


def test_unknown_bitrate_refused(tmp_path):
    with pytest.raises(Blocked, match="comfortbus"):
        guard(tmp_path, {}).check_action_send(action(1), test_fire=True)


def test_session_wires_the_rule():
    src = open("autocan/session/core.py", encoding="utf8").read()
    assert "bus_bitrate=self._bus_bitrate" in src
