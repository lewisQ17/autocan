"""DerivedSignals: values the car does not report directly, computed from the live signals on the SignalBus.

Published keys (all `afgeleid.*`; unknown is published as None or simply not at all, never as a guess):
* versnelling, versnelling_bron   gear 1..8. Source "pid_a4" (the car reports its transmission ratio, PID 0xA4) or
                                  "geschat" (estimated from rpm / speed against the ZF 8HP ratios of kb.giulia). The
                                  estimate refuses (None) at low speed, during shifts, with an ambiguous match, or when the
                                  ratios do not fit this car at all.
* boost_kpa                       MAP minus barometric pressure (PID 0x33, or the MAP seen with the engine off). Unknown
                                  when neither is known: no standard atmosphere is assumed.
* verbruik_lh, verbruik_l100, verbruik_bron   fuel use ESTIMATE from fuel-rate PIDs, else from MAF and lambda.
* vermogen_kw                     ESTIMATE from actual-torque % x reference torque x rpm.
* versnelling_g, versnelling_ms2  longitudinal acceleration from speed (least squares over ~1 s).
* lambda, lambda_bron             measured (wide-band PID 0x24) else commanded (PID 0x44).
* klop_indicatie, ontsteking_terugname   INDIRECT knock indicator: ignition advance (PID 0x0E) dropping below its own recent
                                  median for the same rpm/load bin under load. Standard OBD has no knock sensor data, and
                                  gearbox torque intervention or heat give the same picture, so this is "indirect".
* gaspedaal, accu, achteruit, motor_draait   convenience values with a fallback chain (see the methods).

The module is event driven: it subscribes to the bus and uses the timestamp of the arriving signal as "now", so tests can
feed synthetic streams with their own clock. It never raises into the bus (the bus logs listener errors anyway).
"""
from __future__ import annotations

import logging
import math
import statistics
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from ..kb import giulia
from ..kb.giulia import GearProfile
from .aliases import ALIASES_NL
from .signals import ALIASES, Signal, SignalBus

log = logging.getLogger("autocan.session.derived")

ALIASES.update(ALIASES_NL)          # Dutch names for scripts (idempotent)

# ---- constants -----------------------------------------------------------------------------------------------------------
REPUBLISH_EVERY = 0.5        # re-publish an unchanged value this often so it does not go stale
FRESH = 2.0                  # inputs older than this are unknown here
# Fuel: Belgian pump petrol is E10 (stoichiometric air-fuel ratio ~14.1, ~750 g/l); diesel 14.5 / 832 g/l.
# Wikipedia "Air-fuel ratio" (14.7 for E0 petrol, 14.5 diesel); ethanol lowers the stoichiometric ratio.
AFR_PETROL_E10, DENSITY_PETROL = 14.1, 750.0
AFR_DIESEL, DENSITY_DIESEL = 14.5, 832.0
LAMBDA_FUEL_CUT = 1.9        # wide-band lambda this high on a petrol engine means no fuel is injected (overrun)
GEAR_MIN_SPEED = 8.0         # km/h; below this the torque converter slips too much for a ratio estimate
GEAR_MIN_RPM = 600.0
GEAR_TOL = 0.09              # |ln(observed / expected)| accepted for the best gear
GEAR_MARGIN = 2.0            # second best must be at least this many times further away
SHIFT_RPM_SLOPE = 4000.0     # rpm/s above this: shifting, do not trust
KNOCK_MIN_LOAD = 60.0
KNOCK_MIN_RPM = 1500.0
KNOCK_DEADBAND = 1.5         # degrees of retard that count as nothing
KNOCK_FULL = 6.0             # degrees of retard that map to 1.0
KNOCK_BIN_MIN = 8


@dataclass(slots=True)
class _Bin:
    vals: deque = field(default_factory=lambda: deque(maxlen=30))
    retard_since: float | None = None
    prev_base: float | None = None      # baseline from before a lasting retard: the engine is compared with it until it recovers


REVERSE_MAX_KMH = 45.0       # nobody reverses faster; above this a reverse ratio cannot explain the rpm/speed pair


