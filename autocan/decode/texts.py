"""Dutch labels and sentences of automatic decoding. Pure functions, nothing here touches a car."""
from __future__ import annotations

import re

# Ordered: the first rule whose words appear (as whole words, next to each other) in a DBC signal name wins. Only for showing
# a plain name; the DBC stays the source. Rules marked generic (one common word such as SPEED or LIGHT) are skipped when the name
# also carries a word that says it is something else (ACC_SET_SPEED, REL_SPEED, BRAKE_LIGHTS, WIPER_SPEED...): better no label
# than the wrong one, because the summary tells the user "dit konden we al lezen: ...".
_LABELS: tuple[tuple[str, str, bool], ...] = (
    ("WHEEL_SPEED", "wielsnelheid", False), ("WHEEL_IMPULSE", "wielpulsen", False), ("HUD_SPEED", "ingestelde snelheid", False),
    ("TARGET_SPEED", "ingestelde snelheid", False), ("VEHICLE_SPEED", "snelheid", True), ("SPEED", "snelheid", True),
    ("RPM", "toerental", True), ("TURBINE_SPEED", "toerental in de versnellingsbak", False),
    ("BOOST_PRESSURE", "turbodruk", False), ("OIL_PRESSURE", "oliedruk", False), ("OIL_TEMP", "olietemperatuur", False),
    ("COOLANT_TEMP", "koelvloeistof", False), ("INTAKE_AIR_TEMP", "inlaatlucht", False), ("OUTSIDE_TEMP", "buitentemperatuur", False),
    ("ENGINE_LOAD", "motorbelasting", False), ("GEAR_TARGET", "versnelling die klaargezet wordt", False), ("GEAR", "versnelling", True),
    ("PARK_BRAKE", "handrem", False), ("DAMPING_MODE", "stand van de schokdempers", False), ("TURN_LAMP", "knipperlicht", False),
    ("STEERING_ANGLE", "stuurhoek", False), ("STEER_ANGLE", "stuurhoek", False), ("STEERING_RATE", "stuursnelheid", False),
    ("STEER_RATE", "stuursnelheid", False), ("STEERING_TORQUE", "stuurkracht", False), ("STEER_TORQUE", "stuurkracht", False),
    ("EPS_TORQUE", "stuurkracht", False),
    ("BRAKE_PEDAL", "rempedaal", False), ("BRAKE_PRESSURE", "remdruk", False), ("ACCEL_PEDAL", "gaspedaal", False),
    ("PEDAL", "pedaal", True),
    ("YAW", "draaisnelheid van de auto", False), ("LATERAL_ACCEL", "zijdelingse versnelling", False),
    ("LONG_ACCEL", "versnelling vooruit", False), ("TURN", "richtingaanwijzer", False), ("REVERSE", "achteruit", False),
    ("DOOR", "deur", False), ("TRUNK", "koffer", False), ("HOOD", "motorkap", False), ("SEATBELT", "gordel", False),
    ("LOCKED", "deurslot", True), ("IGNITION", "contact", False),
    ("BEAM", "verlichting", True), ("LIGHT", "verlichting", True), ("LIGHTS", "verlichting", True),
    ("FUEL", "brandstof", True), ("ODOMETER", "kilometerstand", False),
    ("RANGE", "actieradius", True), ("VOLTAGE", "spanning", True), ("TEMP", "temperatuur", True), ("FAN", "ventilator", False),
    ("HEAT", "verwarming", False), ("DNA", "rijmodus", False), ("MIRROR", "spiegel", False),
)
# Words that turn a generic name into something else.
_QUALIFIERS = frozenset({"ACC", "CRUISE", "SET", "SETPOINT", "REL", "RELATIVE", "REQUEST", "REQ", "CONFIG", "CFG", "MAX", "MIN",
                         "LIMIT", "BRAKE", "BRAKING", "WIPER", "WIPERS", "FAN", "TARGET", "DEMAND", "OFFSET"})
_LABEL_RULES = tuple((tuple(k.split("_")), text, generic) for k, text, generic in _LABELS)
_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
COUNTER_NL = "Lopende teller: telt elk bericht een stapje op. Dit is geen meetwaarde."
CHECKSUM_NL = "Controlegetal: daarmee ziet de auto of het bericht goed is overgekomen. Dit is geen meetwaarde."
CHECKSUM_GUESS_NL = "Lijkt op een controlegetal (alle bits wisselen even vaak), maar dat is niet bewezen."


