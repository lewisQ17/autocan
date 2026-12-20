"""Unit tests for the session building blocks: settings, monitor aggregation, recorder/replay, hub, errors."""
from __future__ import annotations

import asyncio
import json
import logging
import time

import pytest

from autocan.core.adapter import ADAPTERS
from autocan.core.model import (AdapterError, AdapterTimeout, Blocked, BusError, Busy, CanFrame, Capability,
                                DiagRequest, NoData, NotConnected, Unsupported)
from autocan.protocols.uds import UdsNegative
from autocan.server.app import error_for
from autocan.server.hub import _Client
from autocan.session import recorder as rec_mod
from autocan.session import scan
from autocan.session.core import ConfirmRequired, parse_hex
from autocan.session.dbcman import DbcManager
from autocan.session.errors import BadRequest, NotFound
from autocan.session.jobs import JobRunner
from autocan.session.logbuf import LogRing
from autocan.session.monitor import MonitorAggregator
from autocan.session.recorder import Recorder
from autocan.session.replay import ReplayAdapter
from autocan.session.settings import DEFAULTS, Settings


# ---- settings ------------------------------------------------------------------------------------
def test_settings_defaults_update_persist(home):
    home.mkdir(parents=True, exist_ok=True)
    (home / "settings.json").unlink()            # the fixture stores auto_trip=false; this test is about the defaults
    s = Settings(home / "settings.json")
    assert s.as_dict() == DEFAULTS
    s.update({"allow_send": True, "live_interval_ms": 500, "theme": "dark"})
    s2 = Settings(home / "settings.json")
    # v3.9: sending/writing are permissions for one sitting and never reach the disk
    assert s2.get("allow_send") is False and s2.get("live_interval_ms") == 500 and s2.get("theme") == "dark"
    for bad in ({"nope": 1}, {"allow_send": "ja"}, {"live_interval_ms": 5}, {"theme": "roze"},
                {"default_bus_bitrate": True}):
        with pytest.raises(BadRequest):
            s.update(bad)
    assert s.get("allow_send") is True          # a rejected patch changes nothing


def test_settings_corrupt_file_falls_back(home):
    home.mkdir(parents=True, exist_ok=True)
    (home / "settings.json").write_text("{kapot", encoding="utf-8")
    assert Settings(home / "settings.json").as_dict() == DEFAULTS
    (home / "settings.json").write_text(json.dumps({"allow_write": "yes", "units": "imperial"}), encoding="utf-8")
    s = Settings(home / "settings.json")
    assert s.get("allow_write") is False and s.get("units") == "imperial"


# ---- monitor aggregation -------------------------------------------------------------------------
def _f(i, data, bus=0, x=False, ts=None):
    return CanFrame(arb_id=i, data=bytes(data), bus=bus, extended=x, ts=ts or time.time())


async def test_monitor_rows_changed_bits_and_raw(home):
    dbc = DbcManager()
    await dbc.load_bundled("obd2_responses", persist=False)
    agg = MonitorAggregator(dbc)
    agg.on_frame(_f(0x100, [0x00, 0xFF]))
    agg.on_frame(_f(0x100, [0x01, 0xFF]))
    agg.on_frame(_f(0x100, [0x03, 0xFF]))
    agg.on_frame(_f(0x18DAF110, [1, 2, 3], x=True))
    agg.on_frame(_f(0x7E8, bytes.fromhex("04410c1af8aaaaaa")))
    p = agg.flush()
    rows = {(r["id"], r["x"]): r for r in p["rows"]}
    r = rows[(0x100, False)]
    assert r["count"] == 3 and r["d"] == "03ff" and r["changed"] == "0300" and r["dlc"] == 2
    assert rows[(0x18DAF110, True)]["d"] == "010203"
    obd = rows[(0x7E8, False)]
    assert obd["msg"] and obd["signals"], "obd2_responses.dbc must decode 7E8"
    assert len(p["raw"]) == 5 and p["raw"][-1]["id"] == 0x7E8
    # nothing new -> no rows and no raw
    p2 = agg.flush()
    assert p2["raw"] == []
    assert all(r["id"] != 0x100 or r["changed"] == "0300" for r in p2["rows"])
    assert len(agg.table()) == 3
    agg.clear()
    assert agg.table() == [] and agg.flush()["rows"] == []


