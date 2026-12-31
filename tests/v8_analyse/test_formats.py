"""Every new log format: detection, reading a sample written from its documented layout, round trips where we write."""
import struct

import pytest

from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.session.errors import BadRequest

T0 = 1_760_000_000.0


def frames():
    return [CanFrame(0x123, bytes.fromhex("0102030405060708"), T0, 0),
            CanFrame(0x18DAF110, bytes.fromhex("DEADBEEF"), T0 + 0.5, 1, extended=True, rx=False),
            CanFrame(0x3A0, bytes(range(12)), T0 + 1.0, 0, fd=True, brs=True)]


def key(f):
    return f.arb_id, f.data, f.extended


def read(tmp_path, name, content):
    p = tmp_path / name
    p.write_bytes(content if isinstance(content, bytes) else content.encode())
    st = logfmt.Stats()
    return logfmt.detect(p), list(logfmt.read_frames(p, st=st)), st


def test_trc_written_and_read_back_keeps_fd(tmp_path):
    p = tmp_path / "x.trc"
    assert logfmt.write_frames(frames(), p, "trc") == 3
    assert logfmt.detect(p) == "trc"
    back = list(logfmt.read_frames(p))
    assert [key(f) for f in back] == [key(f) for f in frames()]
    assert back[2].fd and back[2].brs and back[1].bus == 1 and not back[1].rx
    assert back[2].ts - back[0].ts == pytest.approx(1.0, abs=1e-3)


def test_trc_1_1(tmp_path):
    text = (";$FILEVERSION=1.1\n;$STARTTIME=45900.5\n;\n"
            "     1)      1059.9  Rx         0300  8  00 00 00 00 04 00 00 00\n"
            "     2)      1283.2  Tx     18DAF110  2  0A 0B\n")
    fmt, got, _ = read(tmp_path, "a.trc", text)
    assert fmt == "trc"
    assert [(f.arb_id, f.extended, f.rx) for f in got] == [(0x300, False, True), (0x18DAF110, True, False)]
    assert got[1].data == b"\x0a\x0b"


@pytest.mark.parametrize("fmt", ["asc", "candump", "blf", "jsonl", "csv", "trc"])
def test_fd_flag_survives(tmp_path, fmt):
    p = tmp_path / f"x.{logfmt.FORMATS[fmt]['ext']}"
    logfmt.write_frames(frames(), p, fmt)
    back = list(logfmt.read_frames(p))
    assert back[2].fd and back[2].data == bytes(range(12)) and not back[0].fd
    assert back[2].brs, fmt


def test_generic_csv_round_trip_and_without_times(tmp_path):
    p = tmp_path / "g.csv"
    logfmt.write_frames(frames()[:2], p, "generic")
    assert p.read_text().splitlines()[0] == "time,bus,id,dlc,d0,d1,d2,d3,d4,d5,d6,d7"
    assert logfmt.detect(p) == "generic"
    assert [key(f) for f in logfmt.read_frames(p)] == [key(f) for f in frames()[:2]]
    fmt, got, st = read(tmp_path, "h.csv", "ID,D0,D1,D2,D3,D4,D5,D6,D7\n7E8,03,41,0C,,,,,\n")
    assert fmt == "generic" and got[0].data == bytes.fromhex("03410C") and st.no_times
    res = logfmt.convert(tmp_path / "h.csv", tmp_path / "o.jsonl", "jsonl")
    assert any("geen tijden" in w for w in res["warnings"])
    fmt, got, _ = read(tmp_path, "i.csv", "ID,data\n4f5,ff 34 23\n")
    assert fmt == "generic" and got[0].arb_id == 0x4F5 and got[0].data == b"\xff\x34\x23"


def socketcan(ident, data, flags=0, extended=False):
    return struct.pack(">IBBBB", ident | (0x80000000 if extended else 0), len(data), flags, 0, 0) + data


def test_pcap(tmp_path):
    packets = [socketcan(0x123, b"\x01\x02"), socketcan(0x18DAF110, bytes(range(12)), 0x05, True)]
    blob = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 227)
    for i, pk in enumerate(packets):
        blob += struct.pack("<IIII", int(T0) + i, 500000, len(pk), len(pk)) + pk
    fmt, got, _ = read(tmp_path, "a.pcap", blob)
    assert fmt == "pcap" and [f.arb_id for f in got] == [0x123, 0x18DAF110]
    assert got[1].fd and got[1].brs and got[1].extended and got[0].ts == pytest.approx(T0 + 0.5)
    _, cut, st = read(tmp_path, "b.pcap", blob[:-3])
    assert len(cut) == 1 and st.warnings


