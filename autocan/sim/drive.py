"""Drive cycle of the simulated Alfa Romeo Giulia (Type 952, 2.0 turbo petrol 280 pk, ZF 8HP, MY2024).

A small, deterministic physics-ish model. `DriveCycle.step(dt)` advances time; every ECU and the broadcast
traffic read `DriveCycle.state`. Phases loop: idle -> accelerate -> cruise -> brake -> stand -> accelerate ...
The engine warms up (coolant 20 -> 90 degC in ~3 min), the battery reads 12.4 V with the engine off and
~14.2 V running, the fuel level drops with the fuel actually burnt.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace

# Vehicle constants (public spec sheets of the Giulia 2.0 Veloce; values rounded)
WHEELBASE_M = 2.82
STEERING_RATIO = 11.8
TYRE_CIRCUMFERENCE_M = 2.04            # 225/45 R18
FINAL_DRIVE = 3.09
GEAR_RATIOS = (4.71, 3.14, 2.11, 1.67, 1.29, 1.00, 0.84, 0.67)   # ZF 8HP50
DISPLACEMENT_L = 1.995
TANK_L = 52.0
IDLE_RPM_WARM = 780.0
REFERENCE_TORQUE_NM = 400
AFR_STOICH = 14.7
FUEL_DENSITY_G_PER_L = 745.0

PHASES = (("idle", 14.0), ("accelerate", 16.0), ("cruise", 26.0), ("brake", 9.0), ("stand", 8.0))
HOLD_GEAR_FROM_KMH = 28.0
# Optional reverse manoeuvre after the stand: creep backwards (<= 6 km/h), brake, stand again.
REVERSE_PHASES = (("reverse", 9.0), ("stand", 4.0))
# ZF 8HP reverse ratio: a bit over 3 (Wikipedia "ZF 8HP transmission", gearset tables: R about -3.3 for the 8HP50/70
# family; rounded). PID 0xA4 is unsigned, so reverse is reported as +3.317 and is told apart from 2nd gear (3.14)
# only by the number itself.
REVERSE_RATIO = 3.317
REVERSE_MAX_KMH = 6.0

STYLES = ("standaard", "hard", "eco", "mix", "optrek")
# Alfa Romeo DNA selector: A = Advanced efficiency, N = Natural, D = Dynamic (Giulia owner's handbook).
DRIVE_MODE_A, DRIVE_MODE_N, DRIVE_MODE_D = 0, 1, 2


@dataclass(frozen=True, slots=True)
class DriveStyle:
    """How the accelerate / cruise / brake phases are driven. `standaard` reproduces the original cycle exactly."""
    name: str
    acc_max: float          # m/s2 at standstill
    acc_target: float       # km/h the acceleration tends to
    pedal: float            # pedal % while accelerating
    pedal_swing: float
    cruise_target: float    # km/h
    cruise_set: float
    cruise_load: float
    brake_a: float          # m/s2
    brake_pct: float
    up_rpm: float           # upshift rpm at zero pedal
    up_slope: float         # + this per % pedal
    down_rpm: float         # downshift below this rpm
    load_base: float        # engine load while accelerating = base + amp * pedal
    load_amp: float
    drive_mode: int
    hold_gear: int = 0      # > 0: while accelerating above HOLD_GEAR_FROM_KMH stay in this gear (a clean single-gear pull)


STYLE_TABLE = {
    "standaard": DriveStyle("standaard", 2.6, 118.0, 55.0, 8.0, 112.0, 115.0, 0.28, -3.4, 38.0,
                            2400.0, 12.0, 1150.0, 0.55, 0.25, DRIVE_MODE_N),
    # relaxed: soft pedal, early upshifts (about 1800 rpm), low load
    "eco": DriveStyle("eco", 1.6, 90.0, 24.0, 4.0, 88.0, 90.0, 0.24, -1.6, 14.0,
                      1700.0, 6.0, 1000.0, 0.40, 0.25, DRIVE_MODE_A),
    # flat out: 0-100 km/h in about 6 s, high revs, late upshifts, hard braking
    "hard": DriveStyle("hard", 4.8, 165.0, 90.0, 6.0, 140.0, 140.0, 0.36, -6.0, 70.0,
                       3800.0, 14.0, 1500.0, 0.62, 0.30, DRIVE_MODE_D),
    # flat out in ONE gear (4th) from 28 km/h: what a dyno or a 0-100 pull looks like, which the shifting styles above never give
    # (a gear lasts only 1-2 s there). Not part of "mix"/"alles": a test and demo option (--style optrek).
    "optrek": DriveStyle("optrek", 4.6, 135.0, 95.0, 3.0, 110.0, 110.0, 0.36, -5.0, 60.0,
                         3800.0, 14.0, 1500.0, 0.62, 0.30, DRIVE_MODE_D, hold_gear=4),
}
MIX_ORDER = ("standaard", "eco", "hard")     # one lap each, repeating


@dataclass(frozen=True, slots=True)
class Tune:
    """What differs per simulated car (autocan/sim/cars.py). The defaults are the Alfa Giulia constants above, so a car
    built without a tune drives exactly as before. All values are simulation choices, not measurements of a real car."""
    powertrain: str = "ice"            # "ice" | "hybrid" (engine switches itself off at low speed) | "ev" (never an engine)
    diesel: bool = False
    gear_ratios: tuple[float, ...] = GEAR_RATIOS
    final_drive: float = FINAL_DRIVE
    tyre_circ_m: float = TYRE_CIRCUMFERENCE_M
    displacement_l: float = DISPLACEMENT_L
    tank_l: float = TANK_L
    idle_rpm: float = IDLE_RPM_WARM
    fuel_density: float = FUEL_DENSITY_G_PER_L
    acc_scale: float = 1.0             # multiplies the acceleration of every driving style
    speed_cap_kmh: float = 999.0       # the car never accelerates or cruises above (about) this
    rpm_scale: float = 1.0             # multiplies the shift points (a diesel shifts at lower revs than a petrol engine)
    heat_scale: float = 1.0            # warm-up speed of the engine
    coolant_target_c: float = 90.0
    coolant_start_c: float | None = None
    fuel_start_pct: float | None = None
    odometer_start_km: float | None = None
    # electric / hybrid battery
    battery_kwh: float = 0.0
    soc_start_pct: float = 0.0
    mass_kg: float = 1700.0


DEFAULT_TUNE = Tune()
HYBRID_ICE_ON_KMH, HYBRID_ICE_OFF_KMH = 52.0, 38.0     # the engine joins above / leaves below this speed (with hysteresis)
HYBRID_ICE_ON_PEDAL, HYBRID_ICE_OFF_PEDAL = 55.0, 38.0
HYBRID_MIN_COOLANT_C = 55.0                            # a cold engine keeps running to warm up


@dataclass(slots=True)
class DriveState:
    t: float = 0.0                 # s since the car was switched on
    phase: str = "off"
    ignition: bool = True
    engine_running: bool = False
    run_time_s: float = 0.0        # since engine start
    speed_kmh: float = 0.0
    accel_ms2: float = 0.0
    rpm: float = 0.0
    gear: int = 0                  # 0 = P/N, 1..8
    pedal_pct: float = 0.0         # accelerator pedal
    throttle_pct: float = 0.0
    brake_pct: float = 0.0         # brake pedal travel
    brake_bar: float = 0.0
    load_pct: float = 0.0
    maf_gs: float = 0.0
    map_kpa: float = 101.0
    baro_kpa: float = 101.0
    iat_c: float = 16.0
    ambient_c: float = 16.0
    coolant_c: float = 20.0
    oil_c: float = 20.0
    cat_c: float = 20.0
    atf_c: float = 20.0
    timing_deg: float = 0.0
    stft_pct: float = 0.0
    ltft_pct: float = 2.3
    lambda_cmd: float = 1.0
    lambda_meas: float = 1.0
    o2_b1s2_v: float = 0.45
    fuel_rail_kpa: float = 0.0
    fuel_rate_lh: float = 0.0
    fuel_level_pct: float = 62.0
    battery_v: float = 12.4
    steering_deg: float = 0.0
    steering_rate: float = 0.0
    yaw_rate: float = 0.0          # rad/s
    lat_accel: float = 0.0         # m/s2
    driver_torque_pct: float = 0.0
    actual_torque_pct: float = 0.0
    cruise_active: bool = False
    cruise_set_kmh: float = 0.0
    turn_left: bool = False
    turn_right: bool = False
    odometer_km: float = 23456.7
    trip_km: float = 0.0
    wheel_pulses: float = 0.0      # wheel-impulse counter (ABS), wraps in the encoder
    closed_loop: bool = False
    reverse: bool = False          # selector in R and the car is rolling (or about to roll) backwards
    style: str = "standaard"       # driving style of the current lap: standaard | eco | hard
    drive_mode: int = DRIVE_MODE_N # DNA knob: 0 A, 1 N, 2 D
    timing_retard_deg: float = 0.0 # simulated knock retard (0 unless the knock option is on)
    ready: bool = False            # hybrid / electric car: ready to drive without an engine running
    soc_pct: float = 0.0           # traction battery state of charge (hybrid / electric cars only)
    power_kw: float = 0.0          # traction power, negative = regenerating (electric cars)

    def snapshot(self) -> "DriveState":
        return replace(self)


@dataclass
class DriveCycle:
    seed: int = 1
    state: DriveState = field(default_factory=DriveState)
    reverse: bool = False           # add a reverse manoeuvre to every lap
    style: str = "standaard"        # standaard | hard | eco | mix (mix: normal, eco, hard laps in turn)
    knock: bool = False             # timing retard episodes under load
    manual_mode: int | None = None  # DNA knob forced by the user (None = follows the driving style)
    charger: bool = False           # a battery charger is attached (to try writing on the simulator)
    parked: bool = False            # stay standing with the ignition on and the engine off (to try coding on the simulator)
    tune: Tune = DEFAULT_TUNE       # per-car differences (autocan/sim/cars.py); the default is the Giulia

    def __post_init__(self) -> None:
        if self.style not in STYLES:
            raise ValueError(f"onbekende rijstijl {self.style!r}; kies uit {', '.join(STYLES)}")
        self._rng = random.Random(self.seed)
        tune = self.tune
        if tune.odometer_start_km is not None:
            self.state.odometer_km = tune.odometer_start_km
        if tune.fuel_start_pct is not None:
            self.state.fuel_level_pct = tune.fuel_start_pct
        if tune.coolant_start_c is not None:
            self.state.coolant_c = self.state.oil_c = self.state.atf_c = tune.coolant_start_c
        if tune.battery_kwh:
            self.state.soc_pct = tune.soc_start_pct
        self._knock_rng = random.Random(self.seed * 31 + 7)    # separate: the default cycle stays reproducible
        self._phases = list(PHASES)
        if self.reverse:
            idx = next(i for i, p in enumerate(self._phases) if p[0] == "stand")
            self._phases[idx + 1:idx + 1] = list(REVERSE_PHASES)
        self._phase_idx = -1        # -1 = ignition on, engine off (first seconds only)
        self._phase_t = 0.0
        self._cranking = 0.0
        self._lap = 0
        self._knock_left = 0.0
        self._knock_len = 1.0
        self._knock_depth = 0.0
        self._style = STYLE_TABLE["standaard"]
        self._pick_style()

    def _pick_style(self) -> None:
        name = MIX_ORDER[self._lap % len(MIX_ORDER)] if self.style == "mix" else self.style
        self._style = self._tuned(STYLE_TABLE[name])
        self.state.style = name
        self.state.drive_mode = self.manual_mode if self.manual_mode is not None else self._style.drive_mode

    def _tuned(self, sty: DriveStyle) -> DriveStyle:
        """The driving style as this car drives it (same object when the tune is the default)."""
        t = self.tune
        if t.acc_scale == 1.0 and t.speed_cap_kmh >= 999.0 and t.rpm_scale == 1.0:
            return sty
        cap = t.speed_cap_kmh
        return replace(sty, acc_max=sty.acc_max * t.acc_scale, acc_target=min(sty.acc_target, cap * 1.05),
                       cruise_target=min(sty.cruise_target, cap), cruise_set=min(sty.cruise_set, cap + 3.0),
                       up_rpm=sty.up_rpm * t.rpm_scale, up_slope=sty.up_slope * t.rpm_scale,
                       down_rpm=sty.down_rpm * t.rpm_scale)

    def set_drive_mode(self, mode: int | None) -> None:
        """Turn the DNA knob (0 A, 1 N, 2 D); None gives control back to the driving style."""
        if mode is not None and mode not in (DRIVE_MODE_A, DRIVE_MODE_N, DRIVE_MODE_D):
            raise ValueError("rijmodus moet 0 (A), 1 (N) of 2 (D) zijn")
        self.manual_mode = mode
        self.state.drive_mode = mode if mode is not None else self._style.drive_mode

    # ---- public -------------------------------------------------------------------------------
    def step(self, dt: float) -> DriveState:
        """Advance the model by dt seconds (clamped to 0..1 s so a stalled loop cannot explode values)."""
        dt = max(0.0, min(float(dt), 1.0))
        st = self.state
        st.t += dt
        self._advance_phase(dt)
        self._vehicle(dt)
        self._engine(dt)
        self._thermal(dt)
        self._electrical()
        self._chassis(dt)
        return st

    @property
    def phase(self) -> str:
        return self.state.phase

    # ---- phases -------------------------------------------------------------------------------
    def _advance_phase(self, dt: float) -> None:
        st = self.state
        self._phase_t += dt
        if self._phase_idx == -1:
            st.phase = "contact"
            if self._phase_t >= 3.0 and not self.parked:
                if self.tune.powertrain == "ice":
                    self._cranking = 0.9      # crank for 0.9 s
                else:
                    st.ready = True           # "ready": a hybrid or electric car drives off without cranking
                self._phase_idx, self._phase_t = 0, 0.0
            return
        name, length = self._phases[self._phase_idx]
        if name in ("brake", "reverse") and st.speed_kmh > 0.5:
            length = max(length, self._phase_t + dt)   # keep braking until stopped
        if self._phase_t >= length:
            self._phase_t = 0.0
            first_lap = self._phase_idx == 0                 # leaving the opening idle: still lap 0
            self._phase_idx = (self._phase_idx + 1) % len(self._phases)
            if self._phases[self._phase_idx][0] == "idle":   # loop skips the long idle after the first lap
                self._phase_idx = 1
            if self._phase_idx == 1 and not first_lap:      # a new lap starts with the acceleration
                self._lap += 1
                self._pick_style()
        st.phase = self._phases[self._phase_idx][0]

    def _can_move(self) -> bool:
        st = self.state
        return st.engine_running or st.ready

    # ---- longitudinal ---------------------------------------------------------------------------
    def _vehicle(self, dt: float) -> None:
        st = self.state
        v = st.speed_kmh / 3.6
        phase = st.phase
        sty = self._style
        st.cruise_active = False
        st.reverse = False
        if phase == "accelerate":
            target = sty.acc_target
            a = sty.acc_max * max(0.15, 1.0 - (st.speed_kmh / target) ** 2)
            st.pedal_pct = min(100.0, sty.pedal + sty.pedal_swing * math.sin(self._phase_t * 0.7))
            st.brake_pct = 0.0
        elif phase == "cruise":
            target = sty.cruise_target + 4.0 * math.sin(self._phase_t * 0.15)
            a = max(-1.0, min(1.0, (target / 3.6 - v) * 0.6))
            st.pedal_pct = max(0.0, 21.0 + a * 12.0)
            st.brake_pct = 0.0
            st.cruise_active = self._phase_t > 4.0
            st.cruise_set_kmh = sty.cruise_set
        elif phase == "brake":
            a = sty.brake_a if v > 0.3 else -1.5     # the last bit at walking pace, then standstill
            st.pedal_pct = 0.0
            st.brake_pct = sty.brake_pct if v > 0.3 else 12.0
        elif phase == "reverse":
            # selector in R: creep backwards to REVERSE_MAX_KMH, then brake. speed_kmh stays the magnitude
            # (OBD PID 0D and the wheel-speed messages are unsigned); `reverse` tells the direction.
            st.reverse = True
            vt = REVERSE_MAX_KMH / 3.6
            if self._phase_t < 5.0:
                a = (vt - v) * 0.8
                st.pedal_pct = 9.0 + 3.0 * math.sin(self._phase_t)
                st.brake_pct = 0.0
            else:
                a = -1.2 if v > 0.05 else 0.0
                st.pedal_pct = 0.0
                st.brake_pct = 20.0
        else:  # contact, idle, stand
            a = -1.5 if v > 0.1 else 0.0
            st.pedal_pct = 0.0
            st.brake_pct = 15.0 if self._can_move() else 0.0
        if not self._can_move():
            a = min(a, 0.0)
        v = max(0.0, v + a * dt)
        st.accel_ms2 = a if v > 0.0 else 0.0
        st.speed_kmh = v * 3.6
        dist_km = v * dt / 1000.0
        st.odometer_km += dist_km
        st.trip_km += dist_km
        st.wheel_pulses += v * dt / self.tune.tyre_circ_m * 48.0    # 48 teeth tone wheel
        st.brake_bar = st.brake_pct * 1.6
        # turn signal: left indicator while standing, just before pulling away
        st.turn_left = phase == "stand" and self._phase_t > 4.0 and int(st.t * 1.5) % 2 == 0
        st.turn_right = False

    # ---- engine -------------------------------------------------------------------------------
    def _engine(self, dt: float) -> None:
        st = self.state
        tune = self.tune
        if tune.powertrain == "ev":
            self._electric(dt)
            return
        if tune.powertrain == "hybrid" and st.ready:
            self._hybrid_switch()
        if self._cranking > 0.0:
            self._cranking -= dt
            st.rpm = 220.0 + self._rng.uniform(-20, 20)
            st.engine_running = False
            if self._cranking <= 0.0:
                st.engine_running = True
                st.run_time_s = 0.0
                st.rpm = 1350.0
            self._set_engine_off_values(cranking=True)
            return
        if not st.engine_running:
            st.rpm = 0.0
            self._set_engine_off_values(cranking=False)
            self._battery_step(dt)
            return
        st.run_time_s += dt
        cold = max(0.0, (70.0 - st.coolant_c) / 50.0)      # 1 = cold, 0 = warm
        idle_rpm = tune.idle_rpm + 380.0 * cold
        ratios = tune.gear_ratios
        v = st.speed_kmh / 3.6
        wheel_rpm = v / tune.tyre_circ_m * 60.0
        sty = self._style
        if tune.powertrain == "hybrid":
            # no gearbox to speak of (planetary gearset): the engine revs follow speed and pedal, the gear stays "P/N"
            st.gear = 0
            target = min(5200.0, max(idle_rpm, 1000.0 + 21.0 * st.speed_kmh + 11.0 * st.pedal_pct))
        else:
            # gear selection (D, moderate shift map)
            if st.reverse:
                st.gear = -1                    # R
            elif st.speed_kmh < 1.0:
                st.gear = 1 if st.phase in ("accelerate", "brake", "stand") else 0
            else:
                g = max(1, st.gear)
                up_rpm = sty.up_rpm + sty.up_slope * st.pedal_pct
                while g < len(ratios) and wheel_rpm * tune.final_drive * ratios[g - 1] > up_rpm:
                    g += 1
                while g > 1 and wheel_rpm * tune.final_drive * ratios[g - 1] < sty.down_rpm:
                    g -= 1
                if sty.hold_gear and st.phase == "accelerate" and st.speed_kmh >= HOLD_GEAR_FROM_KMH:
                    g = min(sty.hold_gear, len(ratios))
                st.gear = g
            target = idle_rpm
            if st.gear > 0 and st.speed_kmh >= 1.0:
                target = max(idle_rpm, wheel_rpm * tune.final_drive * ratios[st.gear - 1])
            elif st.gear < 0:
                target = idle_rpm + 55.0 * st.speed_kmh      # creeping in R: a little above idle
        st.rpm += (target - st.rpm) * min(1.0, dt * 6.0)
        st.rpm += self._rng.uniform(-6.0, 6.0)
        # load / air / fuel
        if st.phase == "accelerate":
            load = sty.load_base + sty.load_amp * st.pedal_pct / 100.0
        elif st.phase == "cruise":
            load = sty.cruise_load + 0.15 * st.pedal_pct / 100.0
        elif st.phase == "brake" and st.speed_kmh > 5.0:
            load = 0.10   # overrun (fuel cut)
        else:
            load = 0.19 + 0.06 * cold
        st.load_pct += (load * 100.0 - st.load_pct) * min(1.0, dt * 4.0)
        st.throttle_pct = 4.5 + 0.85 * st.pedal_pct if st.pedal_pct > 0 else 4.5 + 2.0 * cold
        ve = st.load_pct / 100.0
        st.maf_gs = tune.displacement_l * st.rpm / 120.0 * 1.18 * ve * (1.0 + 0.6 * max(0.0, ve - 0.5))
        if tune.diesel:
            # a diesel is not throttled: the intake pressure is ambient plus turbo boost; always lean (lambda 1.2-3.4)
            st.map_kpa = min(260.0, st.baro_kpa + 135.0 * ve ** 1.3)
            st.closed_loop = False
            st.lambda_cmd = max(1.2, 3.4 - 2.2 * ve)
            st.lambda_meas = st.lambda_cmd
            st.stft_pct = st.o2_b1s2_v = 0.0
            st.fuel_rail_kpa = 28000.0 + 130000.0 * ve
            st.timing_retard_deg = 0.0
            st.timing_deg = 2.0 + 10.0 * ve
        else:
            st.map_kpa = min(235.0, 28.0 + 150.0 * ve ** 1.25)
            st.closed_loop = st.coolant_c > 40.0 and st.run_time_s > 20.0 and not (st.phase == "brake" and st.speed_kmh > 5)
            st.lambda_cmd = 1.0 if ve < 0.75 else 0.92
            if st.closed_loop:
                st.stft_pct = 3.0 * math.sin(st.t * 2.1) + self._rng.uniform(-0.8, 0.8)
                st.lambda_meas = st.lambda_cmd + 0.012 * math.sin(st.t * 2.1)
            else:
                st.stft_pct = 0.0
                st.lambda_meas = st.lambda_cmd if load > 0.12 else 2.0
            # P0420 failing catalyst: the downstream sensor mirrors the upstream switching
            st.o2_b1s2_v = 0.45 + 0.33 * math.sin(st.t * 2.1 + 0.4) if st.closed_loop else 0.12
            st.fuel_rail_kpa = 5000.0 + 15000.0 * ve
            st.timing_retard_deg = self._knock_step(dt, ve)
            st.timing_deg = (10.0 + 14.0 * (1.0 - ve) + 4.0 * (1.0 - cold) - (6.0 if st.phase == "accelerate" else 0.0)
                             - st.timing_retard_deg)
        fuel_gs = 0.0 if (st.phase == "brake" and st.speed_kmh > 5.0) else st.maf_gs / (AFR_STOICH * st.lambda_cmd)
        st.fuel_rate_lh = fuel_gs / tune.fuel_density * 3600.0
        st.fuel_level_pct = max(3.0, st.fuel_level_pct - st.fuel_rate_lh / 3600.0 * dt / tune.tank_l * 100.0)
        st.driver_torque_pct = min(100.0, st.pedal_pct * 1.1)
        st.actual_torque_pct = max(0.0, (st.load_pct - 12.0) * 1.15)
        self._battery_step(dt)

    def _hybrid_switch(self) -> None:
        """Hybrid car: decide whether the combustion engine runs. It starts above ~52 km/h or with a firm pedal, always
        runs while cold, stops again below ~38 km/h with a light pedal (hysteresis). Simulation choice, not a measurement."""
        st = self.state
        want = (st.speed_kmh >= HYBRID_ICE_ON_KMH or st.pedal_pct >= HYBRID_ICE_ON_PEDAL
                or st.coolant_c < HYBRID_MIN_COOLANT_C or st.soc_pct < 30.0)
        keep = st.engine_running and (st.speed_kmh >= HYBRID_ICE_OFF_KMH or st.pedal_pct >= HYBRID_ICE_OFF_PEDAL)
        if (want or keep) and not st.engine_running:
            st.engine_running = True
            st.run_time_s = 0.0
            st.rpm = 1100.0
        elif not (want or keep) and st.engine_running:
            st.engine_running = False

    def _battery_step(self, dt: float) -> None:
        """Hybrid traction battery: charges while the engine runs without much load and when braking, drains when it is off."""
        t = self.tune
        st = self.state
        if t.powertrain != "hybrid" or not st.ready:
            return
        v = st.speed_kmh / 3.6
        if st.engine_running:
            rate = 0.012 if st.load_pct < 45.0 else -0.004
        else:
            rate = -0.006 - 0.0006 * st.speed_kmh
        if st.phase == "brake" and v > 1.0:
            rate += 0.05
        st.soc_pct = max(20.0, min(80.0, st.soc_pct + rate * dt * 4.0))

    def _electric(self, dt: float) -> None:
        """Battery-electric car: never an engine. Traction power from rolling, air drag and acceleration; braking
        gives back 60 %. Simulation numbers for a ~1.75 t car, not measured."""
        st = self.state
        t = self.tune
        st.engine_running = False
        st.rpm = 0.0
        st.gear = 0
        v = st.speed_kmh / 3.6
        p = (0.011 * t.mass_kg * 9.81 * v + 0.5 * 1.2 * 0.62 * 2.5 * v ** 3 + t.mass_kg * st.accel_ms2 * v) / 1000.0
        if p < 0.0:
            p *= 0.6
        st.power_kw = p + (0.9 if st.ready else 0.0)
        if t.battery_kwh and st.ready:
            st.soc_pct = max(2.0, st.soc_pct - st.power_kw * dt / 3600.0 / t.battery_kwh * 100.0)
        st.load_pct = max(0.0, min(100.0, st.power_kw / 150.0 * 100.0))
        st.throttle_pct = 0.0
        st.maf_gs = st.fuel_rate_lh = st.fuel_rail_kpa = 0.0
        st.map_kpa = st.baro_kpa
        st.timing_deg = st.stft_pct = 0.0
        st.closed_loop = False
        st.driver_torque_pct = min(100.0, st.pedal_pct * 1.1)
        st.actual_torque_pct = max(0.0, min(100.0, st.load_pct))
        if st.ready:
            st.run_time_s += dt

    def _knock_step(self, dt: float, ve: float) -> float:
        """Timing retard (degrees) of the current knock episode. Episodes start at random under high load, last
        0.8-2 s and pull the ignition back 3-9 degrees (hard laps: more often and deeper). Off unless `knock`."""
        if not self.knock:
            return 0.0
        if self._knock_left > 0.0:
            self._knock_left -= dt
            if self._knock_left <= 0.0:
                self._knock_left = 0.0
                return 0.0
            progress = 1.0 - self._knock_left / self._knock_len
            return self._knock_depth * math.sin(math.pi * progress)
        st = self.state
        if ve >= 0.6 and st.run_time_s > 10.0:
            hard = self._style.name == "hard"
            if self._knock_rng.random() < (0.35 if hard else 0.08) * dt:
                self._knock_len = self._knock_rng.uniform(0.8, 2.0)
                self._knock_left = self._knock_len
                self._knock_depth = self._knock_rng.uniform(4.0, 10.0) if hard else self._knock_rng.uniform(3.0, 7.0)
        return 0.0

    def _set_engine_off_values(self, cranking: bool) -> None:
        st = self.state
        st.gear = 0
        st.timing_retard_deg = 0.0
        st.load_pct = 0.0
        st.maf_gs = 0.4 if cranking else 0.0
        st.map_kpa = st.baro_kpa - (8.0 if cranking else 0.0)
        st.throttle_pct = 4.5
        st.fuel_rate_lh = 0.0
        st.fuel_rail_kpa = 400.0 if cranking else 0.0
        st.timing_deg = 5.0 if cranking else 0.0
        st.stft_pct = 0.0
        st.closed_loop = False
        st.lambda_meas = 1.0
        st.driver_torque_pct = 0.0
        st.actual_torque_pct = 0.0

    # ---- temperatures -------------------------------------------------------------------------
    def _thermal(self, dt: float) -> None:
        st = self.state
        if st.engine_running:
            # ~3 min from 20 degC to the 90 degC thermostat
            heat = (0.30 + 0.6 * st.load_pct / 100.0) * self.tune.heat_scale
            top = self.tune.coolant_target_c
            if st.coolant_c < top - 1.0:
                st.coolant_c = min(top - 1.0, st.coolant_c + heat * dt)
            else:
                st.coolant_c += (top + 1.5 * math.sin(st.t * 0.05) - st.coolant_c) * min(1.0, dt * 0.5)
            st.oil_c += (st.coolant_c + 6.0 - st.oil_c) * min(1.0, dt / 90.0)
            st.atf_c += (st.coolant_c - 5.0 - st.atf_c) * min(1.0, dt / 150.0)
            cat_target = 250.0 + 450.0 * min(1.0, st.load_pct / 60.0) if st.run_time_s > 5 else st.cat_c
            st.cat_c += (cat_target - st.cat_c) * min(1.0, dt / 25.0)
        else:
            st.cat_c += (st.ambient_c - st.cat_c) * min(1.0, dt / 600.0)
        soak = 6.0 if st.speed_kmh < 20.0 and st.engine_running else 1.0
        st.iat_c += (st.ambient_c + soak - st.iat_c) * min(1.0, dt / 30.0)

    def _electrical(self) -> None:
        st = self.state
        if self._cranking > 0.0:
            st.battery_v = 10.6 + self._rng.uniform(-0.2, 0.2)
        elif st.engine_running or (st.ready and self.tune.powertrain != "ice"):
            # alternator, or the DC/DC converter of a hybrid / electric car while it is "ready"
            warm = min(1.0, st.run_time_s / 120.0)
            volts = 14.25 if st.engine_running else 13.9
            st.battery_v = volts - 0.15 * warm + self._rng.uniform(-0.04, 0.04)
        else:
            st.battery_v = (13.5 if self.charger else 12.4) + self._rng.uniform(-0.02, 0.02)

    # ---- lateral ------------------------------------------------------------------------------
    def _chassis(self, dt: float) -> None:
        st = self.state
        prev = st.steering_deg
        if st.phase == "cruise":
            st.steering_deg = 9.0 * math.sin(self._phase_t * 0.45) + 2.0 * math.sin(self._phase_t * 1.7)
        elif st.phase == "reverse":                      # parking: big steering movements
            st.steering_deg = 140.0 * math.sin(self._phase_t * 0.6)
        elif st.phase in ("stand", "idle", "contact"):
            st.steering_deg += (0.0 - st.steering_deg) * min(1.0, dt * 0.8)
        else:
            st.steering_deg = 3.0 * math.sin(self._phase_t * 0.3)
        st.steering_rate = (st.steering_deg - prev) / dt if dt > 0 else 0.0
        v = st.speed_kmh / 3.6
        curvature = math.tan(math.radians(st.steering_deg / STEERING_RATIO)) / WHEELBASE_M
        st.yaw_rate = v * curvature * (-1.0 if st.reverse else 1.0)
        st.lat_accel = v * v * curvature
