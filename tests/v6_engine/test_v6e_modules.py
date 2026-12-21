import asyncio
from types import SimpleNamespace

import pytest

from autocan.core.model import Blocked
from autocan.service.modules import ModuleService, parse_snapshot
from autocan.service.udslog import UdsLog
from tests.v6_engine.v6e_fakes import ABS_TX, make


def wire(s):
    s.v6 = SimpleNamespace(udslog=UdsLog(s.emit))
    return ModuleService(s)


def test_udslog_ring_since_and_mask():
    events = []
    log = UdsLog(lambda t, d: events.append((t, d)), size=3)
    for i in range(5):
        log.add({"dir": "tx", "tx_id": 1, "hex": f"22f1{i:02x}", "source": "console"})
    got = log.since(0)
    assert [e["seq"] for e in got["entries"]] == [3, 4, 5] and got["seq"] == 5
    assert log.since(4)["entries"][0]["seq"] == 5
    seq = log.add({"dir": "tx", "hex": "2701", "source": "service"})
    log.add({"dir": "tx", "hex": "2702a1b2c3d4", "source": "service"})
    log.add({"dir": "rx", "hex": "6701deadbeef", "source": "service"})
    texts = [e["hex"] for e in log.since(seq - 1)["entries"]]
    assert texts == ["2701", "2702xx", "6701xx"]
    assert all("dead" not in str(d) and "a1b2" not in str(d) for _, d in events)
    assert events[-1][0] == "uds" and set(events[-1][1]) >= {"seq", "t", "dir", "tx_id", "rx_id", "ext", "bus", "hex",
                                                              "service_nl", "note_nl", "source", "ecu_key"}


async def test_topology_shapes(tmp_path):
    s, abs_ecu, bcm = make(tmp_path / "h")
    ms = wire(s)
    top = ms.topology()
    assert set(top) == {"scanned_at", "buses", "gateway", "modules"}
    m = {x["key"]: x for x in top["modules"]}
    a = m[f"{ABS_TX:X}"]
    assert a["role"] == "abs" and a["critical"] is True and a["status"] == "unknown" and a["explain_nl"]
    assert set(a) >= {"key", "name", "short", "role", "tx_id", "rx_id", "extended", "bus", "critical", "status", "dtc_count",
                      "ident", "explain_nl"}
    assert m[f"{bcm.tx:X}"]["critical"] is False


async def test_dtcs_status_bits_and_detail(tmp_path):
    s, abs_ecu, _ = make(tmp_path / "h")
    abs_ecu.dtcs = [(b"\x45\x01\x00", 0x09)]
    abs_ecu.snapshot = b"\x01\x02" + b"\xf4\x0d\x00" + b"\xf4\x05\x5a"
    abs_ecu.extended_data = b"\x01\x05\x02\x07"
    ms = wire(s)
    key = f"{ABS_TX:X}"
    lst = await ms.dtcs(key)
    d = lst["dtcs"][0]
    assert d["code"].startswith("C") and d["status"] == 0x09 and d["dtc_hex"] == "450100"
    assert [b["on"] for b in d["bits"]] == [True, False, False, True, False, False, False, False]
    assert all(b["name_nl"] for b in d["bits"])
    assert ms.topology()["modules"][0]["dtc_count"] == 1
    det = await ms.dtc_detail(key, "450100")
    items = det["snapshots"][0]["items"]
    assert [i["did"] for i in items] == [0xF40D, 0xF405] and items[0]["value"] == 0
    assert det["extended"] and det["extended"][0]["raw"]               # length unknown: raw, never guessed


def test_snapshot_unknown_did_stays_raw():
    recs = parse_snapshot(b"\x01\x02" + b"\x12\x34\xaa\xbb" + b"\xf4\x0d\x10")
    assert recs[0]["items"][0]["did"] is None and recs[0]["items"][0]["raw"] == "1234aabbf40d10"
    one = parse_snapshot(b"\x01\x01\x12\x34\xaa\xbb")
    assert one[0]["items"][0]["did"] == 0x1234 and one[0]["items"][0]["raw"] == "aabb"


async def test_clear_human_stationary_sgw(tmp_path):
    s, abs_ecu, _ = make(tmp_path / "h")
    abs_ecu.dtcs = [(b"\x45\x01\x00", 0x09)]
    ms = wire(s)
    key = f"{ABS_TX:X}"
    with pytest.raises(Blocked):
        await ms.clear_dtcs(key, human=False)
    s.sgw.effective = "waarschijnlijk"
    with pytest.raises(Blocked):
        await ms.clear_dtcs(key, human=True)
    s.sgw.effective = "omzeild"
    s.facts(speed=12)
    with pytest.raises(Blocked):
        await ms.clear_dtcs(key, human=True)
    s.facts(speed=0)
    res = await ms.clear_dtcs(key, human=True)
    assert res["ok"] and res["cleared"] and res["before"] == 1 and res["after"] == 0
    assert (abs_ecu.tx, b"\x14\xff\xff\xff") in s.adapter.sent


async def test_clear_checks_again_right_before_sending(tmp_path):
    s, abs_ecu, _ = make(tmp_path / "h")
    ms = wire(s)
    s.facts(speed=0)
    count = ms._count

    async def estop_meanwhile(e):
        s.guard._estop = True
        return await count(e)

    ms._count = estop_meanwhile
    with pytest.raises(Blocked):
        await ms.clear_dtcs(f"{ABS_TX:X}", human=True)
    assert (abs_ecu.tx, b"\x14\xff\xff\xff") not in s.adapter.sent


async def test_read_dids_limits(tmp_path):
    s, abs_ecu, _ = make(tmp_path / "h")
    ms = wire(s)
    out = await ms.read_dids(f"{ABS_TX:X}", [0xF187, 0x1111])
    assert out[0xF187] == b"50557123" and isinstance(out[0x1111], Exception)
    with pytest.raises(Exception):
        await ms.read_dids(f"{ABS_TX:X}", list(range(0xF100, 0xF121)))
    ident = await ms.ident(f"{ABS_TX:X}")
    assert any(i["did"] == 0xF187 and i["value"] for i in ident["ident"])
    assert all(i["did"] != 0xF190 for i in ident["ident"])               # never the VIN
    assert s.v6.udslog.since(0)["entries"][0]["source"] == "module"