def _words(name: str) -> list[str]:
    """'DI_torqueActual' -> ['DI', 'TORQUE', 'ACTUAL']; 'ESP_Torque_Front_Max' -> ['ESP', 'TORQUE', 'FRONT', 'MAX']."""
    return [w.upper() for w in _WORDS.findall(name) if not w.isdigit()]


def label_nl(signal_name: str) -> str | None:
    upper = signal_name.upper()
    if upper.startswith("NEW_SIGNAL") or upper.startswith("UNKNOWN"):
        return None
    words = _words(signal_name)
    n = len(words)
    for key, text, generic in _LABEL_RULES:
        k = len(key)
        if not any(tuple(words[i:i + k]) == key for i in range(n - k + 1)):
            continue
        if generic and any(w in _QUALIFIERS and w not in key for w in words):
            continue
        return text
    return None


def correlation_meaning(label: str, r2: float, n: int, tentative: bool) -> str:
    pct = round(r2 * 100)
    if tentative:
        return (f"Stijgt en daalt mee met {label} ({pct}% overeenkomst, {n} metingen). Dat kan toeval zijn: "
                "deze waarde verandert te traag om het zeker te weten.")
    return f"Volgt {label} ({pct}% overeenkomst met de OBD-waarde, {n} metingen)."


def gateway_note(frames: int, seconds_on: float, sgw_effective: str | None, monitor_on: bool, gateway_make: bool | None = None) -> str | None:
    """Why there is nothing to decode, in plain words. None when traffic is coming in.

    `gateway_make`: True for a make with a documented Security Gateway (FCA group), False for any other known make (the gateway is
    then not mentioned as a reason), None when the make is not known."""
    if frames > 0:
        return None
    if not monitor_on:
        return "De CAN-monitor staat uit. Zet hem aan, dan begint het ontcijferen vanzelf."
    if seconds_on < 5.0:
        return None
    if sgw_effective in ("aanwezig", "waarschijnlijk"):
        return ("We zien geen gewone berichten. Je auto heeft waarschijnlijk een beveiligde tussenschakel (Security Gateway) "
                "die dat verkeer op de OBD-poort tegenhoudt. Dat wil niet zeggen dat de auto zelf stil is: het verkeer komt "
                "alleen niet tot hier. Er valt hier dus niets te ontcijferen. Foutcodes en standaardwaarden blijven gewoon werken.")
    if gateway_make is False:
        return ("We zien geen gewone berichten op deze aansluiting. Veel adapters sturen dat verkeer niet door, en bij sommige auto's "
                "komt het niet tot de OBD-poort. Dat wil niet zeggen dat de auto zelf stil is. Er valt hier dan niets te ontcijferen. "
                "Foutcodes en standaardwaarden blijven gewoon werken.")
    return ("We zien geen gewone berichten op deze aansluiting. Dat verkeer kan tegengehouden worden door de adapter of door een "
            "beveiligde tussenschakel (Security Gateway, vooral bij auto's van de FCA-groep vanaf 2018). Dat wil niet zeggen dat "
            "de auto zelf stil is. Er valt hier dan niets te ontcijferen. Foutcodes en standaardwaarden blijven gewoon werken.")


def summary_text(known: int, found: int, unknown: int, can_read: list[str], note: str | None) -> str:
    total = known + found + unknown
    if total == 0:
        return note or "Nog geen berichten gezien. Zodra we meekijken, begint het ontcijferen vanzelf."
    text = f"{known + found} van {total} berichten herkend"
    parts = []
    if known:
        parts.append(f"{known} uit een bestaand databestand")
    if found:
        parts.append(f"{found} zelf uitgezocht")
    if parts:
        text += " (" + ", ".join(parts) + ")"
    text += "."
    if can_read:
        text += " Dit konden we al lezen: " + ", ".join(can_read[:12]) + ("…" if len(can_read) > 12 else "") + "."
    else:
        text += " We weten nog niet wat de waarden betekenen; rijd een stukje met de motor aan, dan vergelijken we ze met de OBD-waarden."
    if known:
        text += " De namen uit het databestand komen van andere gebruikers en zijn niet op jouw auto nagekeken."
    if note:
        text += " " + note
    return text
