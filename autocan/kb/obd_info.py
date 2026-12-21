"""OBD-II reference texts in Dutch: ELM protocol names, readiness monitors (PID 01), mode 9 infotypes,
mode 6 monitor ids, fuel types (PID 51) and OBD standards (PID 1C).

Pure functions; no I/O. Sources:
- Wikipedia "OBD-II PIDs": PID 01 bit layout, PID 1C and PID 51 tables (https://en.wikipedia.org/wiki/OBD-II_PIDs)
- ELM327 datasheet (Elm Electronics): AT SP / DP protocol numbers 0-C
- SAE J1979 mode 9 infotypes (Wikipedia "OBD-II PIDs", service 09)
- SAE J1979 / ISO 15031-5 mode 6 on-board monitoring test ids (OBDMID / TID lists, see comments below)
"""
from __future__ import annotations

# --------------------------------------------------------------------------------------------------
# ELM327 protocol numbers (AT SP n / AT DPN). A prefix means "automatic, then n".
# Source: ELM327 datasheet, "AT SP" and "ATDPN" tables.
PROTOCOLS: dict[int, dict[str, str]] = {
    0x0: {"name": "Automatisch", "name_en": "Automatic", "bus": "-",
          "explain_nl": "De adapter zoekt zelf uit welk protocol de auto gebruikt."},
    0x1: {"name": "SAE J1850 PWM (41,6 kbit/s)", "name_en": "SAE J1850 PWM", "bus": "J1850",
          "explain_nl": "Oud Ford-protocol (voor ~2008), op OBD-pennen 2 en 10."},
    0x2: {"name": "SAE J1850 VPW (10,4 kbit/s)", "name_en": "SAE J1850 VPW", "bus": "J1850",
          "explain_nl": "Oud GM-protocol (voor ~2008)."},
    0x3: {"name": "ISO 9141-2 (5 baud init)", "name_en": "ISO 9141-2", "bus": "K-line",
          "explain_nl": "Oud K-lijn-protocol, veel Europese en Aziatische auto's voor 2004."},
    0x4: {"name": "ISO 14230-4 KWP (5 baud init)", "name_en": "ISO 14230-4 KWP slow", "bus": "K-line",
          "explain_nl": "K-lijn (KWP2000) met trage start (5 baud)."},
    0x5: {"name": "ISO 14230-4 KWP (snelle init)", "name_en": "ISO 14230-4 KWP fast", "bus": "K-line",
          "explain_nl": "K-lijn (KWP2000) met snelle start."},
    0x6: {"name": "ISO 15765-4 CAN (11 bit, 500 kbit/s)", "name_en": "ISO 15765-4 CAN 11/500", "bus": "CAN",
          "explain_nl": "Standaard CAN voor bijna alle auto's vanaf 2008 (verplicht in de VS sinds 2008, EU rond 2004-2008)."},
    0x7: {"name": "ISO 15765-4 CAN (29 bit, 500 kbit/s)", "name_en": "ISO 15765-4 CAN 29/500", "bus": "CAN",
          "explain_nl": "CAN met lange (29 bit) identifiers, vaak bij bedrijfswagens en sommige Aziatische merken."},
    0x8: {"name": "ISO 15765-4 CAN (11 bit, 250 kbit/s)", "name_en": "ISO 15765-4 CAN 11/250", "bus": "CAN",
          "explain_nl": "Langzamere CAN, voornamelijk bij sommige Aziatische en oudere voertuigen."},
    0x9: {"name": "ISO 15765-4 CAN (29 bit, 250 kbit/s)", "name_en": "ISO 15765-4 CAN 29/250", "bus": "CAN",
          "explain_nl": "Langzamere CAN met lange identifiers (vooral zwaar verkeer en machines)."},
    0xA: {"name": "SAE J1939 CAN (29 bit, 250 kbit/s)", "name_en": "SAE J1939 CAN", "bus": "CAN",
          "explain_nl": "Vrachtwagens, bussen en landbouwmachines."},
    0xB: {"name": "Gebruikergedefinieerde CAN 1", "name_en": "User1 CAN", "bus": "CAN",
          "explain_nl": "Door de gebruiker ingesteld (standaard 11 bit, 125 kbit/s)."},
    0xC: {"name": "Gebruikergedefinieerde CAN 2", "name_en": "User2 CAN", "bus": "CAN",
          "explain_nl": "Door de gebruiker ingesteld (standaard 11 bit, 50 kbit/s)."},
}