def test_monitor_changed_mask_expires(monkeypatch, home):
    agg = MonitorAggregator(DbcManager())
    now = [1000.0]
    monkeypatch.setattr("autocan.session.monitor.time.time", lambda: now[0])
    agg.on_frame(_f(0x200, [0x00], ts=now[0]))
    agg.on_frame(_f(0x200, [0x80], ts=now[0]))
    assert agg.flush()["rows"][0]["changed"] == "80"
    now[0] += 3.0
    rows = agg.flush()["rows"]
    assert rows and rows[0]["changed"] == "00", "the cooled-down mask is sent once"


def test_monitor_throughput_3000_fps(home):
    """60 000 frames (20 s at 3000 fps) through on_frame + flushes must stay far below real time."""
    agg = MonitorAggregator(DbcManager())
    frames = [_f(0x100 + (i % 120), [(i >> s) & 0xFF for s in (0, 8, 16, 24, 0, 8, 16, 24)]) for i in range(60000)]
    t0 = time.perf_counter()
    for i, f in enumerate(frames):
        agg.on_frame(f)
        if i % 450 == 449:            # one flush per 150 ms worth of frames at 3000 fps
            agg.flush()
    agg.flush()
    dt = time.perf_counter() - t0
    assert agg.total == 60000 and agg.dropped == 0
    assert dt < 4.0, f"aggregation too slow: {dt:.2f} s for 20 s of traffic"


def test_monitor_drops_instead_of_growing(monkeypatch, home):
    monkeypatch.setattr("autocan.session.monitor.PENDING_MAX", 100)
    agg = MonitorAggregator(DbcManager())
    for i in range(150):
        agg.on_frame(_f(1, [i & 0xFF]))
    assert agg.dropped == 50
    assert agg.flush()["dropped"] == 50


# ---- recorder + replay ---------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["jsonl", "asc", "csv"])
async def test_recorder_roundtrip(home, fmt):
    r = Recorder()
    name = await r.start(fmt, note="test", adapter={"buses": [{"index": 0, "name": "OBD 6/14", "bitrate": 500000}]})
    t0 = time.time()
    frames = [CanFrame(arb_id=0x7E8, data=bytes([i, 1, 2]), ts=t0 + i * 0.01, bus=i % 2) for i in range(50)]
    frames.append(CanFrame(arb_id=0x18DAF110, data=b"\x01\x02", ts=t0 + 0.6, extended=True, rx=False))
    for f in frames:
        r.add(f)
    r.mark("knop ingedrukt")
    res = await r.stop()
    assert res == {"running": False, "name": name, "frames": 51}
    p = rec_mod.resolve(name)
    back = list(rec_mod.iter_frames(p))
    assert len(back) == 51
    assert back[0].arb_id == 0x7E8 and back[0].data == bytes([0, 1, 2]) and back[1].bus == 1
    assert back[-1].extended and not back[-1].rx and back[-1].data == b"\x01\x02"
    assert abs((back[-1].ts - back[0].ts) - 0.6) < 0.01
    text = p.read_text(encoding="utf-8")
    assert "knop ingedrukt" in text
    if fmt == "asc":
        assert text.startswith("date ") and "Begin Triggerblock" in text and text.rstrip().endswith("End TriggerBlock")
        assert "18DAF110x" in text and " Tx " in text
    items = rec_mod.list_recordings()
    assert items[0]["name"] == name and items[0]["frames"] == 51 and items[0]["format"] == fmt
    rec_mod.delete(name)
    with pytest.raises(NotFound):
        rec_mod.resolve(name)


