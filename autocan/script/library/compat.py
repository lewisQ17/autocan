"""Does this script work on THIS car? Answer "ja", "deels" or "nee", always with a Dutch reason.

The check never guesses. It compares what a script needs with evidence:
  * signals    -> "ja" (seen on the SignalBus), "ondersteund" (the car's own PID list says it answers, not seen live yet),
                  "onbekend" (no evidence either way: not connected, monitor off, ...), "nee" (the car's PID list is known
                  and does not contain it).
  * actions    -> "klaar" (learned and tested by a human), "niet_getest" (learned, but the guard refuses until a human test
                  fire), "ontbreekt" (not learned).
  * profile    -> `# vereist: merk:` / `motor:` lines against the vehicle profile; a mismatch is "nee", a missing profile is
                  "onbekend". `motor:turbo` can only be confirmed, never refuted, because an engine name without the word
                  "turbo" does not prove there is none.

Verdict per trigger (an `als`/`zolang`/`elke`/`bij` block): works / uncertain / blocked. Script: "ja" only when every trigger
works and nothing is missing; "nee" only when every trigger is blocked or a profile requirement is refuted; everything else,
including "nothing known yet", is "deels".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

from ...kb import pids as kb_pids
from ..names import DTC_LOCAL, EVENT_NAMES, canonical, pid_key_of
from ..nodes import (Do, Every, If, LogLine, Mark, Notify, OnDtc, OnTrip, ReadPid, RecStart, RecStop, Script, SetVar, WaitUntil,
                     When, While, Name, walk_block, walk_expr)
from ..parser import parse
from .header import Header, Requirement

SIGNAL_STATES = ("ja", "ondersteund", "onbekend", "nee")
ACTION_STATES = ("klaar", "niet_getest", "ontbreekt")

# afgeleid.* signals and the plain PIDs they can be computed from (autocan/session/derived.py docstring and methods).
# Used only to say "the car answers what this needs" (never to say "no"). any_of: one of these is enough.
DERIVED_FROM: dict[str, tuple[str, ...]] = {
    "afgeleid.versnelling_g": ("speed",),
    "afgeleid.versnelling_ms2": ("speed",),
    "afgeleid.accu": ("ecu_voltage",),
    "afgeleid.gaspedaal": ("pedal_d", "pedal_rel"),
    "afgeleid.motor_draait": ("rpm",),
    "afgeleid.klop_indicatie": ("timing_advance",),
    "afgeleid.ontsteking_terugname": ("timing_advance",),
    "afgeleid.verbruik_l100": ("fuel_rate", "maf"),
    "afgeleid.verbruik_lh": ("fuel_rate", "maf"),
    "afgeleid.boost_kpa": ("map",),
}
# Dutch hints for signals that need more than a PID.
HINTS: dict[str, str] = {
    "afgeleid.achteruit": "Dit signaal bestaat pas als je 'achteruit' zelf hebt geleerd (geleerd.achteruit) of de auto-database het kent.",
}

_PID_BY_KEY = {p.key: p.pid for p in kb_pids.all()}
_LABEL_BY_KEY = {p.key: p.name_nl for p in kb_pids.all()}


def action_slug(name: str) -> str:
    """Same normalisation as session.learned.slug: `Spiegels omlaag` and `spiegels_omlaag` are one action."""
    return re.sub(r"[^a-z0-9_]+", "_", str(name).lower()).strip("_")[:48]


# ---- what a script needs ----------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class TriggerNeeds:
    line: int
    kind: str                         # "als" | "zolang" | "elke" | "foutcode" | "rit"
    required: tuple[str, ...]         # signals the conditions read
    optional: tuple[str, ...]         # signals only shown in a message: unknown there reads "onbekend", nothing breaks
    actions: tuple[str, ...]          # `doe` names
    other_effect: bool                # melding / log / markeer / opname / lees that can run BEFORE a `doe` (a refused `doe` ends the run)


@dataclass(frozen=True, slots=True)
class Needs:
    triggers: tuple[TriggerNeeds, ...]
    signals: tuple[str, ...]          # required, in order of first use
    optional: tuple[str, ...]
    actions: tuple[str, ...]


def _names(root) -> list[str]:
    return [n.name for n in walk_expr(root) if isinstance(n, Name)]


def analyze(script_or_text: "Script | str", libs=None) -> Needs:
    """Needs of a script (`libs`: the saved scripts it may take functions from). A text that does not parse raises ScriptError (the caller decides how to show it)."""
    script = script_or_text if isinstance(script_or_text, Script) else parse(script_or_text, strict=False, libs=libs)
    skip = set(script.variables) | set(EVENT_NAMES) | {DTC_LOCAL}
    triggers: list[TriggerNeeds] = []
    for t in script.triggers:
        required: list[str] = []
        optional: list[str] = []
        actions: list[str] = []
        other = False
        bodies: list[tuple] = []
        if isinstance(t, (When, While)):
            required += _names(t.cond)
            bodies = [t.body, t.orelse] if isinstance(t, When) else [t.body]
            kind = "als" if isinstance(t, When) else "zolang"
        elif isinstance(t, Every):
            bodies, kind = [t.body], "elke"
        elif isinstance(t, OnDtc):
            bodies, kind = [t.body], "foutcode"
        else:
            bodies, kind = [t.body], "rit"
        for body in bodies:
            doe_seen = False        # a refused `doe` ends the run (engine: abort=True), so what follows one never happens
            for s in walk_block(tuple(body)):
                if isinstance(s, Do):
                    doe_seen = True
                if isinstance(s, If):
                    required += _names(s.cond)
                elif isinstance(s, WaitUntil):
                    required += _names(s.cond)
                elif isinstance(s, SetVar):
                    required += _names(s.value)
                elif isinstance(s, Do):
                    actions.append(s.action)
                elif isinstance(s, (Notify, LogLine, Mark)):
                    other = other or not doe_seen
                    for e in s.text.exprs():
                        optional += _names(e)
                elif isinstance(s, RecStart):
                    other = other or not doe_seen
                    if s.note is not None:
                        for e in s.note.exprs():
                            optional += _names(e)
                elif isinstance(s, RecStop):
                    other = other or not doe_seen
                elif isinstance(s, ReadPid):
                    other = other or not doe_seen
                    if s.name is not None:
                        required.append(s.name)
        req = tuple(dict.fromkeys(n for n in required if n not in skip))
        opt = tuple(dict.fromkeys(n for n in optional if n not in skip and n not in req))
        triggers.append(TriggerNeeds(t.line, kind, req, opt, tuple(dict.fromkeys(actions)), other))
    sigs = tuple(dict.fromkeys(n for t in triggers for n in t.required))
    opts = tuple(dict.fromkeys(n for t in triggers for n in t.optional if n not in sigs))
    acts = tuple(dict.fromkeys(a for t in triggers for a in t.actions))
    return Needs(tuple(triggers), sigs, opts, acts)


# ---- what we know about the car ---------------------------------------------------------------------------------------
@dataclass(slots=True)
class Context:
    """Evidence about the car. Every field may be empty: that is "unknown", never "no"."""
    seen: frozenset[str] = frozenset()                  # bus keys that carry a value right now
    supported: frozenset[str] | None = None             # PID keys the car's own list says it answers; None = list not read
    actions: dict[str, str] = field(default_factory=dict)   # action slug -> "klaar" | "niet_getest"
    profile: dict | None = None                         # vehicle profile (make, model, year, engine ...) or None
    connected: bool = False

    @property
    def known_anything(self) -> bool:
        return bool(self.seen) or self.supported is not None or self.connected


def signal_label(name: str) -> str:
    key = canonical(name)
    return _LABEL_BY_KEY.get(key, name)


def signal_state(name: str, ctx: Context) -> tuple[str, str]:
    """(state, short Dutch reason) of one signal name as written in a script."""
    key = canonical(name)
    if key in ctx.seen:
        return "ja", "gezien"
    pid_key = key if key in _PID_BY_KEY else pid_key_of(key)       # a sub-value (`mil`, `def_level`) counts as its PID
    if pid_key is not None and ctx.supported is not None:
        if pid_key in ctx.supported:
            return "ondersteund", "de auto zegt dat hij dit doorgeeft"
        return "nee", "de auto zegt dat hij dit niet doorgeeft"
    derived = DERIVED_FROM.get(key)
    if derived and ctx.supported is not None and any(k in ctx.supported or k in ctx.seen for k in derived):
        return "ondersteund", "wordt berekend uit wat de auto doorgeeft"
    if key in HINTS:
        return "onbekend", HINTS[key]
    if key.startswith("dbc."):
        return "onbekend", "nog niet gezien: zet de CAN-monitor aan en laad de bijpassende database"
    if key.startswith("mfr."):
        return "onbekend", "nog niet gezien: dit is een merkwaarde die eerst opgevraagd moet worden"
    if key.startswith("geleerd."):
        return "onbekend", "nog niet gezien: dit is een signaal dat je zelf moet leren"
    if not ctx.known_anything:
        return "onbekend", "er is nog geen auto verbonden"
    return "onbekend", "nog niet gezien en de auto heeft geen lijst gegeven"


def action_state(name: str, ctx: Context) -> str:
    return ctx.actions.get(action_slug(name), "ontbreekt")


# ---- profile requirements ---------------------------------------------------------------------------------------------
_PETROL = ("benzine", "petrol", "gasoline")
_DIESEL = ("diesel",)
_ELECTRIC = ("elektrisch", "electric", "bev")
_ENGINE_NAME = {"benzine": "benzine", "diesel": "diesel", "turbo": "turbo"}


def _plain(text: str) -> str:
    """Lower case without accents: 'Škoda' and 'skoda' are the same make."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).lower()


