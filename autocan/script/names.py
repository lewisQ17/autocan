"""Known names: signals, functions, keywords, snippets; suggestions for typos; data for editor autocomplete."""
from __future__ import annotations

import difflib
from typing import Iterable

from ..kb import pids as kb_pids
from ..session import signals as _signals
from ..session.aliases import ALIASES_NL
from .builtins import TABLE as BUILTINS
from .lexer import KEYWORDS

# Fallbacks; session/aliases.py wins. Only plain mode-01 PIDs.
BASE_ALIASES: dict[str, str] = {
    "snelheid": "speed",
    "toerental": "rpm",
    "koelvloeistof": "coolant_temp",
    "gaspedaal": "pedal_d",
    "accu": "ecu_voltage",
    "inlaatlucht": "intake_temp",
    "buitentemperatuur": "ambient_temp",
    "brandstofniveau": "fuel_level",
    "motorbelasting": "engine_load",
    # v3 (additive, SCRIPTLIB): plain mode-01 PIDs the script library uses. session/aliases.py wins when it names the same word.
    "katalysatortemperatuur": "cat_temp_0",
    "looptijd_motor": "run_time",
    "km_met_motorlampje": "dist_mil",
    "km_sinds_wissen": "dist_since_clear",
    # v3.2 (additive, SCRIPTLIB): standard PIDs the extra library scripts read. Keys are the ones the decoder publishes
    # (kb/pids.py), so a name never points at a value that is not published.
    "motorlampje": "mil",
    "aantal_foutcodes": "dtc_count",
    "hybride_accu": "hybrid_batt_life",
    "brandstofverbruik_motor": "fuel_rate",
    # Multi-sensor PIDs publish one key per sensor (`egt_b1_1`, `cact_1`, `dpf_temp_1` ...), never the PID's own key with a number:
    # the name points at the first sensor (bank 1 sensor 1, intercooler bank 1 sensor 1, DPF inlet bank 1). Found by the live audit:
    # `roetfilter_temperatuur` -> `dpf_temp` never got a value on a diesel that answers PID 7C.
    "uitlaattemperatuur": "egt_b1_1",
    "intercooler_temperatuur": "cact_1",
    "roetfilter_temperatuur": "dpf_temp_1",
    "adblue": "def_level",
    "motoruren_totaal": "runtime_0",
    "absolute_belasting": "abs_load",
    "gewenste_turbodruk": "boost_cmd_a",
    "egr_opdracht": "egr_commanded",
}

EVENT_NAMES = frozenset({"start_rit", "einde_rit", "foutcode_gezien"})
DTC_LOCAL = "foutcode"
# "mfr." = manufacturer values published by autocan/vehicles/poller.py (docs/V3.md); added so the linter does not call them dead names.
DOTTED_PREFIXES = ("dbc.", "geleerd.", "afgeleid.", "mfr.", "script.", "plug.")

FUNCTIONS: dict[str, tuple[str, str]] = {
    "gem": ("gem(signaal, 10s)", "Gemiddelde van een signaal over de laatste periode."),
    "min": ("min(a, b, ...) of min(signaal, 10s)", "Kleinste waarde, of laagste over een periode."),
    "max": ("max(a, b, ...) of max(signaal, 10s)", "Grootste waarde, of hoogste over een periode."),
    "verschil": ("verschil(signaal, 10s)", "Hoeveel een signaal veranderd is over de laatste periode."),
    "tijd_sinds": ("tijd_sinds(voorwaarde)", "Seconden sinds de voorwaarde laatst waar was; ook tijd_sinds(start_rit)."),
    "abs": ("abs(x)", "Absolute waarde."),
    "afgerond": ("afgerond(x, 1)", "Afgerond op een aantal decimalen."),
    "bekend": ("bekend(signaal)", "Waar als het signaal een verse waarde heeft. Geeft zelf nooit een waarschuwing."),
    "schakelaar": ('schakelaar("Naam")', "Waar als die schakelaar op het scherm aan staat."),
    "schuif": ('schuif("Naam")', "De stand van die schuif op het scherm."),
    **{name: (row[3], row[4]) for name, row in BUILTINS.items()},
}

