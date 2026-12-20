"""A-B-A fuel comparison helper and log-to-run conversion."""
from __future__ import annotations

import pytest
from datalog_helpers import make_log

from autocan.tune.datalog import DatalogError, FuelRun, aba_json, compare_aba, fuel_run_from_log


def run(label, km=50.0, litres=3.5, dur=3000.0, ambient=15.0, estimated=False):
    return FuelRun(label, km, litres, dur, km / (dur / 3600.0), ambient, estimated)


def test_clear_difference_beyond_noise():
    r = compare_aba(run("A1", litres=3.50), run("B", litres=3.20), run("A2", litres=3.52))
    assert r.verdict == "lager"
    assert r.delta_pct < -8 and r.noise_pct < 1
    assert "minder" in r.text_nl and r.warnings == []
    assert r.l100_a1 == 7.0 and r.l100_b == 6.4


def test_higher_use_is_reported_as_higher():
    r = compare_aba(run("A1"), run("B", litres=3.9), run("A2"))
    assert r.verdict == "hoger" and "meer" in r.text_nl


def test_small_difference_is_noise():
    r = compare_aba(run("A1", litres=3.50), run("B", litres=3.46), run("A2", litres=3.52))
    assert r.verdict == "niet_te_onderscheiden"
    assert "geen verbruiksverschil aangetoond" in r.text_nl


def test_difference_must_beat_the_noise_between_the_two_a_runs():
    # A runs differ 8 %: a 5 % gain by B is inside that noise
    r = compare_aba(run("A1", litres=3.4), run("B", litres=3.3), run("A2", litres=3.68))
    assert r.noise_pct > 7
    assert r.verdict == "niet_te_onderscheiden"


def test_min_effect_is_configurable():
    a, b, c = run("A1"), run("B", litres=3.45), run("A2")
    assert compare_aba(a, b, c).verdict == "niet_te_onderscheiden"
    assert compare_aba(a, b, c, min_effect_pct=0.5).verdict == "lager"


def test_different_route_is_unreliable():
    r = compare_aba(run("A1"), run("B", km=30.0, litres=2.0), run("A2"))
    assert r.verdict == "onbetrouwbaar" and "route" in r.text_nl


def test_moderate_distance_difference_warns_but_compares():
    r = compare_aba(run("A1"), run("B", km=44.0, litres=3.0), run("A2"))
    assert r.verdict != "onbetrouwbaar" and any("afstand" in w for w in r.warnings)


def test_ambient_and_speed_warnings():
    r = compare_aba(run("A1", ambient=5.0), run("B", ambient=22.0, dur=2000.0), run("A2", ambient=6.0))
    assert any("buitentemperatuur" in w for w in r.warnings)
    assert any("snelheid" in w for w in r.warnings)


def test_estimated_fuel_carries_a_warning():
    r = compare_aba(run("A1", estimated=True), run("B", litres=3.0, estimated=True), run("A2", estimated=True))
    assert any("OBD-schatting" in w for w in r.warnings) and "lambda 1" in r.text_nl


@pytest.mark.parametrize("bad", [dict(litres=0.0), dict(km=0.0), dict(litres=-1.0)])
def test_invalid_run_is_unreliable(bad):
    r = compare_aba(run("A1"), run("B", **bad), run("A2"))
    assert r.verdict == "onbetrouwbaar" and r.delta_pct is None


def test_json_safe():
    import json
    json.dumps(aba_json(compare_aba(run("A1"), run("B", litres=3.0), run("A2"))))


# ---- from logs ----
def _const_log(name, speed=72.0, secs=600.0, fuel_lh=None, hz=2.0):
    n = int(secs * hz)
    cols = {"speed": [speed] * n}
    if fuel_lh is not None:
        cols["fuel_lh"] = [fuel_lh] * n
    return make_log_like(name, [i / hz for i in range(n)], cols)


def make_log_like(name, t, cols):
    from autocan.tune.datalog import Log
    return Log.from_columns(t, cols, name=name)


def test_distance_from_speed_and_tank_litres():
    r = fuel_run_from_log(_const_log("A"), fuel_l=0.9)
    assert r.distance_km == pytest.approx(72.0 * 600 / 3600, rel=0.01)       # 12 km
    assert r.l100 == pytest.approx(7.5, rel=0.02) and not r.estimated
    assert r.avg_speed_kmh == pytest.approx(72.0, rel=0.02)


def test_fuel_estimate_from_log_is_marked_estimated():
    r = fuel_run_from_log(_const_log("A", fuel_lh=5.4))
    assert r.estimated and r.fuel_l == pytest.approx(5.4 * 600 / 3600, rel=0.01)


def test_missing_data_raises_dutch_errors():
    with pytest.raises(DatalogError, match="afstand"):
        fuel_run_from_log(make_log_like("x", [0.0, 1.0, 2.0], {"rpm": [1.0, 1.0, 1.0]}), fuel_l=1.0)
    with pytest.raises(DatalogError, match="brandstof"):
        fuel_run_from_log(_const_log("A"))


def test_gaps_in_log_do_not_add_distance():
    log = make_log_like("g", [0.0, 1.0, 100.0, 101.0], {"speed": [36.0, 36.0, 36.0, 36.0]})
    r = fuel_run_from_log(log, fuel_l=1.0)
    assert r.distance_km == pytest.approx(0.02, abs=0.001)                  # two 1 s steps at 10 m/s; the 99 s hole counts as nothing


def test_distance_override():
    assert fuel_run_from_log(_const_log("A"), fuel_l=1.0, distance_km=20.0).distance_km == 20.0
