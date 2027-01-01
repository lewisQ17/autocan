"""Periodic broadcast traffic of the virtual Giulia, encoded with cantools from the bundled DBC files.

Bus 0: the Giorgio powertrain/chassis messages of opendbc's fca_giorgio.dbc, signals driven by the drive cycle
where the names match (speed, rpm, steering, pedal, brake, yaw ...), rolling 4-bit counters and the Giorgio
CRC-8 checksum. Unknown signals get plausible values: most static, some slowly changing, so the monitor's
"changed bits" view has something to show.
Bus 1: a small made-up comfort bus (autocan_giulia_body_sim.dbc), incl. the mirror switch, seat heating (rolling
counter + checksum) and drive-mode knob that react to frames sent to the car (see body.py). Bus 2: one heartbeat frame.
With a simulated Security Gateway in front (car.sgw == "present") none of this is transmitted.
Another car than the Giulia (golf, corolla, focus, ev, x29) sends every message of the opendbc file its profile names, on bus 0,
with the signals of carsignals.py driven by the drive cycle; the car "oude" sends nothing at all (profile.broadcast is False).

Cycle times are not in the DBC; the values below are estimates (10-100 Hz for chassis data, slower for
body/camera), scaled down a bit to keep CPU use of the simulator low.
"""
from __future__ import annotations

import asyncio
import heapq
import logging
import math
import random

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Callable

from .. import dbc
from ..core.model import CanFrame
from .carsignals import CHECKSUM_RE, COUNTER_RE

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar
    from .drive import DriveState

log = logging.getLogger("autocan.sim.broadcast")

# CRC-8 SAE J1850 (poly 0x1D, init 0) with a per-message final XOR.
# Source: opendbc/car/chrysler/chryslercan.py::fca_giorgio_checksum (commit a894cc9e era) and its test vectors
# in opendbc/can/tests/test_checksums.py.
_CRC8_J1850 = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = ((_c << 1) ^ 0x1D) & 0xFF if _c & 0x80 else (_c << 1) & 0xFF
    _CRC8_J1850.append(_c)
_FINAL_XOR = {0xDE: 0x10, 0x106: 0xF6, 0x122: 0xF1}


def giorgio_checksum(address: int, data: bytes) -> int:
    """Checksum byte for the last byte of a Giorgio message (computed over all bytes before it)."""
    crc = 0
    for b in data[:-1]:
        crc = _CRC8_J1850[crc ^ b]
    return crc ^ _FINAL_XOR.get(address, 0x0A)


GIORGIO_PERIOD_MS = {
    "EPS_1": 20, "ABS_1": 20, "ABS_2": 20, "ENGINE_1": 20, "EPS_2": 20, "EPS_3": 20,
    "ABS_3": 40, "ABS_6": 40, "ABS_4": 40, "ABS_7": 40, "ABS_5": 40, "NEW_MSG_AB": 40, "NEW_MSG_11A": 40,
    "NEW_MSG_11C": 40, "GEARBOX_1": 40, "LKA_COMMAND": 40,
    "LKA_HUD_2": 500, "NEW_MSG_749": 500, "CAM_UNKNOWN_6": 1000,
}
DEFAULT_PERIOD_MS = 100
COUNTER_NAMES = ("COUNTER", "XCOUNTER")
CHECKSUM_NAMES = ("CHECKSUM", "XCHECKSUM")
TRACK_HALF_M = 0.78


