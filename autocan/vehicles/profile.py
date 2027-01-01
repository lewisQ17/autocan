"""Vehicle profile resolver: which readings exist for this car, from which source, and how sure we are.

Chain (docs/research/datasources.md section 8): own verified entries -> OBDb `Make-Model` (year file) -> OBDb make fallback ->
imported lists (user's own, unverified) -> SAE J1979 standard PIDs. The first source that defines a command wins.

Engine variants: formulas differ per engine (docs/research/datasources.md section 4: the intake air temperature `221935` is
`(A*256+B)*0.02-40` on the 2.2 diesel but `A-40` on the 2.0 petrol; boost `22195A` differs too). OBDb carries no engine field,
so a reading in an engine-dependent group (Engine, Fuel, Emissions, Transmission, Drivetrain, or a module of type engine /
transmission / hybrid) is only "likely" when the engine is known (stated by the user). Otherwise it is "uncertain" with a
Dutch reason. A probe that sees an answer inside the signal's min/max raises it to "answered" (the car replied and the value
is plausible; the formula itself is still unchecked).
Nothing here talks to the car.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..kb import pids as kb_pids
from ..kb import vin_models
from ..kb.model_facts import engine_key
from .commands import Command, Signal
from .dbcs import fingerprint
from .labels import ECU_TYPE_NL, group_nl, is_engine_dependent, label_nl
from .obdb import ObdbBundle
from .custom_pids import entry_to_command
from .packs import PackStore, builtin_for, builtin_packs

# Module / engine names from docs/research/datasources.md section 8 (Multiecuscan supported-vehicles list): diesel = EDC17C69,
# petrol = IAW 10JA / MeD17.3.5. Only these two families are claimed.
_DIESEL = re.compile(r"EDC\s?17\s?C\s?69", re.I)
_PETROL = re.compile(r"IAW\s?10\s?JA|MED\s?17\.?3\.?5", re.I)


ENGINE_FUEL = {"2.0": "benzine", "2.2": "diesel", "2.9": "benzine"}      # the three engines of the cars the built-in packs are for
ENGINE_TX = 0x18DA10F1                            # the engine computer of the cars the built-in packs are for


def stated_fuel(engine: str | None) -> str | None:
    """The fuel in what the person typed as engine ("2.0 benzine"); None when it does not say."""
    t = (engine or "").lower()
    diesel, petrol = bool(re.search(r"diesel|jtd", t)), bool(re.search(r"benzine|petrol|gasoline|turbo b\b", t))
    return None if diesel == petrol else "diesel" if diesel else "benzine"


def vin_engine(f: "Facts") -> str | None:
    """Engine key that the chassis number of a North American Giulia or Stelvio gives, unless the car itself reports another fuel."""
    key = (vin_models.giorgio_details(f.vin) or {}).get("engine")
    return key if key and f.fuel in (None, ENGINE_FUEL[key]) else None


def giorgio_engine(f: "Facts") -> str | None:
    """The most likely engine of a Giulia or Stelvio ("2.0", "2.2", "2.9"), good enough to choose what to show: what the person typed or a computer
    says, else the only diesel there is, else the chassis number."""
    return engine_key(" ".join([f.engine or "", f.model or "", *f.ecu_names])) or ("2.2" if f.fuel == "diesel" else vin_engine(f))


def engine_fits(pack: dict, about: str) -> bool | None:
    """True: what is known names this engine. False: nothing says which one. None: it names another one."""
    if re.search(pack["engine_not"], about, re.I):
        return None
    return bool(re.search(pack["engine_is"], about, re.I))


@dataclass(slots=True)
class Facts:
    vin: str | None = None
    make: str | None = None
    model: str | None = None
    year: int | None = None
    engine: str | None = None                 # stated by the user
    fuel: str | None = None                   # "diesel" | "benzine", derived (not an exact engine)
    fuel_evidence: list[str] = field(default_factory=list)
    year_source: str | None = None            # "vin" | "gekozen"
    year_uncertain: bool = False              # taken from VIN position 10 of a non-North-American VIN: not always the model year
    model_source: str | None = None           # "gekozen" (the person) | "chassisnummer" (derived from the VIN, kb/vin_models.py)
    model_basis: dict | None = None           # when model_source == "chassisnummer": {basis, where_nl, note_nl, sources, type_code, confidence, checked}
    model_candidates: list[str] = field(default_factory=list)   # a code shared by several models: the VIN names none, the person picks
    model_candidates_note: str | None = None
    ecu_names: list[str] = field(default_factory=list)

    @property
    def engine_status(self) -> str:
        if self.engine:
            return "bevestigd"
        return "afgeleid" if self.fuel else "onbekend"


def engine_fingerprint(ecu_names: list[str], values: list[dict] | None = None) -> tuple[str | None, list[str]]:
    """Fuel type from module names and from OBD PID 0x51 when the scan already read it. Evidence is plain Dutch."""
    evidence: list[str] = []
    fuels: set[str] = set()
    for name in ecu_names:
        if _DIESEL.search(name):
            fuels.add("diesel")
            evidence.append(f"Motorcomputer '{name}' hoort bij een dieselmotor.")
        elif _PETROL.search(name):
            fuels.add("benzine")
            evidence.append(f"Motorcomputer '{name}' hoort bij een benzinemotor.")
    for v in values or []:
        if isinstance(v, dict) and v.get("key") == "fuel_type" and isinstance(v.get("text"), str):
            t = v["text"].lower()
            if "diesel" in t:
                fuels.add("diesel")
                evidence.append("De auto meldt zelf: brandstof diesel (OBD PID 51).")
            elif "benzine" in t or "gasoline" in t:
                fuels.add("benzine")
                evidence.append("De auto meldt zelf: brandstof benzine (OBD PID 51).")
    if len(fuels) == 1:
        return next(iter(fuels)), evidence
    if len(fuels) > 1:
        return None, evidence + ["De aanwijzingen spreken elkaar tegen, dus de brandstof blijft onbekend."]
    return None, evidence


def facts_from_vehicle(vehicle: dict | None, choice: dict | None = None, bundle: ObdbBundle | None = None) -> Facts:
    """Facts from the last scan, overridden by what the user picked (never the other way round)."""
    f = Facts()
    choice = choice or {}
    v = vehicle if isinstance(vehicle, dict) else {}
    info = v.get("vin_info") if isinstance(v.get("vin_info"), dict) else {}
    f.vin = v.get("vin") if isinstance(v.get("vin"), str) else None
    f.make = choice.get("make") or info.get("manufacturer")
    f.model = choice.get("model") or None
    f.model_source = "gekozen" if choice.get("model") else None
    if not f.model and f.vin:
        # The model the VIN documents (only where a source backs it). A model the person picked always wins; a make the person
        # picked that differs from the VIN's make switches the VIN model off (they are looking at another car).
        vm = vin_models.model_from_vin(f.vin)
        if vm and (not choice.get("make") or vin_models.same_make(choice.get("make"), vm["make"])):
            f.make = f.make or vm["make"]
            if vm["model"]:
                f.model, f.model_source = vm["model"], "chassisnummer"
                f.model_basis = {k: vm[k] for k in ("basis", "where_nl", "note_nl", "sources", "type_code", "confidence", "checked")}
            else:                                                 # shared code: no model, the candidates are shown
                f.model_candidates, f.model_candidates_note = list(vm["candidates"]), vm["note_nl"]
    y = choice.get("year")
    if isinstance(y, int) and not isinstance(y, bool) and 1950 <= y <= 2100:
        f.year, f.year_source = y, "gekozen"
    elif isinstance(info.get("model_year"), int):
        f.year, f.year_source = info["model_year"], "vin"
        # Position 10 is only a model-year code by rule in North America (49 CFR 565); elsewhere it is often not (kb/vin.py,
        # docs/research/datasources.md section 8). A year the user picked is certain; this one is a guess.
        f.year_uncertain = bool(f.vin) and f.vin[:1] not in "12345"
    f.engine = (str(choice["engine"]).strip() or None) if choice.get("engine") else None
    names: list[str] = []
    for ecu in v.get("ecus") or []:
        if not isinstance(ecu, dict):
            continue
        if ecu.get("name"):
            names.append(str(ecu["name"]))
        for item in ecu.get("identification") or []:
            if isinstance(item, dict) and item.get("value") and item.get("did") in (0xF197, 0xF187, 0xF18C):
                names.append(str(item["value"]))
    f.ecu_names = names
    f.fuel, f.fuel_evidence = engine_fingerprint(names, v.get("values"))
    return f


@dataclass
class Profile:
    facts: Facts
    make_key: str | None = None
    make_name: str | None = None
    model_name: str | None = None
    source_chain: list[dict] = field(default_factory=list)
    commands: list[Command] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    empty_models: list[str] = field(default_factory=list)
    packs: list[dict] = field(default_factory=list)
    dbc: dict | None = None
    attribution: list[dict] = field(default_factory=list)

    def signals(self) -> list[tuple[Command, Signal]]:
        return [(c, s) for c in self.commands for s in c.signals]

    def to_json(self) -> dict:
        f = self.facts
        return {"make": self.make_name or f.make, "model": self.model_name or f.model, "year": f.year,
                "engine": f.engine or {"diesel": "diesel (type onbekend)", "benzine": "benzine (type onbekend)"}.get(f.fuel or ""),
                "source_chain": self.source_chain, "dbc": self.dbc, "notes": list(self.notes),
                "vin": f.vin, "model_source": f.model_source, "model_basis": f.model_basis, "model_candidates": f.model_candidates, "year_source": f.year_source, "year_uncertain": f.year_uncertain, "engine_status": f.engine_status, "fuel": f.fuel,
                "models": self.models, "models_without_data": self.empty_models,
                "packs": self.packs, "commands": len(self.commands),
                "signals": sum(len(c.signals) for c in self.commands),
                "sendable_commands": sum(1 for c in self.commands if c.unsupported is None),
                "attribution": self.attribution}


def _confidence(layer: str, cmd: Command, sig: Signal, facts: Facts, has_year: bool) -> tuple[str, str]:
    """(confidence, Dutch reason) for an OBDb signal."""
    if layer == "obdb_make":
        base, reason = "uncertain", "Dit komt uit de algemene set van het merk, niet uit een set voor jouw model."
    else:
        base, reason = "likely", "Beschreven door de OBDb-gemeenschap voor dit model; niet door ons op een echte auto getest."
    if not has_year or cmd.year_uncertain:
        base, reason = "uncertain", "Het modeljaar is niet bekend, dus de formule kan bij een ander bouwjaar anders zijn."
        sig.formula_doubt = True
    if is_engine_dependent(sig.path, cmd.ecu_type) and facts.engine_status != "bevestigd":
        sig.engine_dep = True
        sig.formula_doubt = True
        extra = ("Formules in dit onderdeel verschillen per motorvariant (diesel of benzine) en de motor is niet bevestigd; "
                 "een verkeerde formule geeft een getal dat er normaal uitziet maar niet klopt.")
        if base == "likely":
            base = "uncertain"
        reason = extra if base == "uncertain" and "motorvariant" not in reason else reason + " " + extra
    return base, reason.strip()


class ProfileResolver:
    def __init__(self, bundle: ObdbBundle, packs: PackStore | None = None, custom_commands: Callable[[], list[Command]] | None = None,
                 seen_ids: Callable[[], list[int]] | None = None):
        self.bundle = bundle
        self.packs = packs
        self._custom = custom_commands
        self._seen = seen_ids
        self._builtin: list[dict] | None = None

    def resolve(self, facts: Facts) -> Profile:
        from .commands import commands_from_signalset
        p = Profile(facts)
        notes = p.notes
        make_key = self.bundle.find_make(facts.make) if facts.make else None
        p.make_key = make_key
        p.make_name = self.bundle.make_name(make_key) if make_key else facts.make
        if not facts.make:
            notes.append("Het merk is nog niet bekend. Doe een scan (dan lezen we het chassisnummer) of kies je auto zelf.")
        elif not make_key:
            notes.append(f"Voor {facts.make} heeft de OBDb-database geen eigen set; alleen de standaard OBD-waarden gelden.")
        model, empty = (self.bundle.find_model(make_key, facts.model) if make_key and facts.model else (None, False))
        if facts.model and make_key and not model:
            notes.append(f"Het model '{facts.model}' staat niet in de OBDb-database voor {p.make_name}; de set van het merk wordt gebruikt.")
        if make_key:
            mi = next((m for m in self.bundle.makes() if m.key == make_key), None)
            if mi:
                p.models, p.empty_models = mi.models, mi.empty_models
        if facts.model_candidates_note and not facts.model:
            notes.append(facts.model_candidates_note)
        if make_key and not facts.model:
            notes.append("Het model is niet bekend (het chassisnummer zegt dat niet betrouwbaar). Kies je model om specifieke waarden te vinden.")
        if facts.model_source == "chassisnummer" and facts.model_basis:
            notes.append(f"{facts.model_basis['note_nl']} Klopt het niet? Kies dan zelf je model; jouw keuze gaat voor.")
        if empty and facts.model:
            notes.append(f"OBDb heeft voor {p.make_name} {facts.model} nog geen eigen waarden; de algemene set van het merk wordt gebruikt.")
            p.model_name = facts.model
        else:
            p.model_name = model
        if facts.year is None and make_key:
            notes.append("Het modeljaar is niet bekend: de standaardset is gebruikt en elke waarde geldt als onzeker.")
        if facts.engine_status == "onbekend" and make_key:
            notes.append("De motor is niet bevestigd. Waarden over motor, brandstof, uitlaat en versnellingsbak kunnen per motorvariant "
                         "verschillen en staan daarom als onzeker.")
        elif facts.engine_status == "afgeleid":
            notes.append(f"Brandstof ({facts.fuel}) is afgeleid. {' '.join(facts.fuel_evidence)} Het exacte motortype is niet bevestigd, "
                         "dus formules die per motor verschillen blijven onzeker.")
        has_year = facts.year is not None and not facts.year_uncertain
        if facts.year_uncertain and make_key:
            notes.append(f"Het modeljaar ({facts.year}) komt uit het chassisnummer, en dat teken is buiten Noord-Amerika niet altijd het "
                         "modeljaar. Kies het jaar zelf als je het zeker weet; tot dan geldt elke waarde als onzeker.")
        pool: dict[str, Command] = {}
        seen_sig: set[str] = set()

        def add(cmds: list[Command]) -> int:
            n = 0
            for c in cmds:
                if c.key in pool:
                    # the user's own formula for a command that is already known (even one of the user's own, e.g. the
                    # three signals of one OBDb JSON command): one request, one more reading of the answer
                    if c.layer in ("import", "pack", "verified", "ingebouwd"):
                        for s in c.signals:
                            if s.id in seen_sig:
                                s.id = f"{s.id}_{len(seen_sig)}"
                            seen_sig.add(s.id)
                            s.label_nl = s.label_nl or label_nl(s.name)
                            s.group_nl = s.group_nl or "Eigen formule"
                            pool[c.key].signals.append(s)
                    continue
                for s in c.signals:
                    if s.id in seen_sig:
                        s.id = f"{s.id}_{len(seen_sig)}"
                    seen_sig.add(s.id)
                    s.label_nl = s.label_nl or label_nl(s.name)
                    s.group_nl = s.group_nl or group_nl(s.path)
                pool[c.key] = c
                n += 1
            return n

        # 1+2. packs: verified entries first (own verified), the rest as import
        verified_cmds: list[Command] = []
        pack_cmds: list[Command] = []
        if self.packs is not None:
            for pack, verdict in self.packs.matching(facts.make, p.model_name or facts.model, facts.year, facts.engine,
                                                     self.bundle.find_make):
                p.packs.append({"id": pack["id"], "name": pack["name"], "matches": verdict})
                for c in self.packs.commands(pack, verdict):
                    (verified_cmds if all(s.confidence == "verified" for s in c.signals) else pack_cmds).append(c)
        if verified_cmds:
            p.source_chain.append({"name": "Eigen geverifieerde gegevens", "kind": "verified", "commands": add(verified_cmds)})
        # 3. the formulas AutoCAN itself keeps for this engine: they go before the model list, which mixes engines
        if self._builtin is None:
            self._builtin = builtin_packs()
        about = " ".join([facts.engine or "", facts.model or "", *facts.ecu_names])
        # a factory engine number the person typed ("55273835"), or the chassis number of a North American car; never only the fuel
        key = (engine_key(facts.engine) or vin_engine(facts) or "")
        fuel = facts.fuel or stated_fuel(facts.engine) or ENGINE_FUEL.get(key)
        about = f"{about} {key}"
        own = [(pack, sure) for pack in builtin_for(self._builtin, p.make_name or facts.make, p.model_name or facts.model, fuel)
               if (sure := engine_fits(pack, about)) is not None]
        ours: set[tuple] = set()                           # by address, because the lists write the same module in different ways (DA10, 18DA10F1)
        for pack, sure in own:
            cmds = []
            for e in pack["pids"]:
                c = entry_to_command(e, layer="ingebouwd")
                c.signals[0].group_nl = e["group"]
                if not sure and c.signals[0].confidence == "likely":
                    c.signals[0].confidence, c.signals[0].formula_doubt = "uncertain", True
                    c.signals[0].reason = f"Deze formule hoort bij de motor '{pack['name']}'. Dat jouw auto die motor heeft, is nog niet zeker. Vul de motor in, dan weet AutoCAN het."
                cmds.append(c)
                ours.add((c.address.tx_id, c.service, c.pid))
            p.source_chain.append({"name": pack["name"], "kind": "model_engine", "commands": add(cmds)})
        # 4. OBDb
        selected, sel_notes = self.bundle.select(make_key, model, facts.year)
        notes.extend(sel_notes)
        for sel in selected:
            src = f"obdb:{sel.repo}" + ("" if sel.file == "default" else f"/{sel.file}")
            cmds = commands_from_signalset(sel.sset, year=facts.year, source=src, layer=sel.layer)
            cmds = [c for c in cmds if c.address is None or (c.address.tx_id, c.service, c.pid) not in ours]
            for c in cmds:
                for s in c.signals:
                    s.confidence, s.reason = _confidence(sel.layer, c, s, facts, has_year)
                    s.source = src
                    if any(pack["fuel"] == "benzine" for pack, _ in own) and c.address is not None and c.address.tx_id == ENGINE_TX:
                        s.confidence, s.formula_doubt = "uncertain", True
                        s.reason = "Deze formule staat in een lijst die benzine en diesel door elkaar gebruikt. Voor jouw motor is ze niet bevestigd."
                    if c.ecu_type:
                        s.group_nl = s.group_nl or ECU_TYPE_NL.get(c.ecu_type, "")
            kind = sel.layer
            nm = (f"OBDb {sel.repo}" + ("" if sel.file == "default" else f" ({sel.file})"))
            p.source_chain.append({"name": nm, "kind": kind, "commands": add(cmds)})
            p.attribution.append({"repo": sel.repo, "file": f"signalsets/v3/{sel.file}.json", "blob": sel.blob,
                                  "url": f"https://github.com/OBDb/{sel.repo}", "license": "CC-BY-SA-4.0"})
        # 5. imported / user's own
        imp: list[Command] = list(pack_cmds)
        if self._custom is not None:
            imp.extend(self._custom())
        if imp:
            p.source_chain.append({"name": "Eigen en geïmporteerde lijsten", "kind": "import", "commands": add(imp)})
        # 6. SAE standard
        p.source_chain.append({"name": "Standaard OBD-II (SAE J1979)", "kind": "sae", "commands": len(kb_pids.all())})
        p.commands = list(pool.values())
        if self._seen is not None:
            try:
                fp = fingerprint(self._seen())
            except Exception:  # noqa: BLE001 - the fingerprint is a nice-to-have; never break the profile
                fp = []
            if fp:
                p.dbc = {"name": fp[0]["name"], "match": fp[0]["match"], "ids_matched": fp[0]["ids_matched"]}
        return p
