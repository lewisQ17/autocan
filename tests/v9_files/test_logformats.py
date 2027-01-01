"""Cabana CSV and openpilot drive logs, through the same door as every other log format (extras/logfmt.py)."""
import bz2
import struct

import pytest

from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.session.errors import BadRequest
from autocan.v9.files import rlog


def test_cabana_csv_as_its_exporter_writes_it(tmp_path):
    """Header and columns of tools/cabana/utils/export.cc (openpilot v0.9.7): no extended flag, so a big id must be 29 bits."""
    p = tmp_path / "a.csv"
    p.write_text("time,addr,bus,data\n1.000000,0x1a0,0,0x0011223344556677\n1.010000,0x18daf110,2,0x0241\n1.02,0x7ff,1,0x\n")
    assert logfmt.detect(p) == "cabana"
    st = logfmt.Stats()
    got = list(logfmt.read_frames(p, st=st))
    assert [(f.arb_id, f.extended, f.bus, f.data.hex()) for f in got] == [
        (0x1A0, False, 0, "0011223344556677"), (0x18DAF110, True, 2, "0241"), (0x7FF, False, 1, "")]
    assert got[1].ts - got[0].ts == pytest.approx(0.01) and st.skipped == 0


def test_cabana_round_trip(tmp_path):
    want = [CanFrame(arb_id=0x100 + i, data=bytes(range(i % 9)), ts=10 + i / 100, bus=i % 3) for i in range(50)]
    logfmt.write_frames(iter(want), tmp_path / "b.csv", "cabana")
    assert (tmp_path / "b.csv").read_text().splitlines()[0] == "time,addr,bus,data"
    got = list(logfmt.read_frames(tmp_path / "b.csv"))
    assert [(f.arb_id, f.data, f.bus) for f in got] == [(f.arb_id, f.data, f.bus) for f in want] and "cabana" in logfmt.FORMATS


# ---- openpilot: messages built here after the public encoding description ------------------------------------------------------
def words(n):
    return (n + 7) // 8


def event(ns, frames, which=4, far=False):
    """One message: Event{logMonoTime, which, can: List(CanData{address, busTime, dat, src})}."""
    body = bytearray()
    n = len(frames)
    body += struct.pack("<Q", n << 2 | 1 << 32 | 2 << 48)                             # tag: n structs of 1 data word and 2 pointers... see below
    size = 3
    tail = bytearray()
    for i, (addr, src, dat) in enumerate(frames):
        at = 8 + i * size * 8                                                     # from the start of the list (the tag)
        ptr_at = at + 8
        where = 8 + n * size * 8 + len(tail)
        off = (where - ptr_at - 8) // 8
        body += struct.pack("<IHBx", addr, 0, src) + struct.pack("<Q", (off << 2 | 1) & 0xFFFFFFFF | (len(dat) << 3 | 2) << 32) + bytes(8)
        tail += dat + bytes(-len(dat) % 8)
    body += tail
    inline = len(body) // 8 - 1
    root = struct.pack("<Q", 0 << 2 | 2 << 32 | 1 << 48) + struct.pack("<QHxxxxxx", ns, which)
    if far:
        root += struct.pack("<Q", 2 | 0 << 3 | 1 << 32)                               # the list stands in the second segment
        other = struct.pack("<Q", 0 << 2 | 1 | (inline << 3 | 7) << 32) + bytes(body)
        return struct.pack("<III", 1, len(root) // 8, len(other) // 8) + bytes(4) + root + other
    root += struct.pack("<Q", 0 << 2 | 1 | (inline << 3 | 7) << 32) + bytes(body)
    return struct.pack("<II", 0, len(root) // 8) + root


DRIVE = [event(1_000_000_000, [(0x1A0, 0, b"\x01\x02"), (0x18DAF110, 1, bytes(8))]), event(1_005_000_000, [], which=7),
         event(1_010_000_000, [(0x1A1, 2, b"\x03" * 7), (0x200, 128, b"\x09"), (0x201, 192, b"\x09")], far=True)]


@pytest.mark.parametrize("pack", [bytes, bz2.compress])
def test_openpilot_log(tmp_path, pack):
    p = tmp_path / ("rlog" if pack is bytes else "rlog.bz2")
    p.write_bytes(pack(b"".join(DRIVE)))
    assert logfmt.detect(p) == "rlog"
    got = list(logfmt.read_frames(p))
    assert [(f.arb_id, f.bus, f.data, f.extended) for f in got[:3]] == [
        (0x1A0, 0, b"\x01\x02", False), (0x18DAF110, 1, bytes(8), True), (0x1A1, 2, b"\x03" * 7, False)]
    assert got[2].ts - got[0].ts == pytest.approx(0.01) and 0x201 not in {f.arb_id for f in got}
    assert all(not f.rx for f in got[3:])                      # what the computer sent itself is not shown as traffic of the car


def test_openpilot_log_is_read_only_and_hostile_files_stop(tmp_path):
    assert "rlog" not in logfmt.FORMATS
    with pytest.raises(BadRequest):
        logfmt.write_frames(iter([]), tmp_path / "x", "rlog")
    good = b"".join(DRIVE)
    p = tmp_path / "x"
    for raw in (struct.pack("<II", 0xFFFFFFF0, 1) + bytes(64), struct.pack("<II", 0, 0x7FFFFFFF) + bytes(64), b"BZh91AY&SY" + bytes(40)):
        p.write_bytes(raw)
        with pytest.raises(BadRequest):
            list(logfmt.read_frames(p, "rlog"))
    p.write_bytes(good[:-5])                                  # torn off while driving: what came before the tear counts, and it says so
    st = logfmt.Stats()
    assert len(list(logfmt.read_frames(p, "rlog", st=st))) == 2 and st.warnings
    rnd = __import__("random").Random(3)
    for _ in range(300):                                      # pointers to anywhere: nothing may hang or blow up
        raw = bytearray(good)
        for _ in range(4):
            raw[rnd.randrange(8, len(raw))] = rnd.randrange(256)
        p.write_bytes(raw)
        try:
            assert sum(1 for _ in logfmt.read_frames(p, "rlog")) < 1000
        except BadRequest:
            pass


def test_unpacking_has_a_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(rlog, "MAX_UNPACKED", 1_000_000)
    p = tmp_path / "bomb.bz2"
    p.write_bytes(bz2.compress(event(1, []) * 200_000))
    with pytest.raises(BadRequest, match="te groot"):
        list(logfmt.read_frames(p, "rlog"))
