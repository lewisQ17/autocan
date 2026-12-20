"""v3.1 fixer: a captured frame that carries a continuously changing value (odometer, speed) can never become a learned action."""
import pytest

from autocan.core.model import Blocked
from autocan.session.guard import BLOCKING_FLAGS, Guard
from autocan.session.learned import LearnedStore
from autocan.session.signals import SignalBus
from learn_fakes import Clock, FakeSettings

FRAME = {"id": 0x3E8, "x": False, "bus": 1, "d": "00000000", "delay_ms": 0}


def test_the_new_flag_is_blocking(tmp_path):
    assert "doorlopende_waarde" in BLOCKING_FLAGS
    clock, bus = Clock(), SignalBus()
    guard = Guard(FakeSettings(allow_send=True), bus, [], tmp_path / "g.json", clock=clock)
    store = LearnedStore(tmp_path / "geleerd.json", bus, guard, clock=clock)
    with pytest.raises(Blocked, match="steeds verandert"):
        store.add_action("Kilometerstand", [FRAME], ["doorlopende_waarde"])
    assert store.list() == []
    action = {"id": "a1", "kind": "actie", "name": "x", "frames": [FRAME], "flags": ["doorlopende_waarde"], "max_speed_kmh": 5.0, "tested": True}
    bus.publish("speed", 0.0, source="obd", t=clock())
    with pytest.raises(Blocked, match="steeds verandert"):                 # also when somebody edited the store by hand
        guard.check_action_send(action)
