"""Simulated wear for the health screens: a battery with cells, a diesel with a filling filter, an engine with an uneven cylinder. Simulation only.

The layouts are those of the open signal lists (OBDb, CC-BY-SA-4.0) for the Hyundai Kona Electric, the Ford Focus and the Volkswagen Golf, so the normal way
of reading finds the values; every number is made up. Option `kwaal` of VirtualCar (a list or "cel,cilinder,roet") says what is wrong with the car:

  cel       kona   cell 37 stands 90 mV lower and has three times the inner resistance
  cilinder  focus  cylinder 2 misfires, and the engine computer corrects it much more than the others
  roet      golf   the filter is nearly full and cleaning burns were interrupted
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from .ecus import SimEcu, u8, u16

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

AILMENTS = ("cel", "cilinder", "roet")
CELLS, WEAK_CELL, WEAK_CYL = 98, 37, 2
R_CELL = 0.0011                 # ohm


def ailments(value: object) -> frozenset[str]:
    got = frozenset(x.strip().lower() for x in (value.split(",") if isinstance(value, str) else list(value or ())) if x.strip())
    if got - set(AILMENTS):
        raise ValueError(f"onbekende kwaal {', '.join(sorted(got - set(AILMENTS)))}; kies uit {', '.join(AILMENTS)}")
    return got


# ---- drive battery (Kona Electric, module 7E4) ----------------------------------------------------------------------------------------------
def cell_volts(car: "VirtualCar") -> list[float]:
    st, amp = car.state, pack_amps(car)
    rest = 3.3 + 0.85 * st.soc_pct / 100
    out = []
    for i in range(1, CELLS + 1):
        weak = "cel" in car.kwaal and i == WEAK_CELL
        out.append(rest - (0.09 if weak else 0.0) - amp * R_CELL * (3.2 if weak else 1.0))
    return out


def pack_amps(car: "VirtualCar") -> float:
    """Positive when the battery delivers."""
    fixed = getattr(car, "load_amps", None)                 # a test holds the current still
    return fixed if fixed is not None else max(-150.0, min(260.0, car.state.power_kw * 1000 / 360)) + 1.5


def _put(size: int, parts: dict[int, bytes]) -> bytes:
    out = bytearray(size)
    for at, b in parts.items():
        out[at:at + len(b)] = b
    return bytes(out)


def _pack(e: SimEcu) -> bytes:
    car = e.car
    v, t = cell_volts(car), round(car.state.ambient_c + 6)
    lo, hi = min(v), max(v)
    temps = [t + d for d in (1, 0, 0, 1, 2)]
    return _put(60, {4: u8(car.state.soc_pct * 2), 10: int(round(pack_amps(car) * 10)).to_bytes(2, "big", signed=True), 12: u16(sum(v) * 10), 14: u8(max(temps)), 15: u8(min(temps)),
                     16: bytes(temps), 22: u8(t), 23: u8(hi * 50), 24: u8(v.index(hi) + 1), 25: u8(lo * 50), 26: u8(v.index(lo) + 1), 29: u8(car.state.battery_v * 10)})


def _cells(first: int) -> Callable[[SimEcu], bytes]:
    return lambda e: _put(38, {4: bytes(min(255, max(0, round(x * 50))) for x in cell_volts(e.car)[first:first + 32])})


def _wear(e: SimEcu) -> bytes:
    return _put(38, {25: u16((71 if "cel" in e.car.kwaal else 96) * 10), 27: u8(WEAK_CELL if "cel" in e.car.kwaal else 1), 34: bytes(round(x * 50) for x in cell_volts(e.car)[96:98])})


def battery_dids() -> dict:
    return {0x0101: _pack, 0x0102: _cells(0), 0x0103: _cells(32), 0x0104: _cells(64), 0x0105: _wear}


# ---- cylinders (Focus, three cylinders) ---------------------------------------------------------------------------------------------------------
def misfire_mode06(car: "VirtualCar") -> list[tuple[int, int, int, int, int, int]]:
    """Mode 06 monitors A1 to A4: test 0B is the average over ten trips, 0C this trip. Unit 24 is a plain count."""
    avg = [1, 184 if "cilinder" in car.kwaal else 2, 0]
    now = [0, 61 if "cilinder" in car.kwaal else 1, 1]
    return [(0xA1, 0x0B, 0x24, sum(avg), 0, 300), *((0xA2 + i, tid, 0x24, c[i], 0, 150) for i in range(3) for tid, c in ((0x0B, avg), (0x0C, now)))]


def focus_dids() -> dict:
    def balance(i: int) -> Callable[[SimEcu], bytes]:
        def read(e: SimEcu) -> bytes:
            v = (0.011, 0.094 if "cilinder" in e.car.kwaal else 0.004, -0.006)[i]
            return b"\x00" + int(round(v * 128000)).to_bytes(3, "big", signed=True)
        return read
    return {**{0x160E + i: (lambda e, i=i: u16((1, 184 if "cilinder" in e.car.kwaal else 2, 0)[i])) for i in range(3)}, **{0x098A + i: balance(i) for i in range(3)}}


# ---- particulate filter (Golf diesel) -----------------------------------------------------------------------------------------------------------
def soot(car: "VirtualCar") -> float:
    """Grams in the filter: grows with the distance, starts again after a burn."""
    return (23.5 if "roet" in car.kwaal else 6.2) + 0.03 * car.state.trip_km


def golf_dids() -> dict:
    return {0x114E: lambda e: u16(soot(e.car) * 100), 0x114F: lambda e: u16((soot(e.car) + 0.8) * 100), 0x1156: lambda e: round((780 if "roet" in e.car.kwaal else 140) * 1000 + e.car.state.trip_km * 1000).to_bytes(4, "big"),
            0x20DA: lambda e: u16(24 * 100), 0x1AC9: lambda e: u8(5 if "roet" in e.car.kwaal else 0)}
