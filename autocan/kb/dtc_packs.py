"""Extra fault-code knowledge from open datasets, layered on top of kb.dtc without replacing any existing Dutch text.

Sources (docs/research/datasources.md section 6; bundled in autocan/vehicles/data/dtc/, see SOURCES there):
- OBDex generic DTCs (https://github.com/foerbsnavi/OBDex, data CC0-1.0): 9,533 codes with English title, likely causes with
  a likelihood, symptoms, repair difficulty/cost/time, flags and related codes. English only (plus German, not bundled).
- Wal33D/dtc-database chrysler/dodge/jeep lists (MIT): manufacturer-specific titles per make (English). Several codes have a
  different title per make or even two titles in one list; all are kept, never merged into one invented meaning.
Rules: (1) a Dutch title that kb.dtc already has (hand-written `dtc_curated.CURATED` first, then the `dtc_generic.json` titles)
always wins; the pack only supplies a Dutch title for codes kb.dtc does not know, and marks it `nl_auto` (rule-based translation,
see kb/data/build_dtc_nl.py). (2) Causes and symptoms get a Dutch phrase that is hand-written below or put together from
hand-written parts (`cause_nl`, kb/symptoms.py); `label_nl` is None where neither says anything, then the English stands. (3) Nothing here says a code has a meaning for a make that the sources do not list.
Public API: `lookup(code, make)`, `describe_with_packs(code, ftb, make)`, `stats()`.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
from pathlib import Path
from typing import Any

from . import dtc as _dtc, symptoms
from .dtc_curated import CURATED

log = logging.getLogger("autocan.kb.dtc_packs")

DATA = Path(__file__).resolve().parent.parent / "vehicles" / "data" / "dtc"
_OBDEX: dict | None = None
_FCA: dict | None = None
_CODE = re.compile(r"^[PBCU][0-9A-F]{4}$")

_DIFFICULTY = {"e": "makkelijk, zelf te doen", "m": "gemiddeld", "h": "moeilijk", "s": "alleen in de garage"}
_LIKELY = {"h": "vaak", "m": "soms", "l": "zelden"}
# Hand-written Dutch for the most frequent cause ids and symptom sentences in the OBDex data (about a third of all causes).
_CAUSE_NL = {
    "wiring": "Bedrading", "sensor": "Sensor", "module": "Module (computer)", "software": "Software", "ecm": "Motorcomputer",
    "connector": "Stekker", "connector_corrosion": "Stekker met corrosie", "module_internal": "Computer intern defect",
    "sensor_drift": "Sensor meet niet meer juist", "signal_short_to_ground": "Signaaldraad sluit naar massa",
    "ecm_driver": "Eindtrap in de computer defect", "sensor_failed": "Sensor defect", "short_to_ground": "Kortsluiting naar massa",
    "short_to_voltage": "Kortsluiting naar plus", "ecm_software": "Software van de motorcomputer",
    "water_in_connector": "Water in de stekker", "ecm_driver_fault": "Eindtrap in de motorcomputer defect",
    "supply": "Voeding", "connector_moisture": "Vocht in de stekker", "sensor_faulty": "Sensor defect",
    "control_software": "Software van de computer", "module_software": "Software van de module", "valve": "Klep",
    "moisture": "Vocht", "short": "Kortsluiting", "loose_terminal": "Losse stekkerpin", "short_positive": "Kortsluiting naar plus",
    "switch": "Schakelaar", "short_ground": "Kortsluiting naar massa", "connector_fault": "Stekker defect",
    "ecm_fault": "Motorcomputer defect", "sensor_internal_fault": "Sensor intern defect", "sensor_internal": "Sensor intern defect",
    "contact_resistance": "Slecht contact in de stekker", "compression": "Te lage compressie", "open": "Onderbreking",
    "fluid": "Te weinig vloeistof of lucht in het systeem", "sensor_ground_open": "Massa van de sensor onderbroken",
    "open_circuit": "Onderbroken draad", "driver": "Eindtrap defect", "signal_short_to_voltage": "Signaaldraad sluit naar plus",
    "actuator": "Actuator defect", "coil": "Bobine defect", "ground": "Massaverbinding", "exhaust_leak": "Lek in de uitlaat",
    "relay": "Relais defect", "ground_open": "Massa onderbroken", "short_to_battery": "Kortsluiting naar accuplus",
    "harness_damage": "Beschadigde kabelboom", "harness_open": "Onderbroken kabelboom", "short_to_power": "Kortsluiting naar plus",
    "contact": "Slecht contact", "reference": "Referentiespanning (5 V) verstoord", "solenoid": "Magneetventiel defect",
    "wire_open": "Onderbroken draad", "harness": "Kabelboom", "drift": "Sensor drijft af",
}
_SYMPTOM_NL = {
    "Check engine light on": "Motorlampje brandt", "Check engine light": "Motorlampje brandt", "Malfunction indicator lamp on": "Motorlampje brandt",
    "MIL on": "Motorlampje brandt", "Check engine lamp on": "Motorlampje brandt", "Airbag warning lamp on": "Airbaglampje brandt",
    "Higher fuel consumption": "Hoger brandstofverbruik", "Usually no change in driving": "Meestal merk je niets aan het rijden",
    "Warning lamp on": "Waarschuwingslampje brandt", "Check engine light after two trips": "Motorlampje gaat pas na twee ritten branden",
    "Limp mode": "Noodprogramma (beperkt vermogen)", "Engine warning lamp on": "Motorlampje brandt",
    "Usually no noticeable symptoms": "Meestal geen merkbare klachten", "Rough idle, vibration": "Onrustig stationair draaien, trillingen",
    "Often no noticeable symptoms": "Vaak geen merkbare klachten", "ABS warning lamp on": "ABS-lampje brandt", "Rough idle": "Onrustig stationair draaien",
    "Loss of power, rough idle": "Vermogensverlies, onrustig stationair", "Reduced power or limp mode": "Minder vermogen of noodprogramma",
    "Reduced power": "Minder vermogen", "Misfire, jerking, rough idle": "Misfires, schokken, onrustig stationair",
    "ABS and stability control disabled": "ABS en stabiliteitsregeling uitgeschakeld", "Harsh or delayed shifts": "Ruw of laat schakelen",
    "Hybrid system warning and MIL": "Hybride-waarschuwing en motorlampje", "Louder combustion noise or knocking": "Luidere verbranding of kloppen",
    "Possibly smoke": "Mogelijk rook",
}


# An OBDex cause id is a part plus what is wrong with it ("connector_water", "injector_worn"): both halves have their own Dutch word.
_PART = (("connector|conn|terminal|contact|contacts", "stekker of contact"), ("reference|ref", "referentiespanning"), ("supply|voltage|power|feed", "voeding"),
         ("ground|massa", "massaverbinding"), ("bus|can|lin", "netwerkdraden"), ("wiring|wire|wires|harness|cable|lead|line|circuit|sent", "bedrading"),
         ("fuse", "zekering"), ("relay", "relais"), ("battery|bms|bpcm|cell|cells", "accu of batterij"), ("charger", "lader"), ("inverter|converter|igbt", "omvormer"),
         ("clockspring", "draaikoppeling in het stuur"), ("solenoid", "magneetventiel"), ("injector|injectors|nozzle", "verstuiver (injector)"), ("plug|plugs|spark", "bougie"),
         ("coil|ignition", "bobine of spoel"), ("heater", "verwarmingselement"), ("compressor", "compressor"), ("turbo|wastegate|vgt|boost|charge", "turbo of turboslangen"), ("egr", "EGR-klep"),
         ("catalyst|cat|converter", "katalysator"), ("dpf|filter|gpf", "filter"), ("thermostat", "thermostaat"), ("fan|blower", "ventilator"), ("pump", "pomp"), ("phaser|vvt|cam|timing|chain|belt", "distributie"),
         ("crank|tone|ring|reluctor|wheel", "tandkrans of wielsensor"), ("actuator|motor|servo", "stelmotor"), ("valve|spool|flap|throttle|body", "klep"), ("clutch|clutches", "koppeling"), ("fork|synchronizer|mech|mechanical|gear|gears|bearing", "mechaniek"),
         ("fluid|oil|lubrication", "olie"), ("coolant", "koelvloeistof"), ("fuel", "brandstof"), ("exhaust", "uitlaat"), ("intake|vacuum|air|hose", "luchtslangen of inlaat"), ("switch|button|selector", "schakelaar"),
         ("lamp|bulb|led", "lamp"), ("sensor|probe|sensors|transducer", "sensor"), ("software|sw|calibration|config|configuration|coding|codes|programming|firmware|adaptation|adaptive|learn|learning|learned", "software of instelling"),
         ("driver|output|stage", "eindtrap in de computer"), ("module|ecm|pcm|tcm|controller|control|ecu|bcm|electronics|board|transceiver|unit|input", "computer (module)"))
_FAULT = (("short|shorted|shorting", "kortsluiting"), ("open|break|broken|cut|interrupted|unplugged|disconnected", "onderbroken of los"), ("water|moisture|ingress|wet|corrosion|corroded|corrosive", "water of corrosie"),
          ("loose|latched|backed|intermittent|poor", "slecht contact"), ("chafed|chafe|chafing|pinched|damage|damaged|cracked|bent|crushed", "beschadigd"), ("resistance|high", "te hoge weerstand"), ("worn|wear|aged|aging|ageing|weak|old|degraded", "versleten of verouderd"),
          ("stuck|sticking|blocked|jammed|seized|restricted|clogged|closed|obstructed", "klemt of zit verstopt"), ("leak|leaking|leaks|leakage|dripping", "lekt"), ("dirty|contaminated|contamination|deposits|carbon|fouled|dirt|coked|debris", "vervuild"),
          ("drift|offset|bias|skewed|implausible", "meet niet meer juist"), ("low|lost|loss|missing|empty", "te laag of weg"), ("overheat|overheated|heat|hot|thermal", "te heet geweest"), ("mismatch|wrong|incorrect|swapped|false", "past niet of staat verkeerd"),
          ("interference|noise|emi", "storing van buitenaf"), ("internal|fault|failed|faulty|defective|failure|dead|burnt", "defect"))
_PART_OF = {w: nl for words, nl in _PART for w in words.split("|")}
_FAULT_OF = {w: nl for words, nl in _FAULT for w in words.split("|")}


def cause_nl(cid: str) -> str | None:
    """Dutch for a cause id: hand-written, or "<part>: <what is wrong>". None when we know neither."""
    if cid in _CAUSE_NL:
        return _CAUSE_NL[cid]
    words = cid.split("_")
    part = next((_PART_OF[w] for w in words if w in _PART_OF), None)
    fault = next((_FAULT_OF[w] for w in words if w in _FAULT_OF), None)
    wiring = any(_PART_OF.get(w) in ("bedrading", "stekker of contact") for w in words)
    if part == "klep" and "open" in words and not wiring:      # a valve that is open is not an open circuit
        fault = "blijft open staan"
    elif fault is None and wiring and part not in ("bedrading", "stekker of contact"):
        fault = "bedrading of stekker"
    text = ": ".join(x for x in (part, fault) if x)
    return text[0].upper() + text[1:] if text else None


def _load(name: str) -> dict:
    try:
        with gzip.open(DATA / name, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        log.error("DTC-pakket %s niet leesbaar: %s", name, e)
        return {"codes": {}}


def _obdex() -> dict:
    global _OBDEX
    if _OBDEX is None:
        _OBDEX = _load("obdex_generic.json.gz")
    return _OBDEX


def _fca() -> dict:
    global _FCA
    if _FCA is None:
        _FCA = _load("wal33d_fca.json.gz")
    return _FCA


def stats() -> dict:
    return {"generic_codes": len(_obdex().get("codes", {})), "fca_codes": len(_fca().get("codes", {})),
            "sources": [{"name": "OBDex", "license": "CC0-1.0", "url": "https://github.com/foerbsnavi/OBDex"},
                        {"name": "Wal33D/dtc-database (chrysler, dodge, jeep)", "license": "MIT", "url": "https://github.com/Wal33D/dtc-database"}]}


def existing_nl_title(code: str) -> str | None:
    """The Dutch title kb.dtc already has: hand-written first, then the generated generic one."""
    code = _dtc.normalize(code)
    if code in CURATED:
        return CURATED[code][0]
    g = _dtc._load().get(code)
    return g[1] if g else None


def _make_key(make: str | None) -> str | None:
    t = re.sub(r"[^a-z]", "", (make or "").lower())
    for k in ("chrysler", "dodge", "jeep"):
        if t.startswith(k):
            return k
    if t.startswith("ram"):
        return "dodge"
    return None


def lookup(code: str, make: str | None = None) -> dict | None:
    """Everything the packs know about one code, or None. Keys: title_en, title_nl (+ nl_auto, nl_source), causes, symptoms,
    repair, flags, related, make_specific ({make: [titles]}), source, license."""
    code = _dtc.normalize(code)
    if not _CODE.match(code):
        return None
    out: dict[str, Any] = {"code": code, "sources": []}
    entry = _obdex().get("codes", {}).get(code)
    if entry:
        out["title_en"] = entry["t"]
        out["sources"].append({"name": "OBDex", "license": "CC0-1.0"})
        nl = existing_nl_title(code)
        if nl:
            out.update(title_nl=nl, nl_auto=code not in CURATED, nl_source="kb")
        elif entry.get("nl"):
            out.update(title_nl=entry["nl"], nl_auto=True, nl_source="pakket (automatisch vertaald)")
        out["causes"] = [{"id": c[0], "label_en": c[1], "label_nl": cause_nl(c[0]), "likelihood": _LIKELY.get(c[2], "soms")}
                         for c in entry.get("c", [])]
        out["symptoms"] = [{"label_en": s, "label_nl": _SYMPTOM_NL.get(s) or symptoms.nl(s)} for s in entry.get("s", [])]
        r = entry.get("r")
        if r:
            out["repair"] = {"difficulty": _DIFFICULTY.get(r[0], "gemiddeld"), "diy": bool(r[1]),
                             "cost_eur": [r[2], r[3]] if r[2] is not None else None, "hours": [r[4], r[5]] if r[4] is not None else None}
        f = entry.get("f", 0)
        out["flags"] = {"motorlampje": bool(f & 1), "emissie": bool(f & 2), "rijcyclus_nodig": bool(f & 4), "noodprogramma_mogelijk": bool(f & 8)}
        out["related"] = list(entry.get("rel", []))
    fca = _fca().get("codes", {}).get(code)
    if fca:
        mk = _make_key(make)
        per = {m: t for m, t in fca.items() if mk is None or m == mk}
        if per:
            out["make_specific"] = {m: [{"title_en": t, "title_nl": _fca().get("nl", {}).get(t), "nl_auto": True} for t in titles]
                                    for m, titles in per.items()}
            out["sources"].append({"name": "Wal33D/dtc-database", "license": "MIT"})
            if "title_en" not in out and mk is not None:
                # Only for a Chrysler/Dodge/Jeep/Ram car is the Wal33D title *the* meaning. For any other make (or an unknown
                # one) it stays under make_specific, labelled per make: it must never read as the meaning for another car.
                first = next(iter(per.values()))[0]
                out["title_en"] = first
                out["title_nl"] = _fca().get("nl", {}).get(first)
                out["nl_auto"] = True
                out["nl_source"] = "pakket (automatisch vertaald)"
    return out if len(out) > 2 else None


def describe_with_packs(code: str, ftb: int | None = None, make: str | None = None) -> dict:
    """kb.dtc.describe(...).to_json() plus a `pack` key. For a code kb.dtc has no meaning for (a manufacturer code, or a
    standard code outside its list) the pack's English/Dutch title and explanation are filled in and `source` says so. Existing
    Dutch titles, curated text and severity are never replaced."""
    info = _dtc.describe(code, ftb, make)
    j = info.to_json()
    extra = lookup(code, make)
    j["pack"] = extra
    if extra and not info.curated:
        unknown = info.title_en in ("Manufacturer specific code", "Unknown generic code")
        if unknown and extra.get("title_en"):
            j["title_en"] = extra["title_en"]
            if extra.get("title_nl"):
                j["title_nl"] = extra["title_nl"]
            src = ", ".join(s["name"] for s in extra["sources"])
            j["explain_nl"] = (f"{j['explain_nl']} Titel uit open databank ({src}); de Nederlandse titel is automatisch vertaald."
                               if extra.get("nl_auto") else j["explain_nl"])
            j["source"] = f"{j['source']}; titel uit {src}"
    return j
