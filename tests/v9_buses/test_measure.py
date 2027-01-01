"""XCP and CCP: only reading, in lists and value by value; a locked unit is refused; the sending rules stay."""
import asyncio

import pytest
from .slaves import Ccp, Xcp

from autocan.session.errors import BadRequest
from autocan.v9.buses import a2lmeas
from autocan.v9.buses import measure as ms

A2L = '''ASAP2_VERSION 1 60
/begin PROJECT P "" /begin MODULE M ""
/begin MOD_COMMON "" BYTE_ORDER MSB_FIRST /end MOD_COMMON
/begin COMPU_METHOD CM_rpm "" RAT_FUNC "%6.1" "rpm" COEFFS 0 8 0 0 0 1 /end COMPU_METHOD
/begin COMPU_METHOD CM_deg "" LINEAR "%4.0" "deg C" COEFFS_LINEAR 0.5 -40 /end COMPU_METHOD
/begin COMPU_METHOD CM_gear "" TAB_VERB "%1.0" "" COMPU_TAB_REF VT_gear /end COMPU_METHOD
/begin COMPU_VTAB VT_gear "" TAB_VERB 2 1 "Drive" 2 "Reverse" /end COMPU_VTAB
/begin MEASUREMENT nEng "Engine speed" UWORD CM_rpm 1 0 0 8000 ECU_ADDRESS 0x1000 /end MEASUREMENT
/begin MEASUREMENT tOil "Oil temperature" UBYTE CM_deg 1 0 -40 87 ECU_ADDRESS 0x1002 /end MEASUREMENT
/begin MEASUREMENT facLam "Lambda" FLOAT32_IEEE NO_COMPU_METHOD 1 0 0 2 ECU_ADDRESS 0x1004 /end MEASUREMENT
/begin MEASUREMENT stGear "Gear" UBYTE CM_gear 1 0 0 3 ECU_ADDRESS 0x2000 BIT_MASK 0x0E /end MEASUREMENT
/begin MEASUREMENT trqSet "Torque" SWORD NO_COMPU_METHOD 1 0 0 0 ECU_ADDRESS 0x1008 /end MEASUREMENT
/begin MEASUREMENT aList "Array" UWORD CM_rpm 1 0 0 8000 ARRAY_SIZE 8 ECU_ADDRESS 0x1100 /end MEASUREMENT
/begin MEASUREMENT virt "No address" UWORD CM_rpm 1 0 0 8000 /end MEASUREMENT
/begin MEASUREMENT ImmoKey "Immobilizer key" ULONG NO_COMPU_METHOD 1 0 0 0 ECU_ADDRESS 0x3000 /end MEASUREMENT
/begin IF_DATA XCP /begin DAQ DYNAMIC 0 1 0 /begin EVENT "10 ms" "10ms" 1 DAQ 1 10 6 0 /end EVENT /begin EVENT "Cranksync" "cs" 2 DAQ 1 0 0 0 /end EVENT /end DAQ
 /begin XCP_ON_CAN 0x100 CAN_ID_BROADCAST 0x100 CAN_ID_MASTER 0x3E1 CAN_ID_SLAVE 0x3E2 BAUDRATE 500000 /end XCP_ON_CAN /end IF_DATA
/end MODULE /end PROJECT'''
START = {"names": ["nEng", "tOil", "facLam", "stGear", "trqSet"], "tx": 0x3E1, "rx": 0x3E2, "event": 1}
WANT = {"nEng": 1000.0, "tOil": 5.0, "facLam": 1.5, "stGear": "Drive", "trqSet": -40}
FORBIDDEN_XCP = {0xF0, 0xEF, 0xEE, 0xED, 0xEC, 0xEB, 0xF8, 0xF7, 0xF9} | set(range(0xC8, 0xD3))
FORBIDDEN_CCP = {0x02, 0x03, 0x23, 0x10, 0x18, 0x22, 0x12, 0x13, 0x0C, 0x11, 0x19}


def test_a2l_measurements_scales_and_addresses():
    a = a2lmeas.parse(A2L.encode())
    assert set(a.items) == set(WANT), "no lists, no address, no immobiliser"
    assert "3 meetwaarden" in a.warnings[0] and (a.protocol, a.tx, a.rx, a.extended) == ("xcp", 0x3E1, 0x3E2, False)
    assert a.events == [{"id": 1, "name": "10 ms", "ms": 10}, {"id": 2, "name": "Cranksync", "ms": None}]
    assert a.items["nEng"].value(b"\x1f\x40", False) == (1000.0, 1000.0) and a.items["stGear"].value(b"\x82", True) == ("Drive", 1)
    ccp = a2lmeas.parse(A2L.replace("IF_DATA XCP", "IF_DATA ASAP1B_CCP").split("/begin IF_DATA")[0].encode()
                        + b"/begin IF_DATA ASAP1B_CCP /begin TP_BLOB 0x200 0x202 0x700 0x701 0x39 2 /end TP_BLOB /end IF_DATA /end MODULE /end PROJECT")
    assert (ccp.protocol, ccp.tx, ccp.rx, ccp.station) == ("ccp", 0x700, 0x701, 0x39)
    for bad in (b"", b"geen a2l", b"/begin PROJECT /begin MODULE M", b"/begin " * 500):
        with pytest.raises(BadRequest):
            a2lmeas.parse(bad)


