"""The bundled Giulia file against a real Giulia: 40 seconds of motorway from a public recording (data/recan_giulia.csv, MIT).

What the engine computer itself answered is not in this recording; the comparison with those answers was done on another public recording
that has no licence to ship (autocan/dbc/SOURCES.md)."""
from pathlib import Path

import pytest

from autocan import dbc
from autocan.sim.broadcast import giorgio_checksum

ROWS = [(float(t), int(i, 16), bytes.fromhex(d)) for t, i, d in
        (line.split(",") for line in (Path(__file__).parent / "data" / "recan_giulia.csv").read_text().splitlines() if not line.startswith("#"))]


@pytest.fixture(scope="module")
def drive():
    db = dbc.load("fca_giorgio")
    out: dict[str, list[float]] = {}
    for _t, i, data in ROWS:
        for k, v in db.decode_message(i, data, decode_choices=False).items():
            out.setdefault(k, []).append(v)
    return out


def test_checksums_of_a_real_car_are_right():
    for i in (0xDE, 0xEE, 0xFC, 0xFE, 0x101, 0x1F7, 0x384):
        mine = [d for _t, n, d in ROWS if n == i]
        assert len(mine) >= 38 and all(giorgio_checksum(i, d) == d[-1] for d in mine), hex(i)


def test_speed_above_128_is_not_cut_off_and_every_wheel_agrees(drive):
    assert max(drive["VEHICLE_SPEED"]) > 155
    for w in ("FL", "FR", "RL", "RR"):
        assert all(abs(a - b) < 4 for a, b in zip(drive[f"WHEEL_SPEED_{w}"], drive["VEHICLE_SPEED"])), w


def test_the_other_values_are_what_a_motorway_drive_looks_like(drive):
    assert 1200 < min(drive["ENGINE_RPM"]) and max(drive["ENGINE_RPM"]) < 4500
    assert all(abs(a) < 20 for a in drive["STEERING_ANGLE"]) and all(abs(a) < 6 for a in drive["LONG_ACCEL"])
    assert all(40 < t < 110 for t in drive["COOLANT_TEMP"]) and all(40 < t < 130 for t in drive["OIL_TEMP"])
    assert all(1 <= p <= 6 for p in drive["OIL_PRESSURE"]) and set(drive["GEAR"]) <= {5, 6, 8, 9}
    assert all(-10 < t < 20 for t in drive["OUTSIDE_TEMP"]) and max(drive["BOOST_PRESSURE"]) < 2600
