"""Pause, step, seek, range and speed while a recording plays."""
import asyncio

import pytest

from autocan.core.model import CanFrame
from autocan.session.recorder import Recorder
from autocan.session.replay import ReplayAdapter


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    return tmp_path


async def until(cond, seconds=3.0):
    for _ in range(int(seconds / 0.01)):
        if cond():
            return True
        await asyncio.sleep(0.01)
    return False


async def test_controls(home):
    r = Recorder()
    name = await r.start("jsonl")
    r.started = next(s for s in (r.started - k * 3e-7 for k in range(100000))       # a start for which rounding makes the last
                     if round(s + 84 * 0.05, 6) - round(s, 6) - 4.2 > 1e-6)          # frame of the range seem just too late
    for i in range(100):
        r.add(CanFrame(0x100, bytes([i]), r.started + i * 0.05))
    await r.stop()
    ad = ReplayAdapter(name, {"speed": 1})
    got: list[int] = []
    await ad.connect()
    try:
        ad.control("pause")
        await ad.start_monitor(lambda f: got.append(f.data[0]))
        await asyncio.sleep(0.2)
        n = len(got)
        await asyncio.sleep(0.2)
        assert len(got) == n, "paused"
        ad.control("seek", 2.0)
        ad.control("step", 3)
        assert await until(lambda: got[n:] == [40, 41, 42])
        await asyncio.sleep(0.1)
        assert got[n:] == [40, 41, 42] and ad.playback()["position"] == pytest.approx(2.1, abs=0.01)
        ad.control("speed", 20)
        ad.control("range", 4.0, 4.2)
        del got[:]
        ad.control("play")
        assert await until(lambda: ad.finished)
        assert got == [80, 81, 82, 83, 84]
        del got[:]
        ad.control("play")                              # again, from the start of the range
        assert await until(lambda: ad.finished and len(got) == 5)
        for bad in (("vlieg",), ("speed", "snel"), ("range", 3, 2)):
            with pytest.raises(ValueError):
                ad.control(*bad)
    finally:
        await ad.close()


async def test_asc_and_csv_replay_and_a_foreign_file_does_not_break_the_list(home):
    from autocan.session import recorder
    for fmt in ("asc", "csv"):
        r = Recorder()
        name = await r.start(fmt)
        r.add(CanFrame(0x3A0, bytes(range(12)), r.started + 0.01, fd=True))
        await r.stop()
        ad = ReplayAdapter(name, {})
        got: list = []
        await ad.connect()
        try:
            await ad.start_monitor(got.append)
            assert await until(lambda: got), fmt
            assert got[0].fd and got[0].data == bytes(range(12)), fmt
        finally:
            await ad.close()
    (recorder.recordings_dir() / "vreemd.csv").write_text("dit is geen log\n")
    assert "vreemd.csv" in [x["name"] for x in recorder.list_recordings()]
