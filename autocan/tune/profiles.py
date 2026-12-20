"""Tuning profiles (docs/V4.md T3, CAL): per role the maximum relative change versus the stock image, an honest Dutch
explanation, and what the profile does NOT promise.

Sources (docs/research/tune-ecu.md section 6): there is no primary source for numeric tuning limits; the research proposes
"+10-15 % torque above stock" as a *proposal*, not a source value. AutoCAN uses the lower end (+10 %) for the torque
roles. Every other number below is an AutoCAN design choice (conservative), stated as such in the texts. No profile
promises a percentage of fuel saving, power or lifetime: independent measurements are missing (research 6.3/6.4).
Nothing has been tested on a real car.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field

from autocan.tune.model import CalDef, CalImage, DataType, Edit, EditSet, TableDef
from autocan.tune.policy import (Limits, OIL_ADVICE, TORQUE_RAISING_ROLES, TORQUE_ROLES, _is_nm, blocking,
                                 check_editset, classify, lspi_cells)

ROLE_NL = {
    "torque_limit": "Koppelbegrenzer", "torque_request": "Pedaal naar koppel", "boost_target": "Laaddruk-doel",
    "boost_limit": "Laaddruk-plafond", "ignition_base": "Basis-ontsteking", "ignition_knock": "Klopgrens",
    "lambda_wot": "Lambda vollast", "rev_limit": "Toerenbegrenzer", "speed_limit": "Snelheidsbegrenzer",
    "throttle_response": "Gasrespons", "other": "Overig",
}

DESIGN_NOTE = ("De grenzen zijn ontwerpkeuzes van AutoCAN (voorzichtig), geen bronwaarden: er bestaat geen publieke "
               "bron met veilige getallen voor deze motor. Niet getest op een echte auto.")


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    title: str
    summary_nl: str
    does_nl: tuple[str, ...]
    not_promised_nl: tuple[str, ...]
    deltas: dict = field(default_factory=dict)      # role -> (min_rel, max_rel) versus stock; missing role = (0, 0)
    proposal: dict = field(default_factory=dict)    # role -> relative change the proposal aims for
    proposal_lspi_only: bool = False                # proposal touches only cells in the LSPI zone
    advice_nl: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"key": self.key, "title": self.title, "summary": self.summary_nl, "does": list(self.does_nl),
                "not_promised": list(self.not_promised_nl), "advice": list(self.advice_nl), "design_note": DESIGN_NOTE,
                "deltas": {r: {"min": lo, "max": hi} for r, (lo, hi) in self.deltas.items()},
                "proposal": dict(self.proposal)}


_ZERO = (0.0, 0.0)

PROFILES: dict[str, Profile] = {
    "standaard": Profile(
        key="standaard", title="Standaard",
        summary_nl="De fabriekskalibratie (stock). Elke afwijking van stock wordt geweigerd; terugzetten naar stock mag altijd.",
        does_nl=("Houdt alle tabellen op de stockwaarde.",),
        not_promised_nl=("Niets: dit is wat de fabriek leverde.",),
        deltas={},
    ),
    "zuinig": Profile(
        key="zuinig", title="Zuinig",
        summary_nl=("Maakt het gaspedaal iets rustiger. AutoCAN verhoogt nooit voorontsteking en maakt het mengsel nooit "
                    "armer: daarvoor is geen veilige bron."),
        does_nl=("Gasrespons tot 10 % zachter (voorstel: 10 %).",
                 "Pedaal-naar-koppel tot 10 % lager (voorstel: 5 %).",
                 "Snelheids- en toerenbegrenzer mogen lager, nooit hoger.",
                 "Geen verhoging van koppel, laaddruk of ontsteking; lambda vollast blijft stock."),
        not_promised_nl=("Geen beloofd besparingspercentage: er is geen onafhankelijke meting van de winst gevonden; "
                         "winsten van 1-2 % verdwijnen in meetruis.",
                         "Meet zelf met een A-B-A-test (zelfde route, meerdere tankbeurten, verbruik uit de tank, niet "
                         "uit de OBD-verbruiksmeter)."),
        deltas={"torque_request": (-0.10, 0.0), "throttle_response": (-0.10, 0.0), "torque_limit": (-0.10, 0.0),
                "boost_target": (-0.10, 0.0), "boost_limit": (-0.10, 0.0), "speed_limit": (-0.20, 0.0),
                "rev_limit": (-0.10, 0.0)},
        proposal={"throttle_response": -0.10, "torque_request": -0.05},
        advice_nl=("Een rustiger rijstijl spaart meer dan een kaart; deze kaart helpt daar hooguit bij.",),
    ),
    "koppel": Profile(
        key="koppel", title="Meer koppel",
        summary_nl=("Tot 10 % meer koppel en tot 5 % meer laaddruk t.o.v. stock, nooit boven het koppelplafond van de "
                    "aandrijflijn dat jij invult en bevestigt, en nooit in het LSPI-gebied (onder 2500 tpm bij hoge last)."),
        does_nl=("Koppelbegrenzer en pedaal-naar-koppel tot +10 % (onderzoek stelt +10-15 % voor; AutoCAN neemt de "
                 "onderkant).",
                 "Laaddruk-doel en -plafond tot +5 % (ontwerpkeuze).",
                 "Ontsteking nooit vroeger; lambda vollast nooit armer.",
                 "Zonder bevestigd koppelplafond geen enkele verhoging."),
        not_promised_nl=("Geen beloofd aantal pk of Nm: de motor-ECU kan elders begrenzen en niets is op een echte auto "
                         "getest.",
                         "Geen garantie dat de versnellingsbak, koppeling of vierwielaandrijving het houdt: hun limieten "
                         "zijn onbekend.",
                         "Meer vermogen: verzekeraar informeren; keuring en gelijkvormigheid kunnen in het gedrang komen."),
        deltas={"torque_limit": (-0.10, 0.10), "torque_request": (-0.10, 0.10), "boost_target": (-0.10, 0.05),
                "boost_limit": (-0.10, 0.05), "ignition_base": (-0.10, 0.0), "ignition_knock": (-0.10, 0.0),
                "lambda_wot": (-0.05, 0.0), "rev_limit": (-0.10, 0.0), "speed_limit": (-0.20, 0.0),
                "throttle_response": (-0.10, 0.10)},
        proposal={"torque_limit": 0.10, "torque_request": 0.10, "boost_target": 0.05, "boost_limit": 0.05},
        advice_nl=(OIL_ADVICE, "Log vóór en na (klop, lambda, inlaattemperatuur, laaddruk) en vergelijk met je stock-log."),
    ),
    "levensduur": Profile(
        key="levensduur", title="Levensduur",
        summary_nl=("Haalt koppel en laaddruk iets terug in het LSPI-gebied (laag toerental, hoge last), waar "
                    "pre-ontsteking het grootste risico is. Verhoogt niets."),
        does_nl=("Koppel en laaddruk tot 10 % lager mogen; het voorstel neemt 5 % terug, alleen in het LSPI-gebied.",
                 "Klopgrens mag iets lager (veiliger), nooit hoger.",
                 "Basis-ontsteking blijft stock: minder voorontsteking verhoogt de uitlaattemperatuur (forumbron)."),
        not_promised_nl=("Geen beloofde extra levensduur: er is geen bron voor deze motor die dat meet.",
                         "Olie volgens API SP en normale onderhoudsintervallen doen meer dan een kaart."),
        deltas={"torque_limit": (-0.10, 0.0), "torque_request": (-0.10, 0.0), "boost_target": (-0.10, 0.0),
                "boost_limit": (-0.10, 0.0), "ignition_knock": (-0.05, 0.0), "lambda_wot": (-0.03, 0.0),
                "rev_limit": (-0.10, 0.0), "speed_limit": (-0.20, 0.0), "throttle_response": (-0.10, 0.0)},
        proposal={"torque_limit": -0.05, "torque_request": -0.05, "boost_target": -0.05},
        proposal_lspi_only=True,
        advice_nl=("Gebruik motorolie volgens API SP (LSPI-risico; bron: SAE-studies).",),
    ),
}


def describe() -> list[dict]:
    return [p.to_dict() for p in PROFILES.values()]


_INT_RANGE = {DataType.U8: (0, 0xFF), DataType.S8: (-0x80, 0x7F), DataType.U16: (0, 0xFFFF),
              DataType.S16: (-0x8000, 0x7FFF), DataType.U32: (0, 0xFFFFFFFF), DataType.S32: (-0x80000000, 0x7FFFFFFF)}


def _quantize(t: TableDef, stock: float, target: float) -> float | None:
    """The representable value closest to target that lies between stock and target (never beyond target). None = no step."""
    lo, hi = min(stock, target), max(stock, target)
    try:
        dtype = DataType(t.dtype)
    except ValueError:
        return None
    from autocan.tune.scaling import compile_scale
    sc = compile_scale(t.scale, dtype)
    if dtype == DataType.F32:
        cands = [struct.unpack(">f", struct.pack(">f", sc.to_raw(target, dtype)))[0]]
    else:
        r = sc.to_raw(target, dtype)
        if not math.isfinite(r):
            return None
        rmin, rmax = _INT_RANGE[dtype]
        cands = [c for c in {math.floor(r), math.ceil(r)} if rmin <= c <= rmax]
    best = None
    for c in cands:
        p = sc.to_phys(c)
        if not math.isfinite(p) or p < lo - 1e-9 or p > hi + 1e-9 or abs(p - stock) <= 1e-12:
            continue
        if best is None or abs(p - target) < abs(best - target):
            best = p
    return best


def _read(img: CalImage, t: TableDef):
    from autocan.tune.tables import read_table
    return read_table(img, t)


def propose(profile: str, d: CalDef, stock: CalImage | None, limits: Limits) -> EditSet:
    """An EditSet for `profile` relative to the stock image: only tables with a known role, every cell obeying T3, a Dutch
    reason per edit. Empty with an explanation in .note when nothing can be proposed. Never applies anything."""
    prof = PROFILES.get(profile)
    es = EditSet(profile=profile, author="profiel")
    notes: list[str] = []
    if prof is None:
        es.note = f"Onbekend profiel '{profile}'."
        return es
    if profile == "standaard":
        es.note = ("Standaard is de fabriekskalibratie: er valt niets voor te stellen. Wil je terug naar stock, gebruik "
                   "dan het stock-beeld.")
        return es
    if stock is None or not stock.stock:
        es.note = "Geen stock-beeld voor deze ECU: importeer eerst het originele beeld en markeer het als stock."
        return es
    ceiling = limits.ceiling()
    candidates = [t for t in d.tables if t.role in prof.proposal]
    if not candidates:
        es.note = ("De definitie heeft geen tabellen met een bekende rol voor dit profiel "
                   f"({', '.join(ROLE_NL[r] for r in prof.proposal)}). Geef tabellen een rol in Kaarten; AutoCAN raadt "
                   "niet welke tabel wat doet.")
        return es
    for t in candidates:
        cat, reason = classify(t)
        if reason:
            notes.append(f"{t.name}: overgeslagen (verboden categorie).")
            continue
        rel = prof.proposal[t.role]
        raising = rel > 0 and t.role in TORQUE_RAISING_ROLES
        if raising and ceiling is None:
            notes.append(f"{t.name}: geen verhoging, want er is geen bevestigd koppelplafond (drivetrain_limit_nm).")
            continue
        if raising and t.role == "torque_limit" and not _is_nm(t.unit):
            notes.append(f"{t.name}: geen verhoging, eenheid is geen Nm dus het plafond is niet te controleren.")
            continue
        try:
            sv = _read(stock, t)
        except Exception as ex:
            notes.append(f"{t.name}: stockwaarden niet leesbaar ({ex}).")
            continue
        zone = lspi_cells(t, sv.x, sv.y)
        n_before = len(es.edits)
        for r in range(t.rows):
            for c in range(t.cols):
                if prof.proposal_lspi_only and (r, c) not in zone:
                    continue
                if raising and (r, c) in zone:
                    continue
                s = float(sv.values[r][c])
                if s == 0 or not math.isfinite(s):
                    continue
                target = s + rel * abs(s)
                capped = ""
                if raising and t.role in TORQUE_ROLES and _is_nm(t.unit) and target > ceiling:
                    target = ceiling
                    capped = f" Afgetopt op jouw koppelplafond van {ceiling:g} Nm."
                if t.phys_max is not None:
                    target = min(target, t.phys_max)
                if t.phys_min is not None:
                    target = max(target, t.phys_min)
                if (rel > 0 and target <= s) or (rel < 0 and target >= s):
                    continue
                try:
                    q = _quantize(t, s, target)
                except Exception:
                    q = None
                if q is None:
                    continue
                pct = (q - s) / abs(s) * 100
                where = " (LSPI-gebied)" if (r, c) in zone and prof.proposal_lspi_only else ""
                es.edits.append(Edit(table=t.name, row=r, col=c, value=q, reason=(
                    f"{ROLE_NL[t.role]}{where}: {pct:+.1f} % t.o.v. stock ({s:g} → {q:g} {t.unit}).{capped} "
                    f"Profiel {prof.title}; ontwerpkeuze, niet getest op een echte auto.").replace(".0 %", " %")))
        if len(es.edits) == n_before:
            notes.append(f"{t.name}: geen cel aan te passen binnen de grenzen.")
    # Belt and braces: drop anything the policy blocks (also catches rounding or definition surprises).
    for _ in range(3):
        issues = check_editset(d, stock, es, limits)
        if not blocking(issues):
            break
        bad_tables = {i.table for i in issues if i.severity == "blok" and not i.cells}
        bad_cells = {(i.table, rc) for i in issues if i.severity == "blok" for rc in i.cells}
        es.edits = [e for e in es.edits if e.table not in bad_tables and (e.table, (e.row, e.col)) not in bad_cells]
        notes.append("Enkele cellen weggelaten omdat de controle ze weigerde.")
    if not es.edits:
        notes.insert(0, "Geen wijzigingen voorgesteld.")
    notes.append(DESIGN_NOTE)
    es.note = "\n".join(notes)
    return es
