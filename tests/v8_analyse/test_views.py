"""Opening a recording without a car: the index, the table, the values at a moment, graphs, compare and the search."""
import json
import random

import pytest

from autocan.analyse import index, views
from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.session.recorder import Recorder

T0 = 1_760_000_000.0


class Dbc:
    def __init__(self, text=None):
        import cantools
        self.db = cantools.database.load_string(text, database_format="dbc") if text else None

    def message(self, arb_id, x):
        if self.db:
            for m in self.db.messages:
                if m.frame_id == arb_id and m.is_extended_frame == x:
                    return m

    def message_name(self, arb_id, x):
        m = self.message(arb_id, x)
        return m.name if m else None

    def decode(self, arb_id, x, data):
        m = self.message(arb_id, x)
        return (m.name, []) if m else None


DBC = 'VERSION ""\nBU_:\nBO_ 256 ENGINE: 8 X\n SG_ RPM : 7|16@0+ (0.25,0) [0|16000] "rpm" X\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    return tmp_path


def car(n=1000, door_after=None, extra=False):
    """0x100: rpm that only rises plus noise, 0x200: a door bit that flips at door_after seconds."""
    rnd = random.Random(1)
    out = []
    for i in range(n):
        t = i * 0.01
        rpm = 4000 + i * 3
        out.append(CanFrame(0x100, rpm.to_bytes(2, "big") + bytes([rnd.randrange(256), 7, 0, 0, 0, 0]), T0 + t))
        if not i % 10:
            opened = door_after is not None and t >= door_after
            out.append(CanFrame(0x200, bytes([0x04 if opened else 0, 0x55]), T0 + t))
    if extra:
        out.append(CanFrame(0x300, b"\x01", T0 + n * 0.01))
    return out


def make(home, name, frames):
    p = home / name
    logfmt.write_frames(frames, p, "jsonl")
    return index.build(p)


def test_table_and_changed_bits(home):
    idx = make(home, "a.jsonl", car(door_after=5))
    res = views.table(idx, Dbc(DBC))
    assert [r["id"] for r in res["rows"]] == [0x100, 0x200] and res["rows"][0]["msg"] == "ENGINE"
    assert res["rows"][0]["count"] == 1000 and res["rows"][0]["hz"] == pytest.approx(100, abs=0.1)
    assert res["rows"][1]["changed"] == "0400"
    assert views.table(idx, Dbc(DBC), q="engine")["total"] == 1
    assert res["duration"] == pytest.approx(9.99, abs=0.01)
    assert index.load(home / "a.jsonl") is not None
    (home / "a.jsonl").write_text((home / "a.jsonl").read_text() + "\n")
    assert index.load(home / "a.jsonl") is None, "a changed file is indexed again"


def test_values_at_a_moment(home):
    idx = make(home, "a.jsonl", car(door_after=5))
    before, after = (views.at(idx, None, t)["rows"][1] for t in (4.95, 5.05))
    assert before["d"] == "0055" and after["d"] == "0455" and after["changed"] == "0400"
    assert views.at(idx, None, 0.0)["total"] == 2
    assert [r["id"] for r in views.at(idx, None, 1.0, q="200")["rows"]] == [0x200], "same page as the table"


def test_series_signal_raw_and_decimation(home):
    idx = make(home, "a.jsonl", car(n=5000))
    spec = {"id": 0x100, "x": False, "bus": 0}
    res = views.series(idx, Dbc(DBC), [{**spec, "signal": "RPM"}, {**spec, "start": 31, "length": 8, "order": "big"}],
                       points=200)
    rpm, constant = res["series"]
    assert rpm["unit"] == "rpm" and len(rpm["v"]) <= 202
    assert rpm["v"][0] == 1000 and rpm["v"][-1] == (4000 + 4999 * 3) * 0.25, "extremes survive decimation"
    assert set(constant["v"]) == {7}
    zoom = views.series(idx, None, [{**spec, "start": 7, "length": 16}], t0=1.0, t1=1.05)["series"][0]
    assert zoom["v"] == [4300, 4303, 4306, 4309, 4312, 4315]


def test_multiplexed_signal_only_at_its_selector(home):
    dbc = Dbc('VERSION ""\nBU_:\nBO_ 256 M: 2 X\n SG_ SEL M : 0|8@1+ (1,0) [0|0] "" X\n SG_ A m1 : 8|8@1+ (1,0) [0|0] "" X\n')
    idx = make(home, "m.jsonl", [CanFrame(0x100, bytes([i % 2, i]), T0 + i) for i in range(10)])
    assert views.series(idx, dbc, [{"id": 0x100, "signal": "A"}])["series"][0]["v"] == [1, 3, 5, 7, 9]


def test_compare_two_recordings_and_two_stretches(home):
    a = make(home, "a.jsonl", car())
    b = make(home, "b.jsonl", car(door_after=0, extra=True))
    res = views.compare(a, (None, None), b, (None, None), None)
    assert res["rows"][0]["id"] == 0x300 and res["rows"][0]["only"] == "b"
    door = next(r for r in res["rows"] if r["id"] == 0x200)
    assert door["bits"] == [{"byte": 0, "bit": 2, "a": "0", "b": "1"}]
    assert door["values"] == [{"byte": 0, "only_a": [0], "only_b": [4], "n_a": 1, "n_b": 1}]
    c = make(home, "c.jsonl", car(door_after=5))
    res = views.compare(c, (0, 4.9), c, (5.0, None), None)
    assert next(r for r in res["rows"] if r["id"] == 0x200)["bits"][0]["b"] == "1"


def test_search(home):
    idx = make(home, "a.jsonl", car(door_after=5))
    rises = views.search(idx, None, widths=[8, 16], orders=["big", "little"], criterion="rises")["hits"]
    assert (rises[0]["id"], rises[0]["start"], rises[0]["length"], rises[0]["order"]) == (0x100, 7, 16, "big")
    assert rises[0]["spark"][0] < rises[0]["spark"][-1]
    marker = views.search(idx, None, widths=[1], orders=["little"], criterion="marker", mark=5.0, window=2)["hits"]
    assert [(h["id"], h["start"]) for h in marker if h["id"] == 0x200] == [(0x200, 2)]
    equals = views.search(idx, None, widths=[8], orders=["little"], criterion="equals", value=0x55)["hits"]
    assert any(h["id"] == 0x200 and h["start"] == 8 for h in equals)


def test_frames_longer_later_and_out_of_order(home):
    frames = [CanFrame(0x100, b"\x01", T0 + 2), CanFrame(0x100, b"\x02", T0 + 1),
              CanFrame(0x100, bytes(range(20)), T0 + 3, fd=True)]
    idx = make(home, "w.jsonl", frames)
    tr = idx.track(0)
    assert [tr.frame(i)[2][:1] for i in range(3)] == [b"\x02", b"\x01", b"\x00"] and tr.frame(2)[2] == bytes(range(20))


async def test_marks_of_the_recorder_in_every_format(home):
    for fmt in ("jsonl", "asc", "csv"):
        r = Recorder()
        name = await r.start(fmt)
        r.add(CanFrame(0x123, b"\x01", r.started + 0.1))
        r.mark("deur open")
        r.add(CanFrame(0x3A0, bytes(range(12)), r.started + 0.2, fd=True))
        await r.stop()
        from autocan.session import recorder
        idx = index.build(recorder.resolve(name))
        assert [m[1] for m in idx.meta["marks"]] == ["deur open"], fmt
        assert idx.ids[1]["fd"] and idx.ids[1]["max_len"] == 12, fmt
        recorder.delete(name)
        assert not idx.folder.exists()