def protocol_text(code: int | str | None, *, auto: bool = False) -> str:
    """Dutch name of an ELM protocol number (0-12, or the hex digit '6', 'A', 'B', 'C').

    A string such as 'A6' (ELM 'automatic, then 6') or a result from ATDPN is accepted.
    Unknown codes give a neutral text rather than an error."""
    if code is None:
        return "Onbekend protocol"
    if isinstance(code, str):
        s = code.strip().upper()
        if s.startswith("A") and len(s) == 2:
            auto, s = True, s[1]
        if not s:
            return "Onbekend protocol"
        try:
            n = int(s, 16)
        except ValueError:
            return s  # already a name such as "ISO 15765-4 (CAN 11/500)"
    else:
        n = int(code)
    p = PROTOCOLS.get(n)
    if p is None:
        return f"Onbekend protocol ({code})"
    return p["name"] + (" (automatisch gekozen)" if auto and n else "")


def protocol_info(code: int | str) -> dict | None:
    """The full protocol entry (name, name_en, bus, explain_nl) or None."""
    try:
        n = int(str(code).strip().upper().lstrip("A") or "0", 16) if isinstance(code, str) else int(code)
    except ValueError:
        return None
    p = PROTOCOLS.get(n)
    return dict(p, number=n) if p else None


# --------------------------------------------------------------------------------------------------
# PID 01 / PID 41 readiness monitors. Layout: Wikipedia "OBD-II PIDs", "Service 01 PID 01".
_COMMON = (("Verbrandingsmislukkingen (misfire)", 0), ("Brandstofsysteem", 1), ("Componenten", 2))
# (name, bit in C (availability) and D (completeness))
_SPARK = (
    ("Katalysator", 0), ("Verwarmde katalysator", 1), ("Brandstofdampsysteem (EVAP)", 2),
    ("Secundaire luchtinblazing", 3), ("Roetfilter benzine (GPF) / A/C-koudemiddel", 4),
    ("Zuurstofsensor", 5), ("Zuurstofsensor-verwarming", 6), ("EGR / variabele kleptiming", 7),
)
_DIESEL = (
    ("NMHC-katalysator", 0), ("NOx/SCR-monitor", 1), ("Reserve (bit 2)", 2), ("Turbodruk (boost)", 3),
    ("Reserve (bit 4)", 4), ("Uitlaatgassensor", 5), ("Roetfilter (DPF)", 6), ("EGR / variabele kleptiming", 7),
)


def readiness(pid01_data: bytes) -> list[dict]:
    """Decode the 4 data bytes of PID 01 (or PID 41, 'this drive cycle').

    Returns [{name_nl, name, available, complete, group}] (``name`` is a copy of ``name_nl`` for the UI).
    ``complete`` is True when the test has finished (the OBD bit says 'not incomplete');
    unsupported monitors have available=False and complete=None.
    Never raises; short data gives []."""
    if pid01_data is None or len(pid01_data) < 4:
        return []
    b, c, d = pid01_data[1], pid01_data[2], pid01_data[3]
    out: list[dict] = []
    for name, bit in _COMMON:
        avail = bool(b & (1 << bit))
        out.append(_mon(name, avail, not bool(b & (1 << (bit + 4))) if avail else None, "gemeenschappelijk"))
    diesel = bool(b & 0x08)
    table = _DIESEL if diesel else _SPARK
    for name, bit in table:
        if name.startswith("Reserve"):
            continue
        avail = bool(c & (1 << bit))
        out.append(_mon(name, avail, not bool(d & (1 << bit)) if avail else None, "diesel" if diesel else "benzine"))
    return out


