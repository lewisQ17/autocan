"""The ECU lists of the simulated cars other than the Giulia (golf, corolla, focus, ev, oude, x29). Simulation only.

Every car has its own modules, addresses, supported OBD PIDs, trouble codes and identification text, the way the Giulia has
in ecus.py. Nothing here was measured on a real car or tried on one. What is borrowed from the real world is only
the shape: VW, Ford and Toyota do use their own 11-bit request/response ids for the body and chassis modules (the ids below
follow the conventions diagnostic tools publish: VW request 0x7xx with the answer at +0x6A, Ford and Toyota at +8), but the
list of modules and every value in them are choices for testing. `describe()` of a car lists what it simulates.

The numbers of the drive behaviour (gear ratios, tank size, warm-up, how the hybrid engine switches itself off) are in
registry.py (`Tune`) and drive.py.
"""
from __future__ import annotations

import zlib
from typing import TYPE_CHECKING, Callable

from .ecus import (ST_CONFIRMED, ST_PENDING, ST_TFSLC, ST_WIR, Dtc, EcuSpec, SimEcu, _freeze_values, _snapshot, ascii_bytes,
                   u8, u16)
from .health_sim import battery_dids, focus_dids, golf_dids, misfire_mode06

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

# ---- OBD PID sets (SAE J1979 PIDs; every PID listed has a value in ecus.mode01_value) -----------------------------------
_PETROL = {0x01, 0x03, 0x04, 0x05, 0x06, 0x07, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x13, 0x15, 0x1C, 0x1F, 0x21,
           0x2F, 0x30, 0x31, 0x33, 0x34, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47, 0x49, 0x4A, 0x4C, 0x4D, 0x4E, 0x51}
FOCUS_PIDS = frozenset(_PETROL | {0x08, 0x09, 0x23, 0x2E, 0x3C, 0x5C, 0x5E, 0x61, 0x62, 0x63})
X29_PIDS = frozenset(_PETROL | {0x08, 0x09, 0x23, 0x2E, 0x3C, 0x5C, 0x5E, 0xA6})
HYBRID_PIDS = frozenset(_PETROL | {0x2E, 0x5E})
# a diesel: no lambda/trim/throttle-flap PIDs; rail pressure, boost (MAP), DPF temperatures (7C)
DIESEL_PIDS = frozenset({0x01, 0x04, 0x05, 0x0B, 0x0C, 0x0D, 0x0F, 0x10, 0x11, 0x1C, 0x1F, 0x21, 0x23, 0x2F, 0x30, 0x31,
                         0x33, 0x42, 0x43, 0x46, 0x49, 0x4C, 0x4D, 0x4E, 0x51, 0x5C, 0x5E, 0x61, 0x62, 0x63, 0x7C, 0xA6})
# a battery-electric car answers a handful (no engine at all): MIL/count, speed, standard, 12 V, ambient, battery life, odometer
EV_PIDS = frozenset({0x01, 0x0D, 0x1C, 0x42, 0x46, 0x5B, 0xA6, 0xB2})
# a 2006-style engine computer: exactly twelve PIDs below 0x20 (so the "next range" bit is never set)
OLD_PIDS = frozenset({0x01, 0x03, 0x04, 0x05, 0x06, 0x07, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x11})
OLD_OBD_MODES = frozenset({0x01, 0x02, 0x03, 0x04, 0x07, 0x09})       # no mode 06 / 0A / 08 on this old car


# ---- helpers ----------------------------------------------------------------------------------------
def _ident(tag: str, key: str, part: str, hw: str, sw: str, system: str) -> dict:
    return {0xF187: ascii_bytes(part), 0xF18C: ascii_bytes(f"SIM{tag}{key}{zlib.crc32(key.encode()) % 100000:05d}"),
            0xF191: ascii_bytes(hw), 0xF195: ascii_bytes(sw), 0xF197: ascii_bytes(system),
            0xF19E: ascii_bytes(f"SIM_{key}_{tag}.odx")}


