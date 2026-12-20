"""End to end: signals on a bus (with DerivedSignals) -> TuneLogger -> CSV -> load -> detect_wot -> analyse."""
from __future__ import annotations

from datalog_helpers import Style, make_log

from autocan.session.derived import DerivedSignals
from autocan.session.signals import SignalBus
from autocan.tune.datalog import BASIS_REL, TuneLogger, analyse, detect_wot

T0 = 1_700_000_000.0
# synthetic column -> real bus key, published by this test the way the live poller would
KEYS = {"rpm": "rpm", "speed": "speed", "load": "engine_load", "throttle": "throttle", "iat": "intake_temp",
        "ambient": "ambient_temp", "lambda_meas": "lambda_s1", "ltft": "ltft_b1", "advance": "timing_advance",
        "coolant": "coolant_temp", "oil": "oil_temp", "torque": "torque_actual"}


def _record(tmp_path, src, name, role=""):
    bus = SignalBus()
    d = DerivedSignals(bus)
    d.start()
    lg = TuneLogger(bus, home=tmp_path, clock=lambda: T0)
    lid = lg.start(name, hz=10, role=role, auto=False)
    for i, t in enumerate(src.t):
        now = T0 + t
        bus.publish("baro", 100.0, t=now)
        bus.publish("map", 100.0 + (src.cols["boost"][i] or 0.0), t=now)
        for col, key in KEYS.items():
            v = src.cols[col][i]
            if v is not None:
                bus.publish(key, v, t=now)
        p = src.cols["pedal"][i]
        bus.publish("pedal_d", p, t=now)
        lg.sample(now)
    lg.stop()
    d.stop()
    return lg.load(lid)


def test_recorded_stream_round_trips_and_is_judged(tmp_path):
    stock = _record(tmp_path, make_log("src-stock", style=Style()), "stock", role="stock")
    assert stock.col("boost") is not None                    # afgeleid.boost_kpa came through DerivedSignals
    assert stock.col("pedal") is not None                    # afgeleid.gaspedaal too
    assert len(detect_wot(stock)) == 2
    lean = _record(tmp_path, make_log("src-lean", style=Style(lam=0.95)), "lean")
    h = analyse(lean, stock)
    assert h.wot_windows == 2
    assert h.verdict == "stop"
    assert any(f.basis == BASIS_REL and f.signal == "lambda_meas" and f.level == "stop" for f in h.findings)
    same = _record(tmp_path, make_log("src-same", style=Style()), "same")
    h2 = analyse(same, stock)
    assert h2.verdict == "goed", [f.text for f in h2.findings]
    assert all(f.level != "stop" for f in h2.findings)
