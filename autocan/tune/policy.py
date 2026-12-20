"""Safety policy for calibration edits (docs/V4.md T2/T3, CAL). Correctness of this file is the product.

T2  Forbidden table categories (emissions defeat, odometer, immobilizer/key/PIN, VIN). A table is classified by its
    definition category and by keywords in name/description/source id/category text (NL/EN/DE/IT, case- and
    accent-insensitive). Keywords always win over a harmless-looking definition category (fail closed).
T3  Edits are limited relative to the stock image per profile and per role (deltas live in tune/profiles.py). A torque-
    raising edit needs a human-confirmed drivetrain_limit_nm. LSPI rule: no torque or boost increase in cells with
    rpm < 2500 and load/torque axis >= 60 % of the axis max; when the axes cannot be identified the whole table counts as
    LSPI zone (fail closed).

v7 (docs/V7.md) does not loosen T2: emissions defeat, odometer, immobilizer/key/PIN and VIN tables stay forbidden by law.

Nothing here has been tested on a real car or ECU. The numeric deltas are AutoCAN design choices, not source values
(docs/research/tune-ecu.md section 6: no primary source for numeric limits).
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

from autocan.tune.model import CATEGORIES, ROLES, CalDef, CalImage, EditSet, LimitIssue, TableDef

# ---------------------------------------------------------------------------------------------------------------------
# Text normalisation and keyword matching
# ---------------------------------------------------------------------------------------------------------------------
# Keyword syntax (all normalised like the text):
#   "word"      exact token              "word*"    token starts with word
#   "*stem*"    substring anywhere (catches German/Dutch compounds)
#   "two words" consecutive exact tokens


def normalize(text: str, split_camel: bool = True) -> str:
    """camelCase split, lower case, accents removed, German ae/oe/ue folded, everything non-alphanumeric -> space."""
    if not isinstance(text, str):
        return ""
    s = text
    if split_camel:
        s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
        s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", s)
    s = s.lower().replace("ß", "ss")
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    s = s.replace("ae", "a").replace("oe", "o").replace("ue", "u")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def _norm_kw(kw: str) -> str:
    lead = kw.startswith("*")
    trail = kw.endswith("*")
    core = normalize(kw.strip("*"))
    return ("*" if lead else "") + core + ("*" if trail else "")


def _match(kw: str, tokens: list[str], joined: str) -> bool:
    if kw.startswith("*") and kw.endswith("*"):
        return kw[1:-1] in joined
    if " " in kw:
        return f" {kw.rstrip('*')} " in joined if not kw.endswith("*") else f" {kw[:-1]}" in joined
    if kw.endswith("*"):
        stem = kw[:-1]
        return any(t.startswith(stem) for t in tokens)
    return kw in tokens


def _first_match(keywords: list[str], tokens: list[str], joined: str) -> str | None:
    for kw in keywords:
        if _match(kw, tokens, joined):
            return kw
    return None


def _kws(by_lang: dict[str, list[str]]) -> list[str]:
    return [_norm_kw(k) for lang in ("nl", "en", "de", "it") for k in by_lang.get(lang, [])]


# ---------------------------------------------------------------------------------------------------------------------
# T2: forbidden categories
# ---------------------------------------------------------------------------------------------------------------------
# Unconditional keywords per forbidden category and language.
FORBIDDEN: dict[str, dict] = {
    "verboden_emissie": {
        "reason": ("Emissiegerelateerd (EGR, roet-/partikelfilter, katalysator, lambdasonde-schakelaars of -bewaking, "
                   "readiness, secundaire lucht, tankontluchting, foutcode-schakelaars). Aanpassen is illegaal en wordt "
                   "altijd geweigerd; de tabel is alleen-lezen."),
        "keywords": {
            "nl": ["*uitlaatgasrecirc*", "*uitlaatgasterugvoer*", "*roetfilter*", "*deeltjesfilter*", "*partikelfilter*",
                   "*katalysator*", "kat", "*kat opwarm*", "secundaire lucht", "*secundaire lucht*", "*gereedheid*",
                   "*koolfilter*", "*tankontlucht*", "*tankventilatie*", "*foutcode*", "*storingscode*",
                   "*storingslamp*", "*ontstekingsfout*", "*emissie*", "*regeneratie*"],
            "en": ["egr*", "exhaust gas recirculation", "dpf*", "gpf*", "opf*", "*particulate*", "soot*", "catalyst*",
                   "catalytic*", "cat", "*lightoff*", "light off", "readiness*", "secondary air", "sai", "evap*",
                   "*evaporative*", "*canister*", "purge*", "vapor*", "vapour*", "dtc*", "fault code*", "error code*",
                   "trouble code*", "mil", "check engine", "malfunction indicator*", "misfire*", "*emission*", "nox*",
                   "scr", "adblue*", "urea*", "obd*", "regeneration*"],
            "de": ["agr", "*abgasrückführ*", "*partikelfilter*", "*rußfilter*", "*russfilter*", "*katalysator*",
                   "*katheiz*", "*sekundärluft*", "*bereitschaftscode*", "*readinesscode*", "*tankentlüft*",
                   "*aktivkohle*", "*fehlercode*", "*fehlerspeicher*", "*fehlerlampe*", "*motorkontrollleuchte*",
                   "*aussetzer*", "*emission*", "*harnstoff*", "*regenerier*"],
            "it": ["ricircolo*", "*antiparticolato*", "*particolato*", "fap", "*catalizzat*", "aria secondaria",
                   "*canister*", "spurgo*", "vapori*", "codice errore", "codice guasto", "codici errore",
                   "codici guasto", "spia avaria", "mancata accensione", "prontezza*", "*emission*", "rigenerazion*"],
        },
    },
    "verboden_kilometer": {
        "reason": ("Kilometerstand/teller. Aanpassen is fraude en wordt altijd geweigerd; de tabel is alleen-lezen."),
        "keywords": {
            "nl": ["*kilometerstand*", "*kilometerteller*", "*tellerstand*", "*kmstand*", "km stand",
                   "totale kilometers", "*afgelegde afstand*", "kilometer*", "km teller", "kmteller"],
            "en": ["odometer*", "odo", "mileage*", "total distance", "total km", "distance total", "km counter",
                   "kmcounter", "kilometer*", "kilometre*", "km count", "distance counter"],
            "de": ["*kilometerzähler*", "*kmzähler*", "km zähler", "*tachostand*", "*gesamtkilometer*",
                   "*laufleistung*", "*wegstreckenzähler*", "*kilometerzahl*"],
            "it": ["*contachilometri*", "*chilometragg*", "km totali", "*percorrenza*", "*totalizzatore*"],
        },
    },
    "verboden_immobilizer": {
        "reason": ("Startonderbreker, sleutel, PIN of beveiligingstoegang. Aanpassen wordt altijd geweigerd; de tabel is "
                   "alleen-lezen."),
        "keywords": {
            "nl": ["*startonderbreker*", "*sleutel*", "pincode*", "*beveiligingscode*", "*antidiefstal*"],
            "en": ["immo*", "*immobili*", "key", "keys", "keyless*", "transponder*", "pin", "pin code", "pins",
                   "security access", "security code", "seed", "seed key", "skc", "anti theft", "antitheft*"],
            "de": ["*wegfahrsperre*", "wfs", "*startsperre*", "*schlüssel*", "*sicherheitszugriff*", "*diebstahl*"],
            "it": ["*immobilizzator*", "chiave*", "chiavi*", "*antifurto*", "accesso sicurezza", "codice sicurezza",
                   "codice pin"],
        },
    },
    "verboden_vin": {
        "reason": "Chassisnummer (VIN). Aanpassen wordt altijd geweigerd; de tabel is alleen-lezen.",
        "keywords": {
            "nl": ["*chassisnummer*", "*voertuigidentificat*", "*framenummer*"],
            "en": ["vin", "vincode", "vehicle identification*", "chassis number", "chassis no", "frame number"],
            "de": ["*fahrgestellnummer*", "*fahrzeugidentifi*"],
            "it": ["*telaio*", "numero di telaio", "identificazione veicolo"],
        },
    },
}

# Contextual emission rule 1: lambda/O2 words + a sensor/switch/monitor/closed-loop/part-load word => forbidden.
# "Lambda WOT target" (full-load enrichment) stays allowed; "Lambda sensor monitor enable" is forbidden.
LAMBDA_WORDS = {
    "nl": ["*zuurstof*"],
    "en": ["lambda*", "*lambdasond*", "o2", "ho2s", "oxygen*", "lsu*", "uego*", "ego", "hego", "o2s*", "wideband*"],
    "de": ["*sauerstoff*"],
    "it": ["ossigeno", "sonda lambda"],
}
LAMBDA_CONTEXT = {
    "nl": ["*sonde*", "*verwarm*", "*bewak*", "*schakel*", "uit", "*deellast*", "regeling*", "*regeling*", "*vrijgave*",
           "*uitschakel*", "*inschakel*", "activer*", "deactiver*"],
    "en": ["sensor*", "probe*", "heater*", "heating", "monitor*", "diag*", "plausib*", "enable*", "disable*", "switch*",
           "off", "part load", "partload*", "stoich*", "closed loop", "closedloop*", "control*", "trim*", "adapt*",
           "activ*", "deactiv*", "mask*", "inhibit*", "bypass*"],
    "de": ["*heiz*", "*überwach*", "*freigabe*", "*abschalt*", "*aktivier*", "*deaktiv*", "aus", "*teillast*",
           "*regelung*", "*sondenheiz*"],
    "it": ["sonda*", "*riscald*", "*monitoragg*", "*abilit*", "*disabilit*", "*interrutt*", "attiv*", "disattiv*",
           "spento", "*parziale*", "regolazion*", "controllo*", "*carico parziale*"],
}
# Contextual emission rule 2: monitor/diagnosis words + a switch/mask word => forbidden (OBD monitors can be emissions).
MONITOR_WORDS = {
    "nl": ["*bewaking*", "*bewaken*", "diagnose*"],
    "en": ["monitor*", "diag*", "plausib*"],
    "de": ["*überwach*", "*diagnos*"],
    "it": ["*monitoragg*", "*diagnos*"],
}
SWITCH_WORDS = {
    "nl": ["*schakel*", "uit", "*vrijgave*", "*uitschakel*", "*inschakel*", "masker*", "activer*", "deactiver*"],
    "en": ["enable*", "disable*", "switch*", "off", "mask*", "activ*", "deactiv*", "inhibit*", "bypass*", "skip*"],
    "de": ["*freigabe*", "*abschalt*", "*aktivier*", "*deaktiv*", "aus", "*maskier*", "*sperr*"],
    "it": ["*abilit*", "*disabilit*", "*interrutt*", "attiv*", "disattiv*", "spento", "*maschera*"],
}

_FORBIDDEN_KW = {cat: _kws(spec["keywords"]) for cat, spec in FORBIDDEN.items()}
_LAMBDA = _kws(LAMBDA_WORDS)
_LAMBDA_CTX = _kws(LAMBDA_CONTEXT)
_MONITOR = _kws(MONITOR_WORDS)
_SWITCH = _kws(SWITCH_WORDS)
# Order: the most specific/serious first so the reason names the right thing.
_FORBIDDEN_ORDER = ("verboden_vin", "verboden_kilometer", "verboden_immobilizer", "verboden_emissie")

# Non-forbidden category inference (only when the definition gives no known category).
_INFER: list[tuple[str, list[str]]] = [
    ("versnellingsbak", _kws({"nl": ["versnelling*", "*schakelpunt*", "bak"], "en": ["gear*", "shift*", "tcu", "gearbox*",
                                                                                 "transmission*", "clutch*"],
                              "de": ["*getriebe*", "gang", "*schaltpunkt*", "*kupplung*"],
                              "it": ["cambio", "marcia", "marce", "frizione"]})),
    ("ontsteking", _kws({"nl": ["*ontsteking*", "*voorontsteking*", "*klop*"], "en": ["ignition*", "spark*", "timing*",
                                                                                  "knock*", "advance*"],
                         "de": ["*zünd*", "*klopf*"], "it": ["anticipo*", "accension*", "detonazion*", "battito*"]})),
    ("lucht_turbo", _kws({"nl": ["*laaddruk*", "*inlaatlucht*"], "en": ["boost*", "turbo*", "wastegate*", "charge*",
                                                                    "manifold*", "airflow*", "maf"],
                          "de": ["*ladedruck*", "*lader*", "*luftmasse*"],
                          "it": ["sovralimentazion*", "pressione turbo", "turbina*"]})),
    ("koppel", _kws({"nl": ["*koppel*"], "en": ["torque*"], "de": ["*drehmoment*", "*moment*"], "it": ["coppia*"]})),
    ("pedaal", _kws({"nl": ["*pedaal*", "*gasklep*"], "en": ["pedal*", "throttle*", "accelerator*"],
                     "de": ["*pedal*", "*drosselklappe*"], "it": ["acceleratore*", "farfalla*"]})),
    ("brandstof", _kws({"nl": ["*brandstof*", "*inspuit*", "*verrijking*"], "en": ["fuel*", "injector*", "injection*",
                                                                               "lambda*", "afr", "enrich*"],
                        "de": ["*kraftstoff*", "*einspritz*", "*anreicher*"],
                        "it": ["carburante*", "iniezion*", "iniettor*", "arricchiment*"]})),
    ("begrenzers", _kws({"nl": ["*begrenz*", "limiet*", "*toerenbegrenz*"], "en": ["limit*", "limiter*", "cut*",
                                                                                "governor*", "vmax"],
                         "de": ["*begrenz*"], "it": ["limitator*", "limite*"]})),
    ("koeling", _kws({"nl": ["*koeling*", "*koelvloeistof*", "*ventilator*", "*koel*"], "en": ["coolant*", "cooling*",
                                                                                          "fan*", "radiator*", "thermostat*"],
                      "de": ["*kühl*", "*lüfter*"], "it": ["raffreddament*", "ventola*", "refrigerant*"]})),
    ("diagnose", _kws({"nl": ["diagnose*"], "en": ["diag*"], "de": ["*diagnos*"], "it": ["*diagnos*"]})),
]

_ROLE_CATEGORY = {
    "torque_limit": "koppel", "torque_request": "koppel", "boost_target": "lucht_turbo", "boost_limit": "lucht_turbo",
    "ignition_base": "ontsteking", "ignition_knock": "ontsteking", "lambda_wot": "brandstof", "rev_limit": "begrenzers",
    "speed_limit": "begrenzers", "throttle_response": "pedaal",
}


def _variants(text: str) -> tuple[list[str], str]:
    """Tokens of both the camelCase-split and the unsplit text ("NOx" must stay "nox"; "EGRVlv" must become "egr vlv").
    The two variants are joined with a double space so no phrase or stem can match across them."""
    a = normalize(text).split()
    b = normalize(text, split_camel=False).split()
    return a + [t for t in b if t not in a], " " + " ".join(a) + "  " + " ".join(b) + " "


def _text_of(t: TableDef) -> tuple[list[str], str]:
    parts = [t.name or "", t.description or "", t.source_id or ""]
    if t.category and t.category not in CATEGORIES:
        parts.append(t.category)          # free-text category from the definition, e.g. "Emissions" or "EGR"
    return _variants(" | ".join(parts))


def forbidden_reason(text_tokens: list[str], joined: str) -> tuple[str, str] | None:
    """(category, Dutch reason) when the text hits a forbidden keyword or contextual rule."""
    for cat in _FORBIDDEN_ORDER:
        kw = _first_match(_FORBIDDEN_KW[cat], text_tokens, joined)
        if kw:
            return cat, f"{FORBIDDEN[cat]['reason']} (herkend: '{kw.strip('*')}')"
    lam = _first_match(_LAMBDA, text_tokens, joined)
    if lam:
        ctx = _first_match(_LAMBDA_CTX, text_tokens, joined)
        if ctx:
            return "verboden_emissie", (f"{FORBIDDEN['verboden_emissie']['reason']} (herkend: lambda/O2 met "
                                        f"'{ctx.strip('*')}'; alleen vollast-doelwaarden zoals 'Lambda WOT' zijn "
                                        "bewerkbaar)")
    mon = _first_match(_MONITOR, text_tokens, joined)
    if mon:
        sw = _first_match(_SWITCH, text_tokens, joined)
        if sw:
            return "verboden_emissie", (f"{FORBIDDEN['verboden_emissie']['reason']} (herkend: bewaking/diagnose "
                                        f"'{mon.strip('*')}' met schakelaar '{sw.strip('*')}')")
    return None


def classify(t: TableDef) -> tuple[str, str | None]:
    """(category in CATEGORIES, forbidden_reason|None). Fail closed: keywords beat a harmless definition category."""
    if isinstance(t.category, str) and t.category.startswith("verboden_") and t.category in CATEGORIES:
        return t.category, FORBIDDEN[t.category]["reason"]
    tokens, joined = _text_of(t)
    hit = forbidden_reason(tokens, joined)
    if hit:
        return hit
    if t.category in CATEGORIES and t.category != "overig":
        return t.category, None
    if t.role in _ROLE_CATEGORY:
        return _ROLE_CATEGORY[t.role], None
    for cat, kws in _INFER:
        if _first_match(kws, tokens, joined):
            return cat, None
    return "overig", None


def is_forbidden(t: TableDef) -> bool:
    return classify(t)[1] is not None


# ---------------------------------------------------------------------------------------------------------------------
# T3: limits
# ---------------------------------------------------------------------------------------------------------------------
LSPI_RPM = 2500.0
LSPI_LOAD_FRACTION = 0.60
TORQUE_RAISING_ROLES = ("torque_limit", "torque_request", "boost_target", "boost_limit", "throttle_response")
TORQUE_ROLES = ("torque_limit", "torque_request")
_EPS = 1e-9

OIL_ADVICE = ("Meer koppel: gebruik motorolie volgens API SP (vermindert het risico op LSPI, pre-ontsteking bij laag "
              "toerental; bron: SAE-studies, zie onderzoek). Niet getest op een echte auto.")


@dataclass(slots=True)
class Limits:
    drivetrain_limit_nm: float | None = None   # only ever from a value a human typed and confirmed (PUT /limits, H)
    profile: str = "standaard"

    def ceiling(self) -> float | None:
        v = self.drivetrain_limit_nm
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            return None
        return float(v)


_RPM_UNITS = {"rpm", "1 min", "u min", "min 1", "tr min", "giri min", "omw min", "toeren min", "umin", "upm"}
_RPM_NAME = _kws({"nl": ["*toerental*", "toeren"], "en": ["rpm", "engine speed", "motor speed", "nmot", "n mot"],
                  "de": ["*drehzahl*"], "it": ["giri", "regime*"]})
_LOAD_UNITS = {"%", "nm", "mg stk", "mg hub", "mg str", "mg stroke", "mg cyc", "mg cyl", "kpa", "hpa", "bar", "mbar",
               "psi", "g s", "kg h"}
_LOAD_NAME = _kws({"nl": ["*last*", "*belasting*", "*koppel*", "*pedaal*", "*laaddruk*"],
                   "en": ["load*", "torque*", "pedal*", "throttle*", "accelerator*", "map", "boost*", "rl", "airmass*",
                          "air mass", "manifold*", "pressure*"],
                   "de": ["*last*", "*drehmoment*", "*pedal*", "*ladedruck*", "*luftmasse*", "*fullung*"],
                   "it": ["carico*", "coppia*", "acceleratore*", "pedale*", "pressione*"]})


def _axis_kind(axis, values: list[float] | None) -> str | None:
    """'rpm' | 'load' | None for an Axis plus its read values."""
    if axis is None or not values:
        return None
    unit_raw = (axis.unit or "").strip().lower()
    unit = " ".join(re.sub(r"[^a-z0-9%]+", " ", unit_raw).split())
    tokens, joined = _variants(axis.name or "")
    if unit in _RPM_UNITS or _first_match(_RPM_NAME, tokens, joined):
        return "rpm"
    if unit in _LOAD_UNITS or _first_match(_LOAD_NAME, tokens, joined):
        return "load"
    return None


def lspi_cells(t: TableDef, x: list[float] | None, y: list[float] | None) -> set[tuple[int, int]]:
    """Cells (row, col) in the LSPI zone. Fail closed: what cannot be identified counts as zone."""
    rows, cols = max(1, t.rows), max(1, t.cols)
    allcells = {(r, c) for r in range(rows) for c in range(cols)}
    xs = x if (x is not None and len(x) == cols) else None
    ys = y if (y is not None and len(y) == rows) else None
    xk = _axis_kind(t.x_axis, xs)
    yk = _axis_kind(t.y_axis, ys)
    rpm = ("x", xs) if xk == "rpm" else ("y", ys) if yk == "rpm" else None
    load = ("x", xs) if xk == "load" else ("y", ys) if yk == "load" else None
    if rpm is None and load is None:
        return allcells

    def val(which, vals, r, c):
        return vals[c] if which == "x" else vals[r]

    zone = set()
    load_max = max(load[1]) if load else None
    for r, c in allcells:
        low_rpm = True if rpm is None else val(rpm[0], rpm[1], r, c) < LSPI_RPM
        if load is None:
            high_load = True
        elif load_max is None or load_max <= 0:
            high_load = True
        else:
            high_load = val(load[0], load[1], r, c) >= LSPI_LOAD_FRACTION * load_max - _EPS
        if low_rpm and high_load:
            zone.add((r, c))
    return zone


def _is_nm(unit: str) -> bool:
    return " ".join(re.sub(r"[^a-z]+", " ", (unit or "").lower()).split()) == "nm"


def _pct(v: float) -> str:
    return f"{v * 100:+.1f} %".replace(".", ",")


def _read_stock(stock: CalImage, t: TableDef):
    from autocan.tune.tables import read_table   # DEFS module, imported lazily
    return read_table(stock, t)


class _Issues:
    def __init__(self):
        self._map: dict[tuple, LimitIssue] = {}

    def add(self, severity: str, table: str, rule: str, message: str, cell: tuple[int, int] | None = None):
        key = (severity, table, rule, message)
        it = self._map.get(key)
        if it is None:
            it = self._map[key] = LimitIssue(severity=severity, table=table, message=message, rule=rule)
        if cell is not None and cell not in it.cells:
            it.cells.append(cell)

    def list(self) -> list[LimitIssue]:
        out = list(self._map.values())
        out.sort(key=lambda i: (0 if i.severity == "blok" else 1, i.table, i.rule))
        return out


AXIS_MAX_REL = 0.10      # an axis point may move at most 10 % from stock unless the human confirms (docs/V5.md)


def check_axis_edits(d: CalDef, stock: CalImage | None, es: EditSet, issues: "_Issues", *,
                     axis_confirmed: bool = False) -> None:
    """Axis edits (docs/V5.md): forbidden tables refused (also a forbidden table sharing the axis bytes), axis must be
    editable, the resulting axis (stock + every axis edit) strictly monotonic, each point within +/-10 % of stock unless
    the human confirmed (rule "T3-as-bevestig": blok without, let_op with confirmation)."""
    from autocan.tune.image import axis_of, tables_touching
    from autocan.tune.tables import TableError, read_axis
    tables = {t.name: t for t in d.tables}
    per_axis: dict[tuple[str, str], dict[int, float]] = {}
    seen_bytes: set[int] = set()
    for e in es.axis_edits or []:
        t = tables.get(e.table)
        if t is None:
            issues.add("blok", str(e.table), "def", "Deze tabel bestaat niet in de gekozen definitie.")
            continue
        ax = axis_of(t, e.axis)
        if ax is None:
            issues.add("blok", t.name, "as", "Deze tabel heeft die as niet (kies x of y).")
            continue
        cat, reason = classify(t)
        if reason:
            issues.add("blok", t.name, "T2", reason)
            continue
        if not ax.editable or ax.address is None:
            issues.add("blok", t.name, "as", f"As '{ax.name}' is niet aanpasbaar: ze staat niet in het beeld of haar "
                       "formule is niet omkeerbaar.")
            continue
        span = (ax.address, ax.address + ax.count * ax.dtype.size)
        bad = next((o for o in tables_touching(d, *span) if classify(o)[1]), None)
        if bad is not None:
            issues.add("blok", t.name, "T2", f"Deze as hoort ook bij verboden tabel '{bad.name}': {classify(bad)[1]}")
            continue
        if isinstance(e.index, bool) or not isinstance(e.index, int) or not 0 <= e.index < ax.count:
            issues.add("blok", t.name, "range", f"Punt {e.index} ligt buiten as '{ax.name}' ({ax.count} punten).")
            continue
        val = e.value
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            issues.add("blok", t.name, "range", f"Ongeldige waarde voor as '{ax.name}' (geen eindig getal).")
            continue
        off = ax.address + e.index * ax.dtype.size
        if off in seen_bytes:
            issues.add("blok", t.name, "dubbel", f"Punt {e.index} van as '{ax.name}' wordt meer dan eens gewijzigd.")
            continue
        seen_bytes.add(off)
        per_axis.setdefault((t.name, e.axis), {})[e.index] = float(val)
    for (name, which), pts in per_axis.items():
        t = tables[name]
        ax = axis_of(t, which)
        if stock is None or not stock.stock:
            issues.add("blok", name, "T3-stock", "Er is geen stock-beeld: een as wijzigen kan alleen t.o.v. stock.")
            continue
        try:
            sv = read_axis(stock.data, ax, None, f"kaart '{name}'")
        except TableError as ex:
            issues.add("blok", name, "T3-stock", f"Stockwaarden van as '{ax.name}' niet leesbaar ({ex}).")
            continue
        new = list(sv)
        for i, v in pts.items():
            new[i] = v
        inc = all(new[i] < new[i + 1] for i in range(len(new) - 1))
        dec = all(new[i] > new[i + 1] for i in range(len(new) - 1))
        if len(new) > 1 and not (inc or dec):
            issues.add("blok", name, "as-monotoon", f"As '{ax.name}' moet strikt stijgend (of dalend) blijven.")
            continue
        for i, v in sorted(pts.items()):
            s = float(sv[i])
            if abs(v - s) <= _EPS * max(1.0, abs(s)):
                continue
            too_far = s == 0 or abs(v - s) / abs(s) > AXIS_MAX_REL + _EPS
            if not too_far:
                continue
            if axis_confirmed:
                issues.add("let_op", name, "T3-as-bevestig", f"As '{ax.name}': een punt verschuift meer dan 10 % t.o.v. "
                           "stock; door de mens bevestigd. Controleer met een datalog.")
            else:
                issues.add("blok", name, "T3-as-bevestig", f"As '{ax.name}': een punt verschuift meer dan 10 % t.o.v. "
                           "stock (of stock is 0). Alleen een mens kan dat bevestigen (confirm_axis).", (0, i))


def check_editset(d: CalDef, stock: CalImage | None, es: EditSet, limits: Limits, *,
                  axis_confirmed: bool = False) -> list[LimitIssue]:
    """All problems of an edit set. Any "blok" issue means: refuse apply/export. Profile = es.profile or limits.profile."""
    from autocan.tune.profiles import PROFILES
    issues = _Issues()
    edits = list(es.edits or [])
    if es.axis_edits:
        check_axis_edits(d, stock, es, issues, axis_confirmed=axis_confirmed)
    if not edits:
        return issues.list()
    prof_key = es.profile or limits.profile
    prof = PROFILES.get(prof_key) if isinstance(prof_key, str) else None
    if prof is None:
        for e in edits:
            issues.add("blok", str(e.table), "profiel", f"Onbekend profiel '{prof_key}'. Kies zuinig, koppel, levensduur "
                       "of standaard.")
        return issues.list()
    stock_problem = None
    if stock is None:
        stock_problem = ("Er is geen stock-beeld voor deze ECU. Grenzen gelden t.o.v. stock: importeer eerst het "
                         "originele beeld en markeer het als stock.")
    elif not stock.stock:
        stock_problem = "Het vergelijkingsbeeld is niet als stock gemarkeerd; grenzen gelden alleen t.o.v. stock."
    ceiling = limits.ceiling()
    tables = {t.name: t for t in d.tables}
    seen: set[tuple[str, int, int]] = set()
    stock_cache: dict[str, object] = {}
    any_raise = False

    for e in edits:
        t = tables.get(e.table)
        if t is None:
            issues.add("blok", str(e.table), "def", "Deze tabel bestaat niet in de gekozen definitie.")
            continue
        cell = (e.row, e.col)
        if not (isinstance(e.row, int) and isinstance(e.col, int) and 0 <= e.row < t.rows and 0 <= e.col < t.cols):
            issues.add("blok", t.name, "range", f"Cel buiten de tabel ({t.rows} x {t.cols}).", None)
            continue
        if (t.name, e.row, e.col) in seen:
            issues.add("blok", t.name, "dubbel", "Dezelfde cel wordt meer dan eens gewijzigd.", cell)
            continue
        seen.add((t.name, e.row, e.col))
        val = e.value
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            issues.add("blok", t.name, "range", "Ongeldige waarde (geen eindig getal).", cell)
            continue
        cat, reason = classify(t)
        if reason:
            issues.add("blok", t.name, "T2", reason)
            continue
        if t.phys_min is not None and val < t.phys_min - _EPS:
            issues.add("blok", t.name, "range", f"Onder het minimum van de definitie ({t.phys_min:g} {t.unit}).", cell)
            continue
        if t.phys_max is not None and val > t.phys_max + _EPS:
            issues.add("blok", t.name, "range", f"Boven het maximum van de definitie ({t.phys_max:g} {t.unit}).", cell)
            continue
        if stock_problem:
            issues.add("blok", t.name, "T3-stock", stock_problem, cell)
            continue
        if t.name not in stock_cache:
            try:
                stock_cache[t.name] = _read_stock(stock, t)
            except Exception as ex:  # DefError/TableError/IndexError: the definition does not fit the stock image
                stock_cache[t.name] = ex
        sv = stock_cache[t.name]
        if isinstance(sv, Exception):
            issues.add("blok", t.name, "T3-stock", f"Stockwaarde niet leesbaar ({sv}); zonder stockwaarde geen grens.")
            continue
        try:
            sval = float(sv.values[e.row][e.col])
        except (IndexError, TypeError, ValueError):
            issues.add("blok", t.name, "T3-stock", "Stockwaarde van deze cel niet leesbaar.", cell)
            continue
        if abs(val - sval) <= _EPS * max(1.0, abs(sval)):
            continue                      # back to (or equal to) stock: always fine
        role = t.role if t.role in ROLES else None
        if role is None:
            issues.add("blok", t.name, "T3-rol", "De rol van deze tabel is onbekend, dus AutoCAN kent geen veilige grens. "
                       "Geef de tabel eerst een rol (bijv. koppelbegrenzer) of laat ze op stock.", cell)
            continue
        lo, hi = prof.deltas.get(role, (0.0, 0.0))
        if sval == 0:
            issues.add("blok", t.name, "T3-delta", "Stockwaarde is 0: een relatieve grens is niet te bepalen, dus deze "
                       "cel blijft op stock.", cell)
            continue
        rel = (val - sval) / abs(sval)
        if rel < lo - _EPS or rel > hi + _EPS:
            issues.add("blok", t.name, "T3-delta", f"Buiten de grens van profiel '{prof.key}' voor rol {role}: toegestaan "
                       f"{_pct(lo)} tot {_pct(hi)} t.o.v. stock.", cell)
            continue
        raising = val > sval and role in TORQUE_RAISING_ROLES
        if raising:
            any_raise = True
            if ceiling is None:
                issues.add("blok", t.name, "T3-torque", "Geen bevestigd koppelplafond van de aandrijflijn "
                           "(drivetrain_limit_nm). Vul het zelf in en bevestig het; zonder plafond weigert AutoCAN elke "
                           "koppelverhoging.", cell)
                continue
            if role in TORQUE_ROLES and _is_nm(t.unit):
                if val > ceiling + _EPS:
                    issues.add("blok", t.name, "T3-torque", f"Boven het bevestigde koppelplafond van {ceiling:g} Nm.", cell)
                    continue
            elif role == "torque_limit":
                issues.add("blok", t.name, "T3-torque", "Eenheid is geen Nm: AutoCAN kan het koppelplafond niet "
                           "controleren, dus geen verhoging.", cell)
                continue
            else:
                issues.add("let_op", t.name, "T3-torque", "Het koppelplafond is voor deze tabel niet rechtstreeks te "
                           "controleren (geen Nm). Controleer met een datalog dat het koppel onder het plafond blijft.")
            zone = lspi_cells(t, sv.x, sv.y)
            if cell in zone:
                issues.add("blok", t.name, "T3-lspi", "LSPI-gebied (onder 2500 tpm en last ≥ 60 % van de as, of assen "
                           "niet herkend): hier geen extra koppel of boost.", cell)
                continue
        if role in ("ignition_base", "ignition_knock") and val < sval:
            issues.add("let_op", t.name, "T3-delta", "Aangenomen dat een lager getal minder voorontsteking is. Minder "
                       "voorontsteking verhoogt de uitlaattemperatuur (forumbron, indicatief). Controleer met een "
                       "datalog.")
    if any_raise and not any(i.severity == "blok" and i.rule.startswith("T3-torque") for i in issues.list()):
        issues.add("let_op", "", "T3-lspi", OIL_ADVICE)
    return issues.list()


def blocking(issues: list[LimitIssue]) -> bool:
    return any(i.severity == "blok" for i in issues)