def _mode09(key: str, cal: str, cvn: str) -> dict[int, Callable[[SimEcu], bytes]]:
    """OBD mode 09: VIN (of the car), calibration id, CVN and ECU name. One data item each."""
    return {0x02: lambda e: b"\x01" + e.car.vin.encode("ascii"),
            0x04: lambda e: b"\x01" + ascii_bytes(cal, 16),
            0x06: lambda e: b"\x01" + bytes.fromhex(cvn),
            0x0A: lambda e: b"\x01" + ascii_bytes(f"{key}\x00-Simulatie", 20)}


def _ecm_dids() -> dict:
    return {0xF40C: lambda e: u16(e.st.rpm * 4), 0xF40D: lambda e: u8(e.st.speed_kmh),
            0xF405: lambda e: u8(e.st.coolant_c + 40), 0x1940: lambda e: u16(e.st.battery_v * 1000)}


def _abs_dids() -> dict:
    return {0x2B01: lambda e: b"".join(u16(e.st.speed_kmh * 100) for _ in range(4)),
            0x2B02: lambda e: u16(e.st.brake_bar * 10)}


def _eps_dids() -> dict:
    return {0x3001: lambda e: int(round(e.st.steering_deg * 10)).to_bytes(2, "big", signed=True),
            0x3002: lambda e: u8(e.st.driver_torque_pct)}


def _bcm_dids() -> dict:
    return {0x4001: lambda e: bytes([0x40 | sum(1 << i for i, k in enumerate(e.car.body.doors) if e.car.body.doors[k])]),
            0x4002: lambda e: bytes([0x01 | (0x10 if e.st.turn_left else 0)]),
            0x4003: lambda e: u8(e.st.ambient_c + 40)}


def _ipc_dids(tank_l: float | None) -> dict:
    """Odometer, and for a car with a tank the fuel level and the tank size (an electric car has neither)."""
    out = {0x6001: lambda e: int(e.st.odometer_km).to_bytes(3, "big")}
    if tank_l:
        out |= {0x6002: lambda e: u8(e.st.fuel_level_pct), 0x6003: lambda e: u16(tank_l * 100)}
    return out


def _battery_dids() -> dict:
    """Traction battery: state of charge in 0.5 % steps, pack voltage in 0.1 V, pack temperature + 40."""
    return {0x5001: lambda e: u8(e.st.soc_pct * 2.0), 0x5002: lambda e: u16((330.0 + 0.9 * e.st.soc_pct) * 10.0),
            0x5003: lambda e: u8(e.st.ambient_c + 40 + 4.0 * e.st.load_pct / 100.0)}


def _snap(rpm: float, kmh: float, coolant: float) -> dict:
    return _snapshot(rpm, kmh, coolant)


def freeze_frame(spec: EcuSpec) -> tuple[dict[int, bytes] | None, str | None]:
    """OBD mode 02 data of the first confirmed emission code of this engine computer, limited to the PIDs it answers."""
    first = next((d for d in spec.dtcs if d.emission and d.status & ST_CONFIRMED), None)
    if first is None:
        return None, None
    return {pid: v for pid, v in _freeze_values().items() if pid in spec.mode01}, first.code


def _uds(key: str, name: str, tag: str, *, tx11: int | None = None, rx11: int | None = None, address: int = 0,
         ext: bool, part: str, hw: str, sw: str, system: str, dids: dict | None = None, dtcs: list[Dtc] | None = None,
         latency: float = 0.008, **kw) -> EcuSpec:
    return EcuSpec(key=key, name=name, address=address, tx11=tx11, rx11=rx11, ext=ext, latency=latency,
                   dids={**_ident(tag, key, part, hw, sw, system), **(dids or {})}, dtcs=dtcs or [], **kw)


