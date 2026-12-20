"""Synthetic signal streams for the DRIVE tests: a tiny believable car that publishes PID-keyed signals on a SignalBus
with an explicit clock, so DerivedSignals / TripRecorder / PerfTimers can be tested without wall-clock time."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from autocan.kb import giulia
from autocan.session.signals import SignalBus

T0 = 1_700_000_000.0
STEP = 0.25


@dataclass
class Seg:
    """One scenario segment: constant longitudinal acceleration (m/s2) and pedal (%) for `dur` seconds."""
    dur: float
    accel: float
    pedal: float = 20.0
    load: float | None = None          # engine load %, default derived from pedal
    force_gear: int | None = None
    advance_offset: float = 0.0        # degrees added to the normal ignition advance (negative = retard)
    speed_cap: float | None = None
    engine_on: bool = True
    volts: float | None = None


@dataclass
class SimCar:
    bus: SignalBus
    rec: object | None = None          # TripRecorder (tick() is called every 0.5 s)
    t: float = T0
    speed: float = 0.0
    gear: int = 1
    coolant: float = 85.0
    scale: float = 1.0                 # tyre / final drive error (rpm per km/h multiplier)
    profile: giulia.GearProfile = giulia.GIULIA_2_0_PETROL
    a4: bool = False                   # publish PID A4 (transmission ratio)
    fuel_pid: bool = False             # publish PID 5E fuel rate
    lam: bool = True                   # publish wide-band lambda
    maf: bool = True
    shift_retard: bool = True
    stft: float = 1.0
    ltft: float = 2.0
    volts: float = 14.1
    oil: float | None = None
    boost: bool = True
    engine_type: str | None = "benzine"
    speed_noise: bool = False
    hold_coolant: bool = False
    _shift_until: float = -1.0
    _n: int = field(default=0)
    _tick_acc: float = 0.0

    def get(self, key: str, max_age: float = 3.0):
        """Fresh value on the simulated clock (the bus default would use wall-clock time)."""
        return self.bus.fresh(key, max_age, now=self.t)

    def idle_rpm(self) -> float:
        cold = max(0.0, (70.0 - self.coolant) / 50.0)
        return 780.0 + 380.0 * cold

    def advance_base(self, rpm: float, load: float) -> float:
        return 32.0 - 0.18 * load - 0.0008 * rpm + (6.0 if load < 30 else 0.0)

    def run(self, segs: list[Seg]) -> None:
        for s in segs:
            steps = int(round(s.dur / STEP))
            for _ in range(steps):
                self.step(s)

    def step(self, s: Seg) -> None:
        dt = STEP
        self.t += dt
        self._n += 1
        t = self.t
        v_ms = self.speed / 3.6
        if s.engine_on:
            v_ms = max(0.0, v_ms + s.accel * dt)
        else:
            v_ms = max(0.0, v_ms - 1.0 * dt)
        self.speed = v_ms * 3.6
        if s.speed_cap is not None:
            self.speed = min(self.speed, s.speed_cap)
        # gear
        if s.force_gear is not None:
            if s.force_gear != self.gear:
                self._shift_until = t + 0.5
            self.gear = s.force_gear
        else:
            while self.gear < 8 and self.speed * self.profile.rpm_per_kmh(self.gear, self.scale) > 2500 + 14 * s.pedal:
                self.gear += 1
                self._shift_until = t + 0.5
            while self.gear > 1 and self.speed * self.profile.rpm_per_kmh(self.gear, self.scale) < 1250:
                self.gear -= 1
                self._shift_until = t + 0.5
            if self.speed < 2:
                self.gear = 1
        k = self.profile.rpm_per_kmh(self.gear, self.scale)
        rpm = max(self.idle_rpm(), self.speed * k) if s.engine_on else 0.0
        if s.engine_on and self.speed >= 8 and t < self._shift_until:
            rpm *= 0.97                                  # a small dip during the shift
        load = s.load if s.load is not None else (12.0 + 0.8 * s.pedal if s.engine_on else 0.0)
        shifting = t < self._shift_until and self.shift_retard
        adv = self.advance_base(rpm, load) + s.advance_offset - (7.0 if shifting else 0.0)
        # publish (explicit timestamps)
        pub = self.bus.publish
        pub("rpm", round(rpm), "tpm", "obd", "", t)
        pub("speed", int(round(self.speed)) if not self.speed_noise else int(round(self.speed)), "km/u", "obd", "", t + 0.01)
        if self._n % 2 == 0:
            pub("timing_advance", round(adv * 2) / 2, "°", "obd", "", t)
            pub("pedal_d", s.pedal, "%", "obd", "", t)
        if self._n % 4 == 0:
            if s.engine_on and not self.hold_coolant:
                self.coolant = min(92.0, self.coolant + 0.3)
            pub("coolant_temp", round(self.coolant), "°C", "obd", "", t)
            pub("engine_load", round(load), "%", "obd", "", t)
            volts = s.volts if s.volts is not None else (self.volts if s.engine_on else 12.4)
            pub("ecu_voltage", volts, "V", "obd", "", t)
            pub("stft_b1", self.stft, "%", "obd", "", t)
            pub("ltft_b1", self.ltft, "%", "obd", "", t)
            if self.oil is not None:
                pub("oil_temp", self.oil, "°C", "obd", "", t)
            if self.engine_type:
                pub("engine_type", self.engine_type, "", "obd", "", t)
            mp = 30 + 1.8 * load if s.engine_on else 100
            if self.boost:
                pub("map", round(mp), "kPa", "obd", "", t)
                pub("baro", 101, "kPa", "obd", "", t)
            if self.maf and s.engine_on:
                maf = 1.995 * rpm / 120.0 * 1.18 * load / 100.0
                pub("maf", round(maf, 2), "g/s", "obd", "", t)
            if self.lam and s.engine_on:
                pub("lambda_s1", 1.0 if s.accel > -2.5 else 1.95, "", "obd", "", t)
            if self.a4 and s.engine_on and self.speed >= 3:
                pub("gear_ratio", self.profile.ratios[self.gear - 1], "", "obd", "", t)
            if self.fuel_pid and s.engine_on:
                maf = 1.995 * rpm / 120.0 * 1.18 * load / 100.0
                pub("fuel_rate", round(maf / 14.1 / 750.0 * 3600.0, 2), "L/u", "obd", "", t)
        if self.rec is not None and self._n % 2 == 0:
            self.rec.tick(t)


def accelerate(to_kmh: float, accel: float = 1.5, pedal: float = 40.0) -> Seg:
    return Seg(dur=to_kmh / 3.6 / accel, accel=accel, pedal=pedal)


def cruise(dur: float, pedal: float = 22.0) -> Seg:
    return Seg(dur=dur, accel=0.0, pedal=pedal)


def brake(from_kmh: float, decel: float = 1.5) -> Seg:
    return Seg(dur=from_kmh / 3.6 / decel + 0.5, accel=-decel, pedal=0.0, load=8.0)
