"""MF4 / MDF3: real files of a CAN logger (data/SOURCES.md), files built here after the block descriptions, and hostile ones."""
import random
import struct
import zlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.session.errors import BadRequest
from autocan.v9.files import mdf

DATA = Path(__file__).parent / "data" / "mdf"


def key(f):
    return round(f.ts, 5), f.arb_id, f.extended, f.bus, f.data, f.rx, f.fd, f.brs


def converted():
    """The lines the makers' own converter wrote: seconds of the minute the file starts in, bus from 1, id (x = 29 bits), Rx, d, code, bytes."""
    for ln in (DATA / "multiple_CAN.asc").read_text().splitlines()[2:]:
        c = ln.split()
        yield float(c[0]), int(c[2].rstrip("x"), 16), c[2].endswith("x"), int(c[1]) - 1, bytes.fromhex("".join(c[6:])), c[3] == "Rx"


# ---- real files --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["multiple.MF4", "multiple_fin.MF4"])
def test_a_real_logger_file_gives_what_its_own_converter_gives(name):
    """multiple.MF4 was never closed (no block length, no counts), multiple_fin.MF4 was."""
    assert logfmt.detect(DATA / name) == "mf4"
    st = logfmt.Stats()
    frames = list(logfmt.read_frames(DATA / name, st=st))
    day = datetime(2020, 2, 14, 8, 51, 20, tzinfo=timezone.utc).timestamp()             # the date line of the converted file
    off = round(frames[0].ts - next(converted())[0])
    got = sorted((round(f.ts - off, 5), f.arb_id, f.extended, f.bus, f.data, f.rx) for f in frames)
    assert len(got) == 164 and got == sorted((round(t, 5), *rest) for t, *rest in converted()) and st.skipped == 0
    assert off == day


def test_lengths_above_eight_are_fd():
    frames = list(logfmt.read_frames(DATA / "multiple.MF4"))
    assert {len(f.data) for f in frames} == {*range(9), 12, 16, 20, 24, 32, 48, 64}
    assert all(f.fd for f in frames if len(f.data) > 8) and not all(f.fd for f in frames)


# ---- our own writer ------------------------------------------------------------------------------------------------------------
def frames(n=5000):
    rnd = random.Random(4)
    t = 1_760_000_000.0
    for i in range(n):
        t += rnd.random() / 200
        if i % 997 == 500:
            yield CanFrame(arb_id=0, data=b"", ts=t, bus=1, error=True)
            continue
        fd = rnd.random() < 0.2
        size = rnd.choice(mdf.DLC) if fd else rnd.randrange(9)
        ext = rnd.random() < 0.3
        yield CanFrame(arb_id=rnd.randrange(1 << (29 if ext else 11)), data=rnd.randbytes(size), ts=t, bus=rnd.randrange(3), extended=ext, fd=fd,
                       brs=fd and rnd.random() < 0.5, rx=rnd.random() < 0.9)


def test_round_trip_through_our_own_file(tmp_path):
    want = list(frames())
    assert logfmt.write_frames(iter(want), tmp_path / "a.mf4", "mf4") == len(want)
    st = logfmt.Stats()
    got = list(logfmt.read_frames(tmp_path / "a.mf4", st=st))
    assert [round(f.ts, 6) for f in got] == sorted(round(f.ts, 6) for f in got)
    assert sorted((*key(f), f.error) for f in got) == sorted((*key(f), f.error) for f in want)
    assert not st.relative and not st.warnings


def test_written_file_follows_the_block_layout(tmp_path):
    """Addresses on 8 bytes, a closed file, one sorted group per data set, counts filled in, zipped data behind a list."""
    p = tmp_path / "a.mf4"
    logfmt.write_frames(frames(300), p, "mf4")
    raw = p.read_bytes()
    assert raw[:8] == b"MDF     " and raw[64:68] == b"##HD" and struct.unpack_from("<H", raw, 60)[0] == 0
    at, seen = 64, set()
    while at < len(raw):
        ident, length = struct.unpack_from("<4s4xQ", raw, at)
        assert ident[:2] == b"##" and length >= 24
        seen.add(ident[2:])
        at = (at + length + 7) // 8 * 8
    assert seen == {b"HD", b"FH", b"MD", b"TX", b"SI", b"CN", b"CG", b"DG", b"DZ", b"DL", b"HL"}
    with mdf.Mdf(p) as f:
        cycles = sum(g.cycles for _i, groups, _a in f.sets for g in groups.values())
        assert cycles == 300 and all(ids == 0 and len(groups) == 1 for ids, groups, _a in f.sets)