def _profile_text(profile: dict | None, key: str) -> str:
    v = (profile or {}).get(key)
    return _plain(v) if v not in (None, "") else ""


def requirement_state(req: Requirement, ctx: Context) -> tuple[str, str]:
    """("ja"|"onbekend"|"nee", Dutch reason) for a `merk:` or `motor:` requirement."""
    p = ctx.profile
    if req.kind == "merk":
        make = _profile_text(p, "make")
        if not make:
            return "onbekend", f"Het merk van je auto is nog niet bekend (dit script is bedoeld voor {req.value})."
        wanted = [_plain(w.strip()) for w in req.value.split("|") if w.strip()]
        if any(w in make or make in w for w in wanted):
            return "ja", ""
        return "nee", f"Dit script is bedoeld voor {req.value}; jouw auto is een {make}."
    if req.kind == "motor":
        engine = _profile_text(p, "engine")
        if not engine:
            return "onbekend", f"De motorsoort van je auto is nog niet bekend (dit script is bedoeld voor {req.value})."
        is_petrol = any(w in engine for w in _PETROL)
        is_diesel = any(w in engine for w in _DIESEL)
        if any(w in engine for w in _ELECTRIC) and not is_petrol and not is_diesel:
            return "nee", f"Dit script is voor een {_ENGINE_NAME.get(req.value, req.value)}-motor; jouw auto is elektrisch en heeft die niet."
        if req.value == "benzine":
            if is_petrol:
                return "ja", ""
            return ("nee", "Dit script is voor een benzinemotor; jouw auto is een dieselmotor.") if is_diesel else \
                ("onbekend", "Ik weet niet zeker of jouw motor op benzine loopt.")
        if req.value == "diesel":
            if is_diesel:
                return "ja", ""
            return ("nee", "Dit script is voor een dieselmotor; jouw auto is een benzinemotor.") if is_petrol else \
                ("onbekend", "Ik weet niet zeker of jouw motor een diesel is.")
        if req.value == "turbo":
            if "turbo" in engine:
                return "ja", ""
            return "onbekend", "Ik weet niet of jouw motor een turbo heeft."
    return "onbekend", "Deze vereiste kan ik niet controleren."


