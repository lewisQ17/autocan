"""Simulator support for the v7 kilometer-controle and TPMS (autocan/service/odocheck.py, tpms.py). Simulation only.

Switched on together with VirtualCar(service=True). The DIDs below are chosen by this simulation (0xB901 odometer, 0xB9A1-0xB9A4 tyre
sensors); they say nothing about a real Giulia. A test can change what a module reports:
    car.odo_tamper = {"ipc": -20000}     # km added to that module's own stored value (here: dashboard shows 20000 km less)
    car.tpms_values[wheel] = (id, kpa, temp_c, battery_pct)
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .ecus import EcuSpec, u8, u16

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

ODO_DID = 0xB901
ODO_ROLES = {"ECM": "ecm", "TCM": "tcm", "ABS": "abs", "IPC": "ipc", "BCM": "bcm"}     # sim ecu key -> role
TPMS_KEY = "BCM"
TPMS_DIDS = {"vl": 0xB9A1, "vr": 0xB9A2, "al": 0xB9A3, "ar": 0xB9A4}
DEFAULT_TPMS = {"vl": (0x1A2B3C01, 230, 21, 95), "vr": (0x1A2B3C02, 232, 21, 94),
                "al": (0x1A2B3C03, 245, 22, 90), "ar": (0x1A2B3C04, 244, 22, 91)}


def _odo(role: str):
    def f(e) -> bytes:
        km = int(round(e.st.odometer_km + getattr(e.car, "odo_tamper", {}).get(role, 0)))
        return max(km, 0).to_bytes(4, "big")
    return f


def _tyre(wheel: str):
    def f(e) -> bytes:
        i, kpa, temp, bat = getattr(e.car, "tpms_values", DEFAULT_TPMS)[wheel]
        return int(i).to_bytes(4, "big") + u16(kpa) + u8(temp + 40) + u8(bat)
    return f


def extend_specs(specs: list[EcuSpec], car: "VirtualCar") -> None:
    """Add the sim DIDs to the modules that exist in this car (never creates a module)."""
    for s in specs:
        role = ODO_ROLES.get(s.key)
        if role is not None:
            s.dids[ODO_DID] = _odo(role)
        if s.key == TPMS_KEY:
            for w, did in TPMS_DIDS.items():
                s.dids[did] = _tyre(w)