def test_pcapng(tmp_path):
    def block(kind, body):
        body += bytes(-len(body) % 4)
        return struct.pack("<II", kind, len(body) + 12) + body + struct.pack("<I", len(body) + 12)

    pk = socketcan(0x7E8, b"\x03\x41\x0c")
    blob = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    blob += block(1, struct.pack("<HHI", 227, 0, 65535) + struct.pack("<HHB3x", 9, 1, 9) + bytes(4))   # nanoseconds
    ticks = int(T0 * 1e9)
    blob += block(6, struct.pack("<IIIII", 0, ticks >> 32, ticks & 0xFFFFFFFF, len(pk), len(pk)) + pk)
    fmt, got, _ = read(tmp_path, "a.pcapng", blob)
    assert fmt == "pcap" and got[0].arb_id == 0x7E8 and got[0].ts == pytest.approx(T0, abs=1e-3)


def test_pcap_of_another_link_type_is_refused(tmp_path):
    blob = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    with pytest.raises(BadRequest, match="SocketCAN"):
        read(tmp_path, "e.pcap", blob)


def test_busmaster(tmp_path):
    text = ("***BUSMASTER Ver 1.6.0***\n***PROTOCOL CAN***\n***[START LOGGING SESSION]***\n***HEX***\n***SYSTEM MODE***\n"
            "***<Time><Tx/Rx><Channel><CAN ID><Type><DLC><DataBytes>***\n"
            "19:12:06:7760 Rx 1 0x100 s 8 00 01 02 03 04 05 06 07\n19:12:06:9760 Tx 2 0x18DAF110 x 2 AA BB\n")
    fmt, got, st = read(tmp_path, "a.log", text)
    assert fmt == "busmaster" and got[0].data == bytes(range(8)) and got[1].extended and got[1].bus == 1 and not got[1].rx
    assert got[1].ts - got[0].ts == pytest.approx(0.2) and st.relative
    with pytest.raises(BadRequest, match="HEX"):
        read(tmp_path, "b.log", text.replace("***HEX***", "***DEC***"))


def test_microchip(tmp_path):
    text = ("//---------------------------------\nMicrochip Technology Inc.\nCAN BUS Analyzer\n//---------------------------------\n"
            "1247;RX;0xC2;8;0x5C;0x87;0x00;0x00;0x01;0x00;0x00;0x1C;\n1347;TX;0x236;1;0x0A;\n")
    fmt, got, _ = read(tmp_path, "a.csv", text)
    assert fmt == "microchip" and got[0].arb_id == 0xC2 and got[0].data[:2] == b"\x5c\x87" and got[1].data == b"\x0a"
    assert got[1].ts - got[0].ts == pytest.approx(0.1) and not got[1].rx


def test_ixxat(tmp_path):
    text = ('ASCII Trace IXXAT canAnalyser\nDate: 1:2:2026\nStart time: 10:00:00\nStop time: 10:00:01\nOverruns: 0\n'
            'Baudrate: 500 kbit/s\n"Time","Identifier (hex)","Format","Flags","Data (hex)"\n'
            '"10:0:0.100","00000123","Std","","00 11 22 "\n"10:0:0.350","18DAF110","Ext","","01 "\n')
    fmt, got, _ = read(tmp_path, "a.csv", text)
    assert fmt == "ixxat" and got[0].data == b"\x00\x11\x22" and got[1].extended
    assert got[1].ts - got[0].ts == pytest.approx(0.25)


def test_vehicle_spy(tmp_path):
    head = "Line,Abs Time(Sec),Rel Time (Sec),Status,Er,Tx,Description,Network,Node,Arb ID,Remote,Xtd,B1,B2,B3,B4,B5,B6,B7,B8,Value,Trigger,Signals"
    text = ("Preamble written by the tool\n" + head + "\n"
            "1,2550.1,0.0,67,F,F,HS CAN $119,HS CAN,,119,F,F,00,00,0D,8B,,,,,,,\n"
            "2,2550.3,0.2,67,F,T,MS CAN $1,MS CAN,,18DAF110,F,T,01,,,,,,,,,,\n")
    fmt, got, _ = read(tmp_path, "a.csv", text)
    assert fmt == "vehiclespy" and got[0].data == b"\x00\x00\x0d\x8b" and got[1].extended and not got[1].rx
    assert (got[0].bus, got[1].bus) == (0, 1)


def test_read_only_formats_are_not_offered_as_output(tmp_path):
    assert not set(logfmt.READ_ONLY) & set(logfmt.FORMATS)
    with pytest.raises(BadRequest):
        logfmt.write_frames(frames(), tmp_path / "x", "ixxat")


def test_binary_garbage_is_refused(tmp_path):
    with pytest.raises(BadRequest):
        read(tmp_path, "x.bin", bytes(range(256)) * 100)
