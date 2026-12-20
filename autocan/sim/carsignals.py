"""Which signal of a bundled opendbc file carries which simulated quantity, for the cars other than the Giulia. Simulation only.

The simulated broadcast of those cars sends EVERY message of the file the profile names (`CarProfile.dbc`, from
autocan/vehicles/data/opendbc, MIT) with the ids, lengths and bit layouts of that file, so a DBC fingerprint finds the file and
decoding with it gives numbers. The signals listed below follow the simulated drive (speed, revs, steering ...); all
others get a fixed or slowly moving value the way the Giulia's unknown signals do. Units are the units of the DBC (its
`unit` field and scale): where the file does not say a unit, the table says what was assumed.

What is NOT the real thing: counters roll, but checksums are a plain XOR of the other bytes of the frame (the manufacturers'
algorithms are not reproduced), cycle times are estimates, and whether a real car of that make sends these frames this way is
not checked. The files belong to related cars (see CarProfile.notes).
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from types import SimpleNamespace
from typing import Callable

from ..vehicles import dbcs

DEFAULT_PERIOD_MS = 200            # messages without a mapped signal: slow body/comfort traffic
MAPPED_PERIOD_MS = 100             # a mapped message without its own entry in PERIODS
KMH_TO_MPH = 0.621371
G = 9.80665

COUNTER_RE = re.compile(r"(^|_)(X?COUNTER|BZ)$", re.I)
CHECKSUM_RE = re.compile(r"(^|_)(X?CHECKSUM(_\dBIT)?|CRC)$", re.I)


@lru_cache(maxsize=8)
def load_dbc(name: str):
    """A bundled opendbc file as a cantools database (strict=False, like the rest of the app). `name` without .dbc."""
    import cantools

    text = dbcs.read_text(f"{name}.dbc")
    if text is None:
        raise FileNotFoundError(f"opendbc-bestand {name}.dbc ontbreekt in autocan/vehicles/data/opendbc")
    return cantools.database.load_string(text, database_format="dbc", strict=False)


def quantities(st, tune) -> SimpleNamespace:
    """The simulated quantities in the units the tables below need."""
    v = st.speed_kmh / 3.6
    wheel_r = tune.tyre_circ_m / (2 * math.pi)
    rate = st.steering_rate
    d = st.yaw_rate * 0.78
    wheels = {"fl": max(0.0, v - d), "fr": max(0.0, v + d), "rl": max(0.0, v - d * 0.97), "rr": max(0.0, v + d * 0.97)}
    return SimpleNamespace(
        speed_kmh=st.speed_kmh, speed_mph=st.speed_kmh * KMH_TO_MPH, rpm=st.rpm, gear=max(0, st.gear),
        pedal_pct=st.pedal_pct, pedal_frac=st.pedal_pct / 100.0, throttle_pct=st.throttle_pct, load_pct=st.load_pct,
        brake_on=1 if st.brake_pct > 5 else 0, brake_bar=st.brake_bar, brake_frac=st.brake_pct / 100.0,
        steer_deg=st.steering_deg, steer_abs=abs(st.steering_deg), steer_neg=1 if st.steering_deg < 0 else 0,
        steer_rate=rate, steer_rate_abs=abs(rate), steer_rate_neg=1 if rate < 0 else 0,
        yaw_rad=st.yaw_rate, yaw_deg=math.degrees(st.yaw_rate), yaw_deg_abs=abs(math.degrees(st.yaw_rate)),
        yaw_neg=1 if st.yaw_rate < 0 else 0, lat_ms2=st.lat_accel, lat_g=st.lat_accel / G, long_ms2=st.accel_ms2,
        coolant_c=st.coolant_c, oil_c=st.oil_c, iat_c=st.iat_c, ambient_c=st.ambient_c, map_bar=st.map_kpa / 100.0,
        fuel_l=st.fuel_level_pct / 100.0 * tune.tank_l, odometer_km=st.odometer_km, battery_v=st.battery_v,
        engine_on=1 if st.engine_running else 0, ready=1 if (st.engine_running or st.ready) else 0,
        standing=1 if st.speed_kmh < 0.5 else 0, turn_left=1 if st.turn_left else 0, turn_right=1 if st.turn_right else 0,
        overrun=1 if (st.engine_running and st.load_pct < 12.0 and st.speed_kmh > 5) else 0,
        idle_rpm=tune.idle_rpm, cruise_kmh=st.cruise_set_kmh if st.cruise_active else 0.0,
        oil_bar=1.0 + st.rpm / 1500.0 if st.engine_running else 0.0,
        wheel_fl_kmh=wheels["fl"] * 3.6, wheel_fr_kmh=wheels["fr"] * 3.6, wheel_rl_kmh=wheels["rl"] * 3.6,
        wheel_rr_kmh=wheels["rr"] * 3.6,
        wheel_fl_mph=wheels["fl"] * 3.6 * KMH_TO_MPH, wheel_fr_mph=wheels["fr"] * 3.6 * KMH_TO_MPH,
        wheel_rl_mph=wheels["rl"] * 3.6 * KMH_TO_MPH, wheel_rr_mph=wheels["rr"] * 3.6 * KMH_TO_MPH,
        wheel_fl_rad=wheels["fl"] / wheel_r, wheel_fr_rad=wheels["fr"] / wheel_r, wheel_rl_rad=wheels["rl"] / wheel_r,
        wheel_rr_rad=wheels["rr"] / wheel_r,
        steer_coarse=round(st.steering_deg / 1.5) * 1.5, steer_fraction=st.steering_deg - round(st.steering_deg / 1.5) * 1.5,
    )


Table = dict[str, dict[str, Callable[[SimpleNamespace], float]]]


def _t(**messages: dict[str, str]) -> Table:
    """{message: {signal: quantity name}} -> {message: {signal: getter}}"""
    return {m: {s: (lambda q, k=k: getattr(q, k)) for s, k in sigs.items()} for m, sigs in messages.items()}


# ---- vw_mqb.dbc (opendbc, MIT) -------------------------------------------------------------------------------------
# Signs of angles and rates are separate bit fields in these files (…_VZ_…); 1 = negative is how opendbc reads them.
VW_MQB: Table = _t(
    ESP_21={"ESP_v_Signal": "speed_kmh", "ESP_QBit_v_Signal": "ready"},
    ESP_19={"ESP_VL_Radgeschw_02": "wheel_fl_kmh", "ESP_VR_Radgeschw_02": "wheel_fr_kmh",
            "ESP_HL_Radgeschw_02": "wheel_rl_kmh", "ESP_HR_Radgeschw_02": "wheel_rr_kmh"},
    ESP_02={"ESP_Gierrate": "yaw_deg_abs", "ESP_VZ_Gierrate": "yaw_neg", "ESP_Querbeschleunigung": "lat_g",
            "ESP_Laengsbeschl": "long_ms2", "ESP_Stillstandsflag": "standing"},
    ESP_05={"ESP_Bremsdruck": "brake_bar", "ESP_Fahrer_bremst": "brake_on"},
    LWI_01={"LWI_Lenkradwinkel": "steer_abs", "LWI_VZ_Lenkradwinkel": "steer_neg", "LWI_Lenkradw_Geschw": "steer_rate_abs",
            "LWI_VZ_Lenkradw_Geschw": "steer_rate_neg"},
    Motor_12={"MO_Drehzahl_01": "rpm"},
    Motor_04={"MO_Anzeigedrehz": "rpm", "MO_Istgang": "gear", "MO_Ladedruck": "map_bar", "MO_Oeldruck": "oil_bar"},
    Motor_20={"MO_Fahrpedalrohwert_01": "pedal_pct", "MO_Schubabschaltung": "overrun", "MO_Solldrehz_Leerlauf": "idle_rpm"},
    Motor_07={"MO_Kuehlmittel_Temp": "coolant_c", "MO_Oel_Temp": "oil_c", "MO_Ansaugluft_Temp": "iat_c"},
    Motor_14={"MO_Motor_laeuft": "engine_on", "MO_Fahrer_bremst": "brake_on", "MO_Kl_75": "ready"},
    Kombi_01={"KBI_angez_Geschw": "speed_kmh"},
    Kombi_02={"KBI_Kilometerstand": "odometer_km", "KBI_Inhalt_Tank": "fuel_l", "KBI_Aussen_Temp_gef": "ambient_c"},
    OBD_01={"OBD_Eng_Cool_Temp": "coolant_c", "OBD_Calc_Load_Val": "load_pct", "OBD_Abs_Pedal_Pos": "pedal_pct",
            "OBD_Abs_Throttle_Pos": "throttle_pct"},
    Klemmen_Status_01={"ZAS_Kl_S": "ready", "ZAS_Kl_15": "ready", "ZAS_Kl_X": "ready"},
    Blinkmodi_02={"Left_Turn_Exterior_Bulb_1": "turn_left", "Left_Turn_Exterior_Bulb_2": "turn_left",
                  "Right_Turn_Exterior_Bulb_1": "turn_right", "Right_Turn_Exterior_Bulb_2": "turn_right"},
)
VW_MQB_PERIODS = {"ESP_21": 20, "ESP_19": 20, "ESP_02": 20, "ESP_05": 20, "LWI_01": 20, "Motor_12": 20, "Motor_04": 20,
                  "Motor_20": 20, "Kombi_01": 50, "Motor_14": 50, "OBD_01": 100, "Motor_07": 100, "Kombi_02": 500,
                  "Klemmen_Status_01": 100, "Blinkmodi_02": 100}

# ---- toyota_prius_2010_pt.dbc (opendbc, MIT): speeds in mph in this file (its `unit`), pedal as a fraction ------------
TOYOTA: Table = _t(
    SPEED={"SPEED": "speed_mph"},
    WHEEL_SPEEDS={"WHEEL_SPEED_FL": "wheel_fl_mph", "WHEEL_SPEED_FR": "wheel_fr_mph", "WHEEL_SPEED_RL": "wheel_rl_mph",
                  "WHEEL_SPEED_RR": "wheel_rr_mph"},
    POWERTRAIN={"ENGINE_RPM": "rpm"},
    GAS_PEDAL={"GAS_PEDAL": "pedal_frac"},
    STEER_ANGLE_SENSOR={"STEER_ANGLE": "steer_coarse", "STEER_FRACTION": "steer_fraction", "STEER_RATE": "steer_rate"},
    BRAKE_MODULE={"BRAKE_PRESSED": "brake_on"},
    ACCELEROMETER={"ACCEL_X": "long_ms2"},
    PCM_CRUISE={"ACCEL_NET": "long_ms2", "GAS_RELEASED": "standing"},
)
TOYOTA_PERIODS = {"SPEED": 20, "WHEEL_SPEEDS": 20, "POWERTRAIN": 20, "STEER_ANGLE_SENSOR": 20, "GAS_PEDAL": 20,
                  "BRAKE_MODULE": 50, "ACCELEROMETER": 20, "PCM_CRUISE": 50}

# ---- ford_cgea1_2_ptcan_2011.dbc (opendbc, MIT): wheel speeds in rad/s, yaw in rad/s ---------------------------------
FORD: Table = _t(
    EngVehicleSpThrottle_CG1={"EngAout_N_Actl": "rpm", "Veh_V_ActlEng": "speed_kmh", "ApedPos_Pc_ActlArb": "pedal_pct",
                              "Veh_V_RqCcSet": "cruise_kmh"},
    WheelSpeed_CG1={"WhlFl_W_Meas": "wheel_fl_rad", "WhlFr_W_Meas": "wheel_fr_rad", "WhlRl_W_Meas": "wheel_rl_rad",
                    "WhlRr_W_Meas": "wheel_rr_rad"},
    BrakeSnData_2_CG1={"SteWhlComp_An_Est": "steer_deg", "StopLamp_B_RqBrk": "brake_on"},
    Yaw_Data={"VehYaw_W_Actl": "yaw_rad"},
    Accel_Data={"VehLat_A_Actl": "lat_ms2", "VehLong_A_Actl": "long_ms2"},
    Engine_Data_6={"EngClnt_Te_Actl": "coolant_c", "EngOil_Te_Actl": "oil_c"},
    EngineData_3_CG1={"AirAmb_Te_ActlFilt": "ambient_c"},
    EngineData_1_CG1={"TurboBoostPressure": "map_bar"},
    EngineData_2_CG1={"TrnAin_N_SpcEcho": "rpm"},
)
FORD_PERIODS = {"EngVehicleSpThrottle_CG1": 20, "WheelSpeed_CG1": 20, "BrakeSnData_2_CG1": 20, "Yaw_Data": 20,
                "Accel_Data": 20, "EngineData_1_CG1": 50, "EngineData_2_CG1": 50, "Engine_Data_6": 100,
                "EngineData_3_CG1": 100}

# ---- byd_atto3.dbc (opendbc, MIT): kph; the pedal values are fractions (the file gives no unit) ----------------------------
BYD: Table = _t(
    WHEEL_SPEED={"WHEELSPEED_FL": "wheel_fl_kmh", "WHEELSPEED_FR": "wheel_fr_kmh", "WHEELSPEED_BL": "wheel_rl_kmh",
                 "WHEELSPEED_BR": "wheel_rr_kmh"},
    WHEELSPEED_CLEAN={"WHEELSPEED_CLEAN": "speed_kmh"},
    STEER_MODULE_2={"STEER_ANGLE_2": "steer_deg"},
    STEERING_MODULE_ADAS={"STEER_ANGLE": "steer_deg"},
    PEDAL={"GAS_PEDAL": "pedal_frac", "BRAKE_PEDAL": "brake_frac"},
    STALKS={"LEFT_BLINKER": "turn_left", "RIGHT_BLINKER": "turn_right"},
    DRIVE_STATE={"BRAKE_PRESSED": "brake_on"},
)
BYD_PERIODS = {"WHEEL_SPEED": 20, "WHEELSPEED_CLEAN": 20, "STEER_MODULE_2": 20, "PEDAL": 20, "DRIVE_STATE": 50,
               "STALKS": 100}

# the Pacifica file has no named speed/revs signals at all (radar tracks): nothing is mapped, every value is noise
PACIFICA: Table = {}

TABLES: dict[str, tuple[Table, dict[str, int]]] = {
    "vw_mqb": (VW_MQB, VW_MQB_PERIODS),
    "toyota_prius_2010_pt": (TOYOTA, TOYOTA_PERIODS),
    "ford_cgea1_2_ptcan_2011": (FORD, FORD_PERIODS),
    "byd_atto3": (BYD, BYD_PERIODS),
    "chrysler_pacifica_2017_hybrid_private_fusion": (PACIFICA, {}),
}


class Mapper:
    """Signal values and cycle times of one car's broadcast."""

    def __init__(self, dbc_name: str, tune):
        self.table, self.periods = TABLES.get(dbc_name, ({}, {}))
        self.tune = tune
        self._q_t = -1.0
        self._q: SimpleNamespace | None = None

    def period(self, message: str) -> float:
        ms = self.periods.get(message)
        if ms is None:
            ms = MAPPED_PERIOD_MS if message in self.table else DEFAULT_PERIOD_MS
        return ms / 1000.0

    def values(self, message: str, st) -> dict[str, float]:
        sigs = self.table.get(message)
        if not sigs:
            return {}
        if self._q is None or st.t != self._q_t:
            self._q, self._q_t = quantities(st, self.tune), st.t
        return {name: fn(self._q) for name, fn in sigs.items()}
