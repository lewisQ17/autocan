"""The simulated cars: a plain list (name, label, make, model, fuel, vin, ...) without any heavy import.

    from autocan.sim.registry import CAR_REGISTRY, names, profile
    CAR_REGISTRY[1]["name"]      # "golf"

Everything here is a SIMULATION. No value was measured on a real car and nothing here has been tried on one: the VIN has a
real manufacturer code (WMI) and a correct check digit but a clearly fictional serial ("TE5T..."), the module list,
addresses, supported PIDs and codes are choices made for testing, the way the Giulia of `autocan/sim/car.py` is. Where a
profile follows a bundled opendbc file, `dbc` names it; that file belongs to a related car of the same make (see `notes`),
which is what a DBC fingerprint can find, not proof that the real car sends these frames.

Chosen names: giulia (the default), golf, corolla, focus, ev, oude, x29.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .drive import Tune

DEFAULT_CAR = "giulia"

# ---- VIN ------------------------------------------------------------------------------------------
_VIN_VALUES = {**{str(i): i for i in range(10)},
               **dict(A=1, B=2, C=3, D=4, E=5, F=6, G=7, H=8, J=1, K=2, L=3, M=4, N=5, P=7, R=9,
                      S=2, T=3, U=4, V=5, W=6, X=7, Y=8, Z=9)}
_VIN_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)


def vin_check_digit(vin: str) -> str:
    """ISO 3779 / 49 CFR 565 check digit (position 9)."""
    total = sum(_VIN_VALUES.get(c, 0) * w for c, w in zip(vin.upper(), _VIN_WEIGHTS, strict=False))
    r = total % 11
    return "X" if r == 10 else str(r)


def make_vin(body: str) -> str:
    """body: 17 chars with any character at position 9; returns the VIN with a valid check digit."""
    return body[:8] + vin_check_digit(body) + body[9:]


@dataclass(frozen=True, slots=True)
class CarProfile:
    name: str                       # "golf": what --sim-auto and the connect screen use
    label: str                      # plain Dutch name shown to people
    make: str
    model: str
    year: int                       # model year encoded in the VIN
    fuel: str                       # "benzine" | "diesel" | "hybride (benzine)" | "elektrisch"
    vin: str
    addressing: str                 # "11" | "29": how the engine computer is addressed on the OBD port
    powertrain: str = "ice"         # "ice" | "hybrid" | "ev"
    diesel: bool = False
    fuel_code: int = 0x01           # OBD PID 0x51 (SAE J1979: 01 gasoline, 04 diesel, 08 electric, 11 hybrid gasoline)
    readiness: str = "spark"        # PID 01 monitors: "spark" | "compression" | "none"
    buses: int = 3
    broadcast: bool = True          # does the car put periodic frames on the OBD port at all
    dbc: str | None = None          # opendbc file (autocan/vehicles/data/opendbc) the broadcast frames follow
    tune: Tune = field(default_factory=Tune)
    transmission: str = "automaat"
    summary_nl: str = ""
    notes: tuple[str, ...] = ()

    def to_json(self) -> dict:
        return {"name": self.name, "label": self.label, "make": self.make, "model": self.model, "fuel": self.fuel,
                "vin": self.vin, "year": self.year, "addressing": self.addressing, "powertrain": self.powertrain,
                "dbc": self.dbc, "broadcast": self.broadcast, "summary_nl": self.summary_nl, "notes": list(self.notes)}


_SIM_NOTE = "Gesimuleerd: niets hiervan is op een echte auto gemeten of geprobeerd; de waarden zijn verzonnen."
_SERIAL_NOTE = "Het chassisnummer heeft een echte merkcode en een kloppend controlecijfer, maar een duidelijk verzonnen serienummer (TE5T..)."

GIULIA = CarProfile(
    name="giulia", label="Alfa Romeo Giulia 2.0 turbo, benzine", make="Alfa Romeo", model="Giulia", year=2024,
    fuel="benzine", vin=make_vin("ZARPAEBN?R7952024"), addressing="11", buses=3, dbc="fca_giorgio",
    summary_nl="De standaard demo-auto: automaat, motor en bak op de gewone OBD-adressen, de rest van de modules op 29-bit adressen.",
    notes=(_SIM_NOTE, "Volgt autocan/dbc/fca_giorgio.dbc (opendbc, MIT); opendbc zelf noemt sommige schalen geschat."))

GOLF = CarProfile(
    name="golf", label="Volkswagen Golf 2.0 TDI, diesel", make="Volkswagen", model="Golf", year=2019, fuel="diesel",
    vin=make_vin("WVWZZZAU?KWTE5T01"), addressing="11", diesel=True, fuel_code=0x04, readiness="compression", buses=1,
    dbc="vw_mqb", transmission="DSG 7 versnellingen",
    tune=Tune(diesel=True, gear_ratios=(3.77, 2.27, 1.53, 1.14, 0.87, 0.69, 0.55), final_drive=4.06, tyre_circ_m=2.0,
              displacement_l=1.968, tank_l=50.0, idle_rpm=850.0, fuel_density=832.0, acc_scale=0.82,
              rpm_scale=0.7, heat_scale=0.8, coolant_target_c=88.0, fuel_start_pct=71.0, odometer_start_km=86420.3,
              mass_kg=1450.0),
    summary_nl="Dieselauto met roetfilter en dubbelkoppelingsbak. Alles op gewone 11-bit adressen, modules in VW-stijl.",
    notes=(_SIM_NOTE, _SERIAL_NOTE,
           "De berichten volgen vw_mqb.dbc (opendbc, MIT), een DBC van het MQB-platform; of een echte Golf precies zo zendt is niet gecontroleerd.",
           "Controlesommen in de berichten zijn een eenvoudige eigen som, niet het algoritme van de fabrikant."))

COROLLA = CarProfile(
    name="corolla", label="Toyota Corolla Hybrid, benzine + elektrisch", make="Toyota", model="Corolla Hybrid", year=2020,
    fuel="hybride (benzine)", vin=make_vin("SB1ZS3JE?LETE5T02"), addressing="11", powertrain="hybrid", fuel_code=0x11,
    buses=1, dbc="toyota_prius_2010_pt", transmission="stufloze automaat",
    tune=Tune(powertrain="hybrid", gear_ratios=(1.0,), final_drive=3.27, tyre_circ_m=1.97, displacement_l=1.798,
              tank_l=43.0, idle_rpm=1000.0, acc_scale=0.78, rpm_scale=0.9, coolant_target_c=84.0,
              coolant_start_c=68.0, fuel_start_pct=55.0, odometer_start_km=41275.0, battery_kwh=0.9, soc_start_pct=58.0,
              mass_kg=1370.0),
    summary_nl="Hybride: rijdt op de accu zolang je langzaam rijdt (dan staat het toerental op 0) en start de benzinemotor bij hogere snelheid.",
    notes=(_SIM_NOTE, _SERIAL_NOTE,
           "De berichten volgen toyota_prius_2010_pt.dbc (opendbc, MIT): de DBC van een oudere Toyota-hybride, niet van deze Corolla.",
           "Controlesommen in de berichten zijn een eenvoudige eigen som, niet het algoritme van de fabrikant."))

FOCUS = CarProfile(
    name="focus", label="Ford Focus 1.0 EcoBoost, benzine", make="Ford", model="Focus", year=2017, fuel="benzine",
    vin=make_vin("WF0XXGCD?HKTE5T03"), addressing="11", buses=1, dbc="ford_cgea1_2_ptcan_2011",
    transmission="handgeschakeld (6 versnellingen)",
    tune=Tune(gear_ratios=(3.58, 1.93, 1.28, 0.95, 0.76, 0.63), final_drive=4.06, tyre_circ_m=1.99,
              displacement_l=0.999, tank_l=47.0, idle_rpm=800.0, acc_scale=0.9, rpm_scale=0.95,
              coolant_target_c=92.0, fuel_start_pct=48.0, odometer_start_km=112904.6, mass_kg=1300.0),
    summary_nl="Gewone benzineauto met handgeschakelde bak: geen versnellingsbak-computer die antwoordt.",
    notes=(_SIM_NOTE, _SERIAL_NOTE,
           "De berichten volgen ford_cgea1_2_ptcan_2011.dbc (opendbc, MIT), een DBC van Ford rond 2011; niet gecontroleerd voor een Focus uit 2017.",
           "Controlesommen in de berichten zijn een eenvoudige eigen som, niet het algoritme van de fabrikant."))

EV = CarProfile(
    name="ev", label="Elektrische auto, BYD Atto 3", make="BYD", model="Atto 3", year=2023, fuel="elektrisch",
    vin=make_vin("LC0CE4CB?PBTE5T04"), addressing="11", powertrain="ev", fuel_code=0x08, readiness="none", buses=1,
    dbc="byd_atto3", transmission="geen (een vaste overbrenging)",
    tune=Tune(powertrain="ev", gear_ratios=(1.0,), final_drive=9.0, tyre_circ_m=2.09, acc_scale=1.25,
              odometer_start_km=14870.2, battery_kwh=60.5, soc_start_pct=74.0, mass_kg=1750.0),
    summary_nl="Elektrisch: geen toerental, geen koelvloeistof, brandstof of uitlaat. Maar een handvol standaardwaarden, de rest zit in de eigen modules.",
    notes=(_SIM_NOTE, _SERIAL_NOTE,
           "De berichten volgen byd_atto3.dbc (opendbc, MIT); dat bestand heeft maar 14 berichten, vooral voor rijhulp.",
           "Controlesommen in de berichten zijn een eenvoudige eigen som, niet het algoritme van de fabrikant."))

OUDE = CarProfile(
    name="oude", label="Oude auto uit 2006, Opel Astra benzine", make="Opel", model="Astra", year=2006, fuel="benzine",
    vin=make_vin("W0L0AHL3?65TE5T05"), addressing="11", buses=1, broadcast=False, dbc=None, transmission="handgeschakeld",
    tune=Tune(gear_ratios=(3.73, 2.14, 1.34, 0.98, 0.78), final_drive=3.74, tyre_circ_m=1.95, displacement_l=1.598,
              tank_l=52.0, idle_rpm=820.0, acc_scale=0.6, speed_cap_kmh=96.0, rpm_scale=0.95, coolant_target_c=92.0,
              fuel_start_pct=36.0, odometer_start_km=187432.1, mass_kg=1250.0),
    summary_nl="Alleen de motorcomputer antwoordt, traag en met weinig waarden. Geen andere modules en geen verkeer op de bus.",
    notes=(_SIM_NOTE, _SERIAL_NOTE, "Antwoordt alleen op OBD (geen UDS) en stuurt zelf niets op de bus."))

X29 = CarProfile(
    name="x29", label="Chrysler Pacifica 3.6, benzine", make="Chrysler", model="Pacifica", year=2019, fuel="benzine",
    vin=make_vin("2C4RC1BG?KRTE5T06"), addressing="29", buses=1, dbc="chrysler_pacifica_2017_hybrid_private_fusion",
    transmission="automaat",
    tune=Tune(gear_ratios=(4.70, 3.13, 2.10, 1.67, 1.29, 1.00, 0.84, 0.67), final_drive=3.62, tyre_circ_m=2.25,
              displacement_l=3.604, tank_l=68.0, idle_rpm=700.0, acc_scale=0.95, rpm_scale=0.8,
              coolant_target_c=93.0, fuel_start_pct=66.0, odometer_start_km=64310.8, mass_kg=2000.0),
    summary_nl="Alle modules praten met 29-bit adressen, ook de motorcomputer. Handig om adapters te testen die dat anders aanpakken.",
    notes=(_SIM_NOTE, _SERIAL_NOTE,
           "Dat deze auto 29-bit adressen gebruikt is een keuze voor de test; het is niet voor dit model gemeten.",
           "De DBC (chrysler_pacifica_2017_hybrid_private_fusion.dbc) bevat vooral radarberichten met naamloze signalen: de berichten zijn herkenbaar aan hun id's, de waarden zijn ruis."))

KONA = CarProfile(
    name="kona", label="Hyundai Kona Electric 64 kWh, elektrisch", make="Hyundai", model="Kona Electric", year=2020, fuel="elektrisch",
    vin=make_vin("KMHK381G?LUTE5T07"), addressing="11", powertrain="ev", fuel_code=0x08, readiness="none", buses=1, broadcast=False,
    transmission="geen (een vaste overbrenging)",
    tune=Tune(powertrain="ev", gear_ratios=(1.0,), final_drive=8.0, tyre_circ_m=2.08, acc_scale=1.2, odometer_start_km=61240.0,
              battery_kwh=64.0, soc_start_pct=62.0, mass_kg=1760.0),
    summary_nl="Elektrisch, met een accu waarvan elke cel te lezen is. Met kwaal 'cel' is cel 37 zwak.",
    notes=(_SIM_NOTE, _SERIAL_NOTE, "De indeling van de accuwaarden volgt de open signaallijst van OBDb voor dit model; de getallen zijn verzonnen."))

# cars for one purpose: chosen by name (options, tests), not offered in the list of demo cars
SPECIAL: dict[str, CarProfile] = {KONA.name: KONA}

PROFILES: dict[str, CarProfile] = {p.name: p for p in (GIULIA, GOLF, COROLLA, FOCUS, EV, OUDE, X29)}

# what tests and the UI import: name, label, make, model, fuel, vin (+ a few more facts)
CAR_REGISTRY: list[dict] = [p.to_json() for p in PROFILES.values()]


def names() -> list[str]:
    return list(PROFILES)


def profile(name: str | None) -> CarProfile:
    """The profile for a name (case and spaces ignored). Raises ValueError with a Dutch sentence for an unknown name."""
    key = str(name or DEFAULT_CAR).strip().lower()
    if key in SPECIAL:
        return SPECIAL[key]
    if key not in PROFILES:
        raise ValueError(f"onbekende auto {name!r}; kies uit {', '.join(PROFILES)}")
    return PROFILES[key]
