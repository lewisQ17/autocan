"""Drive cycle physics, broadcast traffic encoding (DBC, counters, checksums) and the bundled DBC helpers."""
from __future__ import annotations

import asyncio

import cantools
import pytest

from autocan import dbc
from autocan.sim import VirtualCar
from autocan.sim.broadcast import Broadcast, giorgio_checksum
from autocan.sim.drive import DriveCycle


def run_cycle(seconds: float, dt: float = 0.05) -> tuple[DriveCycle, list]:
    d = DriveCycle(seed=1)
    states = []
    for _ in range(int(seconds / dt)):
        d.step(dt)
        states.append(d.state.snapshot())
    return d, states


def test_engine_warms_up_in_about_three_minutes():
    d, states = run_cycle(240)
    by_t = {round(s.t): s for s in states}
    assert by_t[2].coolant_c == pytest.approx(20.0, abs=0.5)
    assert 40 < by_t[60].coolant_c < 80
    first_hot = next(s.t for s in states if s.coolant_c >= 85)
    assert 120 <= first_hot <= 240
    assert 87 <= d.state.coolant_c <= 92


def test_battery_fuel_speed_and_phases():
    d, states = run_cycle(150)
    assert states[10].battery_v == pytest.approx(12.4, abs=0.1)          # contact, engine off
    running = [s for s in states if s.engine_running and s.run_time_s > 5]
    assert all(13.9 <= s.battery_v <= 14.4 for s in running)
    assert states[-1].fuel_level_pct < states[0].fuel_level_pct
    assert max(s.speed_kmh for s in states) > 100
    assert {"contact", "idle", "accelerate", "cruise", "brake", "stand"} <= {s.phase for s in states}
    stopped_after_brake = [s for s in states if s.phase == "stand"]
    assert stopped_after_brake and all(s.speed_kmh < 1 for s in stopped_after_brake)
    assert 700 < min(s.rpm for s in running) and max(s.rpm for s in running) < 5000
    assert any(s.turn_left for s in states)
    assert max(abs(s.steering_deg) for s in states) > 5


def test_dt_is_clamped():
    d = DriveCycle()
    d.step(100.0)
    assert d.state.t == pytest.approx(1.0)


def test_giorgio_checksum_vectors():
    # opendbc/can/tests/test_checksums.py (verified frames). The third EPS_3 sample (7b f0 02 6e) is left out:
    # it does not satisfy the documented algorithm and opendbc's parser test does not detect that.
    vectors = {0xDE: ["175197cc00df", "175197c901a3", "175197cc02e5"],
               0x106: ["7c4357600000a1", "7c6358e00001d5", "7c6358e00002f2"],
               0x122: ["7b3000f8", "7b100190"],
               0xFE: ["7e38007d10318032", "7e38007d1031812f", "7e38007d20318220"]}
    for addr, frames in vectors.items():
        for hexdata in frames:
            data = bytes.fromhex(hexdata)
            assert giorgio_checksum(addr, data) == data[-1], (hex(addr), hexdata)


def test_dbc_bundle():
    names = {d["name"] for d in dbc.available()}
    assert {"fca_giorgio", "obd2_responses", "autocan_giulia_body_sim"} <= names
    for name in names:
        db = dbc.load(name)
        assert db.messages
    assert dbc.path("fca_giorgio").name == "fca_giorgio.dbc"
    with pytest.raises(KeyError):
        dbc.path("bestaat_niet")
    obd = dbc.load("obd2_responses")
    assert obd.decode_message(0x7E8, bytes.fromhex("04410C1AF8AAAAAA"))["ENGINE_RPM"] == 1726.0
    giorgio = dbc.load("fca_giorgio")
    assert giorgio.get_message_by_name("CAM_UNKNOWN_6").is_extended_frame


def test_broadcast_frames_decode_and_carry_drive_values():
    car = VirtualCar(broadcast=False)
    for _ in range(int(40 / 0.05)):         # into the accelerate phase
        car.drive.step(0.05)
    b = Broadcast(car)
    frames = b.snapshot()
    giorgio = dbc.load("fca_giorgio")
    body = dbc.load("autocan_giulia_body_sim")
    ids0 = {f.arb_id for f in frames if f.bus == 0}
    assert len(ids0) == len(giorgio.messages)
    assert any(f.bus == 1 for f in frames)
    by_id = {(f.bus, f.arb_id): f for f in frames}
    eng = giorgio.decode_message(0xFC, by_id[(0, 0xFC)].data)
    assert eng["ENGINE_RPM"] == pytest.approx(car.state.rpm, abs=1.0)
    spd = giorgio.decode_message(0x101, by_id[(0, 0x101)].data)["VEHICLE_SPEED"]
    assert spd == pytest.approx(car.state.speed_kmh / 3.6, abs=0.05)
    for name in ("EPS_1", "ABS_1", "ABS_2", "ENGINE_1", "EPS_2", "EPS_3"):
        msg = giorgio.get_message_by_name(name)
        data = by_id[(0, msg.frame_id)].data
        assert giorgio_checksum(msg.frame_id, data) == data[-1]
    ipc = body.decode_message(0x3E8, by_id[(1, 0x3E8)].data)
    assert ipc["ODOMETER"] == pytest.approx(car.state.odometer_km, abs=0.1)
    ext = [f for f in frames if f.extended]
    assert ext and ext[0].arb_id == 0x1E36001E


def test_broadcast_counters_roll_and_some_bytes_change():
    car = VirtualCar(broadcast=False)
    b = Broadcast(car)
    msg = dbc.load("fca_giorgio").get_message_by_name("ENGINE_1")
    item = next(i for i in b.items if i.message is msg)
    counters = []
    for _ in range(20):
        car.drive.step(0.5)
        f = b.encode(item, car.state.t)
        counters.append(msg.decode(f.data)["COUNTER"])
    assert counters[:17] == [k % 16 for k in range(17)]
    first = {(f.bus, f.arb_id): f.data for f in b.snapshot()}
    for _ in range(100):
        car.drive.step(0.2)
    second = {(f.bus, f.arb_id): f.data for f in b.snapshot()}
    changed = [k for k in first if first[k] != second[k]]
    static = [k for k in first if first[k] == second[k]]
    assert len(changed) > 10 and static


async def test_traffic_rates_and_stop():
    car = VirtualCar(buses=3)
    got = []
    car.attach(got.append)
    await car.start()
    await asyncio.sleep(1.2)
    await car.stop()
    n = len(got)
    assert 300 < n < 2000
    assert {f.bus for f in got} == {0, 1, 2}
    eps = [f for f in got if f.arb_id == 0xDE]
    assert 35 <= len(eps) <= 70                    # 50 Hz
    await asyncio.sleep(0.2)
    assert len(got) == n, "no frames after stop()"


async def test_one_bus_car_only_bus0():
    car = VirtualCar(buses=1)
    got = []
    car.attach(got.append)
    await car.start()
    await asyncio.sleep(0.3)
    await car.stop()
    assert got and {f.bus for f in got} == {0}


async def test_broken_consumer_does_not_stop_car():
    car = VirtualCar()
    calls = []

    def bad(frame):
        calls.append(frame)
        raise RuntimeError("boem")

    car.attach(bad)
    await car.start()
    await asyncio.sleep(0.3)
    n = len(calls)
    await asyncio.sleep(0.3)
    await car.stop()
    assert n > 10 and len(calls) > n
    assert car.running is False


def test_cantools_strict_load_of_bundled_giorgio():
    cantools.database.load_file(str(dbc.path("fca_giorgio")), strict=True)
