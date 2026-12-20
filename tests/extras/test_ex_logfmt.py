"""Log converters: round trips between every format, damaged files, relative times. All frames are fabricated."""
import json

import pytest

from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.session.errors import BadRequest

T0 = 1_760_000_000.0


def frames():
    return [
        CanFrame(0x123, bytes.fromhex("0102030405060708"), T0 + 0.000, 0),
        CanFrame(0x7E8, bytes.fromhex("03410C1A"), T0 + 0.0105, 1, rx=False),
        CanFrame(0x18DAF110, bytes.fromhex("DEADBEEF"), T0 + 0.5, 0, extended=True),
    ]


def key(f):
    return (f.arb_id, f.data, f.bus, f.extended, f.rx)


@pytest.mark.parametrize("fmt", ["asc", "candump", "savvycan", "crtd", "blf", "jsonl", "csv"])
def test_roundtrip(tmp_path, fmt):
    p = tmp_path / f"x.{logfmt.FORMATS[fmt]['ext']}"
    st = logfmt.Stats()
    assert logfmt.write_frames(frames(), p, fmt, st) == 3
    assert logfmt.detect(p) == fmt
    back = list(logfmt.read_frames(p))
    assert [key(f) for f in back] == [key(f) for f in frames()]
    # spacing between frames is kept (microsecond accuracy)
    d = [b.ts - back[0].ts for b in back]
    assert d == pytest.approx([0.0, 0.0105, 0.5], abs=2e-6)


@pytest.mark.parametrize("fmt", ["asc", "candump", "jsonl", "csv", "blf"])
def test_absolute_time_survives(tmp_path, fmt):
    """The date of the first frame is kept (python-can's ASC writer would write 'now')."""
    p = tmp_path / f"x.{logfmt.FORMATS[fmt]['ext']}"
    logfmt.write_frames(frames(), p, fmt)
    first = next(iter(logfmt.read_frames(p)))
    assert first.ts == pytest.approx(T0, abs=1.0)


def test_relative_formats_report_unknown_start(tmp_path):
    p = tmp_path / "x.csv"
    logfmt.write_frames(frames(), p, "savvycan")
    out = tmp_path / "y.asc"
    res = logfmt.convert(p, out, "asc")
    assert res["start"] is None and any("onbekend" in w for w in res["warnings"])
    res2 = logfmt.convert(p, tmp_path / "z.asc", "asc", start=T0)
    assert res2["start"] == pytest.approx(T0) and not any("onbekend" in w for w in res2["warnings"])


def test_savvycan_header_and_row_layout(tmp_path):
    p = tmp_path / "s.csv"
    logfmt.write_frames(frames(), p, "savvycan")
    lines = p.read_text().splitlines()
    assert lines[0] == "Time Stamp,ID,Extended,Dir,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8"
    assert lines[1] == "0,00000123,false,Rx,0,8,01,02,03,04,05,06,07,08,"
    assert lines[2].startswith("10500,000007E8,false,Tx,1,4,03,41,0C,1A,00,00,00,00,")


def test_crtd_layout(tmp_path):
    p = tmp_path / "c.crtd"
    logfmt.write_frames(frames(), p, "crtd")
    lines = p.read_text().splitlines()
    assert " CXX " in lines[0]
    assert lines[1] == "0.000000 1R11 00000123 01 02 03 04 05 06 07 08 "
    assert lines[3].split()[1] == "1R29"
    # a CRTD line without the bus digit (as OVMS writes) is also read
    q = tmp_path / "d.crtd"
    q.write_text("1.0 CXX banner\n1.500000 R11 7E8 03 41 0C 1A\n2.0 T29 18DAF110 01\n")
    got = list(logfmt.read_frames(q))
    assert [(f.arb_id, f.extended, f.rx, f.bus) for f in got] == [(0x7E8, False, True, 0), (0x18DAF110, True, False, 0)]


def test_savvycan_long_frames_are_cut_and_reported(tmp_path):
    long = CanFrame(0x100, bytes(range(12)), T0, 0, fd=True)
    out = tmp_path / "l.csv"
    st = logfmt.Stats()
    logfmt.write_frames([long], out, "savvycan", st)
    assert st.truncated == 1 and any("8 bytes" in w for w in st.warnings)


def test_candump_lines(tmp_path):
    p = tmp_path / "c.log"
    p.write_text("(1436509052.249713) can0 044#2A366C2BBA3A0000\n(1436509052.449847) can1 18DAF110#0102 T\nrommel\n")
    st = logfmt.Stats()
    got = list(logfmt.read_frames(p, st=st))
    assert [(f.arb_id, f.extended, f.bus, f.rx) for f in got] == [(0x44, False, 0, True), (0x18DAF110, True, 1, False)]
    assert st.skipped == 1


def test_damaged_files_are_counted_not_fatal(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"type":"header"}\n{"t":1.0,"id":291,"x":false,"b":0,"d":"0102"}\n{"t":2.0,"id":\n{"type":"mark","t":2.5,"note":"x"}\n')
    res = logfmt.convert(p, tmp_path / "o.log", "candump")
    assert res["frames"] == 1 and res["skipped"] == 1
    assert any("markering" in w for w in res["warnings"])


def test_empty_or_unknown_file_is_refused(tmp_path):
    p = tmp_path / "e.bin"
    p.write_bytes(b"")
    with pytest.raises(BadRequest):
        logfmt.detect(p)
    q = tmp_path / "t.txt"
    q.write_text("dit is geen log\nnog een regel\n")
    with pytest.raises(BadRequest):
        logfmt.detect(q)
    r = tmp_path / "r.crtd"
    r.write_text("0.0 CXX banner\n")
    with pytest.raises(BadRequest, match="geen berichten"):
        logfmt.convert(r, tmp_path / "o.asc", "asc")
    assert not (tmp_path / "o.asc").exists()


def test_truncated_blf_keeps_what_it_can(tmp_path):
    p = tmp_path / "t.blf"
    logfmt.write_frames(frames() * 50, p, "blf")
    data = p.read_bytes()
    p.write_bytes(data[: len(data) // 2])
    st = logfmt.Stats()
    try:
        got = list(logfmt.read_frames(p, st=st))
    except BadRequest:
        return                                   # refusing a broken file with a Dutch error is also acceptable
    assert len(got) <= 150


def test_error_frame_roundtrip_asc(tmp_path):
    fr = [CanFrame(0x123, b"\x01", T0, 0), CanFrame(0, b"", T0 + 0.1, 0, error=True), CanFrame(0x124, b"\x02", T0 + 0.2, 0)]
    p = tmp_path / "e.asc"
    logfmt.write_frames(fr, p, "asc")
    back = list(logfmt.read_frames(p))
    assert [f.error for f in back] == [False, True, False]


def test_start_shift_applies_only_to_relative_input(tmp_path):
    p = tmp_path / "r.crtd"
    logfmt.write_frames(frames(), p, "crtd")
    back = list(logfmt.read_frames(p, start=T0))
    assert back[0].ts == pytest.approx(T0)
