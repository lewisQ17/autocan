"""LDF, FIBEX and EDS files: read, loaded like a DBC, decoded on their own bus; and the LIN and FlexRay lines of a log."""
import pytest

from autocan.session.dbcman import DbcManager
from autocan.session.errors import BadRequest
from autocan.v9.buses import asclines, described, fibex, ldf

LDF = '''/* own example */
LIN_description_file;
LIN_protocol_version = "2.1";
LIN_speed = 19.2 kbps;
Nodes { Master: BCM, 5 ms, 0.1 ms; Slaves: WIN, RAIN; }
Signals {
  WindowPos: 8, 0, WIN, BCM;  Moving: 2, 0, WIN, BCM;  Light: 10, 0, RAIN, BCM;  Serial: 16, {1, 2}, RAIN, BCM;
}
Frames {
  WinStatus: 0x21, WIN, 2 { WindowPos, 0; Moving, 8; }
  RainStatus: 0x22, RAIN, 4 { Light, 0; Serial, 16; }
  Broken: 0x23, RAIN, 1 { Light, 0; }
  OldStyle: 33, WIN { WindowPos, 0; }
}
Schedule_tables { Normal { WinStatus delay 10 ms; RainStatus delay 10 ms; } }
Signal_encoding_types {
  Pos { physical_value, 0, 200, 0.5, 0, "%"; logical_value, 255, "unknown"; }
  Move { logical_value, 0, "stop"; logical_value, 1, "up"; logical_value, 2, "down"; }
  Two { physical_value, 0, 500, 2, 0, "lux"; physical_value, 501, 1000, 10, 0, "lux"; }
}
Signal_representation { Pos: WindowPos; Move: Moving; Two: Light; }
'''