def _mon(name: str, available: bool, complete: bool | None, group: str) -> dict:
    return {"name_nl": name, "name": name, "available": available, "complete": complete, "group": group}


def is_diesel(pid01_data: bytes) -> bool | None:
    """Engine type from PID 01 byte B bit 3 (True = compression ignition)."""
    if pid01_data is None or len(pid01_data) < 2:
        return None
    return bool(pid01_data[1] & 0x08)


def mil_and_count(pid01_data: bytes) -> tuple[bool, int] | None:
    """(MIL on, number of confirmed DTCs) from PID 01 byte A."""
    if pid01_data is None or len(pid01_data) < 1:
        return None
    return bool(pid01_data[0] & 0x80), pid01_data[0] & 0x7F


def readiness_summary(pid01_data: bytes) -> str:
    """One Dutch sentence: how many monitors are ready, which are not."""
    mons = [m for m in readiness(pid01_data) if m["available"]]
    if not mons:
        return "Geen keuringstests gemeld."
    bad = [m["name_nl"] for m in mons if not m["complete"]]
    if not bad:
        return f"Alle {len(mons)} keuringstests zijn klaar."
    return f"{len(mons) - len(bad)} van {len(mons)} keuringstests klaar; nog niet klaar: " + ", ".join(bad) + "."


# --------------------------------------------------------------------------------------------------
# PID 03 fuel system status, PID 12 secondary air: enumerations (Wikipedia "OBD-II PIDs").
FUEL_SYSTEM_STATUS = {
    0: "Uit / niet in gebruik",
    1: "Open lus: motor nog te koud",
    2: "Gesloten lus: regelt op de zuurstofsensor",
    4: "Open lus: belasting of gas loslaten (brandstofafsluiting)",
    8: "Open lus: systeemfout",
    16: "Gesloten lus, maar fout in de terugkoppeling",
}
SECONDARY_AIR_STATUS = {
    0: "Uit",
    1: "Stroomopwaarts (voor de katalysator)",
    2: "Stroomafwaarts (na de katalysator)",
    4: "Buitenlucht of uit",
    8: "Pomp aan voor diagnose",
}

# PID 1C "OBD standards this vehicle conforms to" (Wikipedia table, values 1-35)
OBD_STANDARDS = {
    1: "OBD-II (CARB, Californië)", 2: "OBD (EPA, VS)", 3: "OBD en OBD-II", 4: "OBD-I",
    5: "Niet OBD-conform", 6: "EOBD (Europa)", 7: "EOBD en OBD-II", 8: "EOBD en OBD",
    9: "EOBD, OBD en OBD-II", 10: "JOBD (Japan)", 11: "JOBD en OBD-II", 12: "JOBD en EOBD",
    13: "JOBD, EOBD en OBD-II", 14: "OBD, EOBD en KOBD", 15: "OBD, OBD-II, EOBD en KOBD",
    16: "Gereserveerd", 17: "Motorfabrikant-diagnose (EMD)", 18: "Motorfabrikant-diagnose uitgebreid (EMD+)",
    19: "Zwaar verkeer OBD-C (deels)", 20: "Zwaar verkeer OBD (HD OBD)", 21: "Wereldwijd geharmoniseerde OBD (WWH-OBD)",
    22: "Gereserveerd", 23: "Zwaar EOBD fase I zonder NOx", 24: "Zwaar EOBD fase I met NOx",
    25: "Zwaar EOBD fase II zonder NOx", 26: "Zwaar EOBD fase II met NOx", 27: "Zwaar ZEV",
    28: "Brazilië OBD fase 1", 29: "Brazilië OBD fase 2", 30: "Koreaanse OBD (KOBD)",
    31: "India OBD I", 32: "India OBD II", 33: "Zwaar EOBD fase VI", 34: "OBD, OBD-II en HD OBD",
    35: "Brazilië OBD fase 3",
}


