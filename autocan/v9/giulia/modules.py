"""Which computers this Giulia or Stelvio should have, which of them the last scan saw, and why the others were not seen.

The list is kb/data/modules_giorgio.json in the own folder (ownfiles); without it nothing is said about missing computers. An address from it only helps to recognise a module that answered; it never decides whether something
may be written (that is the guard's work, on what the module says about itself)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from ...safejson import loads as safe_loads
from ... import ownfiles
from ...kb import model_facts

FILE = Path(model_facts.DATA) / "modules_giorgio.json"
ISO_DID = 0xF1A5                                            # a module's own type code on these cars, according to the service messages
PINS = {"c": re.compile(r"\b6\s*/\s*14\b"), "ch": re.compile(r"\b12\s*/\s*13\b"), "bh": re.compile(r"\b3\s*/\s*11\b")}
OBD11 = {0x7E0: 0x10, 0x7E1: 0x18}                          # engine and gearbox, when they answer on the short addresses
BUS_WHY = {
    "ch": "Hangt aan pennen 12 en 13 van de stekker. Die bereikt je adapter nu niet. Meestal is daar de grijze verloopkabel voor nodig.",
    "bh": "Hangt aan pennen 3 en 11 van de stekker. Die bereikt je adapter nu niet. Daar is de blauwe verloopkabel voor nodig, of een adapter die MS-CAN kent.",
    "c": "Deze bus gaf nog geen enkel antwoord.",
}
NO_ADDRESS = "Het adres van deze computers is niet openbaar. AutoCAN kan dus niet zeggen of ze er zijn."
UNSURE = "Het adres van deze computers is niet zeker. Ze kunnen er zijn onder een andere naam."
SILENT = "Deze computers zitten op een bus die AutoCAN bereikt, maar ze antwoordden niet."


@lru_cache(maxsize=1)
def table() -> list[dict]:
    f = ownfiles.path(FILE)
    return safe_loads(f.read_text(encoding="utf-8"))["modules"] if f.is_file() else []


def address_of(ecu: dict) -> int | None:
    tx = ecu.get("tx_id")
    if not isinstance(tx, int):
        return None
    if ecu.get("extended"):
        return (tx >> 8) & 0xFF if tx >> 16 == 0x18DA else None
    return OBD11.get(tx)


def _iso_of(ecu: dict) -> str:
    return next((re.sub(r"\W", "", str(d.get("value") or "")).upper() for d in ecu.get("identification") or [] if d.get("did") == ISO_DID), "")


def recognise(ecu: dict, iso: str = "") -> dict | None:
    """The entry of the list this module answers to: by its own type code, else by an address the sources agree on."""
    iso, addr = (iso or _iso_of(ecu)).upper(), address_of(ecu)
    return (next((m for m in table() if iso and iso in m["iso"]), None)
            or next((m for m in table() if addr is not None and m["address"] == f"{addr:02X}" and m["sure"] != "onzeker"), None))


def overview(ecus: list[dict], buses: list[dict], *, model: str, year: int | None, engine: str | None, scanned: bool, petrol: bool = False) -> dict:
    """{expected, seen: [{code, name_nl, key}], groups: [{why_nl, level, modules: [{code, name_nl, when_nl}]}]}"""
    want = [m for m in table() if model in m["models"] and not (engine and m["engines"] and engine not in m["engines"]) and not (petrol and m["engines"] == ["2.2"])
            and not (m["years"] and year and not m["years"][0] <= year <= m["years"][1])]
    seen = {m["code"]: e for e in ecus if (m := recognise(e))}
    reached = {m["bus"] for m in want if m["code"] in seen} | {b for b, rx in PINS.items() if any(rx.search(str(x.get("name") or "")) for x in buses)}
    groups: dict[str, dict] = {}
    if scanned:
        for m in want:
            if m["code"] in seen:
                continue
            why, level = ((BUS_WHY[m["bus"]], "info") if m["bus"] not in reached else (NO_ADDRESS, "off") if m["address"] is None
                          else (UNSURE, "off") if m["sure"] == "onzeker" else (SILENT, "warn"))
            g = groups.setdefault(why, {"why_nl": why, "level": level, "modules": []})
            g["modules"].append({"code": m["code"], "name_nl": m["name_nl"], "when_nl": m["when_nl"]})
    order = {"warn": 0, "info": 1, "off": 2}
    return {"expected": len(want), "seen": [{"code": m["code"], "name_nl": m["name_nl"], "key": seen[m["code"]].get("key"), "align": m["align"]} for m in want if m["code"] in seen],
            "groups": sorted(groups.values(), key=lambda g: order[g["level"]])}
