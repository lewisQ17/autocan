import asyncio

import pytest

from autocan.adapters.elm327 import (Elm327Adapter, isotp_reassemble, normalise_legacy, parse_frame_line,
                                     parse_headers_off)
from autocan.core.adapter import ADAPTERS
from autocan.core.model import (AdapterError, BusError, Capability, DiagRequest, NoData, NotConnected,
                                Unsupported)
from fake_elm import FakeEcu, FakeElm

VIN = b"WDB2030461A123456"


def car(fake: FakeElm, ext: bool = False) -> FakeElm:
    fake.proto = 7 if ext else 6
    tx, rx = (0x18DA10F1, 0x18DAF110) if ext else (0x7E0, 0x7E8)
    fake.ecus = [
        FakeEcu(tx, rx, ext, {
            b"\x01\x00": b"\x41\x00\xbe\x3e\xa8\x13",
            b"\x01\x0c": b"\x41\x0c\x1a\xf8",
            b"\x09\x02": b"\x49\x02\x01" + VIN,
            b"\x22\xf1\x90": b"\x62\xf1\x90" + VIN,
        }),
        FakeEcu(0x7E1 if not ext else 0x18DA18F1, 0x7E9 if not ext else 0x18DAF118, ext, {
            b"\x01\x00": b"\x41\x00\x98\x18\x80\x01",
        }),
    ]
    return fake


async def connect(fake: FakeElm, **opts) -> Elm327Adapter:
    a = Elm327Adapter("fake", opts, transport=fake)
    await a.connect()
    return a


def test_registered():
    assert ADAPTERS["elm327"] is Elm327Adapter


# ---- init / identification ---------------------------------------------------------------
async def test_init_clone_v15():
    fake = car(FakeElm(banner="ELM327 v1.5"))
    a = await connect(fake)
    info = a.info
    assert info.kind == "elm327"
    assert "(kloon)" in info.name
    assert info.extra["clone"] is True
    assert info.protocol and "11 bit" in info.protocol
    assert {Capability.DIAG, Capability.SNIFF, Capability.EXCLUSIVE_MONITOR, Capability.BATTERY,
            Capability.SEND} <= info.capabilities
    assert a.battery == 12.6
    # settings applied in the right order, search forced with 0100
    s = fake.sent
    assert s.index("ATZ") < s.index("ATE0") < s.index("ATH1") < s.index("0100")
    assert fake.headers and not fake.echo
    await a.close()


async def test_fake_v21_clone_detected():
    fake = car(FakeElm(banner="ELM327 v2.1", unknown={"ATAMC"}))
    a = await connect(fake)
    assert a.info.extra.get("clone") is True
    assert "v1.4" in a.info.extra["clone_note"]
    await a.close()


async def test_genuine_v22_not_clone():
    fake = car(FakeElm(banner="ELM327 v2.2"))
    a = await connect(fake)
    assert not a.info.extra.get("clone")
    assert "(kloon)" not in a.info.name
    await a.close()


async def test_stn_identification():
    fake = car(FakeElm(banner="ELM327 v1.4b", sti="STN2255 v5.6.19", stdi="OBDLink MX+ r1.2"))
    a = await connect(fake)
    assert "OBDLink MX+" in a.info.name and "STN2255" in a.info.name
    assert Capability.MULTI_BUS in a.info.capabilities
    assert [b.name for b in a.info.buses] == ["OBD 6/14 (HS-CAN)", "OBD 3/11 (MS-CAN)", "OBD 1 (SW-CAN)"]
    await a.close()


async def test_no_car_still_connects():
    fake = FakeElm()
    fake.proto = 0
    a = await connect(fake)
    assert a.info.protocol is None
    with pytest.raises(NoData):
        await a.request(DiagRequest(b"\x01\x00"))
    await a.close()


async def test_baud_probe_serial():
    fake = car(FakeElm(kind="serial", baud=115200))
    a = await connect(fake, baud="auto")
    assert fake.cur_baud == 115200
    assert a.info.protocol
    await a.close()


async def test_baud_probe_fails_with_dutch_error():
    fake = car(FakeElm(kind="serial", baud=12345))
    a = Elm327Adapter("fake", {}, transport=fake)
    with pytest.raises(AdapterError, match="Geen ELM327-antwoord"):
        await a.connect()
    assert not fake.is_open