# ---- the cars -----------------------------------------------------------------------------------------
def _golf(car: "VirtualCar") -> list[EcuSpec]:
    t = "GOLF"
    ecm = EcuSpec(
        key="ECM", name="Motorregeling 2.0 TDI (simulatie)", address=0x10, obd=True, tx11=0x7E0, ext=False, latency=0.005,
        dids={**_ident(t, "ECM", "SIM04L906021", "SIMHW-EDC17", "SIM 0021", "MOTORREGELING DIESEL SIMULATIE"), **_ecm_dids(), **golf_dids()},
        dtcs=[Dtc("P2002", 0x00, ST_CONFIRMED | ST_TFSLC | ST_WIR, snapshot=_snap(2150, 96, 88)),     # DPF efficiency
              Dtc("P0401", 0x00, ST_PENDING | ST_TFSLC, snapshot=_snap(1900, 71, 87)),                # EGR flow
              Dtc("P0299", 0x00, 0x00)],                                                              # turbo underboost, history
        mode01=set(DIESEL_PIDS), mode09=_mode09("ECM", "SIMGOLF04L906021", "5C1E2A90"))
    tcm = EcuSpec(
        key="TCM", name="Dubbelkoppelingsbak DSG (simulatie)", address=0x18, obd=True, tx11=0x7E1, ext=False, latency=0.009,
        dids={**_ident(t, "TCM", "SIM0CW927770", "SIMHW-DQ200", "SIM DSG 0.7", "DSG SIMULATIE"),
              0x2001: lambda e: bytes([0xFF if e.st.gear < 0 else e.st.gear]), 0x2002: lambda e: u8(e.st.atf_c + 40)},
        dtcs=[Dtc("P0700", 0x00, 0x00)],
        mode01={0x01, 0x0D, 0x1C} | ({0xA4} if car.gear_pid_enabled else set()),
        mode09={0x04: lambda e: b"\x01" + ascii_bytes("SIMGOLFDSG7CAL01", 16)})
    return [
        ecm, tcm,
        _uds("ABS", "ABS/ESP (simulatie)", t, tx11=0x713, rx11=0x77D, ext=False, part="SIM5Q0614517", hw="SIMHW-MK100",
             sw="SIM ESP 1.2", system="ABS ESP SIMULATIE", dids=_abs_dids(), latency=0.007,
             dtcs=[Dtc("C0031", 0x29, ST_CONFIRMED | ST_TFSLC, emission=False, snapshot=_snap(900, 7, 60))]),
        _uds("EPS", "Stuurbekrachtiging (simulatie)", t, tx11=0x712, rx11=0x77C, ext=False, part="SIM5Q0909144",
             hw="SIMHW-EPS", sw="SIM EPS 2.0", system="STUURBEKRACHTIGING SIMULATIE", dids=_eps_dids()),
        _uds("IPC", "Instrumentenpaneel (simulatie)", t, tx11=0x714, rx11=0x77E, ext=False, part="SIM5G0920740",
             hw="SIMHW-KOMBI", sw="SIM KOMBI 4.4", system="INSTRUMENTENPANEEL SIMULATIE", dids=_ipc_dids(50.0), latency=0.010),
        _uds("AIRBAG", "Airbagcomputer (simulatie)", t, tx11=0x715, rx11=0x77F, ext=False, part="SIM5Q0959655",
             hw="SIMHW-SRS", sw="SIM SRS 3.0", system="AIRBAG SIMULATIE", dids={0x7001: b"\x00"}, latency=0.012),
        _uds("GATEWAY", "Gateway (simulatie)", t, tx11=0x710, rx11=0x77A, ext=False, part="SIM5Q0907530",
             hw="SIMHW-GW", sw="SIM GW 5.1", system="GATEWAY SIMULATIE", latency=0.006,
             dtcs=[Dtc("U0121", 0x87, ST_PENDING | ST_TFSLC, emission=False)]),
        _uds("BCM", "Centrale elektronica (simulatie)", t, tx11=0x70E, rx11=0x778, ext=False, part="SIM5Q0937084",
             hw="SIMHW-BCM", sw="SIM BCM 6.2", system="BODYCOMPUTER SIMULATIE", latency=0.012, fc_bs=4, fc_stmin=10,
             dids={**_bcm_dids(), 0x0600: lambda e: bytes(e.spec.settings[0x0600])},
             settings={0x0600: bytearray.fromhex("3A004C1200800000F1200000000000000040")}),          # invented; lets somebody practise learning a setting
    ]


