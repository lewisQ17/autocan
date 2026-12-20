"""The one list of what a v6 recipe may never do (docs/V6.md section 4). Used by the catalogue, learning, the engine and the
guard. Fail closed: a forbidden keyword in an unknown context, an unknown step type or an unknown role is refused."""
from __future__ import annotations

import re
from typing import Any

from .roles import CRITICAL_ROLES

ALLOWED_RECIPE_SIDS = frozenset({0x10, 0x3E, 0x22, 0x19, 0x14, 0x2F, 0x31, 0x2E, 0x27, 0x11})
NEVER_SIDS = frozenset({0x23, 0x28, 0x34, 0x35, 0x36, 0x37, 0x38, 0x3D, 0x85, 0x2C, 0x24, 0x87})
NEVER_ROLES = frozenset({"immo", "keyless", "wcm", "peps", "sgw"})   # rfhub only for the bundled recipe with category 'banden'
LEARNED_NEVER_ROLES = NEVER_ROLES | {"rfhub"}
# Owner-learned recipes (v7, docs/V7.md §3): 0x2E and 0x27 MAY go to a drive-critical module, but only for a human with the
# per-run approval plus a second confirmation naming the module as rijkritisch (needs_critical_confirm), and 0x27 only with the
# owner's own sha256-pinned key file. Still never: 0x27 on the BCM, cluster, RF hub (keys) or gateway, and no 0x2E at all on
# the instrument cluster: AutoCAN does not know which of its DIDs hold the odometer, so it treats all of them as such.
LEARNED_NO_SECURITY_ROLES = frozenset({"bcm", "ipc", "rfhub", "sgw"})
LEARNED_NO_WRITE_ROLES = frozenset({"ipc"})
LEARNED_CRITICAL_CONFIRM_ROLES = CRITICAL_ROLES
_VIN_RX = re.compile(rb"[A-HJ-NPR-Z0-9]{17}")
FORBIDDEN_WRITE_DIDS = frozenset({0xF190, 0xF18C})
_VIN_LIKE_DIDS = frozenset({0xF1A0})            # VIN-text DIDs some makes use next to F190: never written either

STEP_TYPES = ("ask", "session", "routine", "io", "write", "wait", "poll", "reset", "security")
STEP_SID = {"session": 0x10, "routine": 0x31, "poll": 0x31, "io": 0x2F, "write": 0x2E, "security": 0x27, "reset": 0x11}
IO_CONTROL = {"return_control": 0x00, "reset_to_default": 0x01, "freeze": 0x02, "short_term_adjust": 0x03}
ROUTINE_OP = {"start": 0x01, "stop": 0x02, "result": 0x03}
SAFE_SESSIONS = (0x01, 0x03)
KINDS = ("service", "actuator")

_NEVER_NL = "Dit doet AutoCAN nooit (docs/V6.md §4)"
# (pattern, Dutch reason). Lower-case text, accents kept. Whole words where a short word would hit too much.
_WORDS: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(rx), why) for rx, why in (
    (r"immobili|startonderbreker|wegfahrsperre|immobilizzatore", "startonderbreker"),
    (r"sleutel(?!bestand)|schl[uü]ssel|\bchiave|\bkey\s*-?\s*(prog|learn|lern|add|anlern)|\bkeys?\s+programm", "sleutels programmeren"),
    (r"\bpin\b|\bpincode|\bpin-code", "pincode"),
    (r"km-?\s*stand|kilometer|\bodometer|\bodo\b|tachostand|contachilometri|kilometri", "kilometerstand"),
    (r"\bvin\b|chassisnummer", "chassisnummer (VIN)"),
    (r"\begr\b\W{0,3}(off|uit|delete|verwijder|weg|aus)", "uitstoot uitschakelen (EGR)"),
    (r"\b(dpf|fap|roetfilter|partikelfilter)\b\W{0,3}(off|uit|delete|verwijder|weg|aus|removal|remove)", "roetfilter verwijderen"),
    (r"\b(kat|katalysator|cat|catalyst|katalysator)\b\W{0,3}(off|uit|delete|verwijder|weg|aus)", "katalysator uitschakelen"),
    (r"\blambda\b\W{0,3}(off|uit|delete|aus)", "lambdasonde uitschakelen"),
    (r"readiness", "keuringstesten (readiness) vervalsen"),
    (r"autoauth", "AutoAuth nabouwen"),
    (r"\bsgw\b\W{0,3}(unlock|bypass|ontgrendel)", "Security Gateway in software omzeilen"),
    (r"seed\W{0,3}key\W{0,3}(algo|bereken|calc)", "seed-key-algoritme"),
))


def text_forbidden(text: Any) -> str | None:
    """A Dutch reason when the text names something forbidden, else None. DPF/roetfilter *regeneratie* is service and allowed."""
    t = str(text or "").lower()
    if not t:
        return None
    for rx, why in _WORDS:
        if rx.search(t):
            return f"{_NEVER_NL}: {why}."
    return None