def test_recording_names_are_safe(home):
    for bad in ("../x.jsonl", "a/b.jsonl", "x.txt", "", ".hidden.jsonl"):
        with pytest.raises((BadRequest, NotFound)):
            rec_mod.resolve(bad)


async def _make_recording(n=200, step=0.002, buses=(0, 1)) -> str:
    r = Recorder()
    name = await r.start("jsonl", adapter={"buses": [{"index": b, "name": f"B{b}"} for b in buses]})
    t0 = time.time()
    for i in range(n):
        r.add(CanFrame(arb_id=0x100 + i % 4, data=bytes([i & 0xFF]), ts=t0 + i * step, bus=buses[i % len(buses)]))
    await r.stop()
    return name


async def test_replay_adapter_plays_and_loops(home):
    name = await _make_recording()
    assert ADAPTERS["replay"] is ReplayAdapter
    ad = ReplayAdapter(name, {"speed": 4.0, "loop": True})
    got: list[CanFrame] = []
    info = await ad.connect()
    try:
        assert info.kind == "replay" and info.transport == "virtual" and [b.name for b in info.buses] == ["B0", "B1"]
        assert Capability.SNIFF in info.capabilities and Capability.DIAG not in info.capabilities
        await ad.start_monitor(got.append)
        for _ in range(100):
            await asyncio.sleep(0.05)
            if ad.rounds >= 2:
                break
        assert ad.rounds >= 2, "loop option must replay again"
        assert len(got) >= 200 and {f.bus for f in got} == {0, 1}
        assert abs(got[-1].ts - time.time()) < 2.0, "frames get the current time"
        with pytest.raises(Unsupported):
            await ad.request(DiagRequest(b"\x01\x00"))
        with pytest.raises((Unsupported, Blocked)):
            await ad.send_frame(CanFrame(0x100, b"\x00"))
    finally:
        await ad.close()
    assert not ad.connected


async def test_replay_unknown_recording(home):
    with pytest.raises(NotFound):
        await ReplayAdapter("bestaat-niet.jsonl", {}).connect()


# ---- hub queue policy ----------------------------------------------------------------------------
class _FakeWs:
    async def close(self, **kw):
        return None


def test_hub_client_coalesces_and_drops():
    c = _Client(_FakeWs(), "test")
    for i in range(5):
        c.push("state", f"s{i}")
    for i in range(10):
        c.push("monitor", f"m{i}")
    for i in range(10):
        c.push("live", f"l{i}")
    c.push("log", "x")
    kinds = [t for t, _ in c.q]
    assert kinds.count("state") == 1 and [x for t, x in c.q if t == "state"] == ["s4"]
    assert [x for t, x in c.q if t == "monitor"] == ["m8", "m9"]
    assert len([1 for t, _ in c.q if t == "live"]) == 4
    assert c.dropped == 8 + 6


async def test_hub_client_disconnects_when_hopeless():
    c = _Client(_FakeWs(), "test")
    for i in range(1100):
        c.push("log", str(i))
    assert c.closed and not c.q


# ---- errors, jobs, log, misc ---------------------------------------------------------------------
def test_error_mapping():
    assert error_for(BadRequest("x")) == (400, "bad_request")
    assert error_for(NotFound("x")) == (404, "bad_request")
    assert error_for(ConfirmRequired("x")) == (400, "blocked")
    assert error_for(Blocked("x")) == (403, "blocked")
    assert error_for(NotConnected("x")) == (409, "not_connected")
    assert error_for(Busy("x")) == (409, "busy")
    assert error_for(Unsupported("x")) == (422, "unsupported")
    assert error_for(NoData("x")) == (504, "no_data")
    assert error_for(AdapterTimeout("x")) == (504, "timeout")
    assert error_for(BusError("x")) == (502, "bus_error")
    assert error_for(AdapterError("x")) == (500, "internal")
    assert error_for(UdsNegative(0x27, 0x33)) == (403, "blocked")
    assert error_for(UdsNegative(0x19, 0x11)) == (422, "unsupported")


