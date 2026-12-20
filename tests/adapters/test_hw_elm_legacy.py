"""Cars without CAN (J1850 PWM/VPW, ISO 9141-2, ISO 14230 KWP) through the ELM327 adapter and the OBD layer.

Message layouts come from hw_transcripts.py (SAE J1979, ISO 9141-2, ISO 14230-4, J1850; the bytes of the VIN and the
values are made up). Nothing here was captured from a real car: it proves that the code follows the document.
"""
import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import BusError, DiagRequest, NoData
from autocan.protocols.obd import Obd
from elm_script import ElmScript
from hw_transcripts import VIN, hx, j1850_line, k_line, kwp_line
from hw_wire import ScriptedWire

CASES = {
    # name: (ATDPN answer, ATDP text, line builder, source address of the engine ECU)
    "iso9141": ("A3", "AUTO, ISO 9141-2", k_line, 0x11),
    "kwp-slow": ("A4", "AUTO, ISO 14230-4 (KWP 5BAUD)", kwp_line, 0x11),
    "kwp-fast": ("A5", "AUTO, ISO 14230-4 (KWP FAST)", kwp_line, 0x11),
    "j1850-vpw": ("A2", "AUTO, SAE J1850 VPW", lambda s, d: j1850_line(s, d, 0x48), 0x10),
    "j1850-pwm": ("A1", "AUTO, SAE J1850 PWM", lambda s, d: j1850_line(s, d, 0x41), 0x10),
}


def legacy_car(case: str, dtcs: bool = True) -> dict:
    dpn, dp, line, src = CASES[case]
    state = {"init": False}

    def r0100(chip, cmd):
        out = [] if state["init"] else ["SEARCHING...", "BUS INIT: OK"]   # ELM327DS "Bus Initiation"
        state["init"] = True
        return chip.emit(chip.frame(cmd, out + [line(src, bytes.fromhex("4100BE3EA813"))]))

    vin_data = b"\x00\x00\x00" + VIN                                     # 20 bytes = 5 messages of 4
    vin_lines = [line(src, bytes([0x49, 0x02, i + 1]) + vin_data[4 * i:4 * i + 4]) for i in range(5)]
    car = {
        "0100": r0100,
        "ATDPN": dpn,
        "ATDP": dp,
        "ATRV": "12.4V",
        "010C": line(src, bytes.fromhex("410C1AF8")),
        "0105": line(src, bytes.fromhex("410578")),
        "0902": "\n".join(vin_lines),
        "04": line(src, b"\x44"),
        "0120": line(src, bytes.fromhex("412000000001")),
    }
    car["03"] = line(src, bytes.fromhex("43013300 0000 00".replace(" ", ""))) if dtcs else line(src, bytes.fromhex("43000000000000"))
    return car


async def connect(chip: ElmScript):
    wire = ScriptedWire(chip)
    a = Elm327Adapter("scripted", {}, transport=wire)
    await a.connect()
    return a, wire


@pytest.mark.parametrize("case", list(CASES))
async def test_legacy_protocols_read_values_vin_and_dtcs(case):
    chip = ElmScript(legacy_car(case))
    a, wire = await connect(chip)
    assert a.info.protocol and "CAN" not in a.info.protocol.upper()
    obd = Obd(a)
    assert obd.batch_size == 1                     # non-CAN ECUs get one PID per request
    pids = await obd.read_pids([0x0C, 0x05])
    (ecu, vals), = pids.items()
    assert vals[0x0C] == bytes.fromhex("1AF8") and vals[0x05] == b"\x78"
    assert (await obd.vin()) == VIN.decode()
    assert list((await obd.read_dtcs(0x03)).values())[0] == ["P0133"]
    await a.close()


@pytest.mark.parametrize("case", ["iso9141", "kwp-fast", "j1850-vpw"])
async def test_legacy_without_dtcs_gives_empty_list_not_a_phantom_code(case):
    chip = ElmScript(legacy_car(case, dtcs=False))
    a, wire = await connect(chip)
    codes = list((await Obd(a).read_dtcs(0x03)).values())
    assert codes == [[]]
    await a.close()


async def test_legacy_uses_the_documented_default_request_headers():
    # ELM327DS defaults: J1850 PWM 61 6A F1, VPW / ISO 9141 68 6A F1, KWP C1 33 F1. We must not leave a CAN header behind.
    for case, hdr in (("iso9141", "686AF1"), ("kwp-fast", "C133F1"), ("j1850-pwm", "616AF1")):
        chip = ElmScript(legacy_car(case))
        a, wire = await connect(chip)
        await a.request(DiagRequest(b"\x01\x0c"))
        assert f"ATSH{hdr}" in chip.log, (case, chip.log)
        await a.close()


async def test_legacy_physical_addressing_is_refused_in_plain_dutch():
    from autocan.core.model import Unsupported
    chip = ElmScript(legacy_car("iso9141"))
    a, wire = await connect(chip)
    with pytest.raises(Unsupported, match="CAN-auto"):
        await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0))
    await a.close()


async def test_k_line_bus_init_error_is_reported_as_contact_problem():
    chip = ElmScript({**legacy_car("iso9141"), "0100": "SEARCHING...\nBUS INIT: ...ERROR\nUNABLE TO CONNECT"})
    a, wire = await connect(chip)
    assert a.info.protocol is None
    with pytest.raises(NoData, match="contact"):
        await a.request(DiagRequest(b"\x01\x0c"))
    await a.close()


async def test_k_line_garbled_line_with_rx_error_marker_is_dropped_not_decoded():
    # ELM327DS "Error Messages": a line that ends in '<RX ERROR' had a bad character or checksum: it must not be used.
    chip = ElmScript(legacy_car("iso9141"))
    a, wire = await connect(chip)
    good = k_line(0x11, bytes.fromhex("410C1AF8"))
    chip.replies["010C"] = lambda c, cmd: c.emit(c.frame(cmd, [good[:-2] + "FF<RX ERROR"]))
    with pytest.raises(NoData):
        await a.request(DiagRequest(b"\x01\x0c"))
    await a.close()


async def test_k_line_two_ecus_answer_and_are_kept_apart():
    car = legacy_car("iso9141")
    car["010C"] = "\n".join([k_line(0x11, bytes.fromhex("410C1AF8")), k_line(0x18, bytes.fromhex("410C1AF8"))])
    chip = ElmScript(car)
    a, wire = await connect(chip)
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert sorted(r.rx_id for r in res) == [0x11, 0x18]
    await a.close()


@pytest.mark.parametrize("case,kind", [("iso9141", "K-lijn"), ("kwp-fast", "K-lijn"), ("j1850-vpw", "J1850")])
async def test_non_can_car_gets_a_plain_dutch_limits_note_and_no_raw_monitor(case, kind):
    from autocan.core.model import Capability
    chip = ElmScript(legacy_car(case))
    a, wire = await connect(chip)
    assert a.info.extra["bus_kind"] == kind
    note = a.info.extra["limits_nl"]
    assert "niet via CAN" in note and "motorwaarden" in note and "echte auto" in note
    assert Capability.SEND not in a.info.capabilities and Capability.SNIFF not in a.info.capabilities
    await a.close()


async def test_can_car_has_no_limits_note():
    from hw_transcripts import can_car
    chip = ElmScript(can_car())
    a, wire = await connect(chip)
    assert "limits_nl" not in a.info.extra
    await a.close()
