"""Dutch names for manufacturer values.

OBDb names are English and there are 12,955 different ones, so only two things are translated here, both by hand:
(1) the closed set of top-level groups of the OBDb path schema (`signals.json` pathPattern) and the OBDb module types
(`ecuTypeEnum`), (2) the most common exact signal names (the ones that appear in the most makes) plus a few patterns
(tire/wheel/door positions). Everything else keeps its English name (`label_nl` is None, the UI shows `label_en`): an
invented translation of a technical name would be worse than an honest English one.
"""
from __future__ import annotations

import re

GROUP_NL = {
    "Airbags": "Airbags", "Battery": "Accu", "Brakes": "Remmen", "Climate": "Klimaat", "Clocks": "Klokken",
    "Control": "Bediening", "Cruise control": "Cruisecontrol", "Details": "Gegevens", "Drivetrain": "Aandrijving",
    "Doors": "Deuren", "DTCs": "Foutcodes", "Electrical": "Elektrisch", "ECU": "Computer", "Emissions": "Uitlaat en emissie",
    "Engine": "Motor", "Fluids": "Vloeistoffen", "Fuel": "Brandstof", "GPS": "GPS", "Keys": "Sleutels", "Lights": "Verlichting",
    "Mirrors": "Spiegels", "Monitors": "Controles", "Movement": "Beweging", "OBD": "OBD", "Orientation": "Stand en richting",
    "Seats": "Stoelen", "Seatbelts": "Gordels", "Stats": "Statistieken", "Suspension": "Vering", "Tires": "Banden",
    "Transmission": "Versnellingsbak", "Trips": "Ritten", "Windows": "Ramen", "Windshield": "Voorruit",
}
ECU_TYPE_NL = {
    "abs": "ABS/ESP", "airbag": "Airbag", "allWheelDrive": "Vierwielaandrijving", "battery": "Accu", "bodyControl": "Carrosseriecomputer",
    "charger": "Lader", "cluster": "Instrumentenpaneel", "dcdcConverter": "Spanningsomvormer", "door": "Deurmodule",
    "driverAssistance": "Rijhulpsystemen", "engine": "Motor", "gateway": "Gateway", "hvac": "Klimaat", "hybridControl": "Hybride-aansturing",
    "infotainment": "Radio en scherm", "keyless": "Sleutelloos starten", "lighting": "Verlichting", "motor": "Elektromotor",
    "parkingAssist": "Parkeerhulp", "seat": "Stoelmodule", "steering": "Stuurbekrachtiging", "suspension": "Vering",
    "telematics": "Telematica", "tpms": "Bandenspanning", "transmission": "Versnellingsbak", "vehicleControl": "Voertuigcomputer",
}
# Paths whose formulas are known to differ per engine variant (diesel vs petrol...): see docs/research/datasources.md section 4.
ENGINE_DEPENDENT_GROUPS = frozenset({"Engine", "Fuel", "Emissions", "Transmission", "Drivetrain"})
ENGINE_DEPENDENT_ECU = frozenset({"engine", "transmission", "hybridControl", "motor"})
# Groups whose formulas do not depend on which engine is fitted (a wheel speed read from the engine computer is still a wheel speed).
ENGINE_INDEPENDENT_GROUPS = frozenset({"Tires", "Doors", "Lights", "Climate", "Movement", "GPS", "Seats", "Seatbelts", "Windows",
                                       "Mirrors", "Clocks", "Orientation", "Keys", "Windshield", "Airbags", "Brakes", "Suspension",
                                       "Battery", "Electrical", "DTCs", "Details", "Trips", "Stats", "OBD", "Monitors", "Control"})