def test_export_and_import_routes_know_it():
    assert "mf4" in logfmt.FORMATS and "mf4" in logfmt.EXTENSIONS and "mdf" in logfmt.EXTENSIONS


# ---- a small builder for everything the two sources above do not have -----------------------------------------------------------
class Build:
    def __init__(self, unfinished=0):
        self.raw = bytearray(struct.pack("<8s8s8s4xH30xHH", b"UnFinMF " if unfinished else b"MDF     ", b"4.10    ", b"test    ", 410, unfinished, 0))
        self.hd = self.block(b"HD", [0] * 6, struct.pack("<QhhBBBxdd", 1_700_000_000_000_000_000, 0, 0, 2, 0, 0, 0, 0))

    def block(self, ident, links, data):
        self.raw += bytes(-len(self.raw) % 8)
        at = len(self.raw)
        self.raw += struct.pack(f"<4s4xQQ{len(links)}Q", b"##" + ident, 24 + 8 * len(links) + len(data), len(links), *links) + data
        return at

    def text(self, s):
        return self.block(b"TX", [], s.encode() + b"\0")

    def cn(self, name, nxt=0, kind=0, sync=0, dtype=0, byte=0, bit=0, bits=8, kids=0, cc=0, data=0, unit="", flags=0, bad=0):
        return self.block(b"CN", [nxt, kids, self.text(name), 0, cc, data, self.text(unit) if unit else 0, 0],
                          struct.pack("<BBBBIIIIBxH6d", kind, sync, dtype, bit, byte, bits, flags, bad, 0, 0, *([0.0] * 6)))

    def cc(self, kind, vals, refs=()):
        return self.block(b"CC", [0, 0, 0, 0, *refs], struct.pack(f"<BBHHHdd{len(vals)}d", kind, 0, 0, len(refs), len(vals), 0, 0, *vals))

    def cg(self, cn, size, cycles, nxt=0, rec_id=0, flags=0, bad=0, name=""):
        return self.block(b"CG", [nxt, cn, self.text(name) if name else 0, 0, 0, 0], struct.pack("<QQHH4xII", rec_id, cycles, flags, 0, size, bad))

    def dg(self, cg, data, ids=0, nxt=0):
        return self.block(b"DG", [nxt, cg, data, 0], struct.pack("<B7x", ids))

    def save(self, path, dg):
        struct.pack_into("<Q", self.raw, self.hd + 24, dg)
        path.write_bytes(self.raw)
        return path


def dz(raw, width=0):
    body = raw
    if width:
        rows = len(raw) // width
        body = b"".join(raw[c:rows * width:width] for c in range(width)) + raw[rows * width:]
    z = zlib.compress(body)
    return struct.pack("<2sBxIQQ", b"DT", 1 if width else 0, width, len(raw), len(z)) + z


def signals(path, pick=None):
    got = mdf.read_signals(path, pick or (lambda found: list(range(len(found)))), 100_000)
    return got, {n: (g["t"], v, u) for g in got["groups"] for n, u, v in g["cols"]}


def test_variable_length_data_in_a_signal_block(tmp_path):
    """The layout other loggers use: a sorted group, the bytes in an SD block, an id whose top bit says 29 bits."""
    b = Build()
    payloads = [bytes([i]) * (i % 9) for i in range(20)]
    offs, blob = [], b""
    for p in payloads:
        offs.append(len(blob))
        blob += struct.pack("<I", len(p)) + p
    sd = b.block(b"SD", [], blob)
    data = b.cn("CAN_DataFrame.DataBytes", kind=1, dtype=10, byte=13, bits=64, data=sd)
    length = b.cn("CAN_DataFrame.DataLength", data, byte=12, bits=8)
    ident = b.cn("CAN_DataFrame.ID", length, byte=8, bits=32)
    top = b.cn("CAN_DataFrame", byte=8, dtype=10, bits=8 * 13, kids=ident)
    t = b.cn("t", top, kind=2, sync=1, dtype=0, bits=64, cc=b.cc(1, [0.0, 1e-9]))
    rec = b"".join(struct.pack("<QIBQ", i * 10_000_000, 0x80000000 | 0x18DA10F1 if i % 2 else 0x100 + i, len(p), o) for i, (p, o) in enumerate(zip(payloads, offs)))
    p = b.save(tmp_path / "a.mf4", b.dg(b.cg(t, 21, 20, flags=6, name="CAN2"), b.block(b"DZ", [], dz(rec, 21))))
    got = list(logfmt.read_frames(p))
    assert [f.data for f in got] == payloads and {f.bus for f in got} == {1}
    assert got[1].extended and got[1].arb_id == 0x18DA10F1 and not got[2].extended and got[1].ts == pytest.approx(1_700_000_000.01)


