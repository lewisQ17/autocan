import pytest

from autocan.core.adapter import Adapter
from autocan.core.model import AdapterInfo, DiagRequest, DiagResponse, NoData
from autocan.protocols import obd
from autocan.protocols.obd import Obd, parse_dtc_payload, parse_mode6, parse_multi_pid, parse_vehicle_info
from autocan.protocols.uds import Uds, UdsNegative, discover_ecus

from .fakes import FakeEcu, FakeRawAdapter


class ScriptAdapter(Adapter):
    """Answers DiagRequests from a table {payload: [(rx_id, response), ...]}."""
    kind = "script"

    def __init__(self, table, protocol="ISO 15765-4 CAN (11 bit ID, 500 kbaud)"):
        super().__init__("script")
        self.table = table
        self.info = AdapterInfo("script", "Script", "virtual", "script", protocol=protocol)
        self.log: list[bytes] = []

    async def connect(self):
        return self.info

    async def close(self):
        pass

    @property
    def connected(self):
        return True

    async def request(self, req: DiagRequest):
        self.log.append(req.payload)
        rows = self.table.get(req.payload)
        if not rows:
            raise NoData("Geen antwoord.")
        return [DiagResponse(rx, bytes.fromhex(p)) for rx, p in rows]


# ---- parsing with real-world bytes -----------------------------------------------------------------
def test_bitmap_walk_example_toyota():
    assert obd.bitmap_to_pids(0, bytes.fromhex("be3eb811")) == {
        0x01, 0x03, 0x04, 0x05, 0x06, 0x07, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x11, 0x13, 0x14, 0x15, 0x1C, 0x20}


def test_multi_pid_parse():
    p = bytes.fromhex("410c1af80d32057b")
    assert parse_multi_pid(p, 1, [0x0C, 0x0D, 0x05]) == {0x0C: b"\x1a\xf8", 0x0D: b"\x32", 0x05: b"\x7b"}
    # ECU does not support 0x0D: it is simply missing
    assert parse_multi_pid(bytes.fromhex("410c1af8057b"), 1, [0x0C, 0x0D, 0x05]) == {0x0C: b"\x1a\xf8",
                                                                                     0x05: b"\x7b"}
    # garbage -> None so the caller falls back to single PIDs
    assert parse_multi_pid(bytes.fromhex("410c1af8ff"), 1, [0x0C, 0x0D]) is None
    # mode 02: PID FRAME data
    assert parse_multi_pid(bytes.fromhex("42020001330c001af8"), 2, [0x02, 0x0C]) == {0x02: b"\x01\x33",
                                                                                     0x0C: b"\x1a\xf8"}


def test_dtc_parsing_can_and_non_can():
    assert parse_dtc_payload(bytes.fromhex("4302013302000000")[:6]) == ["P0133", "P0200"]
    assert parse_dtc_payload(bytes.fromhex("4300")) == []
    assert parse_dtc_payload(bytes.fromhex("43013300000000")) == ["P0133"]          # K-line, no count
    assert parse_dtc_payload(bytes.fromhex("4304412381239123c123")) == ["C0123", "B0123", "B1123", "U0123"]
    assert parse_dtc_payload(bytes.fromhex("470103a1")) == ["P03A1"]


def test_vehicle_info_vin_variants():
    vin = b"1G1JC5444R7252367"
    assert parse_vehicle_info(2, [b"\x49\x02\x01" + vin]) == vin
    assert parse_vehicle_info(2, [b"\x49\x02" + vin]) == vin
    # non-CAN (ELM327 datasheet example): one message per 4 bytes with a sequence number
    msgs = [bytes.fromhex(x) for x in ("49020100000031", "49020244344750", "49020330305235",
                                       "49020435423132", "49020533343536")]
    assert parse_vehicle_info(2, msgs[::-1]) == b"1D4GP00R55B123456"
    calid = b"\x49\x04\x02" + b"JMB*36761500".ljust(16, b"\x00") + b"JMB*47872611".ljust(16, b"\x00")
    assert len(parse_vehicle_info(4, [calid])) == 32


def test_mode6_parse():
    recs = parse_mode6(bytes.fromhex("46010a0b0bb80000ffff" + "0185ff" + "fff0" + "ffec" + "0014"))
    assert recs[0] == {"mid": 1, "tid": 0x0A, "uasid": 0x0B, "value": 0x0BB8, "min": 0, "max": 0xFFFF,
                       "passed": True}
    assert recs[1]["value"] == -16 and recs[1]["min"] == -20 and recs[1]["passed"]


def test_pid_length_fallback_table():
    assert obd.PID_LENGTHS[0x0C] == 2 and obd.PID_LENGTHS[0x6D] == 11 and obd.PID_LENGTHS[0xC8] == 1
    assert obd.pid_length(0x0C) == 2


# ---- Obd service against a scripted adapter ------------------------------------------------------
async def test_supported_pids_walk_per_ecu():
    a = ScriptAdapter({
        b"\x01\x00": [(0x7E8, "4100be3eb811"), (0x7E9, "410080000000")],
        b"\x01\x20": [(0x7E8, "412080000001")],
        b"\x01\x40": [(0x7E8, "414040000000")],
    })
    sup = await Obd(a).supported_pids()
    assert 0x21 in sup[0x7E8] and 0x42 in sup[0x7E8] and sup[0x7E9] == {0x01}
    assert a.log == [b"\x01\x00", b"\x01\x20", b"\x01\x40"]


async def test_read_pids_batches_of_six_and_fallback():
    a = ScriptAdapter({
        bytes([1, 0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10]): [(0x7E8, "4104330578" "0c1af8" "0d32" "0f44" "100100")],
        bytes([1, 0x11]): [(0x7E8, "411120")],
    })
    out = await Obd(a).read_pids([0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10, 0x11])
    assert out[0x7E8][0x0C] == b"\x1a\xf8" and out[0x7E8][0x10] == b"\x01\x00" and out[0x7E8][0x11] == b"\x20"


