"""v4.1 AI loop: live read of the running log (cursor, events, snapshot), column choice, notes. Synthetic bus values only."""
from __future__ import annotations

import json

import pytest

from autocan.session.signals import SignalBus
from autocan.tune.datalog import COLUMN_KEYS, LIVE_MAX_ROWS, DatalogError, TuneLogger, load_log

T0 = 1_700_000_000.0


def make(tmp_path):
    box = {"now": T0}
    bus = SignalBus()
    lg = TuneLogger(bus, home=tmp_path, clock=lambda: box["now"])
    return lg, bus, box


def put(bus, t, **vals):
    for k, v in vals.items():
        bus.publish(k.replace("__", "."), v, t=t)


def test_cursor_returns_only_new_rows_with_units(tmp_path):
    lg, bus, _ = make(tmp_path)
    lid = lg.start("live", hz=10, auto=False, columns=["rpm", "boost"])
    for i in range(5):
        t = T0 + i * 0.1
        put(bus, t, rpm=2000 + i, afgeleid__boost_kpa=50.0)
        lg.sample(t)
    r = lg.live_read(0, 3)
    assert r["id"] == lid and r["columns"] == ["rpm", "boost"] and r["units"] == {"rpm": "tpm", "boost": "kPa"}
    assert r["row_format"] == ["t", "rpm", "boost"]
    assert [row[1] for row in r["rows"]] == [2000, 2001, 2002] and r["more"] is True
    r2 = lg.live_read(r["cursor"], 100)
    assert [row[1] for row in r2["rows"]] == [2003, 2004] and r2["more"] is False
    r3 = lg.live_read(r2["cursor"], 100)
    assert r3["rows"] == [] and r3["cursor"] == r2["cursor"]


def test_unknown_stays_null_in_live_rows(tmp_path):
    lg, bus, _ = make(tmp_path)
    lg.start("live", hz=10, auto=False, columns=["rpm", "iat"])
    put(bus, T0, rpm=900)
    lg.sample(T0)
    row = lg.live_read(0)["rows"][0]
    assert row[1] == 900 and row[2] is None
    snap = lg.snapshot()
    assert snap["values"]["iat"]["value"] is None and "iat" in snap["unknown"]
    assert snap["values"]["rpm"]["unit"] == "tpm"


def test_events_wot_start_end_and_knock(tmp_path):
    lg, bus, _ = make(tmp_path)
    lg.start("pull", hz=10, auto=False, columns=["rpm", "pedal", "klop", "retard"])
    t = T0
    for i in range(40):                     # 4 s full throttle
        t = T0 + i * 0.1
        klop = 0.5 if 20 <= i < 23 else 0.0
        put(bus, t, rpm=2500 + i * 50, afgeleid__gaspedaal=100.0, afgeleid__klop_indicatie=klop,
            afgeleid__ontsteking_terugname=3.0 if klop else 0.0)
        lg.sample(t)
    for i in range(40, 52):                 # pedal released
        t = T0 + i * 0.1
        put(bus, t, rpm=3000, afgeleid__gaspedaal=5.0, afgeleid__klop_indicatie=0.0)
        lg.sample(t)
    ev = lg.live_read(0, LIVE_MAX_ROWS)["events"]
    kinds = [e["kind"] for e in ev]
    assert kinds == ["wot_start", "klop_indicatie", "wot_end"], ev
    assert "indirect" in ev[1]["text"] and ev[1]["value"] == 0.5
    assert "3°" in ev[1]["text"] or "3.0°" in ev[1]["text"]
    assert lg.snapshot()["in_wot"] is False
    # an event only comes with a cursor that covers it
    k_seq = ev[1]["seq"]
    assert all(e["kind"] != "klop_indicatie" for e in lg.live_read(k_seq, 600)["events"])


def test_short_pull_is_named_too_short(tmp_path):
    lg, bus, _ = make(tmp_path)
    lg.start("kort", hz=10, auto=False, columns=["rpm", "throttle"])
    for i in range(20):
        t = T0 + i * 0.1
        put(bus, t, rpm=3000, throttle=95.0 if i < 5 else 10.0)
        lg.sample(t)
    ends = [e for e in lg.live_read(0)["events"] if e["kind"] == "wot_end"]
    assert ends and "te kort" in ends[0]["text"]


def test_rows_stay_readable_after_stop_and_new_log_resets(tmp_path):
    lg, bus, _ = make(tmp_path)
    lg.start("a", hz=10, auto=False, columns=["rpm"])
    put(bus, T0, rpm=1000)
    lg.sample(T0)
    lg.stop()
    r = lg.live_read(0)
    assert r["active"] is False and len(r["rows"]) == 1
    lg.start("b", hz=10, auto=False, columns=["rpm"])
    assert lg.live_read(0)["rows"] == []
    # a stale cursor larger than anything seen starts over instead of hiding rows
    put(bus, T0 + 1, rpm=1100)
    lg.sample(T0 + 1)
    assert len(lg.live_read(10_000)["rows"]) == 1


def test_lost_counts_rows_that_left_the_buffer(tmp_path, monkeypatch):
    from autocan.tune import datalog
    lg, bus, _ = make(tmp_path)
    lg.start("lang", hz=20, auto=False, columns=["rpm"])
    lg._live = datalog.deque(maxlen=10)
    for i in range(25):
        put(bus, T0 + i * 0.05, rpm=1000 + i)
        lg.sample(T0 + i * 0.05)
    r = lg.live_read(2)
    assert r["lost"] == 13 and r["rows"][0][1] == 1015


def test_column_choice_and_extra_units(tmp_path):
    lg, bus, _ = make(tmp_path)
    with pytest.raises(DatalogError):
        lg.start("x", columns=["bestaatniet"], auto=False)
    lid = lg.start("x", auto=False, columns=["rpm"], extra={"atf": "mfr.tune_atf"}, extra_units={"atf": "°C"})
    put(bus, T0, rpm=1000, mfr__tune_atf=71.0)
    lg.sample(T0)
    lg.stop()
    log = load_log(lid, tmp_path)
    assert list(log.cols) == ["rpm", "atf"] and log.cols["atf"] == [71.0]
    assert log.meta["columns"]["atf"]["unit"] == "°C"
    assert set(COLUMN_KEYS) >= {"rpm", "boost", "klop"}


def test_annotate_running_and_stored_log(tmp_path):
    lg, bus, _ = make(tmp_path)
    lid = lg.start("n", auto=False, columns=["rpm"])
    note = lg.annotate(lid, 1.5, "derde versnelling, vol gas", "agent:x")
    assert note["t"] == 1.5 and note["author"] == "agent:x"
    lg.stop()
    lg.annotate(lid, 3, "einde")
    meta = json.loads((tmp_path / "tune" / "logs" / f"{lid}.json").read_text())
    assert [n["text"] for n in meta["annotations"]] == ["derde versnelling, vol gas", "einde"]
    with pytest.raises(DatalogError):
        lg.annotate(lid, -1, "x")
    with pytest.raises(DatalogError):
        lg.annotate(lid, 1, "   ")
    with pytest.raises(DatalogError):
        lg.annotate("bestaatniet", 1, "x")
