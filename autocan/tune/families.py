"""ECU families the Tunen module knows about, from docs/research/tune-ecu.md only (sources per entry).

Rules: every fact carries its source URL in `sources`; what the research did not find stays None ("onbekend").
`obd_read`/`obd_write`/`bench`/`boot` say whether a route exists with *some* tool according to the sources, not that
AutoCAN can do it: AutoCAN itself only reads identification and imports/exports images ("lezen_importeren"), except
for the simulator family "sim" ("volledig"). Nothing here has been tested on a real car or a real ECU.
"""
from __future__ import annotations

import re
from dataclasses import replace

from .model import EcuIdent, FamilyInfo

_AUTOTUNER_MM10JA = "https://www.autotuner.com/blogs/news/magneti-marelli-10ja"
_KESS3_MM10JA = "https://www.alientech-tools.com/?p=103044"
_EVC_MM10JA = "https://www.evc.de/en/product/ols/reseller/projectdetails.asp?id=23709"
_CELTIC = ("https://www.celtictuning.co.uk/services/alfa-romeo/giulia-2016/petrol/"
           "2-0-tb-197-bhp-2016-ECU-remap-chiptuning/request")
_TSB_2023 = "https://static.nhtsa.gov/odi/tsbs/2023/MC-10236925-9999.pdf"
_KTAG_RESELLER = "https://chiptuningreseller.com/chip-tuning/cars/alfa-romeo/giulia/2016-2019/q4-veloce-20-tb/20055"