def test_parse_hex():
    assert parse_hex("22 F1 90", "x") == b"\x22\xf1\x90"
    assert parse_hex("0x3e00", "x") == b"\x3e\x00"
    for bad in ("", "123", "zz", None, 12):
        with pytest.raises(BadRequest):
            parse_hex(bad, "x")


async def test_jobs_done_error_cancel():
    seen = []
    jr = JobRunner(lambda j: seen.append((j.id, j.state)))

    async def ok(job):
        job.update(0.5, "half", "regel")

    async def bad(job):
        raise NoData("Geen antwoord van de auto.")

    async def crash(job):
        raise ZeroDivisionError

    async def slow(job):
        await asyncio.sleep(30)

    j = jr.start("scan", ok)
    await j.task
    assert j.state == "done" and j.progress == 1.0 and j.log == ["regel"]
    j = jr.start("scan", bad)
    await j.task
    assert j.state == "error" and j.error == "Geen antwoord van de auto."
    j = jr.start("scan", crash)
    await j.task
    assert j.state == "error" and "Interne fout" in j.error
    j = jr.start("scan", slow)
    with pytest.raises(Busy):
        jr.start("scan", ok)
    await jr.cancel(j.id)
    assert j.state == "cancelled" and j.finished
    with pytest.raises(NotFound):
        jr.get("nope")


def test_logring_threadsafe_and_limited():
    import threading

    ring = LogRing(capacity=50)
    lg = logging.getLogger("autocan.test.ring")
    lg.addHandler(ring)
    lg.setLevel(logging.INFO)
    try:
        ts = [threading.Thread(target=lambda: [lg.info("regel %d", i) for i in range(40)]) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(5)
        lg.warning("let op")
    finally:
        lg.removeHandler(ring)
    lines = ring.lines(500)
    assert len(lines) == 50 and lines[-1] == {"t": lines[-1]["t"], "level": "WARNING", "msg": "let op"}


def test_summary_levels():
    def veh(dtcs, mil=False, bat=None):
        e = scan.new_ecu(0x7E0, 0x7E8, False, 0, "obd")
        for code, kind in dtcs:
            e["dtcs"][kind].append(scan.make_dtc(code, kind, e["name"]))
        return {"ecus": [e], "mil": mil, "battery_v": bat, "readiness": [], "vin": "ZARPAEBN0R7952024"}

    assert scan.build_summary(veh([], bat=14.1))["level"] == "ok"
    s = scan.build_summary(veh([("P0420", "stored")], mil=True))
    assert s["level"] == "let op" and any("P0420" in x for x in s["lines"])
    assert scan.build_summary(veh([], bat=11.2))["level"] == "ernstig"
    pending_only = scan.build_summary(veh([("P0300", "pending")]))
    assert pending_only["level"] == "let op", "unconfirmed (pending) codes are never 'ernstig'"
    dtc = scan.make_dtc("P0301", "stored", "Motor (ECM)")
    assert dtc["title_nl"] and dtc["ecu"] == "Motor (ECM)" and dtc["kind"] == "stored" and dtc["status"] is None
    u = scan.make_dtc("C0035", "uds", "ABS", ftb=0x31, status=0x2F)
    assert u["ftb"] == 0x31 and len(u["status"]) == 8 and u["status"][0][1] is True
    unconfirmed = scan.make_dtc("P0300", "uds", "ECM", status=0x04)          # pending bit only
    assert scan._effective_sev(unconfirmed) <= 1


def test_ecu_naming():
    assert scan.obd_tx_for(0x7E8) == (0x7E0, False)
    assert scan.obd_tx_for(0x18DAF110) == (0x18DA10F1, True)
    assert scan.obd_tx_for(0x10) == (None, False)
    assert scan.default_name(0x7E0, 0x7E8, False) == "Motor (ECM)"
    assert scan.default_name(0x18DA18F1, 0x18DAF118, True) == "Versnellingsbak (TCM)"
    assert scan.ecu_key(0x18DA28F1, None) == "18da28f1" and scan.ecu_key(None, 0x10) == "obd10"