# ---- requests ----------------------------------------------------------------------------
async def test_functional_multi_ecu_headers_on():
    fake = car(FakeElm())
    a = await connect(fake)
    res = await a.request(DiagRequest(b"\x01\x00"))
    assert {r.rx_id for r in res} == {0x7E8, 0x7E9}
    assert next(r for r in res if r.rx_id == 0x7E8).payload == b"\x41\x00\xbe\x3e\xa8\x13"
    await a.close()


@pytest.mark.parametrize("spaces", [False, True])
async def test_multiframe_vin_headers_on(spaces):
    fake = car(FakeElm())
    a = await connect(fake, spaces=spaces)
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert len(res) == 1 and res[0].rx_id == 0x7E8
    assert res[0].payload == b"\x49\x02\x01" + VIN
    await a.close()


async def test_multiframe_vin_headers_off_fallback():
    # A clone that ignores ATH1: replies come in the H0 layout ("014" + "0: .." segments)
    fake = car(FakeElm(unknown=set()))
    a = await connect(fake)
    fake.headers = False
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert res[0].rx_id is None
    assert res[0].payload == b"\x49\x02\x01" + VIN
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    await a.close()


async def test_physical_request_sets_header_filter_and_fc_once():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.sent.clear()
    res = await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0))
    assert res[0].rx_id == 0x7E8 and res[0].payload == b"\x62\xf1\x90" + VIN
    assert "ATSH7E0" in fake.sent and "ATCRA7E8" in fake.sent
    assert fake.sent.index("ATFCSH7E0") < fake.sent.index("ATFCSM1")
    fake.sent.clear()
    await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0))
    assert fake.sent == ["22F190"]          # cached: no AT commands for the same ECU
    await a.close()


async def test_29bit_functional_and_physical():
    fake = car(FakeElm(), ext=True)
    a = await connect(fake)
    assert "29 bit" in a.info.protocol
    res = await a.request(DiagRequest(b"\x01\x00"))
    assert {r.rx_id for r in res} == {0x18DAF110, 0x18DAF118}
    res = await a.request(DiagRequest(b"\x09\x02", tx_id=0x18DA10F1))
    assert res[0].rx_id == 0x18DAF110 and res[0].payload.endswith(VIN)
    assert "ATCP18" in fake.sent and "ATSHDA10F1" in fake.sent and "ATCRA18DAF110" in fake.sent
    await a.close()


async def test_no_data():
    fake = car(FakeElm())
    a = await connect(fake)
    with pytest.raises(NoData):
        await a.request(DiagRequest(b"\x01\x5c"))
    await a.close()


async def test_can_error_maps_to_bus_error():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["010C"] = [["CAN ERROR"]]
    with pytest.raises(BusError, match="CAN-fout"):
        await a.request(DiagRequest(b"\x01\x0c"))
    # next request works again
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    await a.close()


async def test_response_pending_is_swallowed():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.ecus[0].answers[b"\x22\xf1\x87"] = [b"\x7f\x22\x78", b"\x62\xf1\x87\x01\x02"]
    res = await a.request(DiagRequest(b"\x22\xf1\x87", tx_id=0x7E0))
    assert [r.payload for r in res] == [b"\x62\xf1\x87\x01\x02"]
    await a.close()


async def test_garbled_stream_resync_and_retry():
    fake = car(FakeElm())
    a = await connect(fake)
    n = len(fake.sent)
    fake.hang_next = 1                       # chip outputs junk and never prompts
    res = await a.request(DiagRequest(b"\x01\x0c", timeout=0.2))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    assert "ATE0" in fake.sent[n:]           # resync probe (space + ATE0) happened after the hang
    assert a.connected
    await a.close()


async def test_payload_too_long_on_elm():
    fake = car(FakeElm())
    a = await connect(fake)
    with pytest.raises(Unsupported):
        await a.request(DiagRequest(bytes(8), tx_id=0x7E0))
    await a.close()


async def test_legacy_iso9141_dtcs_and_vin_normalised():
    fake = FakeElm()
    fake.proto = 3
    fake.legacy_lines = {
        "0100": ["48 6B 10 41 00 BE 1F B8 10 AA"],
        "03": ["48 6B 10 43 01 33 00 00 00 00 C4", "48 6B 10 43 04 20 00 00 00 00 C5"],
        "0902": [f"48 6B 10 49 02 01 00 00 00 {VIN[0]:02X} 00"] +
                [f"48 6B 10 49 02 {i + 2:02X} " + " ".join(f"{b:02X}" for b in VIN[1 + 4 * i:5 + 4 * i]) + " 00"
                 for i in range(4)],
    }
    a = await connect(fake)
    assert a.info.protocol.startswith("ISO 9141")
    assert Capability.SEND not in a.info.capabilities
    res = await a.request(DiagRequest(b"\x03"))
    assert res[0].rx_id == 0x10
    assert res[0].payload == b"\x43\x02\x01\x33\x04\x20"
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert res[0].payload == b"\x49\x02\x01" + VIN
    with pytest.raises(Unsupported):
        await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0))
    await a.close()