async def ready(rig, unit, **kw):
    await rig.connect()
    rig.s.settings.update({"allow_send": True})
    got = await rig.upload("measure/file", "ecu.a2l", A2L)
    assert got["file"]["count"] == 5
    return unit(rig, **kw)


def measured(rig, n=5):
    async def fn():
        st = await rig.get("measure")
        return st if len(st["values"]) == n else None
    return fn


@pytest.mark.parametrize("kw", [{}, {"free": False}, {"ident": 1}, {"ident": 3}, {"stamp": 2}, {"big": False}])
async def test_xcp_list_streams_by_itself(rig, until, kw):
    unit = await ready(rig, Xcp, **kw)
    await rig.post("measure/start", START)
    st = await until(measured(rig))
    assert {v["name"]: v["value"] for v in st["values"]} == WANT
    asked = len(unit.log)
    await asyncio.sleep(0.2)
    assert len(unit.log) == asked and (await rig.get("measure"))["frames"] > 5, "the unit sends, AutoCAN asks nothing more"
    assert rig.s.bus.get("xcp.nEng").value == 1000.0 and rig.s.bus.get("xcp.nEng").unit == "rpm"
    await rig.post("measure/stop")
    assert unit.log[-2][0] == 0xDD and unit.log[-1][0] == 0xFE and rig.s.bus.get("xcp.nEng") is None
    assert not {d[0] for d in unit.log} & FORBIDDEN_XCP and {d[0] for d in unit.log} <= ms.XCP_ALLOWED


async def test_xcp_value_by_value(rig, until):
    unit = await ready(rig, Xcp, daq=False)
    r = await rig.post("measure/start", START, status=422)
    assert "meetlijsten" in r["error"]
    await rig.post("measure/start", {**START, "mode": "ask"})
    st = await until(measured(rig))
    assert {v["name"]: v["value"] for v in st["values"]} == WANT
    unit.silent = True
    st = await until(lambda: _off(rig))
    assert "Geen antwoord" in st["error"] and not {d[0] for d in unit.log} & FORBIDDEN_XCP


async def _off(rig):
    st = await rig.get("measure")
    return st if st["state"] == "off" else None


async def test_ccp_list_and_value_by_value(rig, until):
    unit = await ready(rig, Ccp)
    await rig.post("measure/start", {**START, "protocol": "ccp", "station": 0x39})
    st = await until(measured(rig))
    assert {v["name"]: v["value"] for v in st["values"]} == WANT
    await rig.post("measure/stop")
    assert unit.log[0][:4] == bytes([1, 1, 0x39, 0]) and unit.log[-1][0] == 7
    await rig.post("measure/start", {**START, "protocol": "ccp", "mode": "ask"})
    await until(measured(rig))
    await rig.post("measure/stop")
    assert {d[0] for d in unit.log} <= ms.CCP_ALLOWED and not ms.CCP_ALLOWED & FORBIDDEN_CCP and not ms.XCP_ALLOWED & FORBIDDEN_XCP


@pytest.mark.parametrize("unit,kw,proto", [(Xcp, {"locked": 4}, "xcp"), (Ccp, {"locked": 2}, "ccp")])
async def test_a_locked_unit_is_refused_without_a_key(rig, unit, kw, proto):
    u = await ready(rig, unit, **kw)
    r = await rig.post("measure/start", {**START, "protocol": proto}, status=403)
    assert "vergrendeld" in r["error"]
    assert not {d[0] for d in u.log} & (FORBIDDEN_XCP if proto == "xcp" else FORBIDDEN_CCP) and (await rig.get("measure"))["state"] == "off"


async def test_the_sending_rules_stay(rig, until):
    unit = await ready(rig, Xcp)
    await rig.post("measure/start", START, human=False, status=403)
    rig.s.settings.update({"allow_send": False})
    await rig.post("measure/start", START, status=403)
    assert not unit.log
    rig.s.settings.update({"allow_send": True})
    await rig.post("measure/start", {**START, "tx": 0x7E0, "rx": 0x7E8}, status=403)         # a diagnosis address is for diagnosis
    await rig.post("measure/start", {**START, "names": ["bestaat niet"]}, status=400)
    await rig.post("measure/start", {**START, "tx": None}, status=400)
    await rig.post("measure/start", START)
    await until(measured(rig))
    await rig.post("/api/scripts/estop")
    st = await until(lambda: _off(rig))
    assert "noodstop" in st["error"]


async def test_on_a_real_car_the_guard_refuses_a_fast_bus(rig):
    unit = await ready(rig, Xcp)
    ad = rig.s.conn.adapter
    ad.info.kind = ad.kind = "gvret"
    r = await rig.post("measure/start", START, status=403)
    assert "comfortbus" in r["error"] and not unit.log


async def test_no_answer_says_what_to_check(rig):
    unit = await ready(rig, Xcp)
    unit.silent = True
    r = await rig.post("measure/start", START, status=504)
    assert "antwoordt niet" in r["error"]