def match_gear(profile: GearProfile, speed_kmh: float, rpm: float, scale: float = 1.0,
               reverse_possible: bool = False) -> tuple[int | None, str]:
    """Best gear for an rpm/speed pair, or (None, reason). Pure function, used by the estimator and the tests.

    The speed PID has no sign, so the car may be reversing. With `reverse_possible` (the direction is not known to be
    forward) a pair that the reverse ratio explains as well as the best forward gear is ambiguous, not a gear."""
    if speed_kmh < GEAR_MIN_SPEED:
        return None, "snelheid te laag"
    if rpm < GEAR_MIN_RPM:
        return None, "toerental te laag"
    k = rpm / speed_kmh
    table = profile.k_table(scale)
    if reverse_possible and speed_kmh <= REVERSE_MAX_KMH and profile.reverse_ratio > 0:
        k_rev = profile.rpm_per_kmh(1, scale) * profile.reverse_ratio / profile.ratios[0]
        fwd = min(abs(math.log(k / kg)) for _, kg in table)
        if abs(math.log(k / k_rev)) <= max(GEAR_TOL, fwd * GEAR_MARGIN):
            return None, "kan ook achteruit zijn"
    errs = sorted((abs(math.log(k / kg)), g) for g, kg in table)
    best, g = errs[0]
    second = errs[1][0]
    kmax, kmin = table[0][1], table[-1][1]
    if k > kmax * 1.12 or k < kmin * 0.88:
        return None, "past bij geen enkele versnelling (slip of andere verhouding)"
    if best > GEAR_TOL:
        return None, "past niet bij een versnelling"
    if second < GEAR_MARGIN * best:
        return None, "twijfel tussen twee versnellingen"
    return g, "ok"


