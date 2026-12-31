"""v8: the script's road to the car goes through the same guard; reading only reads."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from autocan.core.model import Blocked, Capability
from autocan.script.state import text_hash
from autocan.session import Session
from autocan.session.errors import BadRequest

TEXT = 'bij toets "a"\n  stuur bericht 0x123 [1, 2]\n'


class Adapter:
    def __init__(self, kind="elm327"):
        self.info = SimpleNamespace(kind=kind, protocol=None, extra={}, to_json=dict)
        self.sent = []
        self.connected = True

    def has(self, cap):
        return cap in (Capability.SEND, Capability.DIAG)

    async def send_frame(self, frame):
        self.sent.append((frame.arb_id, frame.data, frame.bus))


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    s = Session()
    ad = Adapter()
    s.conn.require = s.conn.connected_adapter = lambda: ad
    s.ad = ad
    s._is_simulation = lambda: False
    s.guard._bus_bitrate = lambda bus: 125_000
    s.settings.update({"allow_send": True})
    s.sid = s.scripts.create(TEXT)["id"]
    s.scripts.approve(s.sid, text_hash(TEXT))
    return s


def speed(s, kmh):
    s.bus.publish("speed", kmh, "km/h", "obd")


async def send(s, arb=0x123, bus=0, answer=False, digest=None):
    await s.script_send(s.sid, digest or text_hash(TEXT), arb, b"\x01\x02", bus, False, answer)


async def test_approved_standing_still_goes_out(session):
    speed(session, 0)
    await send(session)
    assert session.ad.sent == [(0x123, b"\x01\x02", 0)]


async def refused(s, match, **kw):
    with pytest.raises((Blocked, BadRequest), match=match):
        await send(s, **kw)
    assert s.ad.sent == []


async def test_every_rule_applies(session):
    s = session
    await refused(s, "snelheid is niet gekend")
    speed(s, 80)
    await refused(s, "je rijdt")
    speed(s, 0)
    await refused(s, "niet goedgekeurd", digest=text_hash(TEXT + " "))
    for diag in (0x7E0, 0x7DF, 0x6F1):
        await refused(s, "diagnose-adres", arb=diag)
    critical = next(iter(s.guard._critical))
    if critical <= 0x7FF:
        await refused(s, "rijkritisch", arb=critical)
    s.guard._bus_bitrate = lambda bus: 500_000
    await refused(s, "comfortbus")
    s.guard._bus_bitrate = lambda bus: 125_000
    await refused(s, "simulator", answer=True)
    s.settings.update({"allow_send": False})
    await refused(s, "Zenden staat uit")
    s.settings.update({"allow_send": True})
    s.guard.trip_estop("test")
    await refused(s, "noodstop")


async def test_rate_limit(session):
    speed(session, 0)
    with pytest.raises(Blocked, match="Te snel"):
        for _ in range(50):
            await send(session)


async def test_changed_text_withdraws(session):
    speed(session, 0)
    session.scripts.update(session.sid, TEXT + "# x\n")
    await refused(session, "niet goedgekeurd")


async def test_simulator_drops_only_bus_speed_rate(session):
    s = session
    s.ad.info.kind = "simulator"
    s._is_simulation = lambda: True
    s.guard.simulation = lambda: True
    s.guard._bus_bitrate = lambda bus: 500_000
    await send(s, answer=True)
    assert s.ad.sent
    s.ad.sent.clear()
    await refused(s, "diagnose-adres", arb=0x7E8)
    s.settings.update({"allow_send": False})
    await refused(s, "Zenden staat uit")


@pytest.mark.parametrize("request_", ["2E F1 90 00", "11 01", "10 01", "27 01", "31 01 FF 00", "14 FF FF FF", "04"])
async def test_a_script_cannot_change_a_module(session, request_):
    session.settings.update({"allow_send": True, "allow_write": True})
    with pytest.raises(Blocked, match="leesdienst"):
        await session._script_uds(0x7E0, None, request_)


async def test_reading_goes_through_uds_as_not_human(session):
    seen = {}

    async def uds(body, *, human=False):
        seen.update(body, human=human)
        return {"ok": True, "data": "62f19041"}
    session.uds = uds
    assert await session._script_uds(0x7E0, 0x7E8, (0x22, 0xF1, 0x90)) == b"\x62\xf1\x90A"
    assert seen["human"] is False and seen["data"] == "22f190"


async def test_alarm_and_speech_reach_the_screens(session):
    events = []
    session._listeners.append(lambda typ, data: events.append((typ, data)))
    session._script_notify("error", "Te heet", "x")
    session._script_notify("warn", "Let op", "x")
    session._script_say("Schakel", "x")
    assert [e for e in events if e[0].startswith("script_")] == [
        ("script_alarm", {"level": "error", "text": "Te heet", "script": "x"}),
        ("script_say", {"text": "Schakel", "script": "x"})]


async def test_autostart_after_connect(session):
    session.autostart_scripts = [session.sid, "bestaat-niet"]
    session._autostart_scripts()
    assert session.scripts.status()["enabled"] == [session.sid]
