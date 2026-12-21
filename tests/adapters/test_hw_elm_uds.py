"""UDS / physical addressing through an ELM327: the AT commands that must go out, in the form the datasheet defines.

ELM327DS: AT SH xyz (11 bit) / AT SH xxyyzz + AT CP pp (29 bit: priority bits + lower 3 bytes), AT CRA (receive
address), AT FC SH / SD / SM ('Altering Flow Control Messages'), AT ST hh (4 ms units), AT TP/SP (protocol, 'A' prefix =
fall back to automatic).
"""
import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import DiagRequest, NoData, Unsupported
from elm_script import ElmScript
from hw_transcripts import can_car, can_line, sf
from hw_wire import ScriptedWire


async def adapter(chip, **opts):
    wire = ScriptedWire(chip)
    a = Elm327Adapter("scripted", opts, transport=wire)
    await a.connect()
    return a, wire


async def test_physical_11bit_request_sets_header_receive_address_and_flow_control_before_the_request():
    car = can_car()
    car["22F190"] = "7E8 03 62 F1 90".replace(" ", "")
    chip = ElmScript(car)
    a, wire = await adapter(chip)
    chip.log.clear()
    res = await a.request(DiagRequest(bytes.fromhex("22F190"), tx_id=0x7E0, timeout=1.0))
    assert res[0].rx_id == 0x7E8
    seq = [c for c in chip.log if c != "ATRV"]
    i = seq.index("22F190")
    before = seq[:i]
    for want in ("ATSH7E0", "ATCRA7E8", "ATFCSH7E0", "ATFCSD300000", "ATFCSM1"):
        assert want in before, (want, before)
    await a.close()


async def test_physical_29bit_request_splits_the_identifier_over_cp_and_sh():
    car = can_car()
    car["22F190"] = can_line(0x18DAF110, sf(bytes.fromhex("62F190")), ext=True)
    chip = ElmScript(car)
    a, wire = await adapter(chip)
    chip.log.clear()
    res = await a.request(DiagRequest(bytes.fromhex("22F190"), tx_id=0x18DA10F1, extended=True, timeout=1.0))
    assert res[0].rx_id == 0x18DAF110
    i = chip.log.index("22F190")
    before = chip.log[:i]
    assert "ATTP7" in before                           # a 11-bit car is switched to the 29-bit variant of the protocol
    assert "ATCP18" in before and "ATSHDA10F1" in before and "ATCRA18DAF110" in before
    assert "ATFCSH18DA10F1" in before
    await a.close()


async def test_back_to_obd_after_a_29bit_probe_restores_the_cars_own_width_and_functional_header():
    car = can_car()
    car["22F190"] = can_line(0x18DAF110, sf(bytes.fromhex("62F190")), ext=True)
    chip = ElmScript(car)
    a, wire = await adapter(chip)
    await a.request(DiagRequest(bytes.fromhex("22F190"), tx_id=0x18DA10F1, extended=True))
    chip.log.clear()
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    i = chip.log.index("010C")
    before = chip.log[:i]
    assert "ATTP6" in before and "ATSH7DF" in before and "ATFCSM0" in before
    await a.close()


async def test_request_longer_than_seven_bytes_is_refused_on_a_plain_elm327_in_dutch():
    chip = ElmScript(can_car())
    a, wire = await adapter(chip)
    with pytest.raises(Unsupported, match="7 bytes"):
        await a.request(DiagRequest(bytes.fromhex("2EF190") + bytes(10), tx_id=0x7E0))
    await a.close()


async def test_stn_chip_is_allowed_long_requests_and_says_what_it_is():
    car = can_car()
    chip = ElmScript({**car, "STI": "STN1110 v4.2.0", "STDI": "OBDLink SX r1.0", "STCSEGT1": "OK"}, banner="ELM327 v1.4b")
    chip.replies["2EF19000112233445566778899"] = "7E8 03 6E F1 90".replace(" ", "")
    a, wire = await adapter(chip)
    assert "STN" in a.info.name
    res = await a.request(DiagRequest(bytes.fromhex("2EF19000112233445566778899"), tx_id=0x7E0))
    assert res[0].payload == bytes.fromhex("6EF190")
    assert chip.log.index("STCSEGT1") < chip.log.index("2EF19000112233445566778899")
    await a.close()


async def test_pending_answer_on_the_elm_repeats_a_read_but_never_a_write():
    # NRC 0x78 and no final answer: reading services (0x22) may be asked again, writing ones (0x2E) never.
    pend = lambda sid: can_line(0x7E8, sf(bytes([0x7F, sid, 0x78])))
    car = can_car()
    chip = ElmScript({**car, "22F190": pend(0x22), "2EF19001": pend(0x2E)})
    a, wire = await adapter(chip)
    with pytest.raises(Exception):
        await a.request(DiagRequest(bytes.fromhex("2EF19001"), tx_id=0x7E0, timeout=0.3))
    assert chip.log.count("2EF19001") == 1
    n = {"i": 0}

    def eventually(c, cmd):
        n["i"] += 1
        data = pend(0x22) if n["i"] < 3 else can_line(0x7E8, sf(bytes.fromhex("62F19041")))
        return c.emit(c.frame(cmd, [data]))

    chip.replies["22F190"] = eventually
    res = await a.request(DiagRequest(bytes.fromhex("22F190"), tx_id=0x7E0, timeout=0.3))
    assert res[0].payload == bytes.fromhex("62F19041") and n["i"] == 3
    await a.close()
