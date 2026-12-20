"""ELM327 adapter against literal transcripts (see hw_transcripts.py for where each shape comes from)."""
import asyncio

import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import AdapterError, BusError, DiagRequest, NoData, NotConnected
from elm_script import ElmScript
from hw_transcripts import VIN, can_car
from hw_wire import DROP, ScriptedWire, split


async def adapter(script: ElmScript, **opts) -> tuple[Elm327Adapter, ScriptedWire]:
    wire = ScriptedWire(script)
    a = Elm327Adapter("scripted", opts, transport=wire)
    await a.connect()
    return a, wire


async def test_clean_init_and_vin_over_three_frames():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    assert a.info.protocol and "11 bit" in a.info.protocol
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert res[0].rx_id == 0x7E8 and res[0].payload == b"\x49\x02\x01" + VIN
    await a.close()


async def test_every_command_ends_with_cr_and_no_bare_cr_repeat():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    await a.request(DiagRequest(b"\x01\x0c"))
    # ELM327DS: a lone <CR> repeats the previous command. We must never send an empty line.
    assert b"" not in wire.commands
    assert all(w.endswith(b"\r") or w == b" " for w in wire.written)
    await a.close()


# ---- power-up, echo, split reads --------------------------------------------------------------------------
async def test_garbage_after_power_up_and_echo_still_on():
    # ELM327DS: after power-up / ATZ the chip echoes (E1) and uses linefeeds (L1). Bytes of the adapter's own boot
    # (here: noise incl. high-bit characters) may sit in front of the banner.
    chip = ElmScript(can_car(), power_up_noise=b"\xff\xfe\x00\x13#~")
    wire = ScriptedWire(chip)
    a = Elm327Adapter("scripted", {}, transport=wire)
    await wire.open()
    wire.inject(chip.power_up_noise + b"\r\rELM327 v1.5\r\r>")     # unsolicited boot output
    await a.connect()
    assert a.info.kind == "elm327"
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


async def test_clone_that_keeps_echoing_after_ate0():
    chip = ElmScript(can_car(), sticky_echo=True)
    a, wire = await adapter(chip)
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    assert (await a.request(DiagRequest(b"\x09\x02")))[0].payload.endswith(VIN)
    await a.close()


@pytest.mark.parametrize("size,gap", [(1, 0.0), (1, 0.001), (20, 0.003), (7, 0.0)])
async def test_reply_split_across_reads(size, gap):
    # a serial port can hand over one byte at a time; BLE notifications carry 20 bytes at a time
    chip = ElmScript(can_car(), chunk=size, gap=gap)
    a, wire = await adapter(chip)
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert res[0].payload == b"\x49\x02\x01" + VIN
    await a.close()


async def test_second_prompt_after_atz_does_not_shift_every_later_reply():
    # A chip that prints its boot banner + prompt a second time right after ATZ (reboot, or a BLE bridge that repeats
    # it). Without a check every later reply belongs to the previous command: the adapter reads wrong data forever.
    chip = ElmScript(can_car())
    first = {"done": False}

    def atz(c, cmd):
        data = cmd + b"\r\r\rELM327 v1.5\r\r>"
        if first["done"]:
            return c.emit(data)
        first["done"] = True
        return [data, 0.05, b"\r\rELM327 v1.5\r\r>"]

    chip.replies["ATZ"] = atz
    a, wire = await adapter(chip)
    assert a.info.name.startswith("ELM327 v1.5")
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


# ---- ignition off / on -----------------------------------------------------------------------------------
async def test_ignition_off_then_on():
    car = can_car()
    chip = ElmScript({**car, "0100": "SEARCHING...\nUNABLE TO CONNECT"})
    a, wire = await adapter(chip)
    assert a.info.protocol is None
    with pytest.raises(NoData) as e:
        await a.request(DiagRequest(b"\x01\x0c"))
    assert "contact" in str(e.value).lower()
    chip.replies["0100"] = car["0100"]                  # key turned
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    assert a.info.protocol and "CAN" in a.info.protocol
    await a.close()


async def test_ignition_switched_off_while_connected_gives_dutch_errors_and_recovers():
    car = can_car()
    chip = ElmScript(car)
    a, wire = await adapter(chip)
    await a.request(DiagRequest(b"\x01\x0c"))
    saved = chip.replies["010C"]
    chip.replies["010C"] = "NO DATA"                      # ELM327DS: nothing came back within AT ST
    with pytest.raises(NoData, match="Geen antwoord"):
        await a.request(DiagRequest(b"\x01\x0c"))
    chip.replies["010C"] = "CAN ERROR"
    with pytest.raises(BusError, match="contact"):
        await a.request(DiagRequest(b"\x01\x0c"))
    chip.replies["010C"] = saved
    assert (await a.request(DiagRequest(b"\x01\x0c")))[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


# ---- unplugged / dropped --------------------------------------------------------------------------------
async def test_adapter_unplugged_in_the_middle_of_a_reply():
    chip = ElmScript(can_car())
    lost: list[str] = []
    a, wire = await adapter(chip)
    a.on_lost = lost.append
    chip.replies["010C"] = lambda c, cmd: [b"7E8 04 41 0", DROP]
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0c"))
    await asyncio.sleep(0.05)
    assert len(lost) == 1
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0c"))
    assert len(lost) == 1


async def test_late_reply_is_not_mistaken_for_the_next_answer():
    # The answer to the first 010C comes 3 s late, after the adapter gave up waiting and re-synchronised. The retry (and
    # every later request) must never receive that old answer: its value is wrong on purpose.
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    calls = {"n": 0}

    def slow(c, cmd):
        calls["n"] += 1
        if calls["n"] == 1:
            return [3.0, c.frame(cmd, ["7E804410C1111"])]
        return c.emit(c.frame(cmd, ["7E804410C1AF8"]))

    chip.replies["010C"] = slow
    chip.replies["010D"] = "7E803410D32"
    res = await a.request(DiagRequest(b"\x01\x0c", timeout=0.2))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == bytes.fromhex("410D32")
    await asyncio.sleep(3.2)                                  # the old answer lands now; it must not poison the next one
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == bytes.fromhex("410D32")
    await a.close()


async def test_an_old_answer_that_slips_into_the_next_request_is_not_passed_on():
    # No echo on a real adapter, so an answer carries no mark of the request it belongs to. Here the chip hands the
    # answer of 010C (RPM) in reply to 010D (speed), once. It must be thrown away and the request asked again.
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    n = {"i": 0}

    def wrong_once(c, cmd):
        n["i"] += 1
        if n["i"] == 1:
            return c.emit(c.frame(cmd, ["7E804410C1AF8"]))
        return c.emit(c.frame(cmd, ["7E803410D32"]))

    chip.replies["010D"] = wrong_once
    res = await a.request(DiagRequest(b"\x01\x0d"))
    assert res[0].payload == bytes.fromhex("410D32") and n["i"] == 2
    await a.close()


async def test_a_write_service_gets_no_second_try_when_the_answer_does_not_fit():
    chip = ElmScript({**can_car(), "2EF19001": "7E8 03 62 F1 90".replace(" ", "")})
    a, wire = await adapter(chip)
    with pytest.raises(AdapterError):
        await a.request(DiagRequest(bytes.fromhex("2EF19001"), tx_id=0x7E0))
    assert chip.log.count("2EF19001") == 1
    await a.close()