SNIPPETS: list[dict] = [
    {"label": "als ... anders", "text": 'als snelheid > 120\n  melding "Te snel"\nanders\n  log "Weer onder de 120"\n'},
    {"label": "zolang ... elke", "text": 'zolang koelvloeistof > 110 elke 30s\n  melding alarm "Motor te heet: {koelvloeistof} °C"\n'},
    {"label": "elke", "text": 'elke 5m\n  log "Accu: {accu} V"\n'},
    {"label": "bij foutcode", "text": 'bij foutcode nieuw\n  melding waarschuwing "Nieuwe foutcode {foutcode}"\n'},
    {"label": "onthoud", "text": 'onthoud ritten = 0\nbij start rit\n  zet ritten = ritten + 1\n  melding "Rit {ritten}"\n'},
    {"label": "bij bericht", "text": 'bij bericht 0x123\n  log "Byte 0: {data[0]}"\n'},
    {"label": "bij verandering", "text": 'bij verandering versnelling\n  log "Van {vorige} naar {waarde}"\n'},
    {"label": "bediening", "text": 'bij schakelaar "Meten"\n  als waarde\n    start opname "Meten"\n  anders\n    stop opname\n'},
    {"label": "test", "text": 'test "Motor draait"\n  verwacht toerental > 500 binnen 10s "Motor loopt"\n'},
    {"label": "lees uds", "text": 'bij start rit\n  lees uds 0x7E0 "22 F1 90" als antwoord\n  log "Antwoord: {antwoord}"\n'},
    {"label": "melding naar", "text": 'als koelvloeistof > 110\n  melding alarm "Motor te heet: {koelvloeistof}" naar "telefoon"\n'},
    {"label": "signaal van buiten", "text": 'bij signaal van buiten "starten"\n  start opname "Van buiten"\n'},
    {"label": "gebruik", "text": 'gebruik "Rekenhulp"\n'},
    {"label": "bij start rit", "text": 'bij start rit\n  start opname "Rit"\n'},
    {"label": "bij einde rit", "text": "bij einde rit\n  stop opname\n"},
]

_TRIGGER_WORDS = ("script", "als", "zolang", "elke", "bij", "cooldown", "max", "verouderd", "onthoud", "functie", "test", "gebruik")
_STATEMENT_WORDS = ("doe", "melding", "log", "lees", "vraag", "start", "stop", "markeer", "wacht", "zet", "als",
                    "herhaal", "roep", "geef", "stuur", "antwoord", "verwacht", "schrijf", "publiceer", "zeg")
# every other word of the grammar, for the editor's completion and highlighting
GRAMMAR_WORDS = frozenset({"foutcode", "nieuw", "rit", "einde", "opname", "tot", "max", "per", "minuut", "na", "op",
                           "onthoud", "functie", "test", "herhaal", "keer", "met", "roep", "geef", "stuur", "antwoord",
                           "bericht", "bus", "uitgebreid", "verwacht", "binnen", "schrijf", "publiceer", "zeg", "uds",
                           "obd", "foutcodes", "van", "stap", "timer", "verandering", "verbonden", "verbroken", "motor",
                           "tijd", "toets", "knop", "schakelaar", "schuif", "gebruik", "signaal", "buiten", "naar"})


def load_aliases() -> dict[str, str]:
    """BASE_ALIASES overlaid with the DRIVE owner's ALIASES."""
    return {**BASE_ALIASES, **ALIASES_NL, **_signals.ALIASES}


def canonical(name: str) -> str:
    """The bus key for a script name."""
    return load_aliases_cached().get(name) or load_aliases_cached().get(name.lower()) or name


_alias_cache: dict[str, str] | None = None
_alias_cache_size = -1


def load_aliases_cached() -> dict[str, str]:
    global _alias_cache, _alias_cache_size
    if _alias_cache is None or _alias_cache_size != len(_signals.ALIASES):
        _alias_cache = load_aliases()
        _alias_cache_size = len(_signals.ALIASES)
    return _alias_cache


