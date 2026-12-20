"""ELM327DS 'Error Messages and Alerts' and other real-world failure shapes, as literal transcripts."""
import asyncio

import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import AdapterError, BusError, DiagRequest, NoData, NotConnected
from elm_script import ElmScript
from hw_transcripts import VIN, can_car
from hw_wire import DROP, ScriptedWire


async def adapter(script: ElmScript, **opts):
    wire = ScriptedWire(script)
    a = Elm327Adapter("scripted", opts, transport=wire)
    await a.connect()
    return a, wire


def reply(*lines):
    return lambda c, cmd: c.emit(c.frame(cmd, list(lines)))


@pytest.mark.parametrize("text,exc,word", [
    ("NO DATA", NoData, "Geen antwoord"),
    ("CAN ERROR", BusError, "CAN"),
    ("BUS BUSY", BusError, "Bus bezet"),
    ("BUS ERROR", BusError, "Busfout"),
    ("FB ERROR", BusError, "Terugkoppel"),
    ("DATA ERROR", BusError, "Beschadigd"),
    ("BUFFER FULL", AdapterError, "buffer"),
    ("UNABLE TO CONNECT", NoData, "contact"),
])
async def test_error_message_gives_dutch_exception(text, exc, word):
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    chip.replies["010C"] = reply(text)
    with pytest.raises(exc) as e:
        await a.request(DiagRequest(b"\x01\x0c"))
    assert word.lower() in str(e.value).lower()
    # and the adapter is still usable afterwards
    chip.replies["010C"] = can_car()["010C"]
    assert (await a.request(DiagRequest(b"\x01\x0c")))[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


async def test_bus_error_beats_no_data_when_both_are_printed():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    chip.replies["010C"] = reply("NO DATA", "BUS ERROR")
    with pytest.raises(BusError):
        await a.request(DiagRequest(b"\x01\x0c"))
    await a.close()


async def test_data_error_marker_on_a_line_drops_only_that_line():
    # '<DATA ERROR' / '<RX ERROR' mark one damaged line (ELM327DS); the good ECU line next to it is still valid.
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    chip.replies["010C"] = reply("7E8 04 41 0C 1A F8", "7E9 04 41 0C 99<DATA ERROR".replace(" ", "", 0))
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert [r.rx_id for r in res] == [0x7E8]
    await a.close()


async def test_stopped_in_the_middle_of_a_request_is_retried_once_after_resync():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    n = {"i": 0}

    def flaky(c, cmd):
        n["i"] += 1
        if n["i"] == 1:
            return c.emit(c.frame(cmd, ["STOPPED"]))
        return c.emit(c.frame(cmd, ["7E8 04 41 0C 1A F8".replace(" ", "")]))

    chip.replies["010C"] = flaky
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8") and n["i"] == 2
    await a.close()


async def test_stopped_on_a_write_service_is_never_sent_twice():
    chip = ElmScript({**can_car(), "2EF19031": "STOPPED"})
    a, wire = await adapter(chip)
    with pytest.raises(AdapterError):
        await a.request(DiagRequest(bytes.fromhex("2EF19031"), tx_id=0x7E0))
    assert chip.log.count("2EF19031") == 1
    await a.close()


@pytest.mark.parametrize("alert", ["LV RESET", "ERR94"])
async def test_chip_reset_midway_reapplies_settings(alert):
    # LV RESET: supply voltage dipped (starter motor). The chip falls back to echo ON / linefeeds ON / headers OFF.
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    n = {"i": 0}

    def reset(c, cmd):
        n["i"] += 1
        if n["i"] == 1:
            c.echo = c.lf = True
            return c.emit(c.frame(cmd, [alert]))
        return c.emit(c.frame(cmd, ["7E8 04 41 0C 1A F8".replace(" ", "")]))

    chip.replies["010C"] = reset
    with pytest.raises(AdapterError):
        await a.request(DiagRequest(b"\x01\x0c"))
    before = chip.log.count("ATE0")
    assert before >= 2                                    # settings were sent again after the reset
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


async def test_activity_and_low_power_alerts_are_not_errors():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    chip.replies["010C"] = reply("ACT ALERT", "7E804410C1AF8")
    assert (await a.request(DiagRequest(b"\x01\x0c")))[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


async def test_searching_takes_many_seconds_without_a_false_timeout():
    # ELM327DS: the protocol search can run for many seconds; the adapter must keep waiting while it prints SEARCHING...
    car = can_car()
    chip = ElmScript({**car, "0100": lambda c, cmd: [cmd + b"\r\nSEARCHING...\r\n", 7.5, b"7E806410000000000\r\n\r\n>"]})
    a, wire = await adapter(chip, search=True)
    assert a.info.protocol is None or "CAN" in a.info.protocol
    await a.close()


async def test_unplugged_while_waiting_for_the_prompt():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    lost = []
    a.on_lost = lost.append
    chip.replies["010C"] = lambda c, cmd: [DROP]
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0c"))
    await asyncio.sleep(0.05)
    assert len(lost) == 1 and not a.connected


async def test_adapter_that_goes_silent_is_reported_lost_not_hung():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    lost = []
    a.on_lost = lost.append
    chip.default_data = None
    chip.replies["010C"] = lambda c, cmd: []          # reads nothing, ever; also ignores the resync commands
    chip.replies["ATE0"] = lambda c, cmd: []
    chip.replies["ATWS"] = lambda c, cmd: []
    chip.replies["ATZ"] = lambda c, cmd: []
    with pytest.raises(AdapterError):
        await asyncio.wait_for(a.request(DiagRequest(b"\x01\x0c", timeout=0.2)), 40)
    assert lost


async def test_connect_to_a_dead_port_fails_with_a_dutch_message_instead_of_hanging():
    chip = ElmScript({}, default_data=None)
    chip.replies.update({"ATI": lambda c, cmd: [], "ATZ": lambda c, cmd: [], "ATWS": lambda c, cmd: []})
    wire = ScriptedWire(lambda cmd, w: [])
    a = Elm327Adapter("scripted", {"init_timeout": 12}, transport=wire)
    with pytest.raises(AdapterError) as e:
        await a.connect()
    assert "adapter" in str(e.value).lower()
    assert not wire.is_open