def _giorgio_values(name: str, st: "DriveState") -> dict[str, float]:   # noqa: C901 - a plain table
    v = st.speed_kmh / 3.6
    kmh = st.speed_kmh
    moving = 1 if v > 0.2 else 0
    if name == "EPS_1":
        return {"STEERING_ANGLE": st.steering_deg, "STEERING_RATE": st.steering_rate}
    if name == "ABS_1":
        d = st.yaw_rate * TRACK_HALF_M * 3.6
        return {"WHEEL_SPEED_FL": max(0.0, kmh - d), "WHEEL_SPEED_FR": max(0.0, kmh + d),
                "WHEEL_SPEED_RL": max(0.0, kmh - d * 0.97), "WHEEL_SPEED_RR": max(0.0, kmh + d * 0.97)}
    if name == "ABS_2":
        return {"LONG_ACCEL": st.accel_ms2, "LATERAL_ACCEL": st.lat_accel, "YAW_RATE": st.yaw_rate}
    if name == "ABS_7":
        return {"LONG_ACCEL_RAW": st.accel_ms2 * 1.02, "LATERAL_ACCEL_RAW": st.lat_accel * 1.02,
                "YAW_RATE_RAW": st.yaw_rate}
    if name == "ENGINE_1":
        return {"ENGINE_RPM": st.rpm, "ACCEL_PEDAL": st.pedal_pct, "REVERSE": 1 if st.reverse else 0}
    if name == "ABS_3":
        return {"BRAKE_PEDAL_SWITCH": 1 if st.brake_pct > 5 else 0,
                "BRAKE_PRESSURE_THRESHOLD": 1 if st.brake_bar > 10 else 0}
    if name == "ABS_6":
        return {"VEHICLE_SPEED": kmh, "BRAKE_PRESSURE_1": st.brake_bar * 12, "BRAKE_PRESSURE_2": st.brake_bar * 20,
                "MAYBE_ACC_BRAKE": 0}
    if name == "ABS_4":
        return {"BRAKE_PRESSURE": st.brake_bar * 1.5}
    if name == "ABS_5":
        pulses = int(st.wheel_pulses)
        return {"WHEEL_IMPULSE_FL": pulses % 256, "WHEEL_IMPULSE_FR": (pulses + 3) % 256,
                "WHEEL_IMPULSE_RL": (pulses + 7) % 256, "WHEEL_IMPULSE_RR": (pulses + 11) % 256,
                "ACTIVE_FL": moving, "ACTIVE_FR": moving, "ACTIVE_RL": moving, "ACTIVE_RR": moving,
                "FORWARD_1": 0 if st.reverse else moving, "FORWARD_2": 0 if st.reverse else moving,
                "REVERSE_1": moving if st.reverse else 0, "REVERSE_2": moving if st.reverse else 0}
    if name == "EPS_2":
        return {"DRIVER_TORQUE": st.steering_rate * 1.5, "UNKNOWN_TORQUE": st.steering_rate * 3.0,
                "LKA_STATUS": 0, "LKA_FAULT": 0, "UNKNOWN_STATUS": 1 if st.engine_running else 0}
    if name == "EPS_3":
        return {"EPS_TORQUE": st.steering_rate * 4.0}
    if name == "ENGINE_2":
        return {"COOLANT_TEMP": st.coolant_c}
    if name == "ENGINE_3":                          # the code the car sends: 7 is reverse, 7th and 8th gear are 8 and 9, 15 is P
        gear = 7 if st.reverse else {7: 8, 8: 9}.get(st.gear, st.gear) if st.gear else 0 if moving else 15
        return {"GEAR": gear, "GEAR_TARGET": 15, "BOOST_PRESSURE": max(0.0, st.map_kpa - st.baro_kpa) * 10}
    if name == "ENGINE_4":
        return {"ENGINE_LOAD": st.load_pct, "PEDAL_SENSOR": 20 + st.pedal_pct * 0.7}      # about 20 released, 90 with the kickdown switch
    if name == "ENGINE_5":
        return {"INTAKE_AIR_TEMP": st.iat_c}
    if name == "ENGINE_6":
        return {"OIL_TEMP": st.oil_c, "OIL_PRESSURE": 1.4 + st.rpm / 3000 if st.engine_running else 0}
    if name == "GEARBOX_1":
        return {"TURBINE_SPEED": st.rpm * 0.98 if moving else st.rpm * 0.9}
    if name == "PARK_BRAKE":
        return {"PARK_BRAKE_ON": 0 if moving else 1}
    if name == "DRIVE_MODE":
        return {"DNA_MODE": {0: 4, 1: 0, 2: 2}.get(st.drive_mode, 0), "OUTSIDE_TEMP": st.ambient_c}
    if name == "DAMPING":
        return {"DAMPING_MODE": 2 if st.drive_mode == 2 else 0, "NEW_SIGNAL_1": 1 if st.engine_running else 0}
    if name == "NEW_MSG_11A":
        return {"NEW_SIGNAL_1": st.yaw_rate * 120.0 if v > 2.0 else 0.0}
    if name == "ACC_1":
        return {"HUD_SPEED": st.cruise_set_kmh if st.cruise_active else 0,
                "TARGET_SPEED": st.cruise_set_kmh / 3.6 if st.cruise_active else 0,
                "CRUISE_STATUS": 2 if st.cruise_active else 1, "MAYBE_TJA": 0}
    if name == "BCM_1":
        return {"LEFT_TURN_STALK": 1 if st.turn_left else 0, "RIGHT_TURN_STALK": 1 if st.turn_right else 0,
                "LEFT_TURN_LAMP": 1 if st.turn_left and st.t % 0.7 < 0.35 else 0, "RIGHT_TURN_LAMP": 1 if st.turn_right and st.t % 0.7 < 0.35 else 0}
    if name == "NEW_MSG_F1":
        return {"MAYBE_VOLTAGE": st.battery_v}
    if name == "LKA_COMMAND":
        return {"LKA_TORQUE": 0, "LKA_ACTIVE": 0, "HAPTIC_WARN_1": 0, "HAPTIC_WARN_2": 0}
    return {}