# ---- monitor ---------------------------------------------------------------------------
async def test_monitor_frames_and_buffer_full_restart():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.monitor_frames = ["0C9 80 1A F8 00 00 00 00 00", "18FEF100 01 02 03", "123 11 22"]
    fake.buffer_full_after = 4
    got = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.3)
    assert a.monitoring
    assert a.monitor_dropped >= 1
    ids = {f.arb_id for f in got}
    assert {0x0C9, 0x18FEF100, 0x123} <= ids
    f29 = next(f for f in got if f.arb_id == 0x18FEF100)
    assert f29.extended and f29.data == b"\x01\x02\x03"
    assert fake.caf is False                      # raw data during monitor
    await a.stop_monitor()
    assert not a.monitoring and fake.caf is True and fake._busy is None
    await a.close()


async def test_monitor_software_filter():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.monitor_frames = ["0C9 80 1A", "123 11 22", "124 33"]
    got = []
    await a.start_monitor(got.append, filters=[(0x123, 0x7FF)])
    await asyncio.sleep(0.15)
    await a.stop_monitor()
    assert got and all(f.arb_id == 0x123 for f in got)
    assert any(c.startswith("ATCF") for c in fake.sent)
    assert "ATCRA" in fake.sent[fake.sent.index("ATMA"):]     # filter restored afterwards
    await a.close()


async def test_request_pauses_and_resumes_monitor():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.monitor_frames = ["0C9 80 1A F8"]
    got = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.05)
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    i = fake.sent.index("010C")
    assert "ATCAF1" in fake.sent[:i] and "ATMA" in fake.sent[i:]   # stopped, request, resumed
    n = len(got)
    await asyncio.sleep(0.1)
    assert len(got) > n and a.monitoring
    await a.stop_monitor()
    await a.close()


async def test_stma_on_stn_and_fallback():
    fake = car(FakeElm(banner="ELM327 v1.4b", sti="STN1110 v4.2.0", stdi="OBDLink SX r4.2",
                       unknown={"STMA"}))
    a = await connect(fake)
    fake.monitor_frames = ["7E8 03 41 0D 32"]
    got = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.3)
    assert "STMA" in fake.sent and "ATMA" in fake.sent
    assert got and got[0].arb_id == 0x7E8
    await a.stop_monitor()
    await a.close()


# ---- link loss ---------------------------------------------------------------------------
async def test_link_loss_on_lost_once_and_reconnect():
    fake = car(FakeElm())
    a = await connect(fake)
    calls = []
    a.on_lost = calls.append
    fake.monitor_frames = ["0C9 80"]
    await a.start_monitor(lambda f: None)
    fake.drop("kabel uitgetrokken")
    fake.drop("nog eens")
    await asyncio.sleep(0.05)
    assert calls == ["kabel uitgetrokken"]
    assert not a.connected
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0c"))
    # session reconnect cycle: close() + connect()
    await a.close()
    await a.connect()
    assert a.connected and fake.opened == 2
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    fake.drop("weer weg")
    await asyncio.sleep(0)
    assert calls == ["kabel uitgetrokken", "weer weg"]
    await a.close()


async def test_loss_during_request_raises_not_connected():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["010C"] = ["__HANG__"]

    async def pull():
        await asyncio.sleep(0.1)
        fake.drop("BLE weg")

    asyncio.get_running_loop().create_task(pull())
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0c", timeout=2.0))
    await a.close()


# ---- bus config / send / battery ---------------------------------------------------------
async def test_configure_bus_user_protocol_b_and_send():
    fake = car(FakeElm(banner="ELM327 v2.2"))
    a = await connect(fake)
    await a.configure_bus(0, bitrate=125000)
    assert "ATPBA104" in fake.sent and "ATTPB" in fake.sent
    assert a.info.buses[0].bitrate == 125000
    await a.configure_bus(0, bitrate=500000)
    assert "ATTP6" in fake.sent
    with pytest.raises(Unsupported):
        await a.configure_bus(0, bitrate=500000, fd=True)
    with pytest.raises(Unsupported):
        await a.configure_bus(0, bitrate=77000)
    from autocan.core.model import CanFrame
    await a.configure_bus(0, listen_only=False)          # raw frames are refused on a listen-only bus
    fake.sent.clear()
    await a.send_frame(CanFrame(0x321, b"\x01\x02"))
    assert fake.sent[:4] == ["ATCAF0", "ATV1", "ATR0", "ATSH321"] and "0102" in fake.sent
    assert fake.sent[-1] == "ATCAF1"
    assert await a.battery_voltage() == 12.6
    await a.close()


