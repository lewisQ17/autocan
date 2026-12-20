"""A garbled reply or NRC 0x78 must never make the ELM adapter resend a programming/safety-system session."""
import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import DiagRequest
from elm_script import ElmScript
from hw_transcripts import can_car, can_line, sf
from hw_wire import ScriptedWire


async def adapter(chip, **opts):
    wire = ScriptedWire(chip)
    a = Elm327Adapter("scripted", opts, transport=wire)
    await a.connect()
    return a, wire


pend = lambda sid: can_line(0x7E8, sf(bytes([0x7F, sid, 0x78])))


@pytest.mark.parametrize("req", ["1002", "1004", "1082"])
async def test_pending_answer_never_repeats_programming_or_safety_sessions(req):
    chip = ElmScript({**can_car(), req: pend(0x10)})
    a, _ = await adapter(chip)
    with pytest.raises(Exception):
        await a.request(DiagRequest(bytes.fromhex(req), tx_id=0x7E0, timeout=0.3))
    assert chip.log.count(req) == 1
    await a.close()


async def test_pending_answer_may_still_repeat_the_extended_session():
    n = {"i": 0}

    def eventually(c, cmd):
        n["i"] += 1
        data = pend(0x10) if n["i"] < 3 else can_line(0x7E8, sf(bytes.fromhex("5003003200C8")))
        return c.emit(c.frame(cmd, [data]))

    chip = ElmScript({**can_car(), "1003": eventually})
    a, _ = await adapter(chip)
    res = await a.request(DiagRequest(bytes.fromhex("1003"), tx_id=0x7E0, timeout=0.3))
    assert res[0].payload[:2] == bytes.fromhex("5003") and n["i"] == 3
    await a.close()