_EXACT = {
    "Odometer": "Kilometerstand", "Vehicle speed": "Snelheid", "Engine oil temperature": "Motorolietemperatuur",
    "Current gear": "Huidige versnelling", "Gear": "Versnelling", "Target gear": "Gewenste versnelling", "Desired gear": "Gewenste versnelling",
    "Battery voltage": "Accu", "12V battery voltage": "Accu (12 V)", "Engine torque": "Motorkoppel",
    "Steering wheel angle": "Stuurhoek", "Steering angle": "Stuurhoek", "Transmission fluid temperature": "Temperatuur versnellingsbakolie",
    "Automatic transmission fluid temperature": "Temperatuur versnellingsbakolie", "Transmission temperature": "Temperatuur versnellingsbakolie",
    "Fuel level": "Brandstofpeil", "Fuel remaining": "Brandstof over", "Fuel temperature": "Brandstoftemperatuur", "Fuel pressure": "Brandstofdruk",
    "Fuel rail pressure": "Druk in de brandstofrail", "Accelerator pedal position": "Gaspedaal", "Accelerator position": "Gaspedaal",
    "Relative accelerator pedal position": "Gaspedaal (relatief)", "Engine oil pressure": "Motoroliedruk", "Oil pressure, actual value": "Oliedruk",
    "Oil temperature": "Olietemperatuur", "Ambient air temperature": "Buitentemperatuur", "Ambient temperature": "Buitentemperatuur",
    "Outside temperature": "Buitentemperatuur", "Outside air temperature": "Buitentemperatuur", "Cabin temperature": "Temperatuur in de cabine",
    "Coolant temperature": "Koelvloeistoftemperatuur", "Engine coolant temperature": "Koelvloeistoftemperatuur",
    "Barometric pressure": "Luchtdruk", "Brake pressure": "Remdruk", "Battery temperature": "Accutemperatuur",
    "12V battery temperature": "Accutemperatuur (12 V)", "Intake air temperature": "Temperatuur inlaatlucht", "Engine RPM": "Toerental",
    "Engine speed": "Toerental", "Battery current": "Accustroom", "12V battery current": "Accustroom (12 V)",
    "HV battery current": "Stroom hoogspanningsaccu", "HV battery voltage": "Spanning hoogspanningsaccu", "HV battery charge": "Lading hoogspanningsaccu",
    "State of charge": "Laadtoestand", "Torque converter slip": "Slip koppelomvormer", "Turbine speed": "Turbinetoerental",
    "Engine run time": "Looptijd motor", "Time since engine start": "Tijd sinds motorstart", "Acceleration": "Versnelling (g-kracht)",
    "Lateral acceleration": "Zijwaartse versnelling", "Longitudinal acceleration": "Langse versnelling", "Cylinder head temperature": "Temperatuur cilinderkop",
    "Parking brake": "Handrem", "Brake booster pressure": "Druk remversterker", "Boost pressure": "Turbodruk", "Boost pressure, actual": "Turbodruk",
    "Turbo boost pressure": "Turbodruk", "Mass air flow": "Luchtmassa (MAF)", "Cruise control speed": "Ingestelde cruisesnelheid",
    "Brake switch": "Remlichtschakelaar", "Brake pedal": "Rempedaal", "Stop light": "Remlicht", "Control module temperature": "Temperatuur van de computer",
    "Control module voltage": "Voedingsspanning van de computer", "Air conditioning pressure": "Airco-druk",
    "Air conditioning high side pressure": "Airco-druk (hoge zijde)", "Spare tire temperature": "Temperatuur reservewiel",
    "Spare tire pressure": "Bandenspanning reservewiel", "Manifold pressure": "Inlaatdruk", "Ignition advance": "Ontstekingsvoorsprong",
    "Engine load": "Motorbelasting", "Throttle position": "Gasklepstand", "Exhaust gas temperature": "Uitlaatgastemperatuur",
    "Catalyst temperature": "Katalysatortemperatuur", "Injector pulse width": "Injectietijd", "Diesel particulate filter differential pressure": "Drukverschil roetfilter",
    "Auxiliary battery voltage": "Hulpaccu", "Heading": "Rijrichting", "Tire size": "Bandenmaat", "Model year": "Modeljaar",
    "High beams": "Grootlicht", "High beam mode": "Grootlichtstand", "Rear wiper": "Achterruitenwisser", "Trunk open": "Kofferbak open",
    "Driver door open": "Bestuurdersdeur open", "Passenger door open": "Passagiersdeur open", "Rear left door open": "Deur linksachter open",
    "Rear right door open": "Deur rechtsachter open", "Satellites, tracked": "Satellieten (gevolgd)", "Satellites, visible": "Satellieten (zichtbaar)",
    "Knock adjust": "Klopcorrectie", "Knock feedback": "Klopmelding", "Fuel cut": "Brandstofafsluiting", "Torque limitation": "Koppelbegrenzing",
}
_POS = {"front left": "linksvoor", "front right": "rechtsvoor", "rear left": "linksachter", "rear right": "rechtsachter"}
_PAT = [
    (re.compile(r"^(front|rear) (left|right) tire pressure(, altitude compensated)?$", re.I), "Bandenspanning {pos}"),
    (re.compile(r"^(front|rear) (left|right) tire temperature$", re.I), "Bandentemperatuur {pos}"),
    (re.compile(r"^(front|rear) (left|right) wheel speed$", re.I), "Wielsnelheid {pos}"),
    (re.compile(r"^(front|rear) (left|right) tire pressure,? (valid\?|invalid\?)$", re.I), "Bandenspanning {pos}: geldig?"),
    (re.compile(r"^(front|rear) (left|right) tire sensor id$", re.I), "Sensor-ID band {pos}"),
]
_CYL = re.compile(r"^Misfires,? (?:current,? )?cylinder (\d+)$", re.I)
_VARIANT = re.compile(r"^(Transmission fluid temperature), variant (\d+)$", re.I)


def label_nl(name: str) -> str | None:
    """Dutch label for a known name, else None (never a guess)."""
    n = (name or "").strip()
    if n in _EXACT:
        return _EXACT[n]
    for rx, tpl in _PAT:
        m = rx.match(n)
        if m:
            return tpl.format(pos=_POS[f"{m.group(1).lower()} {m.group(2).lower()}"])
    m = _CYL.match(n)
    if m:
        return f"Verbrandingsmissers, cilinder {m.group(1)}"
    m = _VARIANT.match(n)
    if m:
        return f"Temperatuur versnellingsbakolie (variant {m.group(2)})"
    return None


def group_nl(path: str) -> str:
    top = (path or "").split(".")[0]
    return GROUP_NL.get(top, "Overig")


def is_engine_dependent(path: str, ecu_type: str | None) -> bool:
    top = (path or "").split(".")[0]
    if top in ENGINE_DEPENDENT_GROUPS:
        return True
    if top in ENGINE_INDEPENDENT_GROUPS:
        return False
    return (ecu_type or "") in ENGINE_DEPENDENT_ECU
