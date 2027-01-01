"""CANopen: what an EDS or DCF describes, what nodes say, and reading (never writing) a value."""
from .slaves import Node

from autocan.analyse.talks import Talks, localized
from autocan.core.model import CanFrame
from autocan.session.dbcman import DbcManager
from autocan.v9.buses import canopen

EDS = '''[FileInfo]
FileName=lift.eds
[DeviceInfo]
VendorName=Example
[1018]
ParameterName=Identity Object
ObjectType=0x9
[1018sub1]
ParameterName=Vendor-ID
DataType=0x0007
[1800]
ParameterName=Transmit PDO 1
[1800sub1]
ParameterName=COB-ID
DataType=0x0007
DefaultValue=$NODEID+0x180
[1A00]
ParameterName=Mapping 1
[1A00sub0]
DataType=0x0005
DefaultValue=3
[1A00sub1]
DataType=0x0007
DefaultValue=0x60440010
[1A00sub2]
DataType=0x0007
DefaultValue=0x20000108
[1A00sub3]
DataType=0x0007
DefaultValue=0x20100020
[1801sub1]
DataType=7
DefaultValue=0x80000280
[1A01sub0]
DataType=5
DefaultValue=1
[1A01sub1]
DataType=7
DefaultValue=0x60440010
[6044]
ParameterName=Speed
DataType=0x0003
[2000]
ParameterName=Battery
[2000sub1]
ParameterName=Level
DataType=0x0005
[2010]
ParameterName=Torque
DataType=0x0008
'''


async def manager(tmp_path, monkeypatch, name="lift.eds", text=EDS):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    m = DbcManager()
    await m.load_upload(name, text.encode())
    return m


async def test_process_data_of_any_node_then_of_the_chosen_one(tmp_path, monkeypatch):
    m = await manager(tmp_path, monkeypatch)
    data = (-300).to_bytes(2, "little", signed=True) + b"\x50" + bytes.fromhex("0000c03f")
    for arb, name in ((0x185, "TPDO 1_5"), (0x19A, "TPDO 1_26")):
        got = m.decode(arb, False, data)
        assert got[0] == name and {s["name"]: s["value"] for s in got[1]} == {"Speed": -300, "Battery: Level": 80, "Torque": 1.5}
    assert m.decode(0x180, False, data) is None and m.decode(0x285, False, data) is None, "a PDO that is switched off is not shown"
    assert m.loaded()[-1]["node"] is None and m.loaded()[-1]["kind"] == "canopen"
    await m.set_option("lift.eds", node=5)
    assert m.decode(0x185, False, data)[0] == "TPDO 1" and m.decode(0x19A, False, data) is None
    again = DbcManager()
    await again.restore()
    assert again.loaded()[-1]["node"] == 5 and again.decode(0x185, False, data)[0] == "TPDO 1"


async def test_a_dcf_knows_its_own_number(tmp_path, monkeypatch):
    m = await manager(tmp_path, monkeypatch, "lift.dcf", EDS + "[DeviceComissioning]\nNodeID=7\n")
    assert m.decode(0x187, False, bytes(7))[0] == "TPDO 1" and m.decode(0x185, False, bytes(7)) is None


def hear(items):
    talks = Talks()
    for i, (arb, d) in enumerate(items):
        talks.on_frame(CanFrame(arb_id=arb, data=bytes.fromhex(d), ts=i * 0.01))
    return [localized(m) for m in talks.messages]


def test_conversations_of_a_machine():
    got = hear([(0x705, "05"), (0x705, "05"), (0x000, "0105"), (0x605, "4008100000000000"), (0x585, "4108100009000000"), (0x605, "6000000000000000"),
                (0x585, "00466f726b6c6966"), (0x605, "7000000000000000"), (0x585, "1b74207800000000"), (0x605, "2b17100088130000"),
                (0x585, "8017100002000106"), (0x085, "3081000000000000")])
    assert [(m["dir"], m["service"]) for m in got] == [
        ("msg", "Levensteken"), ("msg", "Opdracht aan het netwerk"), ("req", "Gegeven lezen"), ("res", "Gegeven lezen"),
        ("req", "Gegeven schrijven"), ("neg", "Gegeven lezen of schrijven"), ("msg", "Noodbericht")]
    assert got[3]["detail"] == "toestel 5, 1008.00 Naam van het toestel = Forklift " and got[3]["reply_to"] == got[2]["seq"]
    assert got[4]["detail"].endswith("= 5000 (0x1388)") and "alleen gelezen" in got[5]["detail"] and "geen levensteken" in got[6]["detail"]


def test_a_car_with_the_same_ids_is_no_machine():
    got = hear([(0x605, "4008100000000000"), (0x585, "4108100009000000"), (0x701, "0000000000000000"), (0x000, "0105"), (0x085, "3081000000000000"),
                (0x7E0, "0322F19000000000")])
    assert [m["service"] for m in got] == ["Gegevens lezen (DID)"] and "proto" not in got[0]


def test_an_emergency_comes_from_a_known_node_and_once():
    got = hear([(0x705, "05")] + [(0x085, "3081000000000000"), (0x0FE, "8008007fb0980e5b")] * 20 + [(0x085, "0000000000000000")])
    assert [(m["service"], m["addr"]) for m in got] == [("Levensteken", 5), ("Noodbericht", 5), ("Noodbericht", 5)]


def test_names_from_the_loaded_file_and_types():
    objects = {(0x6044, 0): ("Speed", 3)}
    assert canopen.describe("value", 5, bytes.fromhex("446000" + "d4fe"), objects) == ("Gegeven lezen", "toestel 5, 6044.00 Speed = -300")


async def test_reading_a_value_asks_and_never_writes(rig, until):
    await rig.connect()
    node = Node(rig)
    node.alive()
    live = await until(lambda: _nodes(rig))
    assert live[0]["nodes"] == [{"node": 5, "state": "werkt"}]
    ask = {"node": 5, "index": 0x1018, "sub": 1}
    await rig.post("canopen/read", ask, human=False, status=403)
    await rig.post("canopen/read", ask, status=403)                            # sending is off
    assert not node.log
    rig.s.settings.update({"allow_send": True})
    assert (await rig.post("canopen/read", ask))["text"] == "4660 (0x1234)"
    long = await rig.post("canopen/read", {"node": 5, "index": 0x1008, "sub": 0})
    assert long["text"] == "Forklift drive 48V" and long["name"] == "1008.00 Naam van het toestel"
    r = await rig.post("canopen/read", {"node": 5, "index": 0x9999, "sub": 0}, status=422)
    assert "dit gegeven bestaat niet" in r["error"]
    await rig.post("canopen/read", {"node": 200, "index": 1, "sub": 0}, status=400)
    assert {d[0] >> 5 for d in node.log} == {2, 3}, "only upload requests left"


async def _nodes(rig):
    return (await rig.get("live"))["canopen"]