def _body_values(name: str, st: "DriveState") -> dict[str, float]:
    if name == "BODY_LIGHTS_SIM":
        return {"LOW_BEAM": 1, "HIGH_BEAM": 0, "PARK_LIGHTS": 1, "FOG_REAR": 0,
                "TURN_LEFT": 1 if st.turn_left else 0, "TURN_RIGHT": 1 if st.turn_right else 0,
                "REVERSE_LIGHT": 1 if st.reverse else 0, "LIGHT_SENSOR": 650 + 120 * math.sin(st.t * 0.05)}
    if name == "BODY_DOORS_SIM":
        return {"DOOR_FL": 0, "DOOR_FR": 0, "DOOR_RL": 0, "DOOR_RR": 0, "TRUNK": 0, "HOOD": 0,
                "LOCKED": 1 if st.odometer_km > 0 and (st.speed_kmh > 15 or st.trip_km > 0.05) else 0,
                "SEATBELT_DRIVER": 1, "IGNITION": 3 if st.phase == "contact" and st.rpm > 100 else 2}
    if name == "CLIMATE_SIM":
        cabin = min(21.0, st.ambient_c + (st.coolant_c - 20.0) * 0.08)
        return {"CABIN_TEMP": cabin, "SET_TEMP": 21.0, "AMBIENT_TEMP": st.ambient_c, "FAN_LEVEL": 3,
                "AC_ON": 1, "RECIRC": 0}
    if name == "IPC_INFO_SIM":
        litres = st.fuel_level_pct / 100.0 * 52.0
        return {"ODOMETER": st.odometer_km, "FUEL_LEVEL": st.fuel_level_pct, "RANGE": litres / 7.4 * 100.0,
                "OUTSIDE_TEMP": st.ambient_c}
    if name == "CLOCK_SIM":
        now = datetime.now()
        return {"SECOND": now.second, "MINUTE": now.minute, "HOUR": now.hour, "DAY": now.day,
                "MONTH": now.month, "YEAR": now.year}
    return {}


@dataclass
class _Sig:
    name: str
    lo: float
    hi: float
    kind: str = "static"       # "static" | "wave"
    base: float = 0.0
    amp: float = 0.0
    freq: float = 0.0


@dataclass
class _Item:
    bus: int
    message: object                      # cantools Message
    period: float
    values: Callable[[str, "DriveState"], dict[str, float]]
    sigs: dict[str, _Sig] = field(default_factory=dict)
    mux_name: str | None = None
    mux_branches: dict[int, list[str]] = field(default_factory=dict)
    counter_sig: str | None = None
    checksum: bool = False
    counter: int = 0
    mux_idx: int = 0
    static_bytes: bytes | None = None
    failed: bool = False
    tree: list | None = None             # other cars: the signal tree, walked for multiplexed messages (all levels)
    xor_sig: str | None = None           # other cars: a checksum field filled with the XOR of the other bytes (not the real algorithm)
    xor_bits: int = 0


def _phys_limits(sig) -> tuple[float, float]:
    n = sig.length
    if sig.is_signed:
        rlo, rhi = -(1 << (n - 1)), (1 << (n - 1)) - 1
    else:
        rlo, rhi = 0, (1 << n) - 1
    a, b = rlo * sig.scale + sig.offset, rhi * sig.scale + sig.offset
    return min(a, b), max(a, b)


