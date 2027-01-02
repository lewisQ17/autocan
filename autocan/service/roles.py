"""Which kind of module an ECU is (docs/V6.md). Fail closed: an unknown module has role None, and None counts as critical."""
from __future__ import annotations

import re
from typing import Any

ROLES = ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera", "bcm", "ipc", "rfhub", "hvac", "radio", "door",
         "seat", "tpms", "sgw", "immo", "keyless", "wcm", "peps", "other")
CRITICAL_ROLES = frozenset({"ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera"})

# Order matters: the first match wins, so the specific names come before the broad ones (PARK BRAKE before BRAKE,
# STEERING ANGLE before STEERING, immobiliser words before BODY).
_PATTERNS: tuple[tuple[str, re.Pattern], ...] = tuple((role, re.compile(rx)) for role, rx in (
    ("immo", r"IMMOBI|STARTONDERBREKER|WEGFAHRSPERRE|\bIMMO\b"),
    ("keyless", r"KEYLESS|PASSIVE ENTRY|\bKES\b|\bKEYLESS GO\b"),
    ("peps", r"\bPEPS\b"),
    ("wcm", r"\bWCM\b|WIRELESS CONTROL"),
    ("rfhub", r"\bRF ?HUB\b|\bRFH\b|\bRFHM\b"),
    ("sgw", r"\bSGW\b|GATEWAY|\bCGW\b"),
    ("tpms", r"\bTPMS\b|TYRE PRESSURE|TIRE PRESSURE|BANDENSPANNING"),
    ("orc", r"AIRBAG|\bORC\b|\bSRS\b|RESTRAINT|OCCUPANT"),
    ("epb", r"\bEPB\b|PARK(ING)? ?BRAKE|PARKEERREM"),
    ("sas", r"\bSAS\b|STEERING ANGLE|STUURHOEK"),
    ("eps", r"\bEPS\b|POWER STEERING|STUURBEKRACHTIGING|\bSTEER"),
    ("abs", r"\bABS\b|\bESC\b|\bESP\b|BRAKE|\bREM\b|REMSYSTEEM"),
    ("radar", r"RADAR|\bACC\b|\bFLR\b|\bDASM\b"),       # DASM/HALF: names Multiecuscan uses on the Giulia (public logs)
    ("camera", r"CAMERA|\bFFC\b|\bLDW\b|\bLKA\b|\bADAS\b|\bHALF\b"),
    ("tcm", r"\bTCM\b|TRANSM|GEARBOX|VERSNELLING|AUTOMAATBAK"),
    ("ecm", r"\bECM\b|\bPCM\b|ENGINE|\bMOTOR|\bMM10|\bEDC\d*|\bMED\d*"),
    ("bcm", r"\bBCM\b|\bBODY\b|BODYCOMPUTER|CARROSSERIE|\bNBC\b|\bCBC\b"),
    ("ipc", r"\bIPC\b|INSTRUMENT|CLUSTER|QUADRO|KOMBI|COMBINATION METER"),
    ("hvac", r"\bHVAC\b|CLIMATE|\bCLIMA\b|AIRCO|KLIMA"),
    ("radio", r"\bRADIO\b|INFOTAINMENT|UCONNECT|HEAD UNIT"),
    ("door", r"\bDOOR\b|\bDEUR|PORTIER|\bDDM\b|\bPDM\b"),
    ("seat", r"\bSEAT\b|STOEL|SEDILE"),
))


def _tokens(text: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", str(text or "").upper()).strip()


def _f197(ecu: dict) -> str | None:
    for item in ecu.get("identification") or []:
        if isinstance(item, dict) and item.get("did") == 0xF197 and item.get("value"):
            return str(item["value"])
    return None


def names_role(ecu: Any, role: str) -> bool:
    """Does any of its names fit this role? role_of() gives the first that fits; a combined module can be more than one thing."""
    if not isinstance(ecu, dict):
        return False
    text = f" {_tokens(_f197(ecu))} {_tokens(ecu.get('name'))} "
    return any(r == role and rx.search(text) for r, rx in _PATTERNS)


def role_of(ecu: Any) -> str | None:
    """The role from the name the module reports (F197) and its display name; then the standard OBD addresses."""
    if not isinstance(ecu, dict):
        return None
    text = f" {_tokens(_f197(ecu))} {_tokens(ecu.get('name'))} "
    for role, rx in _PATTERNS:
        if rx.search(text):
            return role
    tx, ext = ecu.get("tx_id"), bool(ecu.get("extended"))
    if isinstance(tx, bool) or not isinstance(tx, int):
        return None
    if not ext:
        return {0x7E0: "ecm", 0x7E1: "tcm"}.get(tx)
    target = (tx >> 8) & 0xFF
    if (tx >> 16) == 0x18DA:
        if target in (0x10, 0x11):
            return "ecm"
        if target in (0x17, 0x18):
            return "tcm"
    return None


def is_critical_role(role: str | None) -> bool:
    return role is None or role in CRITICAL_ROLES or role not in ROLES