async def test_non_can_protocol_uses_single_pids():
    a = ScriptAdapter({b"\x01\x0c": [(None, "410c1af8")], b"\x01\x0d": [(None, "410d32")]},
                      protocol="ISO 9141-2")
    out = await Obd(a).read_pids([0x0C, 0x0D])
    assert out[None] == {0x0C: b"\x1a\xf8", 0x0D: b"\x32"}
    assert a.log == [b"\x01\x0c", b"\x01\x0d"]


async def test_read_dtcs_and_clear_and_vin():
    a = ScriptAdapter({
        b"\x03": [(0x7E8, "4302013302000000"[:12]), (0x7E9, "4300")],
        b"\x04": [(0x7E8, "44"), (0x7E9, "7f0422")],
        b"\x09\x02": [(0x7E8, "490201" + b"ZAREAEBN0K7612345".hex())],
    })
    o = Obd(a)
    assert await o.read_dtcs(3) == {0x7E8: ["P0133", "P0200"], 0x7E9: []}
    assert await o.clear_dtcs() == {0x7E8: True, 0x7E9: False}
    assert await o.vin() == "ZAREAEBN0K7612345"
    assert await Obd(ScriptAdapter({})).vin() is None


async def test_freeze_frame_and_mode6():
    a = ScriptAdapter({
        b"\x02\x00\x00": [(0x7E8, "42000058180000")],
        bytes([2, 0x02, 0, 0x04, 0, 0x05, 0]): [(0x7E8, "420200013304004c050078")],
        bytes([2, 0x0C, 0, 0x0D, 0]): [(0x7E8, "420c000fa00d0000")],
        b"\x06\x00": [(0x7E8, "4600c0000000")],
        b"\x06\x01": [(0x7E8, "46010a0b0bb80000ffff")],
        b"\x06\x02": [(0x7E8, "4602850b0064000000c8")],
    })
    ff = await Obd(a).freeze_frame()
    assert ff[0x7E8][0x02] == b"\x01\x33" and ff[0x7E8][0x0C] == b"\x0f\xa0"
    m6 = await Obd(a).mode6()
    assert [(r["mid"], r["tid"]) for r in m6[0x7E8]] == [(1, 0x0A), (2, 0x85)]


# ---- UDS -------------------------------------------------------------------------------------------
async def test_uds_services():
    a = ScriptAdapter({
        b"\x22\xf1\x90": [(0x7E8, "62f190" + b"ZAREAEBN0K7612345".hex())],
        b"\x19\x02\xff": [(0x7E8, "5902ff0123452f0abcde08")],
        b"\x10\x03": [(0x7E8, "5003003201f4")],
        b"\x22\x12\x34": [(0x7E8, "7f2231")],
    })
    u = Uds(a, 0x7E0)
    assert await u.read_did(0xF190) == b"ZAREAEBN0K7612345"
    assert await u.read_dtcs() == [(bytes.fromhex("012345"), 0x2F), (bytes.fromhex("0abcde"), 0x08)]
    assert await u.session(3) == bytes.fromhex("003201f4")
    with pytest.raises(UdsNegative) as ei:
        await u.read_did(0x1234)
    assert ei.value.nrc == 0x31 and ei.value.sid == 0x22
    res = await u.read_dids([0xF190, 0x1234])
    assert isinstance(res[0x1234], UdsNegative) and res[0xF190].startswith(b"ZAR")


async def test_discover_ecus_on_fake_bus():
    def ecu_handler(name):
        def h(p, functional):
            if p == b"\x3e\x00":
                return None if functional and name != "ecm" else b"\x7e\x00"
            if p == b"\x22\xf1\x90":
                return b"\x62\xf1\x90" + b"ZAREAEBN0K7612345"
            if p[0] == 0x22:
                return b"\x7f\x22\x31"
            return None
        return h

    ecus = [FakeEcu(0x7E0, 0x7E8, ecu_handler("ecm")),
            FakeEcu(0x740, 0x748, ecu_handler("bcm")),
            FakeEcu(0x18DA28F1, 0x18DAF128, ecu_handler("abs"), extended=True)]
    a = FakeRawAdapter(ecus)
    await a.connect()
    steps = []
    found = await discover_ecus(a, probe_timeout=0.1, concurrency=32,       # 10 ms was flaky on a busy machine (a late answer is a missed ECU)
                                progress=lambda v, t: steps.append((v, t)))
    keys = [(e["tx_id"], e["rx_id"], e["extended"]) for e in found]
    assert keys == [(0x740, 0x748, False), (0x7E0, 0x7E8, False), (0x18DA28F1, 0x18DAF128, True)]
    assert found[0]["dids"][0xF190] == b"ZAREAEBN0K7612345"
    assert 0xF187 not in found[0]["dids"]
    assert steps[-1][0] == 1.0 and all(0 <= v <= 1 for v, _ in steps)
    # never transmitted on the OBD response ids
    assert not any(0x7E8 <= f.arb_id <= 0x7EF for f in a.sent if not f.extended and f.data[0] >> 4 != 3)


async def test_unanswered_freeze_frame_batch_does_not_slow_live_data():
    a = ScriptAdapter({b"\x02\x00\x00": [(0x7E8, "42000018180000")], bytes([2, 0x04, 0]): [(0x7E8, "4204004c")], bytes([2, 0x05, 0]): [(0x7E8, "42050078")]})
    before = Obd(a).batch_size
    await Obd(a).freeze_frame()
    assert Obd(a).batch_size == before > 1
