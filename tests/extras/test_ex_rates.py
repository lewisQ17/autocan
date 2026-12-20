import pytest

from autocan.extras import rates
from autocan.session.signals import SignalBus


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def test_rate_per_channel_stale_and_unknown():
    bus, clk = SignalBus(), Clock()
    rt = rates.RateTracker(bus, clk)
    rt.start()
    for i in range(21):                                         # 10 Hz for 2 s
        bus.publish("speed", 50 + i, "km/u", "obd", "Snelheid", t=clk.t - 2.0 + i * 0.1)
    bus.publish("coolant_temp", 90, "°C", "obd", "Koelvloeistof", t=clk.t - 3)
    bus.publish("rpm", 2000, "tpm", "obd", "Toeren", t=clk.t)               # one sample only: no rate can be known
    rep = {c["key"]: c for c in rt.report()["channels"]}
    assert rep["speed"]["hz"] == pytest.approx(10.0, rel=0.02) and rep["speed"]["quiet"] is False
    assert rep["rpm"]["hz"] is None and rep["coolant_temp"]["hz"] is None
    clk.t += 10                                                  # everything goes quiet: no stale number is shown
    rep = {c["key"]: c for c in rt.report()["channels"]}
    assert rep["speed"]["hz"] is None and rep["speed"]["quiet"] is True
    assert rt.report()["total_hz"] is None
    rt.stop()
    bus.publish("new", 1, "", "obd", "x", t=clk.t)
    assert "new" not in {c["key"] for c in rt.report()["channels"]}          # stopped means unsubscribed


def test_same_instant_counts_once_and_prefix_filter():
    bus, clk = SignalBus(), Clock()
    rt = rates.RateTracker(bus, clk)
    rt.start()
    for _ in range(3):
        bus.publish("speed", 1, "", "obd", "s", t=clk.t)
    assert len(rt._t["speed"]) == 1
    bus.publish("dbc.X.Y", 1, "", "dbc", "d", t=clk.t)
    assert [c["key"] for c in rt.report(prefix="dbc.")["channels"]] == ["dbc.X.Y"]


def test_key_cap_protects_memory():
    bus, clk = SignalBus(), Clock()
    rt = rates.RateTracker(bus, clk)
    rt.start()
    for i in range(rates.MAX_KEYS + 50):
        bus.publish(f"k{i}", 1, "", "dbc", "x", t=clk.t)
    assert len(rt._t) == rates.MAX_KEYS


def test_hints_group_fast_and_rotate_slow():
    h = rates.batching_hints([0x0D, 0x0C, 0x05, 0x0F, 0x2F, 0x5C, 0x46, 0x42, 0x06], fast=[0x0D, 0x0C], round_ms=400,
                             adapter={"transport": "bluetooth", "extra": {"chip": "ELM327", "clone": True}})
    assert h["plan"]["fast"] == [0x0D, 0x0C] and len(h["plan"]["slow"]) == 7
    assert h["plan"]["requests_per_round"] == 2 and h["plan"]["slow_rounds"] == 2
    assert h["expected_hz"]["fast"] == pytest.approx(2.5) and h["expected_hz"]["slow"] == pytest.approx(1.25)
    ids = {s["id"] for s in h["suggestions"]}
    assert {"rouleer", "bt_batch", "kloon", "elm_timing", "elm_antwoorden", "traag"} <= ids
    unv = [s for s in h["suggestions"] if s["id"] in ("bt_batch", "kloon", "elm_timing")]
    assert unv and all(s["verified"] is False and s["source"] for s in unv)        # anecdotes are labelled as such


def test_hints_stn_and_interval_and_empty():
    h = rates.batching_hints([0x0D], adapter={"transport": "tcp", "extra": {"chip": "STN", "stn": "STN2255"}}, round_ms=100, interval_ms=20)
    assert {"stn_groepen", "interval"} <= {s["id"] for s in h["suggestions"]}
    e = rates.batching_hints([])
    assert e["plan"]["requests_per_round"] == 0 and e["expected_hz"] == {"fast": None, "slow": None}


def test_feature_rate_verdict():
    assert rates.feature_rate_ok("dyno", 10) == "goed" and rates.feature_rate_ok("dyno", 3) == "beperkt"
    assert rates.feature_rate_ok("dyno", None) == "onbekend" and rates.feature_rate_ok("onbekend", 5) == "onbekend"