def looks_like_vin(data: bytes, vin: Any = None) -> bool:
    """True when stored bytes hold a 17-character VIN (or the car's own VIN): such a value is never overwritten."""
    raw = bytes(data or b"")
    if isinstance(vin, str) and len(vin) == 17 and vin.encode("ascii", "ignore").upper() in raw.upper():
        return True
    return bool(_VIN_RX.search(raw))


def hex_id(v: Any) -> int | None:
    """'0x4A10' / 0x4A10 -> int; None for null or anything that is not a clean id."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 <= v <= 0xFFFF else None
    if isinstance(v, str) and re.fullmatch(r"0[xX][0-9a-fA-F]{1,4}", v.strip()):
        return int(v.strip(), 16)
    return None


def step_id_value(step: dict, key: str) -> int | None:
    """The int id of a step field ('did' / 'rid'), from the normalized '_did'/'_rid' or the '0x..' string."""
    v = step.get("_" + key)
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    return hex_id(step.get(key))


def step_problem(step: Any, role: str | None, *, learned: bool) -> str | None:
    """Why this step may not be in a recipe for a module with this role (Dutch), or None."""
    if not isinstance(step, dict):
        return "Een stap van het recept is ongeldig."
    sid = step.get("sid")
    if sid is not None:
        if isinstance(sid, bool) or not isinstance(sid, int) or sid in NEVER_SIDS or sid not in ALLOWED_RECIPE_SIDS:
            return f"Dienst {sid if not isinstance(sid, int) else f'{sid:02X}'} mag nooit in een recept. {_NEVER_NL}."
    typ = step.get("type")
    if typ not in STEP_TYPES:
        return f"Staptype '{str(typ)[:20]}' bestaat niet in een recept."
    never = LEARNED_NEVER_ROLES if learned else NEVER_ROLES
    if role in never:
        return f"Een recept mag de module met rol '{role}' nooit aanraken (startonderbreker, sleutels, gateway). {_NEVER_NL}."
    if role is not None and role not in ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera", "bcm", "ipc",
                                         "rfhub", "hvac", "radio", "door", "seat", "tpms", "other"):
        return "Onbekende modulerol: AutoCAN weigert."
    why = text_forbidden(step.get("text_nl"))
    if why:
        return why
    if typ == "session":
        s = step.get("session")
        if isinstance(s, bool) or s not in SAFE_SESSIONS:
            return "Alleen de standaardsessie (01) of de uitgebreide sessie (03); nooit programmeer- of veiligheidssessie."
    elif typ in ("routine", "poll"):
        op = step.get("op", "result" if typ == "poll" else None)
        if typ == "poll":
            op = "result"
        if op not in ROUTINE_OP:
            return "Een routinestap heeft op 'start', 'stop' of 'result'."
    elif typ == "io":
        if step.get("control") not in IO_CONTROL:
            return "Een IO-stap heeft control 'return_control', 'reset_to_default', 'freeze' of 'short_term_adjust'."
        did = step_id_value(step, "did")
        if did is not None and (did in FORBIDDEN_WRITE_DIDS or did in _VIN_LIKE_DIDS):
            return f"DID {did:04X} (chassisnummer/serienummer) wordt nooit aangestuurd. {_NEVER_NL}."
    elif typ == "write":
        did = step_id_value(step, "did")
        if did is not None and (did in FORBIDDEN_WRITE_DIDS or did in _VIN_LIKE_DIDS):
            return f"Het chassisnummer of serienummer (DID {did:04X}) wordt nooit geschreven. {_NEVER_NL}."
        if step.get("backup") is not True:
            return "Een schrijfstap moet eerst een back-up maken (backup: true)."
        if learned and role in LEARNED_NO_WRITE_ROLES:
            return ("Een geleerd recept schrijft nooit in het instrumentenpaneel: AutoCAN weet niet welke nummers daar de "
                    f"kilometerstand bewaren. {_NEVER_NL}.")
    elif typ == "security":
        lvl = step.get("level")
        if isinstance(lvl, bool) or not isinstance(lvl, int) or lvl < 1 or lvl > 0x7F or lvl % 2 == 0:
            return "Een toegangsstap (0x27) heeft een oneven niveau."
        if learned and role in LEARNED_NO_SECURITY_ROLES:
            return f"Een geleerd recept vraagt nooit toegang (0x27) tot de module met rol '{role}'. {_NEVER_NL}."
    elif typ == "reset":
        if learned:
            return "Een geleerd recept herstart nooit een module (0x11)."
        if step.get("reset") != 1:
            return "Alleen een gewone herstart (11 01) mag, en alleen als laatste stap."
    return None


_UNSET: Any = object()


def needs_critical_confirm(recipe: Any, ecu: Any = _UNSET) -> bool:
    """True for an owner-learned recipe that writes (0x2E) or asks access (0x27) on a drive-critical module (v7): the human
    then confirms a second time, naming the module as rijkritisch. Unknown role on a learned recipe counts as critical.
    With `ecu`, the role of the real module (role_of) decides, never the role the recipe declares about itself."""
    if not isinstance(recipe, dict) or recipe.get("source") != "eigen":
        return False
    if ecu is _UNSET:
        role = _role(recipe)
    else:
        from .roles import role_of
        role = role_of(ecu)
    if role is not None and role not in LEARNED_CRITICAL_CONFIRM_ROLES:
        return False
    return any(isinstance(s, dict) and s.get("type") in ("write", "security")
               for s in [*(recipe.get("steps") or []), *(recipe.get("on_stop") or [])])


SIM_ODOMETER_DIDS = frozenset({0xB901})     # the simulator's km DID (kb/data/odo_tpms.json "sim"); refused everywhere


def odometer_dids(home: Any) -> frozenset:
    """Every DID AutoCAN knows to hold a km value: the owner-learned ones (<home>/service/odo_learned.json, any module) and the
    simulator's. Such a DID is never written, restored or actuated (changing the odometer is illegal). Unknown km DIDs stay
    unknown: nothing is invented here."""
    out = set(SIM_ODOMETER_DIDS)
    try:
        from .odocheck import load_learned
        out |= {int(e["did"]) for e in load_learned(home).values()}
    except Exception:  # noqa: BLE001 - a broken file never widens anything; the sim set stays
        pass
    return frozenset(out)


ODOMETER_NL = ("Dit nummer bewaart de kilometerstand. De kilometerstand veranderen is verboden; AutoCAN schrijft dit nummer "
               f"nooit. {_NEVER_NL}.")


def odometer_step_problem(recipe: Any, home: Any) -> str | None:
    """A Dutch refusal when a write/io step of the recipe targets a known km DID, else None."""
    if not isinstance(recipe, dict):
        return None
    dids = odometer_dids(home)
    for st in [*(recipe.get("steps") or []), *(recipe.get("on_stop") or [])]:
        if isinstance(st, dict) and st.get("type") in ("write", "io") and step_id_value(st, "did") in dids:
            return ODOMETER_NL
    return None


def _role(recipe: dict) -> Any:
    mod = recipe.get("module") if isinstance(recipe.get("module"), dict) else {}
    return mod.get("role")


def recipe_problems(recipe: Any, *, learned: bool) -> list[str]:
    """Every §4 problem of a recipe (Dutch); [] = allowed."""
    if not isinstance(recipe, dict):
        return ["Het recept is ongeldig."]
    out: list[str] = []
    for key in ("id", "name_nl", "what_nl", "explain_nl", "category", "learn_hint_nl"):
        why = text_forbidden(recipe.get(key))
        if why and why not in out:
            out.append(why)
    kind = recipe.get("kind")
    if kind not in KINDS:
        out.append("Een recept is een 'service' of een 'actuator'.")
    role = _role(recipe)
    if role not in (r for r in ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera", "bcm", "ipc", "rfhub",
                                "hvac", "radio", "door", "seat", "tpms", "other")):
        if role in NEVER_ROLES:
            out.append(f"Een recept mag de module met rol '{role}' nooit aanraken (startonderbreker, sleutels, gateway). {_NEVER_NL}.")
        else:
            out.append("Het recept heeft geen gekende modulerol.")
    if role == "rfhub":
        if learned:
            out.append("Een geleerd recept raakt de RF-hub nooit aan (ook niet voor banden).")
        elif recipe.get("category") != "banden":
            out.append("Op de RF-hub mag alleen het gekeurde TPMS-recept (categorie banden).")
    steps = recipe.get("steps")
    if not isinstance(steps, list) or not steps:
        out.append("Het recept heeft geen stappen.")
        steps = []
    check_role = role if role in ("rfhub",) or role not in NEVER_ROLES else role
    if learned and role == "ecm":
        # The engine computer holds the immobilizer pairing; those routines run as 27 xx + 31 01. A learned recipe may ask
        # access to the ECM (for a write), but never start a routine after that.
        seen_sec = False
        for st in [*steps, *(recipe.get("on_stop") or [])]:
            if isinstance(st, dict) and st.get("type") == "security":
                seen_sec = True
            elif seen_sec and isinstance(st, dict) and st.get("type") in ("routine", "poll"):
                out.append("Een geleerd recept start nooit een routine (0x31) op de motorcomputer na een toegangsstap (0x27): "
                           f"zo werkt het koppelen van de startonderbreker. {_NEVER_NL}.")
                break
    for i, step in enumerate([*steps, *(recipe.get("on_stop") or [])]):
        why = step_problem(step, check_role, learned=learned)
        if why and why not in out:
            out.append(why)
        if isinstance(step, dict):
            if step.get("type") == "write" and kind != "service":
                out.append("Schrijven (0x2E) mag alleen in een servicerecept, niet in een actuatortest.")
            if step.get("type") == "reset" and (i != len(steps) - 1):
                out.append("Een herstart (11 01) mag alleen de laatste stap zijn.")
    return out