FX = '''<?xml version="1.0"?>
<fx:FIBEX xmlns:fx="http://www.asam.net/xml/fbx" xmlns:ho="http://www.asam.net/xml"><fx:ELEMENTS>
<fx:CHANNELS><fx:CHANNEL ID="C"><fx:FRAME-TRIGGERINGS>
 <fx:FRAME-TRIGGERING ID="T1"><fx:TIMINGS><fx:ABSOLUTELY-SCHEDULED-TIMING><fx:SLOT-ID>13</fx:SLOT-ID><fx:BASE-CYCLE>0</fx:BASE-CYCLE><fx:CYCLE-REPETITION>2</fx:CYCLE-REPETITION></fx:ABSOLUTELY-SCHEDULED-TIMING></fx:TIMINGS><fx:FRAME-REF ID-REF="F1"/></fx:FRAME-TRIGGERING>
 <fx:FRAME-TRIGGERING ID="T2"><fx:TIMINGS><fx:ABSOLUTELY-SCHEDULED-TIMING><fx:SLOT-ID>13</fx:SLOT-ID><fx:BASE-CYCLE>1</fx:BASE-CYCLE><fx:CYCLE-REPETITION>2</fx:CYCLE-REPETITION></fx:ABSOLUTELY-SCHEDULED-TIMING></fx:TIMINGS><fx:FRAME-REF ID-REF="F2"/></fx:FRAME-TRIGGERING>
 <fx:FRAME-TRIGGERING ID="T3"><fx:TIMINGS><fx:ABSOLUTELY-SCHEDULED-TIMING><fx:SLOT-ID>20</fx:SLOT-ID></fx:ABSOLUTELY-SCHEDULED-TIMING></fx:TIMINGS><fx:FRAME-REF ID-REF="F2"/></fx:FRAME-TRIGGERING>
</fx:FRAME-TRIGGERINGS></fx:CHANNEL></fx:CHANNELS>
<fx:FRAMES>
 <fx:FRAME ID="F1"><ho:SHORT-NAME>Wheels</ho:SHORT-NAME><fx:BYTE-LENGTH>4</fx:BYTE-LENGTH><fx:SIGNAL-INSTANCES>
  <fx:SIGNAL-INSTANCE ID="I1"><fx:BIT-POSITION>0</fx:BIT-POSITION><fx:IS-HIGH-LOW-BYTE-ORDER>false</fx:IS-HIGH-LOW-BYTE-ORDER><fx:SIGNAL-REF ID-REF="S1"/></fx:SIGNAL-INSTANCE>
  <fx:SIGNAL-INSTANCE ID="I2"><fx:BIT-POSITION>23</fx:BIT-POSITION><fx:IS-HIGH-LOW-BYTE-ORDER>true</fx:IS-HIGH-LOW-BYTE-ORDER><fx:SIGNAL-REF ID-REF="S2"/></fx:SIGNAL-INSTANCE></fx:SIGNAL-INSTANCES></fx:FRAME>
 <fx:FRAME ID="F2"><ho:SHORT-NAME>Gear</ho:SHORT-NAME><fx:BYTE-LENGTH>2</fx:BYTE-LENGTH><fx:PDU-INSTANCES><fx:PDU-INSTANCE ID="P1"><fx:PDU-REF ID-REF="D1"/><fx:BIT-POSITION>8</fx:BIT-POSITION></fx:PDU-INSTANCE></fx:PDU-INSTANCES></fx:FRAME></fx:FRAMES>
<fx:PDUS><fx:PDU ID="D1"><ho:SHORT-NAME>GearPdu</ho:SHORT-NAME><fx:SIGNAL-INSTANCES><fx:SIGNAL-INSTANCE ID="I3"><fx:BIT-POSITION>0</fx:BIT-POSITION><fx:IS-HIGH-LOW-BYTE-ORDER>false</fx:IS-HIGH-LOW-BYTE-ORDER><fx:SIGNAL-REF ID-REF="S3"/></fx:SIGNAL-INSTANCE></fx:SIGNAL-INSTANCES></fx:PDU></fx:PDUS>
<fx:SIGNALS><fx:SIGNAL ID="S1"><ho:SHORT-NAME>Speed</ho:SHORT-NAME><fx:CODING-REF ID-REF="K1"/></fx:SIGNAL>
 <fx:SIGNAL ID="S2"><ho:SHORT-NAME>Force</ho:SHORT-NAME><fx:CODING-REF ID-REF="K2"/></fx:SIGNAL><fx:SIGNAL ID="S3"><ho:SHORT-NAME>Lever</ho:SHORT-NAME><fx:CODING-REF ID-REF="K3"/></fx:SIGNAL></fx:SIGNALS></fx:ELEMENTS>
<fx:PROCESSING-INFORMATION><ho:UNIT-SPEC><ho:UNITS><ho:UNIT ID="U1"><ho:SHORT-NAME>kmh</ho:SHORT-NAME><ho:DISPLAY-NAME>km/h</ho:DISPLAY-NAME></ho:UNIT></ho:UNITS></ho:UNIT-SPEC><fx:CODINGS>
 <fx:CODING ID="K1"><ho:CODED-TYPE ho:BASE-DATA-TYPE="A_UINT16"><ho:BIT-LENGTH>16</ho:BIT-LENGTH></ho:CODED-TYPE><ho:COMPU-METHODS><ho:COMPU-METHOD><ho:CATEGORY>LINEAR</ho:CATEGORY><ho:UNIT-REF ID-REF="U1"/><ho:COMPU-INTERNAL-TO-PHYS><ho:COMPU-SCALES><ho:COMPU-SCALE><ho:COMPU-RATIONAL-COEFFS><ho:COMPU-NUMERATOR><ho:V>10</ho:V><ho:V>1</ho:V></ho:COMPU-NUMERATOR><ho:COMPU-DENOMINATOR><ho:V>100</ho:V></ho:COMPU-DENOMINATOR></ho:COMPU-RATIONAL-COEFFS></ho:COMPU-SCALE></ho:COMPU-SCALES></ho:COMPU-INTERNAL-TO-PHYS></ho:COMPU-METHOD></ho:COMPU-METHODS></fx:CODING>
 <fx:CODING ID="K2"><ho:CODED-TYPE ho:BASE-DATA-TYPE="A_INT16"><ho:BIT-LENGTH>16</ho:BIT-LENGTH></ho:CODED-TYPE></fx:CODING>
 <fx:CODING ID="K3"><ho:CODED-TYPE ho:BASE-DATA-TYPE="A_UINT8"><ho:BIT-LENGTH>4</ho:BIT-LENGTH></ho:CODED-TYPE><ho:COMPU-METHODS><ho:COMPU-METHOD><ho:CATEGORY>TEXTTABLE</ho:CATEGORY><ho:COMPU-INTERNAL-TO-PHYS><ho:COMPU-SCALES><ho:COMPU-SCALE><ho:LOWER-LIMIT>1</ho:LOWER-LIMIT><ho:UPPER-LIMIT>1</ho:UPPER-LIMIT><ho:COMPU-CONST><ho:VT>Drive</ho:VT></ho:COMPU-CONST></ho:COMPU-SCALE></ho:COMPU-SCALES></ho:COMPU-INTERNAL-TO-PHYS></ho:COMPU-METHOD></ho:COMPU-METHODS></fx:CODING>
</fx:CODINGS></fx:PROCESSING-INFORMATION></fx:FIBEX>'''

values = lambda found: {s["name"]: s["text"] for s in found[1]}                     # noqa: E731


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    return DbcManager()


async def test_lin_description_decodes_only_on_lin(manager):
    loaded = await manager.load_upload("deur links.LDF", LDF.encode())
    assert loaded[-1] == {"name": "deur_links.ldf", "messages": 3, "source": "upload", "kind": "lin"} and manager.left_out == ["Broken"]
    assert values(ldf.decode(0x21, bytes([100, 2]))) == {"WindowPos": "50 %", "Moving": "down"}
    assert values(ldf.decode(0x21, bytes([255, 0]))) == {"WindowPos": "unknown", "Moving": "stop"}
    assert values(ldf.decode(0x22, bytes([0x10, 0x00, 0x34, 0x12])))["Light"] == "16", "two scales: the raw number, no guess"
    assert manager.decode(0x21, False, bytes(2)) is None and manager.message_name(0x21, False) is None, "a CAN message 021 is something else"
    assert manager.decode(0x21, False, bytes(2), kind="lin")[0] == "WinStatus"
    with pytest.raises(BadRequest):
        manager.database("deur_links.ldf")
    fresh = DbcManager()
    await fresh.restore()
    assert fresh.message_name(0x22, False, kind="lin") == "RainStatus"
    assert "deur_links.ldf" in {x["name"] for x in fresh.available()}