FAMILIES: list[FamilyInfo] = [
    FamilyInfo(
        key="mm10ja", name="Magneti Marelli MM10JA", supplier="Magneti Marelli", kind="motor",
        obd_read=True, obd_write=True, bench=True, boot=True,
        tools=["Autotuner (OBD lezen; OBD schrijven met 'adaptation required'; bench; boot)",
               "Alientech KESS3 (bench: lezen, schrijven, klonen)",
               "KTAG (door één reseller genoemd, lage betrouwbaarheid)"],
        vehicles=["Alfa Romeo Giulia 2.0 turbo benzine (147 kW en 206 kW Q4)",
                  "Alfa Romeo Stelvio 2.0 turbo benzine (147 kW en 206 kW Q4)"],
        autocan="lezen_importeren",
        notes_nl=("Motorcomputer van de Giulia/Stelvio 2.0 turbo volgens tuning-leveranciers. Er is geen openbare of "
                  "open-source manier gevonden om hem via OBD te programmeren; seed-key, checksum en handtekening zijn "
                  "niet publiek, dus AutoCAN kan hem niet zelf schrijven. Lees het beeld met een tool (Autotuner, KESS3), "
                  "importeer het in AutoCAN, pas aan en exporteer het voor die tool. Of een MY2023-auto exact dezelfde "
                  "hardware heeft is onbekend: AutoCAN herkent de computer altijd ter plekke, nooit uit het bouwjaar. "
                  "Processorfamilie: onbekend. De OBD-schrijfroute van Autotuner vraagt een niet-beschreven 'adaptatie'. "
                  "'Schrijven via OBD' hierboven geldt dus voor die commerciële tool (claim van de leverancier), niet voor "
                  "AutoCAN: gebruik Tunen > Schrijven > 'Schrijven met een extern toestel'."),
        sources=[_AUTOTUNER_MM10JA, _KESS3_MM10JA, _EVC_MM10JA, _CELTIC, _TSB_2023, _KTAG_RESELLER],
        confidence="middel",
        # EVC reseller record (low confidence): build MM10JA, hardware id "MM10JAHW232", software "G54310".
        match={"hardware_contains": ["MM10JA"], "supplier_contains": ["MARELLI"]},
    ),
    FamilyInfo(
        key="bosch_med17", name="Bosch MED17 / MEDC17", supplier="Bosch", kind="motor",
        obd_read=None, obd_write=None, bench=True, boot=None,
        tools=["Commerciële bench-tools (leveranciersdocument, lage betrouwbaarheid)"],
        vehicles=["Alfa Romeo Giulia en Stelvio Quadrifoglio 2.9 V6 (MED17.3.5, twee motorcomputers)"],
        autocan="lezen_importeren",
        notes_nl=("Niet de motorcomputer van de Giulia 2.0. De Quadrifoglio 2.9 V6 heeft er wel twee: een voor cilinder 1 tot 3 en een "
                  "voor cilinder 4 tot 6. De dealer programmeert eerst de eerste en dan de tweede, en beide horen bij elkaar. Tools beschrijven meerdere checksums (CRC32, ADD32, ADD16) en "
                  "RSA-controle; RSA neemt toe en maakt sommige computers ontunebaar. Welke auto's: onbekend in het onderzoek."),
        sources=["https://github.com/ConnorHowell/medc17-checksum-tool",
                 "https://chipsoft.com.ua/download/docs/EN_Module_%5B51%5D_Bosch_MEDC17_-_Bench.pdf",
                 "https://www.evc.de:443/en/service/q1304.asp", "https://static.nhtsa.gov/odi/tsbs/2025/MC-11014159-0001.pdf"],
        confidence="laag",
        match={},
    ),
    FamilyInfo(
        key="bosch_mg1_md1", name="Bosch MG1 / MD1", supplier="Bosch", kind="motor",
        obd_read=None, obd_write=None, bench=None, boot=None,
        tools=["Ontgrendeldiensten van FEMTO en Autotuner (volgens een leverancier)"],
        vehicles=[],
        autocan="lezen_importeren",
        notes_nl=("Referentiefamilie. Volgens een leverancier hebben exemplaren vanaf ongeveer 2020 een vergrendelde bootloader "
                  "(CSM + Secure Boot); oudere zijn doorgaans via bench/OBD leesbaar en schrijfbaar. Lezen/schrijven hangt "
                  "dus af van het exemplaar: onbekend tot de computer herkend is. Voor de Giulia 2.0 noemt niemand MG1."),
        sources=["https://abrites.com/blog/bosch-mg1-md1-ecus-mysteries-myths-and-legends"],
        confidence="laag",
        match={},
    ),
    FamilyInfo(
        key="simos18", name="Continental Simos18", supplier="Continental", kind="motor",
        obd_read=None, obd_write=True, bench=None, boot=None,
        tools=["VW_Flash (open source, BSD-2-Clause; ISO-TP/UDS, Simos18.1/6/10)"],
        vehicles=["VW AG (volgens VW_Flash)"],
        autocan="lezen_importeren",
        notes_nl=("Referentie voor een openbaar gedocumenteerd UDS-flashpad. VW_Flash corrigeert checksums per blok en "
                  "bevat RSA-omzeiling; de seed-key staat in een aparte repository. AutoCAN neemt daar niets van over "
                  "(geen seed-key, geen RSA-omzeiling in deze repository)."),
        sources=["https://github.com/bri3d/VW_Flash"],
        confidence="hoog",
        match={},
    ),
    FamilyInfo(
        key="zf_8hp", name="ZF 8HP (versnellingsbakcomputer)", supplier="ZF / Bosch", kind="versnellingsbak",
        obd_read=None, obd_write=None, bench=None, boot=None,
        tools=["Alientech KESS3 Upgrade 2.98 (OBD, ZF8HP50, Giulia/Stelvio vanaf 2016)",
               "Alientech KESS3 Upgrade 2.99 (OBD, ZF8HP75, Giulia/Stelvio Quadrifoglio vanaf 2016)",
               "Autotuner (ZF 8HP Gen1/2/3-pagina's; gevonden vermeldingen gaan over andere auto's)"],
        vehicles=["Alfa Romeo Giulia/Stelvio 2.0 (8HP50) en Quadrifoglio 2.9 (8HP75), volgens de fabrikant"],
        autocan="lezen_importeren",
        notes_nl=("De 2.0 heeft volgens de fabrikant een 8HP50 met eindoverbrenging 3,15, de 2.9 een 8HP75 met 3,09. De bronnen zeggen 'OBD-"
                  "ondersteuning' zonder te specificeren of dat lezen en schrijven is: onbekend. Open-source TCU-flash: "
                  "onbekend. Maximumkoppel uit een Wikipedia-tabel (8HP50: 500 Nm benzine) is geen ZF-document."),
        sources=["https://www.alientech-tools.com/?p=352757", "https://www.alientech-tools.com/?p=352940",
                 "https://autotuner.com/blogs/news/zf-8-gen-1-2-3", "https://www.autotuner.com/blogs/news/zf-8hp-gen3",
                 "https://en.wikipedia.org/wiki/ZF_8HP_transmission", "https://www.alfaromeo.ca/documents/alfaromeo/specifications/2020-alfaromeo-giulia-specifications-en.pdf"],
        confidence="middel",
        match={},
    ),
    FamilyInfo(
        key="sim", name="AutoCAN-simulator (nep-motorcomputer)", supplier="AutoCAN simulatie", kind="motor",
        obd_read=True, obd_write=True, bench=None, boot=None,
        tools=["AutoCAN (alleen de simulator)"],
        vehicles=["Virtuele Giulia (simulatie, optie tune_ecu)"],
        autocan="volledig",
        notes_nl=("Een verzonnen motorcomputer in de simulator, om het volledige pad te oefenen: herkennen, back-up lezen, "
                  "aanpassen, checksum, controles, schrijven, terugleescontrole. Niets hiervan geldt voor een echte auto."),
        sources=["autocan/sim/tune_ecu.py"],
        confidence="hoog",
        match={"part_prefix": ["SIMTUNE"], "supplier_contains": ["AUTOCAN SIMULATIE"]},
    ),
]

