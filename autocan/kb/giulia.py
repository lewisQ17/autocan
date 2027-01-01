"""Alfa Romeo Giulia (Type 952) 2.0 turbo petrol: gearbox ratios, drive constants and cockpit gauges.

The gearing was checked against a public recording of a 2017 Giulia 2.0 Q4 automatic (autocan/dbc/SOURCES.md): engine speed per km/h in 2nd to
8th gear is within 1.2% of this table. The rest has not been checked against a real car. Everything that is a physical constant of the driveline is a *starting
point* the estimators label as "geschat" (estimated); DerivedSignals can calibrate the overall scale against PID 0xA4
when the car reports its real gear.

Sources (checked while writing this file, 2026-11):
* ZF 8HP50 (2nd generation) ratios 5.000 / 3.200 / 2.143 / 1.720 / 1.314 / 1.000 / 0.822 / 0.640, reverse 3.456:
  Wikipedia "ZF 8HP transmission", key-data table (https://en.wikipedia.org/wiki/ZF_8HP_transmission). Alfa Romeo's own
  US/CA spec sheets list the same rounded values for the Giulia 2.0 turbo
  (e.g. https://www.alfaromeo.ca/documents/alfaromeo/specifications/2020-alfaromeo-giulia-specifications-en.pdf).
* Final drive 3.15: the same Alfa Romeo Canada spec sheets / goo-net catalogue entry for the 2.0 turbo (AWD, North America
  and Japan). The EU RWD 200 hp car may use another axle ratio: that is NOT verified. A wrong value makes the gear
  estimator refuse (it never shows a gear it cannot match), see GearEstimator mismatch detection in session/derived.py.
* Tyre rolling circumference 2.05 m: 225/45 R18 = 2.07 m, 225/50 R17 = 2.06 m geometric, minus ~1 % for loaded radius.
* Rev limiter 6200 rpm and tachometer red zone from 5500 rpm: the manufacturer's own data sheets for the Giulia 2020 (Canada) and the Stelvio
  2025 (US), and a press road test (https://ericpetersautos.com/?p=110081).
* The other profiles (data sheets collected 2026-12-31, addresses in data/model_giorgio.json): Giulia 2.9 V6 final drive 3.09 (Canada 2020), Stelvio
  2.0 final drive 3.73 (Europe 2017 and US 2025), Stelvio 2.2 210 hp Q4 final drive 3.27 (Europe 2017); all with the same eight ratios. Tyres: the
  size of the handbook, minus about 1 % for the loaded radius. The final drive of the European Giulia diesel and of the Stelvio Quadrifoglio is
  not public, so those cars have no profile.
* Peak power 280 PS at 5250 rpm, peak torque 400 N.m at 2250 rpm (ultimatespecs / autotijd spec pages).
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GearProfile:
    name: str
    ratios: tuple[float, ...]           # transmission ratio per forward gear (gear 1 first)
    reverse_ratio: float
    final_drive: float
    tyre_circumference_m: float
    fuel: str = "benzine"               # engine type this profile is valid for ("benzine" | "diesel")
    source: str = ""

    def rpm_per_kmh(self, gear: int, scale: float = 1.0) -> float:
        """Engine rpm per km/h in a gear (1-based) with a locked torque converter."""
        r = self.ratios[gear - 1]
        # rpm = v[m/s] / circumference * 60 * final_drive * ratio ; v[m/s] = v[km/h] / 3.6
        return (60.0 / 3.6) / self.tyre_circumference_m * self.final_drive * r * scale

    def k_table(self, scale: float = 1.0) -> list[tuple[int, float]]:
        return [(g, self.rpm_per_kmh(g, scale)) for g in range(1, len(self.ratios) + 1)]

    def gear_from_transmission_ratio(self, ratio: float, tol: float = 0.06) -> int | None:
        """Map a reported transmission ratio (PID 0xA4) to a forward gear. None when no gear is within tol."""
        if not isinstance(ratio, (int, float)) or ratio <= 0 or not math.isfinite(ratio):
            return None
        best = min(range(len(self.ratios)), key=lambda i: abs(math.log(ratio / self.ratios[i])))
        if abs(math.log(ratio / self.ratios[best])) <= tol:
            return best + 1
        return None


GIULIA_2_0_PETROL = GearProfile(
    name="Giulia 2.0 turbo benzine (ZF 8HP50)",
    ratios=(5.000, 3.200, 2.143, 1.720, 1.314, 1.000, 0.822, 0.640),
    reverse_ratio=3.456,
    final_drive=3.15,
    tyre_circumference_m=2.05,
    fuel="benzine",
    source="Wikipedia ZF 8HP key data + Alfa Romeo CA spec sheets; tyre/final drive for EU cars not verified",
)

_RATIOS = GIULIA_2_0_PETROL.ratios
_SHEET = "Technische gegevens van de fabrikant; niet op een echte auto nagemeten"
PROFILES: dict[tuple[str, str], GearProfile] = {          # (model, engine key of kb/model_facts.engine_key)
    ("giulia", "2.0"): GIULIA_2_0_PETROL,
    ("giulia", "2.9"): GearProfile("Giulia 2.9 V6 (ZF 8HP75)", _RATIOS, 3.456, 3.09, 2.03, "benzine", _SHEET),
    ("stelvio", "2.0"): GearProfile("Stelvio 2.0 turbo benzine (ZF 8HP50)", _RATIOS, 3.456, 3.73, 2.30, "benzine", _SHEET),
    ("stelvio", "2.2"): GearProfile("Stelvio 2.2 diesel 210 pk Q4 (ZF 8HP50)", _RATIOS, 3.456, 3.27, 2.30, "diesel", _SHEET),
}


def gear_profile(model: str | None, engine: str | None) -> GearProfile | None:
    """The gearing of this car, or None when it is not known. `engine` is an engine key ("2.0"). A Giulia whose engine nobody named keeps the 2.0
    (the estimator refuses by itself when the numbers do not fit); a Stelvio without an engine has no profile."""
    name = (model or "").lower().split(" ")[0]
    return PROFILES.get((name or "giulia", engine or ("2.0" if name in ("", "giulia") else "")))


# --- engine limits (see module docstring) -------------------------------------------------------------
REDLINE_RPM = 5500          # tachometer red zone starts here
LIMITER_RPM = 6200          # rev limiter
OVERREV_RPM = 6000          # "overtoeren" event: within ~200 rpm of the limiter
PEAK_TORQUE_NM = 400
PEAK_POWER_KW = 206         # 280 PS
IDLE_RPM_WARM = (650, 900)  # rough warm idle window (indicative)

# Operating temperatures. The thermostat of this engine family opens around 90 degC (indicative); the numbers below are
# conservative warning levels, not manufacturer limits.
COOLANT_WARM_C = 80.0       # treated as "warm" (fully loadable)
COOLANT_COLD_C = 70.0       # below this: "koude motor" share and cold-load events
COOLANT_WARN_C = 108.0
COOLANT_DANGER_C = 115.0
OIL_WARN_C = 145.0
OIL_DANGER_C = 160.0

# Reference consumption for the score: the 280 PS petrol is rated around 7 l/100 km combined in catalogue data
# (e.g. a database lists 7.1 l/100 km for the 2.0T 280; the test cycle was not stated). Real mixed driving is higher.
REFERENCE_L100 = 8.0


@dataclass(frozen=True, slots=True)
class Gauge:
    key: str                  # SignalBus key
    label_nl: str
    unit: str
    min: float
    max: float
    decimals: int = 0
    warn_from: float | None = None
    danger_from: float | None = None
    warn_below: float | None = None
    danger_below: float | None = None
    note_nl: str = ""

    def as_dict(self) -> dict:
        return {"key": self.key, "label_nl": self.label_nl, "unit": self.unit, "min": self.min, "max": self.max,
                "decimals": self.decimals, "warn_from": self.warn_from, "danger_from": self.danger_from,
                "warn_below": self.warn_below, "danger_below": self.danger_below, "note_nl": self.note_nl}


GAUGES: tuple[Gauge, ...] = (
    Gauge("rpm", "Toerental", "tpm", 0, 7000, 0, warn_from=REDLINE_RPM, danger_from=OVERREV_RPM),
    Gauge("speed", "Snelheid", "km/u", 0, 260, 0),
    Gauge("afgeleid.versnelling", "Versnelling", "", 0, 8, 0,
          note_nl="Geschat uit toeren en snelheid, tenzij de auto de versnelling zelf meldt."),
    Gauge("afgeleid.boost_kpa", "Turbodruk (t.o.v. buitenlucht)", "kPa", -100, 200, 0,
          note_nl="Negatief = onderdruk (gas los). Afgeleid uit inlaatdruk min luchtdruk."),
    Gauge("coolant_temp", "Koelvloeistof", "°C", 40, 130, 0, warn_from=COOLANT_WARN_C, danger_from=COOLANT_DANGER_C),
    Gauge("oil_temp", "Olie", "°C", 40, 170, 0, warn_from=OIL_WARN_C, danger_from=OIL_DANGER_C,
          note_nl="Niet elke auto meldt de olietemperatuur via OBD."),
    Gauge("intake_temp", "Inlaatlucht", "°C", -20, 90, 0, warn_from=60, danger_from=75),
    Gauge("engine_load", "Motorbelasting", "%", 0, 100, 0),
    Gauge("afgeleid.accu", "Accu / boordspanning", "V", 10, 16, 1, warn_below=12.4, danger_below=11.8,
          note_nl="Bij draaiende motor hoort 13,5 tot 14,8 V; slimme dynamo's kunnen kort lager zitten."),
    Gauge("afgeleid.klop_indicatie", "Klop-indicatie (indirect)", "", 0, 1, 2, warn_from=0.4, danger_from=0.7,
          note_nl="Indirect: afgeleid uit teruggenomen ontsteking. Standaard-OBD meldt geen echte klop."),
    Gauge("afgeleid.verbruik_l100", "Verbruik (schatting)", "l/100 km", 0, 30, 1),
    Gauge("afgeleid.vermogen_kw", "Vermogen (schatting)", "kW", 0, 220, 0),
)


def gauges_json() -> list[dict]:
    return [g.as_dict() for g in GAUGES]