def _corolla(car: "VirtualCar") -> list[EcuSpec]:
    t = "CORO"
    ecm = EcuSpec(
        key="ECM", name="Motorregeling 1.8 hybride (simulatie)", address=0x10, obd=True, tx11=0x7E0, ext=False,
        latency=0.006, dids={**_ident(t, "ECM", "SIM89661-0001", "SIMHW-ENG", "SIM 18.2", "MOTORREGELING SIMULATIE"), **_ecm_dids()},
        dtcs=[Dtc("P0172", 0x00, ST_PENDING | ST_TFSLC, snapshot=_snap(2300, 64, 80))],
        mode01=set(HYBRID_PIDS), mode09=_mode09("ECM", "SIMCORO18HYB0001", "7A3B0C11"))
    hv = EcuSpec(
        key="HV", name="Hybride-computer (simulatie)", address=0x18, obd=True, tx11=0x7E2, rx11=0x7EA, ext=False,
        latency=0.008,
        dids={**_ident(t, "HV", "SIM89981-0001", "SIMHW-HV", "SIM HV 6.0", "HYBRIDE SIMULATIE"), **_battery_dids()},
        dtcs=[Dtc("P0A94", 0x00, ST_CONFIRMED | ST_TFSLC, snapshot=_snap(0, 34, 70))],      # DC/DC converter performance
        mode01={0x01, 0x5B}, mode09=_mode09("HV", "SIMCORO18HV000001", "19D40E05"))
    batt = _uds("BATT", "Hybride-accu (simulatie)", t, tx11=0x7E3, rx11=0x7EB, ext=False, part="SIM G9280-0001",
                hw="SIMHW-BATT", sw="SIM BATT 2.1", system="HYBRIDE ACCU SIMULATIE", dids=_battery_dids(), latency=0.010)
    return [
        ecm, hv, batt,
        _uds("ABS", "ABS/VSC (simulatie)", t, tx11=0x7B0, rx11=0x7B8, ext=False, part="SIM89540-0001", hw="SIMHW-VSC",
             sw="SIM VSC 3.3", system="ABS VSC SIMULATIE", dids=_abs_dids(), latency=0.007,
             dtcs=[Dtc("C0040", 0x29, ST_PENDING | ST_TFSLC, emission=False, snapshot=_snap(0, 12, 70))]),
        _uds("EPS", "Stuurbekrachtiging (simulatie)", t, tx11=0x7A0, rx11=0x7A8, ext=False, part="SIM89650-0001",
             hw="SIMHW-EPS", sw="SIM EPS 4.0", system="STUURBEKRACHTIGING SIMULATIE", dids=_eps_dids()),
        _uds("IPC", "Instrumentenpaneel (simulatie)", t, tx11=0x7C0, rx11=0x7C8, ext=False, part="SIM83800-0001",
             hw="SIMHW-METER", sw="SIM METER 2.2", system="INSTRUMENTENPANEEL SIMULATIE", dids=_ipc_dids(43.0), latency=0.010),
        _uds("HVAC", "Klimaatregeling (simulatie)", t, tx11=0x7C4, rx11=0x7CC, ext=False, part="SIM88650-0001",
             hw="SIMHW-AC", sw="SIM AC 1.5", system="KLIMAAT SIMULATIE", dids={0x8001: lambda e: u8(e.st.ambient_c + 40)},
             latency=0.012),
    ]