_BY_KEY = {f.key: f for f in FAMILIES}


def get_family(key: str | None) -> FamilyInfo | None:
    return _BY_KEY.get(key) if isinstance(key, str) else None


def family_json(f: FamilyInfo) -> dict:
    return {"key": f.key, "name": f.name, "supplier": f.supplier, "kind": f.kind, "obd_read": f.obd_read,
            "obd_write": f.obd_write, "bench": f.bench, "boot": f.boot, "tools": list(f.tools),
            "vehicles": list(f.vehicles), "autocan": f.autocan, "notes_nl": f.notes_nl, "sources": list(f.sources),
            "confidence": f.confidence}


def _norm(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9 ]+", " ", str(text or "").upper()).strip()


def match_family(ident: EcuIdent) -> tuple[FamilyInfo | None, str]:
    """(family, confidence) from the identification only; ("onbekend") when nothing in the research fits.

    "sim": the simulator's part number prefix AND its supplier text -> "hoog".
    "mm10ja": "MM10JA" in a hardware/software/part number -> "middel" (the only source for that id format is a
    low-confidence reseller record); only a Marelli supplier text -> "laag" (Marelli makes more computers).
    Bosch, Continental and ZF families have no identification hints in the research: never guessed.
    """
    supplier = _norm(ident.supplier or ident.dids.get("F18A"))
    numbers = " ".join(_norm(x) for x in (ident.hardware, ident.software, ident.dids.get("F187"),
                                         ident.dids.get("F191"), ident.dids.get("F192"), ident.dids.get("F194"),
                                         ident.dids.get("F197")))
    part = _norm(ident.dids.get("F187"))
    sim = _BY_KEY["sim"]
    if any(part.startswith(p) for p in sim.match["part_prefix"]) and \
            any(s in supplier for s in sim.match["supplier_contains"]):
        return sim, "hoog"
    mm = _BY_KEY["mm10ja"]
    if any(h in numbers.replace(" ", "") for h in mm.match["hardware_contains"]):
        return mm, "middel"
    if any(s in supplier for s in mm.match["supplier_contains"]):
        return mm, "laag"
    return None, "onbekend"


def apply_match(ident: EcuIdent) -> EcuIdent:
    """A copy of `ident` with family/family_confidence filled in by match_family."""
    fam, conf = match_family(ident)
    return replace(ident, family=fam.key if fam else None, family_confidence=conf)
