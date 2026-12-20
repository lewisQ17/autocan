from __future__ import annotations

import math

from autocan.decode.correlate import REFERENCES, best_match, bins, match_reference, pearson


def wave(n: int, f):
    return [(float(i), float(f(i))) for i in range(n)]


def speed(i):
    return 60 + 50 * math.sin(i / 11) + 8 * math.sin(i / 3)


def test_scale_and_offset_are_recovered():
    raw = wave(120, lambda i: (speed(i) + 5) / 0.0612)
    refs = {"speed": wave(120, speed)}
    m = best_match(raw, refs)
    assert m is not None and m.key == "speed" and not m.tentative
    assert m.scale == pytest_approx(0.0612, rel=0.01)
    assert m.offset == pytest_approx(-5, abs=0.5)
    assert m.confidence > 0.8


def pytest_approx(*a, **k):
    import pytest
    return pytest.approx(*a, **k)


def test_lag_of_obd_polling_is_handled():
    raw = wave(120, lambda i: speed(i + 2))
    m = best_match(raw, {"speed": wave(120, speed)})
    assert m is not None and m.lag != 0


def test_unrelated_wave_is_not_a_match():
    raw = wave(200, lambda i: 100 + 40 * math.sin(i * 0.9) + 10 * math.cos(i * 2.3))
    assert best_match(raw, {"speed": wave(200, speed), "rpm": wave(200, lambda i: speed(i) * 40)}) is None


def test_slow_drift_cannot_prove_speed():
    # two slow ramps correlate on levels; the changes second by second are unrelated noise
    raw = [(float(i), i * 0.5 + (i * 7919 % 13) * 0.05) for i in range(200)]
    ref = [(float(i), 20 + i * 0.3 + (i * 104729 % 17) * 0.05) for i in range(200)]
    assert best_match(raw, {"speed": ref}) is None


def test_coolant_is_at_most_a_tentative_match():
    raw = wave(200, lambda i: i * 2)
    m = best_match(raw, {"coolant_temp": wave(200, lambda i: 20 + i * 0.3)})
    assert m is not None and m.tentative and m.confidence <= 0.5


def test_a_standing_car_says_nothing():
    raw = wave(120, lambda i: i)
    assert best_match(raw, {"speed": wave(120, lambda i: 0.0)}) is None


def test_too_little_data_says_nothing():
    assert best_match(wave(10, speed), {"speed": wave(10, speed)}) is None


def test_constant_field_is_refused():
    assert match_reference(bins(wave(50, lambda i: 7)), bins(wave(50, speed)), REFERENCES["speed"]) is None


def test_pearson_edges():
    assert pearson([1, 2], [1, 2]) is None
    assert pearson([1, 1, 1], [1, 2, 3]) is None
    assert abs(pearson([1, 2, 3], [2, 4, 6]) - 1.0) < 1e-9