class DerivedSignals:
    REQUIRED_PIDS: list[int] = [
        0x0C, 0x0D, 0x05, 0x04, 0x0B, 0x0E, 0x10, 0x11, 0x42, 0x49, 0x24, 0x44, 0x06, 0x07, 0x33, 0x5E, 0xA4, 0x62,
        0x63, 0x01, 0x5C, 0x0F,
    ]
    #: every `afgeleid.<name>` this class can publish (a test checks the Dutch aliases against this list)
    PUBLISHED: tuple[str, ...] = (
        "versnelling", "versnelling_bron", "versnelling_g", "versnelling_ms2", "boost_kpa", "verbruik_lh", "verbruik_l100",
        "verbruik_bron", "vermogen_kw", "lambda", "lambda_bron", "klop_indicatie", "ontsteking_terugname", "gaspedaal",
        "accu", "achteruit", "motor_draait")
    #: the two PIDs that matter for gear, acceleration and 0-100 timing; poll these fastest
    FAST_PIDS: list[int] = [0x0D, 0x0C]

    def __init__(self, bus: SignalBus, profile: GearProfile | None = None):
        self.bus = bus
        self.profile: GearProfile = profile or giulia.GIULIA_2_0_PETROL
        #: the gear estimate uses one car's ratios; the session switches it on only for a car that matches (default on for tests)
        self.gear_profile_ok = True
        self._off = None
        self._pub_cache: dict[str, tuple[Any, float]] = {}
        self._speed_hist: deque[tuple[float, float]] = deque(maxlen=64)
        self._accel: float | None = None
        self._rpm_prev: tuple[float, float] | None = None
        self._rpm_slope = 0.0
        # gear
        self._gear: int | None = None
        self._gear_src: str | None = None
        self._gear_cand: tuple[int, float] | None = None       # (candidate, first seen)
        self._gear_last_ok = -1e9
        self._last_shift_t = -1e9
        self._k_prev: tuple[float, float] | None = None
        self._knock_prev: tuple[float, float] | None = None
        self._scale_samples: deque[float] = deque(maxlen=60)
        self._scale = 1.0
        self._steady: deque[bool] = deque(maxlen=100)
        self._profile_bad_until = -1.0
        self._warned_ratio = False
        # boost
        self._baro_off: tuple[float, float] | None = None
        # fuel
        self._ema_lh: float | None = None
        self._ema_v: float | None = None
        self._ema_t: float | None = None
        self._torque_ref: tuple[float, float] | None = None
        # knock
        self._bins: dict[tuple[int, int], _Bin] = {}
        self._routes = {
            "speed": (self._on_speed,),
            "rpm": (self._on_rpm,),
            "gear_ratio": (self._on_a4,),
            "map": (self._on_boost,), "baro": (self._on_boost,),
            "maf": (self._on_fuel,), "lambda_s1": (self._on_lambda, self._on_fuel),
            "lambda_commanded": (self._on_lambda, self._on_fuel),
            "fuel_rate": (self._on_fuel,), "engine_fuel_rate": (self._on_fuel,),
            "timing_advance": (self._on_timing,),
            "torque_actual": (self._on_power,), "torque_ref": (self._on_torque_ref,),
            "friction_torque": (self._on_power,),
            "ecu_voltage": (self._on_accu,), "systeem.accu": (self._on_accu,),
            "pedal_d": (self._on_pedal,), "pedal_rel": (self._on_pedal,), "dbc.ENGINE_1.ACCEL_PEDAL": (self._on_pedal,),
            "dbc.ENGINE_1.REVERSE": (self._on_reverse,), "geleerd.achteruit": (self._on_reverse,),
        }

    # ---- lifecycle -------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._off is None:
            self._off = self.bus.subscribe(self._on_signal)

    def stop(self) -> None:
        if self._off is not None:
            self._off()
            self._off = None

    def status(self) -> dict:
        return {"versnelling": self._gear, "bron": self._gear_src, "schaal": round(self._scale, 3),
                "profiel": self.profile.name, "profiel_past": self._profile_bad_until < 0}

    def set_profile(self, profile: GearProfile) -> None:
        self.profile = profile
        self._scale_samples.clear()
        self._scale = 1.0
        self._steady.clear()
        self._profile_bad_until = -1.0

    # ---- plumbing --------------------------------------------------------------------------------------------------------
    def _on_signal(self, sig: Signal) -> None:
        fns = self._routes.get(sig.key)
        if not fns:
            return
        for fn in fns:
            try:
                fn(sig)
            except Exception:  # noqa: BLE001 - a bug in one derivation must not stop the others
                log.exception("afgeleide waarde faalde (%s)", sig.key)

    def _f(self, key: str, now: float, max_age: float = FRESH) -> Any | None:
        s = self.bus.get(key)
        if s is None or s.value is None or now - s.t > max_age or s.t - now > 5.0:
            return None
        return s.value

    def _num(self, key: str, now: float, max_age: float = FRESH) -> float | None:
        v = self._f(key, now, max_age)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        return float(v)

    def _pub(self, name: str, value: Any, t: float, unit: str = "", label: str = "") -> None:
        """Publish afgeleid.<name> when the value changed or REPUBLISH_EVERY passed."""
        key = "afgeleid." + name
        last = self._pub_cache.get(key)
        if last is not None and last[0] == value and t - last[1] < REPUBLISH_EVERY:
            return
        self._pub_cache[key] = (value, t)
        self.bus.publish(key, value, unit, "afgeleid", label, t)

    # ---- acceleration ----------------------------------------------------------------------------------------------------
    def _on_speed(self, sig: Signal) -> None:
        v = sig.value
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return
        t = sig.t
        if self._speed_hist and (t - self._speed_hist[-1][0] > 2.0 or t < self._speed_hist[-1][0]):
            self._speed_hist.clear()
        self._speed_hist.append((t, float(v)))
        pts = [(a, b) for a, b in self._speed_hist if t - a <= 1.0]
        acc = None
        if len(pts) >= 3 and pts[-1][0] - pts[0][0] >= 0.4:
            ts = [p[0] for p in pts]
            vs = [p[1] for p in pts]
            mt, mv = sum(ts) / len(ts), sum(vs) / len(vs)
            den = sum((x - mt) ** 2 for x in ts)
            if den > 0:
                acc = sum((x - mt) * (y - mv) for x, y in zip(ts, vs)) / den / 3.6      # km/h per s -> m/s2
        self._accel = acc
        if acc is not None:
            self._pub("versnelling_ms2", round(acc, 2), t, "m/s²", "Versnelling (lengte, uit snelheid)")
            self._pub("versnelling_g", round(acc / 9.80665, 3), t, "g", "Versnelling in g (uit snelheid)")
        else:
            self._pub("versnelling_ms2", None, t, "m/s²", "Versnelling (lengte, uit snelheid)")
            self._pub("versnelling_g", None, t, "g", "Versnelling in g (uit snelheid)")
        self._watch_shift(t)
        self._update_gear(t)
        self._update_l100(t)

    def _watch_shift(self, t: float) -> None:
        """A jump of rpm/speed means the gear ratio just changed: the ECU retards the ignition during such a shift."""
        sp, rp = self._num("speed", t, 0.6), self._num("rpm", t, 0.6)
        if sp is None or rp is None or sp < 20.0 or rp < 800.0:
            self._k_prev = None
            return
        k = rp / sp
        if self._k_prev is not None and 0 < t - self._k_prev[0] < 1.0 and abs(math.log(k / self._k_prev[1])) > 0.07:
            self._last_shift_t = t
        self._k_prev = (t, k)

    # ---- rpm / engine running ---------------------------------------------------------------------------------------------
    def _on_rpm(self, sig: Signal) -> None:
        r = sig.value
        if isinstance(r, bool) or not isinstance(r, (int, float)):
            return
        t = sig.t
        if self._rpm_prev is not None and 0 < t - self._rpm_prev[0] < 1.0:
            self._rpm_slope = (r - self._rpm_prev[1]) / (t - self._rpm_prev[0])
        else:
            self._rpm_slope = 0.0
        self._rpm_prev = (t, float(r))
        self._watch_shift(t)
        self._pub("motor_draait", bool(r >= 400), t, "", "Motor draait")
        self._update_gear(t)
        self._on_power(sig)

    # ---- gear -------------------------------------------------------------------------------------------------------------
    def _gear_publish(self, g: int | None, src: str | None, t: float) -> None:
        if g != self._gear and g is not None and self._gear is not None:
            self._last_shift_t = t
        self._gear, self._gear_src = g, src
        lab = ("Versnelling (van de auto, PID A4)" if src == "pid_a4" else
               "Versnelling (geschat uit toeren/snelheid)" if src == "geschat" else "Versnelling (onbekend)")
        self._pub("versnelling", g, t, "", lab)
        self._pub("versnelling_bron", src, t, "", "Bron van de versnelling")

    def _on_a4(self, sig: Signal) -> None:
        g = self.profile.gear_from_transmission_ratio(sig.value) if isinstance(sig.value, (int, float)) else None
        t = sig.t
        if g is None:
            return
        self._gear_last_ok = t
        self._gear_publish(g, "pid_a4", t)
        # learn the overall scale (tyre size / final drive) while the car tells the truth
        sp, rp = self._num("speed", t, 1.0), self._num("rpm", t, 1.0)
        if sp and rp and sp >= 20 and rp >= GEAR_MIN_RPM and (self._accel is None or abs(self._accel) < 0.5):
            kexp = self.profile.rpm_per_kmh(g)
            self._scale_samples.append((rp / sp) / kexp)
            if len(self._scale_samples) >= 15:
                self._scale = max(0.7, min(1.4, statistics.median(self._scale_samples)))

    def _update_gear(self, t: float) -> None:
        # a fresh PID A4 answer wins; the estimate only runs when the car does not report its gear
        if t - self._gear_last_ok < 3.0 and self._gear_src == "pid_a4":
            return
        if not self.gear_profile_ok:
            # the ratios are those of one specific car: without a car that fits them there is no estimate, only a dash
            self._gear_refuse("de versnellingsverhoudingen die AutoCAN kent horen bij één ander type auto", t, hold=0.0)
            return
        reverse = self._f("afgeleid.achteruit", t, 3.0)
        if reverse is True:
            self._gear_refuse("achteruit", t, hold=0.0)
            return
        sp_s, rp_s = self.bus.get("speed"), self.bus.get("rpm")
        eng = self._f("engine_type", t, 3600.0)
        if eng == "diesel" and self.profile.fuel != "diesel":
            self._gear_refuse("ander motortype dan het profiel", t, hold=0.0)
            return
        if sp_s is None or rp_s is None or not isinstance(sp_s.value, (int, float)) or not isinstance(rp_s.value, (int, float)):
            return
        if t - sp_s.t > 1.0 or t - rp_s.t > 1.0 or abs(sp_s.t - rp_s.t) > 1.0:
            self._gear_refuse("snelheid/toerental niet vers", t)
            return
        speed = float(sp_s.value)
        if self._accel is not None and abs(sp_s.t - rp_s.t) > 0.1:
            speed = max(0.0, speed + self._accel * 3.6 * (rp_s.t - sp_s.t))        # align speed to the rpm sample time
        if t < self._profile_bad_until:
            self._gear_refuse("verhoudingen passen niet bij deze auto", t, hold=0.0)
            return
        if abs(self._rpm_slope) > SHIFT_RPM_SLOPE:
            self._gear_refuse("schakelmoment", t)
            return
        g, why = match_gear(self.profile, speed, float(rp_s.value), self._scale, reverse_possible=reverse is not False)
        steady = speed >= 30 and (self._accel is None or abs(self._accel) < 0.4)
        if steady:
            self._steady.append(g is not None)
            if len(self._steady) >= 60 and sum(1 for x in self._steady if not x) / len(self._steady) > 0.7:
                self._profile_bad_until = t + 120.0
                self._steady.clear()
                if not self._warned_ratio:
                    self._warned_ratio = True
                    log.warning("Versnellingsschatting uitgezet: toeren/snelheid passen niet bij de verhoudingen van %s "
                                "(andere achterasverhouding of bandenmaat?)", self.profile.name)
        if g is None:
            self._gear_refuse(why, t)
            return
        # debounce: the same candidate twice, >= 0.2 s apart, before the published gear switches
        if g == self._gear and self._gear_src == "geschat":
            self._gear_cand = None
            self._gear_last_ok = t
            self._gear_publish(g, "geschat", t)
            return
        if self._gear_cand is None or self._gear_cand[0] != g:
            self._gear_cand = (g, t)
            return
        if t - self._gear_cand[1] >= 0.2:
            self._gear_cand = None
            self._gear_last_ok = t
            self._gear_publish(g, "geschat", t)

    def _gear_refuse(self, why: str, t: float, hold: float = 1.5) -> None:
        """Keep the last gear for `hold` seconds (a shift is short), then publish unknown."""
        self._gear_cand = None
        if self._gear is not None and t - self._gear_last_ok <= hold:
            return
        self._gear_publish(None, None, t)

    # ---- boost ------------------------------------------------------------------------------------------------------------
    def _on_boost(self, sig: Signal) -> None:
        t = sig.t
        mp = self._num("map", t)
        if sig.key == "map" and mp is not None:
            rpm = self._num("rpm", t, 1.5)
            if rpm is not None and rpm < 50 and 80.0 <= mp <= 106.0:
                self._baro_off = (mp, t)        # ignition on, engine off: MAP equals the outside air pressure
        if mp is None:
            return
        baro = self._num("baro", t, 1800.0)
        if baro is None and self._baro_off is not None and t - self._baro_off[1] < 1800.0:
            baro = self._baro_off[0]
        if baro is None:
            self._pub("boost_kpa", None, t, "kPa", "Turbodruk (luchtdruk onbekend)")
            return
        self._pub("boost_kpa", round(mp - baro, 1), t, "kPa", "Turbodruk (inlaatdruk min luchtdruk)")

    # ---- lambda / fuel ----------------------------------------------------------------------------------------------------
    def _on_lambda(self, sig: Signal) -> None:
        t = sig.t
        lam = self._num("lambda_s1", t)
        if lam is not None and 0.5 <= lam <= 2.2:
            self._pub("lambda", round(lam, 3), t, "", "Lambda (gemeten)")
            self._pub("lambda_bron", "gemeten", t, "", "Bron van lambda")
            return
        lc = self._num("lambda_commanded", t)
        if lc is not None and 0.5 <= lc <= 2.2:
            self._pub("lambda", round(lc, 3), t, "", "Lambda (gevraagd door de motor)")
            self._pub("lambda_bron", "gevraagd", t, "", "Bron van lambda")
        else:
            self._pub("lambda", None, t, "", "Lambda (onbekend)")

    def fuel_lh(self, t: float) -> tuple[float | None, str | None]:
        """Instantaneous fuel use in l/h and where it came from; (None, None) when it cannot be known."""
        diesel = self._f("engine_type", t, 3600.0) == "diesel"
        afr, rho = (AFR_DIESEL, DENSITY_DIESEL) if diesel else (AFR_PETROL_E10, DENSITY_PETROL)
        fr = self._num("fuel_rate", t)
        if fr is not None and fr >= 0:
            return fr, "motor (PID 5E)"
        gs = self._num("engine_fuel_rate", t)
        if gs is not None and gs >= 0:
            return gs / rho * 3600.0, "motor (PID 9D)"
        maf = self._num("maf", t)
        if maf is None or maf < 0:
            return None, None
        lam_m = self._num("lambda_s1", t)
        if lam_m is not None and 0.5 <= lam_m <= 2.2:
            if not diesel and lam_m >= LAMBDA_FUEL_CUT:
                return 0.0, "luchtmassa + lambda (brandstofafsluiting)"
            return maf / (afr * lam_m) / rho * 3600.0, "luchtmassa + lambda (gemeten)"
        lam_c = self._num("lambda_commanded", t)
        if lam_c is not None and 0.5 <= lam_c <= 2.2:
            return maf / (afr * lam_c) / rho * 3600.0, "luchtmassa + lambda (gevraagd)"
        if diesel:
            return None, None            # diesel burns lean: without lambda the air flow says nothing about fuel
        return maf / afr / rho * 3600.0, "luchtmassa (lambda 1 aangenomen)"

    def _on_fuel(self, sig: Signal) -> None:
        t = sig.t
        lh, src = self.fuel_lh(t)
        if lh is None:
            self._pub("verbruik_lh", None, t, "l/u", "Verbruik (onbekend)")
            self._pub("verbruik_l100", None, t, "l/100 km", "Verbruik (onbekend)")
            return
        sp = self._num("speed", t, 1.5)
        if self._ema_t is None or t - self._ema_t > 5.0 or t < self._ema_t:
            self._ema_lh, self._ema_v = lh, sp
        else:
            a = 1.0 - math.exp(-(t - self._ema_t) / 3.0)
            self._ema_lh += a * (lh - self._ema_lh)
            if sp is not None:
                self._ema_v = sp if self._ema_v is None else self._ema_v + a * (sp - self._ema_v)
        self._ema_t = t
        self._pub("verbruik_lh", round(self._ema_lh, 2), t, "l/u", "Verbruik per uur (schatting)")
        self._pub("verbruik_bron", src, t, "", "Bron van het verbruik")
        self._update_l100(t)

    def _update_l100(self, t: float) -> None:
        if self._ema_lh is None or self._ema_t is None or t - self._ema_t > FRESH:
            return
        v = self._ema_v
        sp = self._num("speed", t, 1.5)
        if sp is not None and sp < 5.0:
            v = None
        if v is None or v < 5.0:
            self._pub("verbruik_l100", None, t, "l/100 km", "Verbruik per 100 km (stilstaand: onbekend)")
            return
        self._pub("verbruik_l100", round(self._ema_lh / v * 100.0, 1), t, "l/100 km", "Verbruik per 100 km (schatting)")

    # ---- power ------------------------------------------------------------------------------------------------------------
    def _on_torque_ref(self, sig: Signal) -> None:
        if isinstance(sig.value, (int, float)) and sig.value > 0:
            self._torque_ref = (float(sig.value), sig.t)         # a car constant: remembered while the app runs

    def _on_power(self, sig: Signal) -> None:
        t = sig.t
        if self._torque_ref is None:
            ref = self.bus.get("torque_ref")
            if ref is not None and isinstance(ref.value, (int, float)) and ref.value > 0:
                self._torque_ref = (float(ref.value), ref.t)
        pct = self._num("torque_actual", t, 1.5)
        rpm = self._num("rpm", t, 1.5)
        if pct is None or rpm is None or self._torque_ref is None:
            return
        fr = self._num("friction_torque", t, 3.0)
        net = pct - fr if fr is not None else pct
        kw = max(0.0, net / 100.0 * self._torque_ref[0] * rpm * 2.0 * math.pi / 60.0 / 1000.0)
        lab = ("Vermogen (schatting, koppel min wrijving)" if fr is not None else
               "Vermogen (schatting uit aangegeven koppel, zonder wrijving)")
        self._pub("vermogen_kw", round(kw, 1), t, "kW", lab)

    # ---- knock (indirect) -------------------------------------------------------------------------------------------------
    def _on_timing(self, sig: Signal) -> None:
        t = sig.t
        adv = sig.value
        label = "Klop-indicatie (indirect: ontstekingsvertraging onder belasting)"
        if isinstance(adv, bool) or not isinstance(adv, (int, float)):
            return
        load = self._num("engine_load", t, 1.0)
        rpm = self._num("rpm", t, 1.0)
        if load is None or rpm is None or load < KNOCK_MIN_LOAD or rpm < KNOCK_MIN_RPM:
            self._pub("klop_indicatie", None, t, "", label)
            return
        if t - self._last_shift_t < 1.0 or abs(self._rpm_slope) > SHIFT_RPM_SLOPE:
            self._pub("klop_indicatie", None, t, "", label)       # gearbox torque intervention retards the ignition too
            return
        key = (int(rpm // 500), int(load // 10))
        b = self._bins.setdefault(key, _Bin())
        lasting_label = "Klop-indicatie (indirect: ontsteking blijft langdurig teruggenomen, basislijn opnieuw opgebouwd)"
        if b.prev_base is not None and float(adv) >= b.prev_base - KNOCK_DEADBAND:
            b.prev_base = None                       # the ignition is back at its earlier level: start a clean baseline
            b.vals.clear()
        if len(b.vals) < KNOCK_BIN_MIN:
            b.vals.append(float(adv))
            if b.prev_base is not None:
                self._pub("klop_indicatie", None, t, "", lasting_label)
                self._pub("ontsteking_terugname", round(max(0.0, b.prev_base - float(adv)), 1), t, "°",
                          "Ontsteking teruggenomen t.o.v. eerder normaal")
            else:
                self._pub("klop_indicatie", None, t, "", label)
            return
        base = statistics.median(b.vals)
        if b.prev_base is not None and base < b.prev_base - KNOCK_DEADBAND:
            # The new baseline is itself retarded: a lasting intervention (fuel, a fault) must not read as "calm" just
            # because the baseline followed it down. Say it is unknown and keep showing the drop against the old level.
            b.vals.append(float(adv))
            self._pub("klop_indicatie", None, t, "", lasting_label)
            self._pub("ontsteking_terugname", round(max(0.0, b.prev_base - float(adv)), 1), t, "°",
                      "Ontsteking teruggenomen t.o.v. eerder normaal")
            return
        drop = base - float(adv)
        if drop > KNOCK_DEADBAND:
            if b.retard_since is None:
                b.retard_since = t
            elif t - b.retard_since > 30.0:        # lasting change (heat, fuel): rebuild the baseline, but remember the old one
                b.prev_base = base
                b.vals.clear()
                b.retard_since = None
        else:
            b.retard_since = None
            b.vals.append(float(adv))
        ind = max(0.0, min(1.0, (drop - KNOCK_DEADBAND) / (KNOCK_FULL - KNOCK_DEADBAND)))
        prev, self._knock_prev = self._knock_prev, (t, ind)
        if prev is not None and t - prev[0] < 0.8:
            ind = min(ind, prev[1])               # a single odd sample (shift, glitch) never shows: two in a row needed
        else:
            ind = 0.0 if ind > 0.0 else ind
        self._pub("klop_indicatie", round(ind, 2), t, "", label)
        self._pub("ontsteking_terugname", round(max(0.0, drop), 1), t, "°", "Ontsteking teruggenomen t.o.v. normaal")

    # ---- convenience values -----------------------------------------------------------------------------------------------
    def _on_accu(self, sig: Signal) -> None:
        t = sig.t
        v = self._num("ecu_voltage", t, 3.0)
        if v is None:
            v = self._num("systeem.accu", t, 5.0)
        if v is not None and 0.0 < v < 40.0:
            self._pub("accu", round(v, 2), t, "V", "Accu / boordspanning")

    def _on_pedal(self, sig: Signal) -> None:
        t = sig.t
        for k in ("dbc.ENGINE_1.ACCEL_PEDAL", "pedal_d", "pedal_rel"):
            v = self._num(k, t, 1.0)
            if v is not None and 0.0 <= v <= 100.5:
                self._pub("gaspedaal", round(min(100.0, v), 1), t, "%", "Gaspedaal")
                return

    def _on_reverse(self, sig: Signal) -> None:
        t = sig.t
        v = self._f("geleerd.achteruit", t, 3.0)
        src = "geleerd"
        if v is None:
            v = self._f("dbc.ENGINE_1.REVERSE", t, 3.0)
            src = "dbc"
        if v is None or isinstance(v, str):
            return
        self._pub("achteruit", bool(v), t, "", f"Achteruit ({src})")