def signal_names(extra: Iterable[str] = ()) -> set[str]:
    names = set(load_aliases_cached()) | {p.key for p in kb_pids.all()} | set(subkey_pids())
    names.update(extra)
    return names


_SUBKEY_PID: dict[str, int] | None = None


def subkey_pids() -> dict[str, int]:
    """Bus keys that are published by a PID under another name than the PID's own key (`mil` and `dtc_count` from PID 01,
    `def_level` from PID 9B ...) -> that PID. Found by decoding a dummy answer once; a key that is also the primary key of a
    PID is not in here (the primary PID wins). Without this a script that reads such a value would never get it polled."""
    global _SUBKEY_PID
    if _SUBKEY_PID is None:
        primary = {p.key for p in kb_pids.all()}
        out: dict[str, int] = {}
        for p in kb_pids.all():
            if p.key.startswith("supported_"):
                continue
            # 0x40 fills a normal answer; 0xFF also sets every "sensor present" bit of the multi-sensor PIDs (`dpf_temp_1` ...)
            for fill in (0x40, 0xFF):
                try:
                    values = kb_pids.decode(p.pid, bytes([fill]) * max(p.bytes, 1))
                except Exception:  # noqa: BLE001 - a decoder that dislikes dummy bytes just contributes nothing
                    continue
                for v in values:
                    if v.key not in primary and v.key not in out:
                        out[v.key] = p.pid
        _SUBKEY_PID = out
    return _SUBKEY_PID


def pid_key_of(key: str) -> str | None:
    """The kb PID key that publishes bus key `key` (itself, or the parent PID of a sub-value), else None."""
    if any(p.key == key for p in kb_pids.all()):
        return key
    pid = subkey_pids().get(key)
    if pid is None:
        return None
    return next((p.key for p in kb_pids.all() if p.pid == pid), None)


def resolve_pid(name: str) -> int | None:
    """Mode-01 PID for a script name, None when the name is not a PID (a sub-value like `def_level` gives its PID)."""
    key = canonical(name)
    for p in kb_pids.all():
        if p.key == key:
            return p.pid
    return subkey_pids().get(key)


def suggest(word: str, candidates: Iterable[str], n: int = 3) -> tuple[str, ...]:
    return tuple(difflib.get_close_matches(word, sorted(set(candidates)), n=n, cutoff=0.6))


def did_you_mean(word: str, candidates: Iterable[str]) -> tuple[str, tuple[str, ...]]:
    """(' Bedoelde je "x"?', ('x', ...)) or ('', ())."""
    found = suggest(word, candidates)
    if not found:
        return "", ()
    shown = " of ".join(f'"{s}"' for s in found)
    return f" Bedoelde je {shown}?", found


def trigger_words() -> tuple[str, ...]:
    return _TRIGGER_WORDS


def statement_words() -> tuple[str, ...]:
    return _STATEMENT_WORDS


def known_names(bus=None, actions: Iterable[str] = ()) -> dict:
    """Everything an editor needs for autocomplete. `bus` adds what is live right now (dbc.*, geleerd.*, afgeleid.*)."""
    signals: dict[str, dict] = {}
    for p in kb_pids.all():
        signals[p.key] = {"name": p.key, "label": p.name_nl, "unit": p.unit, "kind": "pid"}
    for alias, key in load_aliases_cached().items():
        target = signals.get(key)
        signals[alias] = {"name": alias, "label": target["label"] if target else key,
                          "unit": target["unit"] if target else "", "kind": "naam", "target": key}
    if bus is not None:
        for key, s in bus.snapshot().items():
            signals.setdefault(key, {"name": key, "label": s.get("label") or key, "unit": s.get("u") or "", "kind": "live"})
    return {
        "keywords": sorted(KEYWORDS | GRAMMAR_WORDS),
        "functions": [{"name": k, "usage": v[0], "help": v[1]} for k, v in FUNCTIONS.items()],
        "signals": sorted(signals.values(), key=lambda s: s["name"]),
        "actions": sorted(set(actions)),
        "events": sorted(EVENT_NAMES),
        "snippets": SNIPPETS,
        "levels": ["info", "ok", "waarschuwing", "alarm"],
    }
