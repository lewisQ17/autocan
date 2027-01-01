"""The values of the built-in petrol pack (vehicles/data/packs/ingebouwd/alfa-benzine-20.json), answered by the simulated Giulia 2.0.

Simulation only: the layouts come from the pack, the numbers from the drive cycle. A subset, chosen so that a test and the demo show one
value of every module: the engine computer (18DA10F1), the gearbox (18DA18F1), the body computer (18DA40F1) and the tyres (18DAC7F1).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar


def _u16(v: float) -> bytes:
    return max(0, min(0xFFFF, round(v))).to_bytes(2, "big")


def _s16(v: float) -> bytes:
    return max(-32768, min(32767, round(v))).to_bytes(2, "big", signed=True)


def _u8(v: float) -> bytes:
    return bytes([max(0, min(255, round(v)))])


def _gear(st) -> bytes:
    return _u8(16 if st.reverse or (st.gear == 0 and st.speed_kmh < 0.5) else st.gear)


def _battery(car: "VirtualCar") -> bytes:
    """The record of the battery sensor: charge in byte B, temperature in G, voltage in J-K and current in L-M."""
    b = bytearray(13)
    b[1], b[6] = 82, 58
    b[9:11], b[11:13] = _u16(car.state.battery_v * 800), _u16(32768 + (4 if car.state.rpm > 400 else -6) * 125)
    return bytes(b)


def _tyre(car: "VirtualCar", wheel: str) -> bytes:
    bar, celsius = car.body.tire(wheel)
    return _u16(bar * 1000) + b"\0\0" + _u8(celsius + 50)


ENGINE: dict[int, Callable] = {
    0x195A: lambda e: _u16(e.st.map_kpa * 10), 0x1959: lambda e: _u16(max(e.st.map_kpa, e.st.baro_kpa) * 10), 0x1956: lambda e: _u16(e.st.baro_kpa * 10),
    0x1937: lambda e: _u16(e.st.map_kpa * 10), 0x1935: lambda e: _u8(e.st.iat_c + 40), 0x1302: lambda e: _s16(e.st.oil_c),
    0x130A: lambda e: _u8((1.4 + e.st.rpm / 3000 if e.st.rpm > 400 else 0) * 25.5), 0x1003: lambda e: _u8(e.st.coolant_c + 40),
    0x1000: lambda e: _u16(e.st.rpm * 4), 0x192D: lambda e: _gear(e.st), 0x1004: lambda e: _u16(e.st.battery_v * 10),
    0x3A41: lambda e: _u16(4900), 0x1837: lambda e: _u8((e.st.cat_c + 50) / 5), 0x1812: lambda e: _s16(e.st.timing_deg * 16),
    0x1001: lambda e: _u8(e.st.fuel_level_pct * 2.55), 0x1924: lambda e: _u8(e.st.pedal_pct * 2.55)}
GEARBOX: dict[int, Callable] = {0x04FE: lambda e: _u8(e.st.atf_c + 40)}
BODY: dict[int, Callable] = {0x1004: lambda e: _u8(e.st.battery_v * 10), 0x1005: lambda e: _battery(e.car)}
TYRES: dict[int, Callable] = {0x40B1 + i: (lambda e, w=w: _tyre(e.car, w)) for i, w in enumerate(("FL", "FR", "RL", "RR"))}