class Broadcast:
    """Builds the periodic frame list and runs the transmit schedule."""

    def __init__(self, car: "VirtualCar", seed: int = 1):
        self.car = car
        self._rng = random.Random(seed * 7919 + 17)
        self.items: list[_Item] = []
        self.frames_sent = 0
        if car.profile.name == "giulia":
            giorgio = dbc.load("fca_giorgio")
            for msg in giorgio.messages:
                period = GIORGIO_PERIOD_MS.get(msg.name, DEFAULT_PERIOD_MS) / 1000.0
                self.items.append(self._make_item(0, msg, period, _giorgio_values))
            if car.buses >= 2:
                body = dbc.load("autocan_giulia_body_sim")
                for msg in body.messages:
                    period = (msg.cycle_time or 500) / 1000.0
                    self.items.append(self._make_item(1, msg, period, self._body_values))
        else:
            from . import carsignals
            mapper = carsignals.Mapper(car.profile.dbc or "", car.profile.tune)
            for msg in (carsignals.load_dbc(car.profile.dbc).messages if car.profile.dbc else []):
                self.items.append(self._make_item(0, msg, mapper.period(msg.name), mapper.values, generic=True))
        self._heartbeat = car.buses >= 3 and car.profile.name == "giulia"
        self._hb_counter = 0
        # v3: extra SYN_* messages with an exact truth table (variety.py); only when the car was built with variety
        self.synth = None
        if getattr(car, "variety_enabled", False):
            from .variety import VarietyTraffic
            self.synth = VarietyTraffic(car, seed)

    def _body_values(self, name: str, st: "DriveState") -> dict[str, float]:
        vals = _body_values(name, st)
        vals.update(self.car.body.values(name))
        return vals

    def _make_item(self, bus: int, msg, period: float, values, generic: bool = False) -> _Item:
        item = _Item(bus=bus, message=msg, period=period, values=values)
        counter_names = COUNTER_NAMES if not generic else ()
        checksum_names = CHECKSUM_NAMES if not generic else ()
        if not msg.signals:
            item.static_bytes = bytes(self._rng.randrange(256) for _ in range(msg.length))
            return item
        known = values(msg.name, self.car.state)
        for sig in msg.signals:
            lo, hi = _phys_limits(sig)
            s = _Sig(sig.name, lo, hi)
            if sig.name in counter_names or (generic and COUNTER_RE.search(sig.name)):
                item.counter_sig = sig.name
            elif generic and CHECKSUM_RE.search(sig.name):
                item.xor_sig, item.xor_bits = sig.name, sig.length
            elif sig.name in checksum_names:
                item.checksum = True
            elif sig.is_multiplexer:
                item.mux_name = sig.name
            elif sig.name not in known:
                raw_max = (1 << min(sig.length, 16)) - 1
                raw = self._rng.randrange(raw_max + 1) if sig.length > 1 else self._rng.randrange(2)
                s.base = raw * sig.scale + sig.offset
                if sig.length >= 4 and self._rng.random() < 0.3:
                    s.kind = "wave"
                    s.amp = (hi - lo) * self._rng.uniform(0.02, 0.15)
                    s.freq = self._rng.uniform(0.05, 0.6)
            item.sigs[sig.name] = s
        if item.mux_name:
            tree = msg.signal_tree
            for node in tree:
                if isinstance(node, dict) and item.mux_name in node:
                    item.mux_branches = {k: list(v) for k, v in node[item.mux_name].items()}
            if generic:
                item.tree = tree
        return item

    @classmethod
    def _walk(cls, nodes, step: int, vals: dict, names: list) -> None:
        """Plain signals of a multiplexed message plus the signals of one branch per multiplexer (a different one each round)."""
        for node in nodes:
            if isinstance(node, dict):
                for mux_name, branches in node.items():
                    keys = sorted(branches)
                    k = keys[step % len(keys)]
                    vals[mux_name] = k
                    cls._walk(branches[k], step, vals, names)
            else:
                names.append(node)

    # ---- encoding -------------------------------------------------------------------------------
    def encode(self, item: _Item, t: float) -> CanFrame | None:
        msg = item.message
        ext = bool(msg.is_extended_frame)
        if item.static_bytes is not None:
            return CanFrame(arb_id=msg.frame_id, data=item.static_bytes, bus=item.bus, extended=ext)
        st = self.car.state
        known = item.values(msg.name, st)
        names: list[str]
        vals: dict[str, float] = {}
        if item.tree is not None:
            names = []
            self._walk(item.tree, item.mux_idx, vals, names)
            item.mux_idx += 1
        elif item.mux_name and item.mux_branches:
            keys = sorted(item.mux_branches)
            mux_val = keys[item.mux_idx % len(keys)]
            item.mux_idx += 1
            names = item.mux_branches[mux_val]
            vals[item.mux_name] = mux_val
        else:
            names = list(item.sigs)
        for n in names:
            s = item.sigs[n]
            if n == item.xor_sig:
                v = 0
            elif n == item.counter_sig:
                v = item.counter
                if item.bus == 1:
                    self.car.body.note_counter(msg.name, v)      # the seat module checks the next one against this
            elif n in known:
                v = known[n]
            elif s.kind == "wave":
                v = s.base + s.amp * math.sin(t * s.freq * 2 * math.pi)
            else:
                v = s.base
            vals[n] = min(s.hi, max(s.lo, v))
        if item.counter_sig:
            item.counter = (item.counter + 1) & 0x0F
        if item.xor_sig:
            raw = msg.encode(vals, scaling=True, padding=False, strict=False)
            x = 0
            for b in raw:
                x ^= b
            vals[item.xor_sig] = x & ((1 << item.xor_bits) - 1)
        data = bytearray(msg.encode(vals, scaling=True, padding=False, strict=False))
        if item.checksum and len(data) >= 2:
            data[-1] = giorgio_checksum(msg.frame_id, bytes(data))
        return CanFrame(arb_id=msg.frame_id, data=bytes(data), bus=item.bus, extended=ext)

    def snapshot(self) -> list[CanFrame]:
        """Encode every message once (tests, debugging)."""
        t = self.car.state.t
        frames = [f for f in (self.encode(i, t) for i in self.items) if f is not None]
        if self.synth is not None:
            frames += [self.synth.encode(k) for k in range(len(self.synth.messages))]
        return frames

    # ---- schedule -------------------------------------------------------------------------------
    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time()
        heap: list[tuple[float, int]] = []
        for idx in range(len(self.items)):
            heapq.heappush(heap, (start + (idx % 20) * 0.0009, idx))
        n_items = len(self.items)
        if self.synth is not None:
            for k in range(len(self.synth.messages)):
                heapq.heappush(heap, (start + 0.0004 * (k + 1), n_items + k))
        if self._heartbeat:
            heapq.heappush(heap, (start + 0.5, -1))
        while True:
            now = loop.time()
            due, idx = heap[0]
            if due > now:
                await asyncio.sleep(due - now)
                continue
            heapq.heappop(heap)
            if idx == -1:
                self._hb_counter = (self._hb_counter + 1) & 0xFF
                if self.car.broadcast_visible:
                    self.car.transmit(CanFrame(arb_id=0x500, data=bytes([0x01, self._hb_counter, 0, 0]), bus=2))
                period = 1.0
            elif idx >= n_items:
                k = idx - n_items
                period = self.synth.messages[k].period_ms / 1000.0
                if self.car.broadcast_visible:
                    try:
                        self.car.transmit(self.synth.encode(k))
                        self.frames_sent += 1
                    except Exception:  # noqa: BLE001 - one bad message must not stop the traffic
                        log.exception("simulatie: bericht %s kan niet gecodeerd worden", self.synth.messages[k].name)
                        period = 10.0
            else:
                item = self.items[idx]
                period = item.period
                if not item.failed and self.car.broadcast_visible:
                    try:
                        frame = self.encode(item, self.car.state.t)
                    except Exception:  # noqa: BLE001 - one bad DBC entry must not stop the traffic
                        item.failed = True
                        log.exception("simulatie: bericht %s kan niet gecodeerd worden; overgeslagen",
                                      item.message.name)
                        frame = None
                    if frame is not None:
                        self.car.transmit(frame)
                        self.frames_sent += 1
            nxt = due + period
            if nxt < now - 0.5:          # event loop stalled: resync instead of bursting
                nxt = now + period
            heapq.heappush(heap, (nxt, idx))