def obd_standard_text(n: int) -> str:
    if n in OBD_STANDARDS:
        return OBD_STANDARDS[n]
    if 53 <= n <= 250:
        return "Gereserveerd"
    if 251 <= n <= 255:
        return "Niet beschikbaar"
    return "Gereserveerd"


# PID 51 fuel type (Wikipedia table)
FUEL_TYPES = {
    0: "Niet beschikbaar", 1: "Benzine", 2: "Methanol", 3: "Ethanol", 4: "Diesel", 5: "LPG", 6: "CNG (aardgas)",
    7: "Propaan", 8: "Elektrisch", 9: "Tweebrandstof op benzine", 10: "Tweebrandstof op methanol",
    11: "Tweebrandstof op ethanol", 12: "Tweebrandstof op LPG", 13: "Tweebrandstof op CNG",
    14: "Tweebrandstof op propaan", 15: "Tweebrandstof op elektriciteit",
    16: "Tweebrandstof op elektriciteit en verbrandingsmotor", 17: "Hybride benzine", 18: "Hybride ethanol",
    19: "Hybride diesel", 20: "Hybride elektrisch", 21: "Hybride elektrisch en verbrandingsmotor",
    22: "Hybride met remenergie-terugwinning", 23: "Tweebrandstof op diesel",
}


def fuel_type_text(n: int) -> str:
    return FUEL_TYPES.get(n, "Gereserveerd")


# --------------------------------------------------------------------------------------------------
# Mode 9 infotypes. Source: Wikipedia "OBD-II PIDs", service 09; SAE J1979 table.
MODE9_NAMES: dict[int, str] = {
    0x00: "Ondersteunde infotypes 01-20",
    0x01: "VIN-bericht telling",
    0x02: "Chassisnummer (VIN)",
    0x03: "Calibratie-ID telling",
    0x04: "Calibratie-ID's (software-versie)",
    0x05: "Calibratie-controlegetal telling",
    0x06: "Calibratie-controlegetallen (CVN)",
    0x07: "Prestatiemeting telling",
    0x08: "Prestatiemeting benzinemotor",
    0x09: "ECU-naam telling",
    0x0A: "ECU-naam",
    0x0B: "Prestatiemeting dieselmotor",
    0x0C: "Motorserienummer telling",
    0x0D: "Motorserienummer",
    0x0E: "Uitlaat-regelingsgegevens telling",
    0x0F: "Uitlaat-regelingsgegevens",
    0x10: "Ondersteunde infotypes 11-20",
    0x14: "Ondersteunde infotypes 21-40",
}


def mode9_name(infotype: int) -> str:
    if infotype in MODE9_NAMES:
        return MODE9_NAMES[infotype]
    if infotype % 0x20 == 0:
        return f"Ondersteunde infotypes {infotype + 1:02X}-{infotype + 0x20:02X}"
    return f"Infotype 0x{infotype:02X}"


