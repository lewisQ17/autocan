"""TuneLogger: sampling a SignalBus into CSV + meta, reading back, safety of ids."""
from __future__ import annotations

import asyncio
import csv
import json

import pytest

from autocan.kb import pids
from autocan.session.derived import DerivedSignals
from autocan.session.signals import SignalBus
from autocan.tune import datalog
from autocan.tune.datalog import COLUMNS, DatalogError, TuneLogger, load_log

T0 = 1_700_000_000.0


def _bus_with(now: float = T0, **vals) -> SignalBus:
    bus = SignalBus()
    for k, v in vals.items():
        bus.publish(k.replace("__", "."), v, t=now)
    return bus


def _logger(tmp_path, bus=None, clock_value=T0) -> TuneLogger:
    box = {"now": clock_value}
    lg = TuneLogger(bus or SignalBus(), home=tmp_path, clock=lambda: box["now"])
    lg._box = box  # type: ignore[attr-defined]
    return lg


def test_columns_use_only_keys_that_exist():
    """Every logged key is a real PID key (kb.pids) or an afgeleid.* value that DerivedSignals publishes."""
    pid_keys = set()
    for d in pids._DEFS.values():
        pid_keys.add(d.key)
        pid_keys.update(f[0] for f in d.fields)
    published = {"afgeleid." + n for n in DerivedSignals.PUBLISHED}
    for col, key, _unit, _label in COLUMNS:
        assert key in pid_keys or key in published, f"{col}: onbekende sleutel {key}"
    assert len({c for c, *_ in COLUMNS}) == len(COLUMNS)


def test_sample_writes_rows_and_leaves_unknown_empty(tmp_path):
    bus = _bus_with(rpm=3000, speed=80, **{"afgeleid__boost_kpa": 55.5}, intake_temp=40)
    lg = _logger(tmp_path, bus)
    lid = lg.start("Eerste test", hz=10, auto=False)
    for i in range(5):
        assert lg.sample(T0 + i * 0.1)
    assert lg.stop() == lid
    log = load_log(lid, tmp_path)
    assert len(log) == 5
    assert log.t == pytest.approx([0.0, 0.1, 0.2, 0.3, 0.4])
    assert log.cols["rpm"] == [3000.0] * 5
    assert log.cols["boost"][0] == 55.5
    assert log.cols["lambda_meas"] == [None] * 5          # never published: unknown, not a guess
    assert log.meta["state"] == "klaar" and log.meta["rows"] == 5
    assert "lambda_meas" in log.meta["missing"] and "rpm" not in log.meta["missing"]
    assert log.meta["coverage"]["rpm"] == 1.0


def test_stale_values_are_not_logged(tmp_path):
    bus = SignalBus()
    bus.publish("rpm", 2500, t=T0)
    lg = _logger(tmp_path, bus)
    lid = lg.start("stale", auto=False)
    lg.sample(T0 + 0.5)
    lg.sample(T0 + 5.0)                                  # older than FRESH_MAX_AGE: unknown again
    lg.stop()
    assert load_log(lid, tmp_path).cols["rpm"] == [2500.0, None]


def test_bool_and_text_values_are_ignored(tmp_path):
    bus = SignalBus()
    bus.publish("rpm", True, t=T0)
    bus.publish("speed", "snel", t=T0)
    lg = _logger(tmp_path, bus)
    lid = lg.start("typen", auto=False)
    lg.sample(T0 + 0.1)
    lg.stop()
    log = load_log(lid, tmp_path)
    assert log.cols["rpm"] == [None] and log.cols["speed"] == [None]


def test_same_instant_is_not_duplicated(tmp_path):
    lg = _logger(tmp_path)
    lg.start("dup", auto=False)
    lg.sample(T0 + 1.0)
    lg.sample(T0 + 1.0)
    lg.sample(T0 + 0.5)                                  # clock going back: ignored
    lid = lg.stop()
    assert len(load_log(lid, tmp_path)) == 1


def test_only_one_active_log_and_validation(tmp_path):
    lg = _logger(tmp_path)
    lg.start("a", auto=False)
    with pytest.raises(DatalogError):
        lg.start("b", auto=False)
    lg.stop()
    for bad_hz in (0, 0.5, 100, float("nan"), "10", None):
        with pytest.raises(DatalogError):
            lg.start("x", hz=bad_hz, auto=False)  # type: ignore[arg-type]
    with pytest.raises(DatalogError):
        lg.start("x", role="baas", auto=False)
    assert lg.stop() is None
    assert lg.sample(T0) is False


def test_unique_ids_for_same_name_and_second(tmp_path):
    lg = _logger(tmp_path)
    ids = []
    for _ in range(3):
        ids.append(lg.start("Zelfde naam!", auto=False))
        lg.stop()
    assert len(set(ids)) == 3
    assert all(datalog.LOG_ID_RE.match(i) for i in ids)
    assert ids[0].endswith("zelfde-naam")


def test_extra_columns_for_manufacturer_dids(tmp_path):
    bus = _bus_with(rpm=2000, **{"fabrikant__egt1": 612.0})
    lg = _logger(tmp_path, bus)
    lid = lg.start("extra", extra={"egt1": "fabrikant.egt1"}, auto=False)
    lg.sample(T0 + 0.1)
    lg.stop()
    log = load_log(lid, tmp_path)
    assert log.cols["egt1"] == [612.0]
    assert log.meta["columns"]["egt1"]["key"] == "fabrikant.egt1"
    for bad in ({"rpm": "x"}, {"Bad Name": "x"}, {"ok": ""}, {"../x": "y"}):
        with pytest.raises(DatalogError):
            lg.start("x", extra=bad, auto=False)
    assert not lg.active