def test_signals_with_conversions_and_lists(tmp_path):
    b = Build()
    text = b.cn("gear", byte=11, bits=8, cc=b.cc(7, [0, 1], (b.text("N"), b.text("D"))))
    gone = b.cn("broken", text, byte=10, bits=8, flags=2, bad=0)
    table = b.cn("temp", gone, byte=10, bits=8, cc=b.cc(4, [0, -40, 100, 60, 255, 215]), unit="°C")
    speed = b.cn("speed", table, dtype=1, byte=8, bits=16, cc=b.cc(1, [0.0, 0.01]), unit="km/h")
    formula = b.cn("sum", speed, byte=10, bits=8, cc=b.cc(3, [], (b.text("2*X1+1"),)))
    t = b.cn("time", formula, kind=2, sync=1, dtype=4, bits=64)
    rows = [struct.pack("<d", i / 10) + struct.pack(">H", 100 * i) + bytes([i, i % 2, i % 4 == 0]) for i in range(30)]
    parts = [b.block(b"DT", [], b"".join(rows[:10])), b.block(b"DZ", [], dz(b"".join(rows[10:20]))), b.block(b"DZ", [], dz(b"".join(rows[20:]), 13))]
    dl2 = b.block(b"DL", [0, parts[2]], struct.pack("<B3xIQ", 0, 1, 0))
    dl = b.block(b"DL", [dl2, *parts[:2]], struct.pack("<B3xIQQ", 0, 2, 0, 0))
    p = b.save(tmp_path / "a.mf4", b.dg(b.cg(t, 12, 30, bad=1), b.block(b"HL", [dl], bytes(8))))
    got, s = signals(p)
    assert got["start"] == 1_700_000_000 and got["texts"] == 1
    assert s["speed"][0] == [i / 10 for i in range(30)] and s["speed"][1] == pytest.approx([float(i) for i in range(30)]) and s["speed"][2] == "km/h"
    assert s["temp"][1][:3] == [-40, -39, -38] and s["sum"][1][3] == 7 and s["gear"][1][:3] == [0, 1, 0]
    assert s["broken"][1][:5] == [None, 1, 2, 3, None]
    with pytest.raises(BadRequest, match="Tunen"):
        list(logfmt.read_frames(p))


def test_a_bus_file_is_sent_to_the_recordings():
    with pytest.raises(BadRequest, match="Opnames"):
        signals(DATA / "multiple.MF4")