# ---- verdict ----------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class Compat:
    compatible: str                                   # "ja" | "deels" | "nee"
    why: str
    signals: dict[str, dict] = field(default_factory=dict)      # name -> {state, label, why}
    optional_signals: dict[str, dict] = field(default_factory=dict)
    actions: dict[str, str] = field(default_factory=dict)       # name -> klaar | niet_getest | ontbreekt
    requirements: list[dict] = field(default_factory=list)      # {kind, value, state, why}

    def to_json(self) -> dict:
        return {"compatible": self.compatible, "why": self.why, "signals": self.signals,
                "optional_signals": self.optional_signals, "actions": self.actions, "requirements": self.requirements}


def _join(items: Iterable[str], limit: int = 4) -> str:
    items = list(items)
    shown = items[:limit]
    text = ", ".join(shown)
    if len(items) > limit:
        text += f" en {len(items) - limit} andere"
    return text


def check(needs: Needs, header: Header, ctx: Context) -> Compat:
    sig_info: dict[str, dict] = {}
    for name in needs.signals:
        state, why = signal_state(name, ctx)
        sig_info[name] = {"state": state, "label": signal_label(name), "why": why}
    # explicit signals from `# vereist:` that the code does not mention
    for r in header.vereist:
        if r.kind == "signaal" and r.value not in sig_info:
            state, why = signal_state(r.value, ctx)
            sig_info[r.value] = {"state": state, "label": signal_label(r.value), "why": why}
    opt_info: dict[str, dict] = {}
    for name in needs.optional:
        state, why = signal_state(name, ctx)
        opt_info[name] = {"state": state, "label": signal_label(name), "why": why}
    act_names = list(dict.fromkeys([*needs.actions, *(r.value for r in header.vereist if r.kind == "actie")]))
    act_info = {a: action_state(a, ctx) for a in act_names}
    req_info: list[dict] = []
    refuted: list[str] = []
    unsure: list[str] = []
    for r in header.vereist:
        if r.kind in ("merk", "motor"):
            state, why = requirement_state(r, ctx)
            req_info.append({"kind": r.kind, "value": r.value, "state": state, "why": why})
            if state == "nee":
                refuted.append(why)
            elif state == "onbekend":
                unsure.append(why)

    # a signal named in `# vereist:` is a requirement of the whole script, also when the code only logs it
    for r in header.vereist:
        if r.kind != "signaal":
            continue
        info = sig_info[r.value]
        req_info.append({"kind": "signaal", "value": r.value, "state": info["state"] if info["state"] != "ondersteund" else "ja", "why": info["why"]})
        if info["state"] == "nee":
            refuted.append(f"Jouw auto geeft {info['label']} niet door.")
        elif info["state"] == "onbekend":
            unsure.append(f"Nog niet gezien: {info['label']}. {info['why'][:1].upper()}{info['why'][1:]}.")

    if refuted:
        return Compat("nee", refuted[0], sig_info, opt_info, act_info, req_info)

    # per trigger
    works = unsure_t = blocked = 0
    blocked_reasons: list[str] = []
    unsure_reasons: list[str] = []
    for t in needs.triggers:
        states = [sig_info[s]["state"] for s in t.required if s in sig_info]
        dead = [s for s in t.required if sig_info[s]["state"] == "nee"]
        missing = [a for a in t.actions if act_info.get(a) != "klaar"]
        if dead:
            blocked += 1
            blocked_reasons.append(f"Jouw auto geeft {_join(signal_label(s) for s in dead)} niet door.")
            continue
        if t.actions and len(missing) == len(t.actions) and not t.other_effect:
            blocked += 1
            blocked_reasons.append(_missing_action_text(missing, act_info))
            continue
        uncertain = False
        if any(s == "onbekend" for s in states):
            uncertain = True
            names = [s for s in t.required if sig_info[s]["state"] == "onbekend"]
            why0 = sig_info[names[0]]["why"].rstrip(".")
            unsure_reasons.append(f"Nog niet gezien: {_join(names)}. {why0[:1].upper()}{why0[1:]}.")
        if missing:
            uncertain = True
            unsure_reasons.append(_missing_action_text(missing, act_info, partial=True))
        if not t.required and not t.actions and not ctx.known_anything:
            uncertain = True
            unsure_reasons.append("Er is nog geen auto verbonden: dit script werkt pas zodra AutoCAN de auto kan uitlezen.")
        if uncertain:
            unsure_t += 1
        else:
            works += 1

    total = len(needs.triggers)
    # a trigger that needs nothing (only events) still waits for a connection; handled above via known_anything
    if total and blocked == total:
        why = " ".join(dict.fromkeys(blocked_reasons))
        return Compat("nee", why or "Dit script kan op jouw auto niets doen.", sig_info, opt_info, act_info, req_info)
    if total and works == total and not unsure:
        ondersteund = [n for n, i in sig_info.items() if i["state"] == "ondersteund"]
        why = "Past bij jouw auto."
        if ondersteund:
            why += f" Nog niet live gezien: {_join(ondersteund)}; het komt binnen zodra het script aanstaat."
        return Compat("ja", why, sig_info, opt_info, act_info, req_info)
    parts = list(dict.fromkeys([*unsure, *unsure_reasons, *blocked_reasons]))
    if blocked and works + unsure_t:
        parts.append("Een deel van het script kan op jouw auto niets doen; de rest wel.")
    why = " ".join(parts) or "Ik kan nog niet zeker zeggen of dit werkt op jouw auto."
    return Compat("deels", why, sig_info, opt_info, act_info, req_info)