def test_lin_checksum_and_protected_id():
    assert ldf.protected_id(0x3C) == 0x3C and ldf.protected_id(0x01) == 0xC1
    assert ldf.checksum(0x2D, bytes.fromhex("00f0f0ffffffffff")) == 0x70, "the example line of a real log"
    assert ldf.checksum(0x3C, bytes([0x4A, 0x55, 0x93, 0xE5]), enhanced=False) == 0xE6, "the example in the LIN text"


async def test_flexray_description_needs_the_cycle_for_a_shared_slot(manager):
    await manager.load_upload("net.xml", FX.encode())
    data = bytes([0x10, 0x27, 0xFF, 0xFE])
    assert values(fibex.decode(13, data, 4)) == {"Speed": "100,1 km/h", "Force": "-2"}
    assert values(fibex.decode(13, bytes([0, 1]), 7)) == {"Lever": "Drive"}
    assert fibex.decode(13, data) == ("Wheels / Gear", []), "without the cycle only the names, never a guess"
    assert values(fibex.decode(20, bytes([0, 1]))) == {"Lever": "Drive"} and fibex.decode(99, data) is None


@pytest.mark.parametrize("name,data", [
    ("x.ldf", b"geen ldf"), ("x.ldf", b"LIN_description_file; } } {"), ("x.xml", b"<a"), ("x.xml", b"<a/>"), ("x.eds", b"[FileInfo]\na=1\n"),
    ("x.xml", b'<!DOCTYPE a [<!ENTITY b "c">]><FIBEX/>'), ("x.dcf", b"\xff\xfe\x00"), ("x.ldf", b"LIN_description_file;" + b"a{" * 50)])
async def test_a_damaged_file_ends_in_a_sentence(manager, name, data):
    with pytest.raises(BadRequest):
        await manager.load_upload(name, data)
    assert manager.loaded() == []


async def test_lin_messages_are_never_offered_for_sending(rig):
    await rig.upload("/api/dbc/load", "a.ldf", LDF)
    got = await rig.get("/api/v8/can/dbc/messages?q=Win")
    assert got["messages"] == []
    await rig.get("/api/v8/can/dbc/message?db=a.ldf&name=WinStatus", status=400)


def test_log_lines_of_lin_and_flexray():
    lin = asclines.parse("   0.073973 Li 2d  Tx  8 00 f0 f0 ff ff ff ff ff   checksum = 70   header time =  40, full time = 130  SOF = 0.067195  "
                         "BR = 19230  break = 937125 114062  sim = 1  CSM = enhanced")
    assert (lin["kind"], lin["bus"], lin["id"], lin["rx"], lin["checksum"], lin["model"]) == ("lin", 0, 0x2D, False, 0x70, "enhanced")
    assert lin["data"].hex() == "00f0f0ffffffffff" and ldf.checksum(lin["id"], lin["data"]) == lin["checksum"]
    assert asclines.parse("0.3 L2 60 Rx 4 1 2 3 200 checksum = 100", 10)["data"] == bytes([1, 2, 3, 200])
    fr = asclines.parse("   0.039255 Fr RMSG 0 0 1 1 4 7 Rx   0 14 5 32 151 Message_2 4 4  27  24  29 241 0 0 0", 10)
    assert (fr["kind"], fr["id"], fr["cycle"], fr["channel"], fr["name"], fr["data"]) == ("flexray", 4, 7, "A", "Message_2", bytes([27, 24, 29, 241]))
    old = asclines.parse("   0.042600 Fr 2 V9  13 25 0 0 620 x  4   2  89   0  13 0180 88", 10)
    assert (old["id"], old["cycle"], old["channel"], old["name"], old["data"]) == (13, 25, "B", None, bytes([2, 89, 0, 13]))
    for other in ("0.1 1 123 Rx d 8 1 2 3 4 5 6 7 8", "0.5 Li SleepModeEvent 1 external wakeup", "0.1 Li 3C Rx 8 1 2", "", "0.1 Fr RMSG 0 0",
                  "0.047906 Fr PDU  0 2 1 1 3 7 Tx   0 2313218 5 32 559 PDU_DEMO_1 1 1   0 0 0 0 40", "0.1 1 1F334455x Rx d 2 AA BB"):
        assert asclines.parse(other) is None


def test_without_any_file_nothing_is_described(manager):
    assert described.manager() is manager and ldf.decode(1, b"\0") is None and fibex.decode(1, b"\0") is None