def _focus(car: "VirtualCar") -> list[EcuSpec]:
    t = "FOCU"
    ecm = EcuSpec(
        key="ECM", name="Motorregeling 1.0 EcoBoost (simulatie)", address=0x10, obd=True, tx11=0x7E0, ext=False, latency=0.005,
        dids={**_ident(t, "ECM", "SIMGV61-12A650", "SIMHW-PCM", "SIM PCM 12.1", "MOTORREGELING SIMULATIE"), **_ecm_dids(), **focus_dids()},
        dtcs=[Dtc("P0171", 0x00, ST_CONFIRMED | ST_TFSLC | ST_WIR, snapshot=_snap(1750, 58, 90)),
              Dtc("P0106", 0x00, ST_PENDING | ST_TFSLC, snapshot=_snap(2100, 77, 91)),
              Dtc("P0128", 0x00, 0x00)],
        mode01=set(FOCUS_PIDS), mode09=_mode09("PCM", "SIMFOCUS10ECO0001", "6E0F4410"), mode06=misfire_mode06(car))
    return [
        ecm,
        _uds("ABS", "ABS/ESP (simulatie)", t, tx11=0x760, rx11=0x768, ext=False, part="SIMGV61-2C405", hw="SIMHW-ABS",
             sw="SIM ABS 5.0", system="ABS ESP SIMULATIE", dids=_abs_dids(), latency=0.007),
        _uds("IPC", "Instrumentenpaneel (simulatie)", t, tx11=0x720, rx11=0x728, ext=False, part="SIMGV61-10849",
             hw="SIMHW-IPC", sw="SIM IPC 3.8", system="INSTRUMENTENPANEEL SIMULATIE", dids=_ipc_dids(47.0), latency=0.010),
        _uds("BCM", "Bodycomputer (simulatie)", t, tx11=0x726, rx11=0x72E, ext=False, part="SIMGV61-14B476",
             hw="SIMHW-BCM", sw="SIM BCM 7.7", system="BODYCOMPUTER SIMULATIE", dids=_bcm_dids(), latency=0.012,
             dtcs=[Dtc("B1318", 0x00, ST_CONFIRMED | ST_TFSLC, emission=False)]),              # battery voltage low
        _uds("PSCM", "Stuurbekrachtiging (simulatie)", t, tx11=0x730, rx11=0x738, ext=False, part="SIMGV61-3D070",
             hw="SIMHW-PSCM", sw="SIM PSCM 2.4", system="STUURBEKRACHTIGING SIMULATIE", dids=_eps_dids()),
        _uds("RCM", "Airbagcomputer (simulatie)", t, tx11=0x737, rx11=0x73F, ext=False, part="SIMGV61-14B321",
             hw="SIMHW-RCM", sw="SIM RCM 1.9", system="AIRBAG SIMULATIE", dids={0x7001: b"\x00"}, latency=0.012),
    ]