# ---- pure parsers ------------------------------------------------------------------------
def test_parse_frame_line_variants():
    assert parse_frame_line("7E8 06 41 00 BE 3E A8 13") == (0x7E8, False, bytes.fromhex("064100BE3EA813"))
    assert parse_frame_line("7E8064100BE3EA813") == (0x7E8, False, bytes.fromhex("064100BE3EA813"))
    assert parse_frame_line("18 DA F1 10 03 41 0C 1A") == (0x18DAF110, True, bytes.fromhex("03410C1A"))
    assert parse_frame_line("18DAF11003410C1A") == (0x18DAF110, True, bytes.fromhex("03410C1A"))
    assert parse_frame_line("410C1AF8") is None          # headers off: not a 29-bit id
    assert parse_frame_line("41 0C 1A F8") is None
    assert parse_frame_line("NO DATA") is None


def test_isotp_missing_frame_warns():
    msgs, warns = isotp_reassemble([(0x7E8, bytes.fromhex("1014490201314434")),
                                    (0x7E8, bytes.fromhex("2247505330")), ])
    assert msgs == [] and any("frame ontbreekt" in w for w in warns)


def test_headers_off_parser():
    assert parse_headers_off(["014", "0: 49 02 01 31 44 34", "1: 47 50 30 30 52 35 35",
                              "2: 42 31 32 33 34 35 36"]) == [
        bytes.fromhex("490201314434" + "47503030523535" + "42313233343536")]


def test_normalise_legacy_mode9_bitmap():
    assert normalise_legacy([b"\x49\x00\x01\x55\x40\x00\x00"]) == [b"\x49\x00\x55\x40\x00\x00"]


async def test_response_pending_without_final_is_repeated_then_answered():
    # clone (< v2.1) returns the prompt after only "7F 22 78": the adapter repeats the read request
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["22F18C"] = [["7E8 03 7F 22 78"], ["7E8 03 7F 22 78"], ["7E8 05 62 F1 8C 12 34"]]
    res = await a.request(DiagRequest(b"\x22\xf1\x8c", tx_id=0x7E0))
    assert res[0].payload == b"\x62\xf1\x8c\x12\x34"
    assert fake.sent.count("22F18C") == 3
    await a.close()


async def test_response_pending_never_final_raises_dutch_timeout(monkeypatch):
    import autocan.adapters.elm327 as m
    monkeypatch.setattr(m, "_P2_STAR", 0.3)
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["22F18D"] = [["7E8 03 7F 22 78"]] * 50
    from autocan.core.model import AdapterTimeout
    with pytest.raises(AdapterTimeout, match="geduld"):
        await a.request(DiagRequest(b"\x22\xf1\x8d", tx_id=0x7E0))
    assert a.connected
    await a.close()


async def test_lv_reset_reapplies_settings():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["010C"] = [["LV RESET"]]
    with pytest.raises(AdapterError, match="lage spanning"):
        await a.request(DiagRequest(b"\x01\x0c"))
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    await a.close()


async def test_stn_ms_can_bus_switch():
    fake = car(FakeElm(banner="ELM327 v1.4b", sti="STN1170 v3.3.1", stdi="OBDLink MX r2.1"))
    a = await connect(fake)
    res = await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0, bus=1))
    assert res[0].payload.endswith(VIN)
    assert "STP53" in fake.sent
    n = len(fake.sent)
    await a.request(DiagRequest(b"\x01\x0c", bus=0))
    assert "ATSP0" in fake.sent[n:]                  # back to HS-CAN with auto search
    with pytest.raises(Unsupported):
        await a.request(DiagRequest(b"\x01\x0c", bus=3))
    await a.close()


async def test_bus1_unsupported_on_plain_elm():
    fake = car(FakeElm())
    a = await connect(fake)
    with pytest.raises(Unsupported, match="Bus 1"):
        await a.request(DiagRequest(b"\x01\x0c", bus=1))
    await a.close()