# --------------------------------------------------------------------------------------------------
# Mode 6 (on-board monitoring test results). The OBDMID list is defined in SAE J1979-DA (paywalled);
# the O2 sensor monitors 0x01-0x08 are confirmed by Wikipedia "OBD-II PIDs" (service 05). The remaining
# groups (catalyst 0x21, EGR 0x31, VVT 0x35, EVAP 0x39-0x3D, heaters 0x41, ...) follow the usual J1979-DA grouping and
# are a best-effort Dutch summary; unknown ids fall back to a neutral text.
MODE6_MIDS: dict[int, str] = {
    0x01: "Zuurstofsensor bank 1 sensor 1",
    0x02: "Zuurstofsensor bank 1 sensor 2",
    0x03: "Zuurstofsensor bank 1 sensor 3",
    0x04: "Zuurstofsensor bank 1 sensor 4",
    0x05: "Zuurstofsensor bank 2 sensor 1",
    0x06: "Zuurstofsensor bank 2 sensor 2",
    0x07: "Zuurstofsensor bank 2 sensor 3",
    0x08: "Zuurstofsensor bank 2 sensor 4",
    0x21: "Katalysator bank 1",
    0x22: "Katalysator bank 2",
    0x23: "Katalysator bank 3",
    0x24: "Katalysator bank 4",
    0x31: "EGR-systeem bank 1",
    0x32: "EGR-systeem bank 2",
    0x33: "EGR-systeem bank 3",
    0x34: "EGR-systeem bank 4",
    0x35: "VVT-systeem bank 1",
    0x36: "VVT-systeem bank 2",
    0x37: "VVT-systeem bank 3",
    0x38: "VVT-systeem bank 4",
    0x39: "Brandstofdampsysteem (EVAP) lektest 1",
    0x3A: "Brandstofdampsysteem (EVAP) lektest 2",
    0x3B: "Brandstofdampsysteem (EVAP) lektest 3",
    0x3C: "Brandstofdampsysteem (EVAP) lektest 4",
    0x3D: "Brandstofdampsysteem (EVAP) spoelstroom (purge)",
    0x41: "Zuurstofsensor-verwarming bank 1 sensor 1",
    0x42: "Zuurstofsensor-verwarming bank 1 sensor 2",
    0x43: "Zuurstofsensor-verwarming bank 1 sensor 3",
    0x44: "Zuurstofsensor-verwarming bank 1 sensor 4",
    0x45: "Zuurstofsensor-verwarming bank 2 sensor 1",
    0x46: "Zuurstofsensor-verwarming bank 2 sensor 2",
    0x47: "Zuurstofsensor-verwarming bank 2 sensor 3",
    0x48: "Zuurstofsensor-verwarming bank 2 sensor 4",
    0x61: "Verwarmde katalysator bank 1",
    0x62: "Verwarmde katalysator bank 2",
    0x71: "Secundaire lucht 1",
    0x72: "Secundaire lucht 2",
    0x73: "Secundaire lucht 3",
    0x74: "Secundaire lucht 4",
    0x81: "Brandstofsysteem bank 1",
    0x82: "Brandstofsysteem bank 2",
    0xA1: "Misfire cilinder (algemeen)",
    0xA2: "Misfire cilinder 1",
    0xA3: "Misfire cilinder 2",
    0xA4: "Misfire cilinder 3",
    0xA5: "Misfire cilinder 4",
    0xA6: "Misfire cilinder 5",
    0xA7: "Misfire cilinder 6",
    0xA8: "Misfire cilinder 7",
    0xA9: "Misfire cilinder 8",
    0xAA: "Misfire cilinder 9",
    0xAB: "Misfire cilinder 10",
    0xAC: "Misfire cilinder 11",
    0xAD: "Misfire cilinder 12",
}

# Test ids (TID) 0x01-0x09: the legacy O2 sensor tests (Wikipedia "OBD-II PIDs", service 05). On CAN,
# most tests use manufacturer-defined TIDs (0x80-0xFF) whose meaning is not standardized.
MODE6_TIDS: dict[int, str] = {
    0x01: "Drempelspanning rijk naar arm",
    0x02: "Drempelspanning arm naar rijk",
    0x03: "Lage sensorspanning (voor schakeltijd)",
    0x04: "Hoge sensorspanning (voor schakeltijd)",
    0x05: "Schakeltijd rijk naar arm",
    0x06: "Schakeltijd arm naar rijk",
    0x07: "Minimale spanning",
    0x08: "Maximale spanning",
    0x09: "Tijd tussen overgangen",
}


def mode6_text(mid: int, tid: int | None = None) -> str:
    """Dutch label for a mode 6 monitor id (and optionally test id). Unknown ids give a neutral text."""
    base = MODE6_MIDS.get(mid)
    if base is None:
        base = f"Monitor 0x{mid:02X}"
    if tid is None:
        return base
    t = MODE6_TIDS.get(tid)
    if t is None:
        t = "Fabrikantspecifieke test" if tid >= 0x80 else f"Test 0x{tid:02X}"
    return f"{base}: {t}"