def _ev(car: "VirtualCar") -> list[EcuSpec]:
    t = "BEV1"
    vcu = EcuSpec(
        key="ECM", name="Voertuigcomputer VCU (simulatie)", address=0x10, obd=True, tx11=0x7E0, ext=False, latency=0.006,
        dids={**_ident(t, "VCU", "SIMVCU-0001", "SIMHW-VCU", "SIM VCU 3.2", "VOERTUIGCOMPUTER SIMULATIE"),
              0xF40D: lambda e: u8(e.st.speed_kmh), 0x1940: lambda e: u16(e.st.battery_v * 1000)},
        dtcs=[Dtc("P0AFA", 0x00, ST_CONFIRMED | ST_TFSLC | ST_WIR, snapshot={0xF40D: u8(0)})],   # battery system voltage low
        mode01=set(EV_PIDS), mode09=_mode09("VCU", "SIMBEV1VCU000001", "42C81D07"))
    return [
        vcu,
        _uds("BMS", "Hoogspanningsaccu BMS (simulatie)", t, tx11=0x7E3, rx11=0x7EB, ext=False, part="SIMBMS-0001",
             hw="SIMHW-BMS", sw="SIM BMS 5.0", system="BATTERIJBEHEER SIMULATIE", dids=_battery_dids(), latency=0.010,
             dtcs=[Dtc("P0AFA", 0x00, ST_CONFIRMED | ST_TFSLC, emission=False)]),
        _uds("MCU", "Aandrijfomvormer (simulatie)", t, tx11=0x7E2, rx11=0x7EA, ext=False, part="SIMMCU-0001",
             hw="SIMHW-MCU", sw="SIM MCU 2.6", system="ELEKTRISCHE MOTOR SIMULATIE",
             dids={0x5101: lambda e: u8(e.st.ambient_c + 40 + 0.3 * max(0.0, e.st.power_kw)),
                   0x5102: lambda e: int(round(e.st.power_kw * 10)).to_bytes(2, "big", signed=True)}),
        _uds("ABS", "ABS/ESP (simulatie)", t, tx11=0x7B0, rx11=0x7B8, ext=False, part="SIMESP-0001", hw="SIMHW-ESP",
             sw="SIM ESP 4.1", system="ABS ESP SIMULATIE", dids=_abs_dids(), latency=0.007),
        _uds("EPS", "Stuurbekrachtiging (simulatie)", t, tx11=0x7A0, rx11=0x7A8, ext=False, part="SIMEPS-0001",
             hw="SIMHW-EPS", sw="SIM EPS 3.0", system="STUURBEKRACHTIGING SIMULATIE", dids=_eps_dids()),
        _uds("IPC", "Instrumentenpaneel (simulatie)", t, tx11=0x7C0, rx11=0x7C8, ext=False, part="SIMIPC-0001",
             hw="SIMHW-IPC", sw="SIM IPC 6.6", system="INSTRUMENTENPANEEL SIMULATIE", dids=_ipc_dids(None), latency=0.010),
        _uds("BCM", "Bodycomputer (simulatie)", t, tx11=0x743, ext=False, part="SIMBCM-0001", hw="SIMHW-BCM",
             sw="SIM BCM 2.9", system="BODYCOMPUTER SIMULATIE", dids=_bcm_dids(), latency=0.012),
    ]


def _kona(car: "VirtualCar") -> list[EcuSpec]:
    t = "KONA"
    return [
        EcuSpec(key="ECM", name="Voertuigcomputer VCU (simulatie)", address=0x10, obd=True, tx11=0x7E0, ext=False, latency=0.006,
                dids={**_ident(t, "VCU", "SIM36601-0001", "SIMHW-VCU", "SIM VCU 1.9", "VOERTUIGCOMPUTER SIMULATIE"), 0xF40D: lambda e: u8(e.st.speed_kmh)},
                mode01=set(EV_PIDS) - {0xB2}, mode09=_mode09("VCU", "SIMKONAVCU000001", "51B20E77")),
        _uds("BMS", "Hoogspanningsaccu BMS (simulatie)", t, tx11=0x7E4, rx11=0x7EC, ext=False, part="SIM375K4-0001", hw="SIMHW-BMS", sw="SIM BMS 2.3",
             system="BATTERIJBEHEER SIMULATIE", dids=battery_dids(), latency=0.010),
        _uds("ABS", "ABS/ESP (simulatie)", t, tx11=0x7D1, rx11=0x7D9, ext=False, part="SIM58900-0001", hw="SIMHW-ESP", sw="SIM ESP 3.0",
             system="ABS ESP SIMULATIE", dids=_abs_dids(), latency=0.007),
    ]


def _oude(car: "VirtualCar") -> list[EcuSpec]:
    """2006: only the engine computer, OBD only (no UDS), twelve PIDs, slow answers, no freeze of anything but one code."""
    return [EcuSpec(
        key="ECM", name="Motorregeling 1.6 (simulatie)", address=0x10, obd=True, tx11=0x7E0, ext=False, latency=0.085,
        uds=False, obd_modes=OLD_OBD_MODES,
        dtcs=[Dtc("P0420", 0x00, ST_CONFIRMED | ST_TFSLC | ST_WIR, snapshot=_snap(2200, 80, 88)),
              Dtc("P0135", 0x00, ST_PENDING | ST_TFSLC, snapshot=_snap(900, 0, 40))],
        mode01=set(OLD_PIDS),
        mode09={0x02: lambda e: b"\x01" + e.car.vin.encode("ascii")})]