def test_csv_is_plain_and_has_header(tmp_path):
    bus = _bus_with(rpm=2000.25)
    lg = _logger(tmp_path, bus)
    lid = lg.start("plain", auto=False)
    lg.sample(T0 + 0.1)
    lg.stop()
    rows = list(csv.reader(open(tmp_path / "tune" / "logs" / f"{lid}.csv", encoding="utf-8")))
    assert rows[0][0] == "t" and rows[0][1] == "rpm"
    assert rows[1][1] == "2000.25"
    meta = json.loads((tmp_path / "tune" / "logs" / f"{lid}.json").read_text())
    assert len(meta["sha256"]) == 64
    assert any("Niet getest" in n for n in meta["notes_nl"])


def test_list_set_meta_delete(tmp_path):
    lg = _logger(tmp_path)
    a = lg.start("eerste", auto=False)
    lg.sample(T0 + 0.1)
    lg.stop()
    lg._box["now"] = T0 + 100
    b = lg.start("tweede", auto=False)
    lg.stop()
    listing = lg.list_logs()
    assert [m["id"] for m in listing] == [b, a]
    m = lg.set_meta(a, role="stock", note="origineel")
    assert m["role"] == "stock" and lg.load(a).role == "stock"
    with pytest.raises(DatalogError):
        lg.set_meta(a, role="vreemd")
    with pytest.raises(DatalogError):
        lg.set_meta("bestaat-niet", role="stock")
    assert lg.delete(a) is True and lg.delete(a) is False
    assert [m["id"] for m in lg.list_logs()] == [b]


def test_crashed_log_is_reported_as_interrupted(tmp_path):
    lg = _logger(tmp_path)
    lid = lg.start("crash", auto=False)
    lg.sample(T0 + 0.1)
    lg.sample(T0 + 0.2)
    lg._fh.flush()                                       # pretend the process died here: meta still says "bezig"
    other = TuneLogger(SignalBus(), home=tmp_path)
    assert other.list_logs()[0]["state"] == "onderbroken"
    log = other.load(lid)
    assert len(log) == 2 and log.meta["state"] == "onderbroken"
    with pytest.raises(DatalogError):
        lg.delete(lid)                                   # cannot delete the running log
    lg.stop()


def test_torn_last_line_is_skipped(tmp_path):
    lg = _logger(tmp_path, _bus_with(rpm=2000))
    lid = lg.start("torn", auto=False)
    lg.sample(T0 + 0.1)
    lg.stop()
    p = tmp_path / "tune" / "logs" / f"{lid}.csv"
    p.write_text(p.read_text() + "0.5,20", encoding="utf-8")
    assert len(load_log(lid, tmp_path)) == 1


@pytest.mark.parametrize("bad", ["../etc/passwd", "a/b", "", "..", ".hidden", "x" * 200, "a b", None, 5])
def test_unsafe_log_ids_are_refused(tmp_path, bad):
    lg = _logger(tmp_path)
    with pytest.raises(DatalogError):
        load_log(bad, tmp_path)                          # type: ignore[arg-type]
    with pytest.raises(DatalogError):
        lg.delete(bad)                                   # type: ignore[arg-type]
    with pytest.raises(DatalogError):
        lg.set_meta(bad, role="stock")                   # type: ignore[arg-type]


def test_foreign_csv_is_refused(tmp_path):
    d = tmp_path / "tune" / "logs"
    d.mkdir(parents=True)
    (d / "vreemd.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(DatalogError):
        load_log("vreemd", tmp_path)


def test_row_cap_stops_the_log(tmp_path, monkeypatch):
    monkeypatch.setattr(datalog, "MAX_ROWS", 3)
    lg = _logger(tmp_path)
    lid = lg.start("cap", auto=False)
    for i in range(10):
        lg.sample(T0 + i * 0.1)
    assert not lg.active
    log = load_log(lid, tmp_path)
    assert len(log) == 3 and log.meta["state"] == "vol"


def test_status(tmp_path):
    lg = _logger(tmp_path)
    assert lg.status()["active"] is False
    lg.start("s", hz=5, auto=False)
    lg.sample(T0 + 1.0)
    st = lg.status()
    assert st["active"] and st["rows"] == 1 and st["hz"] == 5 and st["name"] == "s"
    lg.stop()


async def test_background_task_samples_and_stops(tmp_path):
    bus = SignalBus()
    lg = TuneLogger(bus, home=tmp_path)                  # real clock
    bus.publish("rpm", 3100)
    lid = lg.start("live", hz=20)
    for _ in range(5):
        bus.publish("rpm", 3100)
        await asyncio.sleep(0.06)
    assert lg.stop() == lid
    await asyncio.sleep(0.05)
    log = load_log(lid, tmp_path)
    assert 3 <= len(log) <= 12
    assert 3100.0 in log.cols["rpm"]
    assert lg._task is None


async def test_start_without_auto_creates_no_task(tmp_path):
    lg = TuneLogger(SignalBus(), home=tmp_path)
    lg.start("manual", auto=False)
    assert lg._task is None
    lg.stop()


def test_meta_role_stock_via_start(tmp_path):
    lg = _logger(tmp_path)
    lid = lg.start("stock-log", role="stock", context={"ecu": "demo"}, auto=False)
    lg.stop()
    log = load_log(lid, tmp_path)
    assert log.role == "stock" and log.meta["context"] == {"ecu": "demo"}