def mdf3(order="<", ids=0):
    """An MDF 3.3 file with two signals, big or low byte first."""
    o = order
    blocks = bytearray(struct.pack("<8s8s8sHHHH", b"MDF     ", b"3.30    ", b"test    ", 0 if o == "<" else 1, 0, 0, 0))
    struct.pack_into(o + "H", blocks, 28, 330)
    blocks += bytes(64 - len(blocks))

    def add(ident, body):
        at = len(blocks)
        blocks.extend(ident + struct.pack(o + "H", 4 + len(body)) + body)
        return at

    hd = add(b"HD", struct.pack(o + "IIIH10s8s128sQhH32s", 0, 0, 0, 1, b"02:03:2024", b"10:20:30", b"", 0, 0, 0, b""))

    def cc(kind, unit, vals):
        return add(b"CC", struct.pack(f"{o}Hdd20sHH{len(vals)}d", 0, 0, 0, unit, kind, len(vals) if kind == 0 else len(vals) // 2, *vals))

    def cn(nxt, conv, kind, name, start, bits, dtype):
        return add(b"CN", struct.pack(o + "IIIIIH32s128sHHHHdddIIH", nxt, conv, 0, 0, 0, kind, name, b"", start, bits, dtype, 0, 0, 0, 0, 0, 0, 0))

    c2 = cn(0, cc(1, b"kPa", [0, 100, 10, 200]), 0, b"druk", 48, 8, 0)
    c1 = cn(c2, cc(0, b"rpm", [0.0, 0.25]), 0, b"toeren", 32, 16, 0)
    c0 = cn(c1, 0, 1, b"time", 0, 32, 2)
    cg = add(b"CG", struct.pack(o + "IIIHHHI", 0, c0, 0, 1, 3, 7, 5))
    rec = [struct.pack(o + "fHB", i * 0.5, 4000 + i * 4, i) for i in range(5)]
    data = len(blocks)
    for r in rec:
        blocks.extend(b"\x01" * (ids > 0) + r + b"\x01" * (ids > 1))
    dg = add(b"DG", struct.pack(o + "IIIIHHI", 0, cg, 0, data, 1, ids, 0))
    struct.pack_into(o + "I", blocks, hd + 4, dg)
    return bytes(blocks)


@pytest.mark.parametrize("order,ids", [("<", 0), (">", 0), ("<", 1), ("<", 2)])
def test_mdf3(tmp_path, order, ids):
    p = tmp_path / "a.dat"
    p.write_bytes(mdf3(order, ids))
    got, s = signals(p)
    assert s["toeren"][:2] == ([0, 0.5, 1, 1.5, 2], [1000, 1001, 1002, 1003, 1004]) and s["toeren"][2] == "rpm"
    assert s["druk"][1] == [100, 110, 120, 130, 140] and s["druk"][2] == "kPa" and got["start"] > 1_709_000_000


# ---- hostile files ------------------------------------------------------------------------------------------------------------------
def test_damaged_files_give_a_sentence_and_never_hang(tmp_path):
    base = (DATA / "multiple.MF4").read_bytes()
    rnd = random.Random(1)
    p = tmp_path / "x.mf4"
    for n in range(250):
        raw = bytearray(base)
        if n % 3 == 0:
            raw = raw[:rnd.randrange(64, len(raw))]
        for _ in range(rnd.randrange(1, 12)):
            raw[rnd.randrange(8, len(raw))] = rnd.randrange(256)
        p.write_bytes(raw)
        for read in (lambda: sum(1 for _ in logfmt.read_frames(p, "mf4")), lambda: signals(p)):
            try:
                read()
            except BadRequest as e:
                assert str(e)


def test_lists_that_bite_their_tail_and_zip_bombs(tmp_path):
    b = Build()
    t = b.cn("t", kind=2, sync=1, dtype=4, bits=64)
    struct.pack_into("<Q", b.raw, t + 24, t)
    b.save(tmp_path / "loop.mf4", b.dg(b.cg(t, 8, 1), b.block(b"DT", [], bytes(8))))
    with pytest.raises(BadRequest, match="beschadigd"):
        signals(tmp_path / "loop.mf4")

    def packed(claim, raw):
        b = Build()
        v = b.cn("v", byte=8, bits=8)
        t = b.cn("t", v, kind=2, sync=1, dtype=4, bits=64)
        z = zlib.compress(raw)
        d = b.block(b"DZ", [], struct.pack("<2sBxIQQ", b"DT", 0, 0, claim, len(z)) + z)
        return b.save(tmp_path / "bomb.mf4", b.dg(b.cg(t, 9, 1), d))
    with pytest.raises(BadRequest, match="te groot"):
        signals(packed(1 << 40, b"x"))
    with pytest.raises(BadRequest, match="beschadigd"):
        signals(packed(90, bytes(50_000_000)))


def test_a_list_that_names_the_same_piece_again_is_refused(tmp_path):
    b = Build()
    v = b.cn("v", byte=8, bits=8)
    t = b.cn("t", v, kind=2, sync=1, dtype=4, bits=64)
    d = b.block(b"DT", [], bytes(9 * 100))
    dl = b.block(b"DL", [0, *[d] * 5000], struct.pack("<B3xI", 0, 5000) + bytes(8 * 5000))
    b.save(tmp_path / "veel.mf4", b.dg(b.cg(t, 9, 500_000), dl))
    with pytest.raises(BadRequest, match="beschadigd"):
        signals(tmp_path / "veel.mf4")