def _missing_action_text(missing: list[str], act_info: dict[str, str], partial: bool = False) -> str:
    absent = [a for a in missing if act_info.get(a) == "ontbreekt"]
    untested = [a for a in missing if act_info.get(a) == "niet_getest"]
    bits: list[str] = []
    plain = lambda names: _join([n.replace("_", " ") for n in names])      # "spiegels_omlaag" is a file name, not words
    if absent:
        bits.append(f"De knop \"{plain(absent)}\" heb je nog niet aangeleerd: laat AutoCAN hem eerst zien (bij Ontdekken) en test hem één keer.")
    if untested:
        bits.append(f"De knop \"{plain(untested)}\" is aangeleerd maar nog niet getest: test hem één keer met de hand, anders weigert AutoCAN hem.")
    text = " ".join(bits)
    if partial:
        text += " De meldingen werken wel; de actie zelf doet pas iets als dit klaar is."
    return text


def check_text(text: str, header: Header, ctx: Context, libs=None) -> tuple[Needs, Compat]:
    needs = analyze(text, libs)
    return needs, check(needs, header, ctx)


__all__ = ["Context", "Compat", "Needs", "TriggerNeeds", "analyze", "check", "check_text", "signal_state", "action_state",
           "action_slug", "requirement_state", "SIGNAL_STATES", "ACTION_STATES"]