def _x29(car: "VirtualCar") -> list[EcuSpec]:
    t = "PACI"
    ecm = EcuSpec(
        key="ECM", name="Motorregeling 3.6 V6 (simulatie)", address=0x10, obd=True, ext=True, latency=0.005,
        dids={**_ident(t, "ECM", "SIM68311-0001", "SIMHW-PCM", "SIM PCM 9.3", "MOTORREGELING SIMULATIE"), **_ecm_dids()},
        dtcs=[Dtc("P0456", 0x00, ST_CONFIRMED | ST_TFSLC | ST_WIR, snapshot=_snap(1500, 40, 92)),     # EVAP small leak
              Dtc("P0301", 0x00, ST_PENDING | ST_TFSLC, snapshot=_snap(2400, 90, 93))],
        mode01=set(X29_PIDS), mode09=_mode09("ECM", "SIMPACI36PCM0001", "2D6F9A33"))
    tcm = EcuSpec(
        key="TCM", name="Automaatbak 9-traps (simulatie)", address=0x18, obd=True, ext=True, latency=0.009,
        dids={**_ident(t, "TCM", "SIM68312-0001", "SIMHW-TCM", "SIM TCM 4.4", "AUTOMAATBAK SIMULATIE"),
              0x2001: lambda e: bytes([0xFF if e.st.gear < 0 else e.st.gear]), 0x2002: lambda e: u8(e.st.atf_c + 40)},
        dtcs=[Dtc("P0732", 0x00, ST_CONFIRMED | ST_TFSLC, snapshot=_snap(2100, 55, 90))],
        mode01={0x01, 0x0D, 0x1C} | ({0xA4} if car.gear_pid_enabled else set()),
        mode09={0x04: lambda e: b"\x01" + ascii_bytes("SIMPACI9SPDCAL01", 16)})
    return [
        ecm, tcm,
        _uds("ABS", "ABS/ESC (simulatie)", t, address=0x28, ext=True, part="SIM68313-0001", hw="SIMHW-ESC",
             sw="SIM ESC 7.1", system="ABS ESC SIMULATIE", dids=_abs_dids(), latency=0.007, fc_bs=8, fc_stmin=5,
             dtcs=[Dtc("C0035", 0x29, ST_CONFIRMED | ST_TFSLC, emission=False, snapshot=_snap(900, 7, 60))]),
        _uds("EPS", "Stuurbekrachtiging (simulatie)", t, address=0x30, ext=True, part="SIM68314-0001", hw="SIMHW-EPS",
             sw="SIM EPS 2.2", system="STUURBEKRACHTIGING SIMULATIE", dids=_eps_dids()),
        _uds("BCM", "Bodycomputer (simulatie)", t, address=0x40, ext=True, part="SIM68315-0001", hw="SIMHW-BCM",
             sw="SIM BCM 8.0", system="BODYCOMPUTER SIMULATIE", dids=_bcm_dids(), latency=0.012, fc_bs=4, fc_stmin=10),
        _uds("IPC", "Instrumentenpaneel (simulatie)", t, address=0x60, ext=True, part="SIM68316-0001", hw="SIMHW-IPC",
             sw="SIM IPC 5.5", system="INSTRUMENTENPANEEL SIMULATIE", dids=_ipc_dids(68.0), latency=0.010),
        _uds("HVAC", "Klimaatregeling (simulatie)", t, address=0x98, ext=True, part="SIM68317-0001", hw="SIMHW-HVAC",
             sw="SIM HVAC 2.0", system="KLIMAAT SIMULATIE", dids={0x8001: lambda e: u8(e.st.ambient_c + 40)},
             latency=0.012),
    ]


_BUILDERS = {"golf": _golf, "corolla": _corolla, "focus": _focus, "ev": _ev, "oude": _oude, "x29": _x29, "kona": _kona}


def build_profile_specs(car: "VirtualCar") -> list[EcuSpec]:
    """The ECU descriptions of a car other than the Giulia."""
    return _BUILDERS[car.profile.name](car)
