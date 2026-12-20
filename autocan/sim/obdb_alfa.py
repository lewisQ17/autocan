"""A subset of the OBDb `Alfa-Romeo` signal set, answered by the simulated Giulia (simulation only).

Source of the commands and bit layouts: https://github.com/OBDb/Alfa-Romeo `signalsets/v3/default.json` (CC-BY-SA-4.0),
read from the bundled copy `autocan/vehicles/data/obdb/makes/alfaromeo.json.gz`; summary in docs/research/datasources.md
section 1. OBDb marks these signals `dbg: true` (not confirmed on a car), and nothing here has been tried on a real
car: this module only makes the simulator answer in the OBDb shape, so the profile resolver, the prober and the
manufacturer-value poller can be tested end to end. The VALUES are made up from the drive cycle.

What is answered (OBDb header -> where it lives in the simulation):
  7E1  (TCM, 11-bit)    22 04FE ATF temperature, 22 5503 current gear, 22 5504 target gear
  DA18 (TCM, 29-bit)    22 051A gear (one byte: two nibbles, or the shift byte), 22 2024 tire size, 22 F158 model year
  DA30 (EPS in the sim) 22 0885 steering angle, 22 2962 lateral/longitudinal acceleration + 4 wheel speeds
  DAC7 (RF hub, new)    22 0123/0124/0125/0127 tyre sensor ids, 22 012F tyre invalid flags, 22 013C/013D/013E/013F tyre
                        pressure + temperature, 22 0302 doors and boot
Not answered: the commands on the non-standard 11-bit ids (740/4C0, 742, 763/4E3, 7AB/52B, 6B4/694): the simulated ECUs
use the standard `request + 8` response id. Every DID that is not in the table answers NRC 0x31 (requestOutOfRange)
like any UDS ECU does for a DID it does not have; unknown stays unknown.

Simulation choices (OBDb does not say): the number of bytes of each answer is the smallest that holds every signal
of the command; the 8 bytes before the tire size in 2024 are 0x00. Command 051A lists three signals on the same first
byte: the two gear nibbles (desired, current) and the whole byte as "shift gear" (map: 0 neutral, 221 = 0xDD park,
238 = 0xEE reverse). The two views fit one byte: park = both nibbles 13, reverse = both 14, neutral = 0, drive = the gear
number in both nibbles (0x33 = third gear; the "shift gear" map has no entry for it, so a reader must say unknown).
For 5503/5504 the gear map is 0 neutral, 1-10 gears, 11 reverse ("Rear"), 13 park.

Bit numbering of `bix`: from the most significant bit of the first data byte (the bytes after `62 DID`), values are
`raw * mul / div + add` (OBDb schema; the same rule as autocan/vehicles/fmtdecode.py, checked independently in tests).
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

TRACK_HALF_M = 0.78          # same as broadcast.py: wheel speeds differ by yaw rate x half the track
TYRE_ROLLING_MM = 2040       # 225/45 R18 circumference, drive.py TYRE_CIRCUMFERENCE_M

GEAR_PARK_BIX, GEAR_REAR = 13, 11
SHIFT_NEUTRAL, SHIFT_PARK, SHIFT_REVERSE = 0, 221, 238            # 051A as one byte


# ---- bit helpers ----------------------------------------------------------------------------------
def put_bits(buf: bytearray, bix: int, length: int, raw: int) -> None:
    """Write `raw` (unsigned, `length` bits) at bit `bix`, MSB-first numbering (bix 0 = top bit of byte 0)."""
    for i in range(length):
        if (raw >> (length - 1 - i)) & 1:
            pos = bix + i
            buf[pos // 8] |= 0x80 >> (pos % 8)


def get_bits(data: bytes, bix: int, length: int) -> int:
    """Read `length` bits at `bix` (MSB-first numbering) as an unsigned integer."""
    v = 0
    for i in range(length):
        pos = bix + i
        v = (v << 1) | ((data[pos // 8] >> (7 - pos % 8)) & 1)
    return v


def physical_to_raw(fmt: dict, value: float) -> int:
    """Inverse of `raw * mul / div + add`, clamped to the field width."""
    mul, div, add = fmt.get("mul", 1), fmt.get("div", 1), fmt.get("add", 0)
    raw = round((value - add) * div / mul)
    length = fmt["len"]
    if fmt.get("sign"):
        raw = max(-(1 << (length - 1)), min((1 << (length - 1)) - 1, raw))
        return raw & ((1 << length) - 1)
    return max(0, min((1 << length) - 1, raw))


def raw_to_physical(fmt: dict, raw: int) -> float:
    if fmt.get("sign") and raw >> (fmt["len"] - 1):
        raw -= 1 << fmt["len"]
    return raw * fmt.get("mul", 1) / fmt.get("div", 1) + fmt.get("add", 0)


# ---- table ------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Sig:
    id: str                                   # OBDb signal id
    fmt: dict                                 # OBDb `fmt` object, as in the signal set
    fn: Callable[["VirtualCar"], float | int]  # value the simulation reports now
    raw: bool = False                         # fn returns the raw integer (map / flag / hex signals)
    name: str = ""

    @property
    def bits(self) -> int:
        return self.fmt.get("bix", 0) + self.fmt["len"]


@dataclass(frozen=True)
class Command:
    hdr: str                                  # OBDb header: "7E1" (11-bit) or "DA18" (29-bit 18DA18F1)
    rax: str
    did: int
    ecu: str                                  # key of the simulated ECU that answers
    signals: tuple[Sig, ...]
    min_bytes: int = 0
    freq: float = 1.0                         # OBDb poll frequency in Hz (informational)

    @property
    def cmd(self) -> str:
        return f"22 {self.did:04X}"

    @property
    def length(self) -> int:
        return max(self.min_bytes, max((s.bits + 7) // 8 for s in self.signals))


def _gear_raw(car: "VirtualCar") -> int:
    st = car.state
    if st.gear < 0 or st.reverse:
        return GEAR_REAR
    if st.gear == 0:
        return GEAR_PARK_BIX if st.speed_kmh < 0.5 else 0
    return st.gear


def _shift_byte(car: "VirtualCar") -> int:
    """The byte of command 051A: 0x00 neutral, 0xDD park, 0xEE reverse, otherwise the gear in both nibbles."""
    g = _gear_raw(car)
    if g == GEAR_REAR:
        return SHIFT_REVERSE
    if g == GEAR_PARK_BIX:
        return SHIFT_PARK
    return (g << 4) | g


def _nibble051a(car: "VirtualCar") -> int:
    return _shift_byte(car) & 0x0F


def wheel_speeds_kmh(car: "VirtualCar") -> dict[str, float]:
    """Wheel speeds like the ABS_1 broadcast message (outer wheels faster in a corner), in km/h."""
    st = car.state
    v = st.speed_kmh / 3.6
    d = st.yaw_rate * TRACK_HALF_M
    return {"FL": max(0.0, v - d) * 3.6, "FR": max(0.0, v + d) * 3.6,
            "RL": max(0.0, v - d * 0.97) * 3.6, "RR": max(0.0, v + d * 0.97) * 3.6}


def tyre_sensor_id(car: "VirtualCar", wheel: str) -> int:
    return zlib.crc32(f"giulia-sim-{car.seed}-{wheel}".encode()) & 0xFFFFFFFF


_NOYES = {"len": 1, "max": 1, "unit": "noyes"}
_ORD = ("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth")
# the `map` of OBDb's ALFAROMEO_GEAR / ALFAROMEO_GEAR_TARGET (keys are strings, as in the JSON)
GEAR_MAP = {"0": {"description": "Neutral", "value": "NEUTRAL"},
            **{str(i + 1): {"description": f"{w} gear", "value": str(i + 1)} for i, w in enumerate(_ORD)},
            "11": {"description": "Rear", "value": "REAR"}, "13": {"description": "Park", "value": "PARK"}}
SHIFT_MAP = {"0": {"description": "Neutral", "value": "NEUTRAL"}, "221": {"description": "Park", "value": "PARK"},
             "238": {"description": "Reverse", "value": "REVERSE"}}


def _door(name: str, bix: int, text: str, door: str) -> Sig:
    return Sig(f"ALFAROMEO_{name}", {"bix": bix, **_NOYES}, lambda c, k=door: int(c.body.doors[k]), raw=True, name=text)


def _tyre_pressure(wheel: str, name: str) -> Sig:
    return Sig(f"ALFAROMEO_TP_{wheel}", {"div": 1000, "len": 16, "max": 65.535, "nullmin": 0, "unit": "bars"},
               lambda c, w=wheel: c.body.tire(w)[0], name=name)


def _tyre_temp(wheel: str, name: str) -> Sig:
    return Sig(f"ALFAROMEO_TT_{wheel}", {"add": -50, "bix": 16, "len": 8, "max": 205, "min": -50, "nullmin": -50,
                                         "unit": "celsius"}, lambda c, w=wheel: c.body.tire(w)[1], name=name)


def _invalid(wheel: str, bix: int, text: str) -> Sig:
    # OBDb: flag 1 = "tire pressure invalid" (no usable reading); the simulation raises it for a flat tyre (< 0.2 bar)
    return Sig(f"ALFAROMEO_TP_{wheel}_INVALID", {"bix": bix, **_NOYES},
               lambda c, w=wheel: int(c.body.tire(w)[0] < 0.2), raw=True, name=text)


def _wheel(speed_id: str, wheel: str, bix: int, text: str) -> Sig:
    return Sig(speed_id, {"bix": bix, "div": 16, "len": 16, "max": 4095, "unit": "kilometersPerHour"},
               lambda c, w=wheel: wheel_speeds_kmh(c)[w], name=text)


_ACC = {"add": -40.96, "div": 50, "len": 12, "max": 40.94, "min": -40.94, "nullmax": 40,
        "unit": "metersPerSecondSquared"}

COMMANDS: tuple[Command, ...] = (
    Command("7E1", "7E9", 0x04FE, "TCM", (
        Sig("ALFAROMEO_ATF_T", {"add": -40, "len": 8, "max": 300, "min": -30, "mul": 1.8, "unit": "fahrenheit"},
            lambda c: c.state.atf_c * 1.8 + 32.0, name="Transmission temperature"),)),
    Command("7E1", "7E9", 0x5503, "TCM", (
        Sig("ALFAROMEO_GEAR", {"bix": 4, "len": 4, "map": GEAR_MAP}, _gear_raw, raw=True, name="Current gear"),)),
    Command("7E1", "7E9", 0x5504, "TCM", (
        Sig("ALFAROMEO_GEAR_TARGET", {"bix": 4, "len": 4, "map": GEAR_MAP}, _gear_raw, raw=True, name="Target gear"),)),
    Command("DA18", "18", 0x051A, "TCM29", (
        Sig("ALFAROMEO_GEAR_DESIRED", {"len": 4, "max": 15, "nullmax": 13, "nullmin": 0, "unit": "scalar"},
            _nibble051a, raw=True, name="Desired gear"),
        Sig("ALFAROMEO_GEAR_CURRENT", {"bix": 4, "len": 4, "max": 15, "nullmax": 13, "nullmin": 0, "unit": "scalar"},
            _nibble051a, raw=True, name="Current gear"),
        Sig("ALFAROMEO_GEAR_SHFT", {"len": 8, "map": SHIFT_MAP}, _shift_byte, raw=True, name="Shift gear")), freq=0.5),
    Command("DA18", "18", 0x2024, "TCM29", (
        Sig("ALFAROMEO_TIRE_SIZE", {"bix": 64, "len": 16, "max": 65535, "unit": "millimeters"},
            lambda c: TYRE_ROLLING_MM, name="Tire size"),), freq=1 / 86400),
    Command("DA18", "18", 0xF158, "TCM29", (
        Sig("ALFAROMEO_MODEL_YEAR", {"add": 2000, "len": 8, "max": 2225, "unit": "scalar"},
            lambda c: 2024, name="Model year"),), freq=1 / 86400),
    Command("DA30", "30", 0x0885, "EPS", (
        Sig("ALFAROMEO_STEER_ANGLE", {"add": -720, "div": 10, "len": 16, "max": 720, "min": -720, "unit": "degrees"},
            lambda c: c.state.steering_deg, name="Steering wheel angle"),), freq=0.1),
    Command("DA30", "30", 0x2962, "EPS", (
        Sig("ALFAROMEO_LAT_G", {"bix": 4, **_ACC}, lambda c: c.state.lat_accel, name="Lateral acceleration"),
        Sig("ALFAROMEO_LNG_G", {"bix": 20, **_ACC}, lambda c: c.state.accel_ms2, name="Longitudinal acceleration"),
        _wheel("ALFAROMEO_FL_VSS", "FL", 112, "Front left wheel speed"),
        _wheel("ALFAROMEO_RL_VSS", "RL", 144, "Rear left wheel speed"),
        _wheel("ALFAROMEO_FR_VSS", "FR", 176, "Front right wheel speed"),
        _wheel("ALFAROMEO_RR_VSS", "RR", 208, "Rear right wheel speed")), freq=0.1),
    *(Command("DAC7", "C7", did, "RFHUB", (
        Sig(f"ALFAROMEO_TID_{w}", {"len": 32, "max": 4294967295, "unit": "hex"},
            lambda c, w=w: tyre_sensor_id(c, w), raw=True, name=f"{w} tire sensor id"),), freq=1 / 86400)
      for did, w in ((0x0123, "FL"), (0x0124, "FR"), (0x0125, "RL"), (0x0127, "RR"))),
    Command("DAC7", "C7", 0x012F, "RFHUB", (
        _invalid("RL", 4, "Rear left tire pressure invalid?"), _invalid("RR", 5, "Rear right tire pressure invalid?"),
        _invalid("FR", 6, "Front right tire pressure invalid?"), _invalid("FL", 7, "Front left tire pressure invalid?")),
        freq=5),
    *(Command("DAC7", "C7", did, "RFHUB", (_tyre_pressure(w, f"{w} tire pressure"), _tyre_temp(w, f"{w} tire temperature")),
              freq=5)
      for did, w in ((0x013C, "FL"), (0x013D, "FR"), (0x013E, "RL"), (0x013F, "RR"))),
    Command("DAC7", "C7", 0x0302, "RFHUB", (
        _door("RRD_OPEN", 3, "Rear right door open", "RR"), _door("RLD_OPEN", 4, "Rear left door open", "RL"),
        _door("PASSENGER_DOOR_OPEN", 5, "Passenger door open", "FR"),
        _door("DRIVER_DOOR_OPEN", 6, "Driver door open", "FL"), _door("TRUNK_OPEN", 7, "Trunk open", "TRUNK"))),
)
BY_DID: dict[tuple[str, int], Command] = {(c.ecu, c.did): c for c in COMMANDS}
ECU_KEYS = ("TCM", "TCM29", "EPS", "RFHUB")


def encode(cmd: Command, car: "VirtualCar") -> bytes:
    """The data bytes (after `62 DID`) the simulation answers for one command right now."""
    buf = bytearray(cmd.length)
    for sig in cmd.signals:
        value = sig.fn(car)
        raw = int(value) if sig.raw else physical_to_raw(sig.fmt, value)
        put_bits(buf, sig.fmt.get("bix", 0), sig.fmt["len"], raw)
    return bytes(buf)


def decode(cmd: Command, data: bytes) -> dict[str, float | int]:
    """Reference decoder (independent of autocan.vehicles): signal id -> physical value or raw integer."""
    out: dict[str, float | int] = {}
    for sig in cmd.signals:
        raw = get_bits(data, sig.fmt.get("bix", 0), sig.fmt["len"])
        out[sig.id] = raw if sig.raw else raw_to_physical(sig.fmt, raw)
    return out


def truth(car: "VirtualCar") -> dict[str, float | int]:
    """Every OBDb signal the simulation answers, with the value it reports right now (OBDb units: fahrenheit, psi...)."""
    return {s.id: s.fn(car) for c in COMMANDS for s in c.signals}


def dids_for(car: "VirtualCar") -> dict[str, dict[int, Callable]]:
    """{simulated ECU key: {DID: function(SimEcu) -> bytes}} for the ECU specs of ecus.build_specs."""
    out: dict[str, dict[int, Callable]] = {k: {} for k in ECU_KEYS}
    for c in COMMANDS:
        out[c.ecu][c.did] = lambda e, c=c: encode(c, e.car)
    return out
