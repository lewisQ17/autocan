"""Recipe catalogue v2 (docs/V6.md section 5): validation, loading of the bundled recipes, public API shape.

`validate_recipe(item, source=...)` refuses with `RecipeV2Error` (Dutch message) on any broken shape or any rule of the
shared forbidden list; `load_bundled()` reads `autocan/service/recipes/*.json`, drops (and logs) invalid items and never
crashes. An id is never invented: an unknown FCA id is `null` and the recipe says `leren_nodig`.

autocan.service.roles / forbidden belong to the engine package; they are imported lazily so this module also imports
(and the shape checks run) when they are not there yet.
"""
from __future__ import annotations

import copy
import json
import logging
import re
from pathlib import Path
from typing import Any
from ..safejson import loads as safe_loads

log = logging.getLogger("autocan.service.catalog")

SCHEMA = 2
RECIPE_DIR = Path(__file__).resolve().parent / "recipes"
REPO_ROOT = Path(__file__).resolve().parents[2]

KINDS = ("service", "actuator")
CATEGORIES = ("olie", "remmen", "stuur", "motor", "uitlaat", "banden", "adas", "bak", "accu", "verlichting", "comfort",
              "module")
CONFIDENCES = ("bevestigd", "onbevestigd", "eigen")
CONFIDENCE_NL = {
    "bevestigd": "Bevestigd: de nummers staan in een bron die in de AutoCAN-map zit.",
    "onbevestigd": "Niet bevestigd: de nummers zijn niet bewezen voor jouw auto. Controleer ze eerst.",
    "eigen": "Eigen: opgenomen op je eigen auto met de meekijkkabel.",
}
STATUSES = ("klaar", "leren_nodig")
RISKS = ("laag", "middel", "hoog")
STEP_TYPES = ("ask", "session", "routine", "io", "write", "wait", "poll", "reset", "security")
IO_CONTROLS = {"return_control": 0x00, "reset_to_default": 0x01, "freeze": 0x02, "short_term_adjust": 0x03}
ROUTINE_OPS = {"start": 0x01, "stop": 0x02, "result": 0x03}
VERIFY_TYPES = ("read_did", "routine_result", "dtc_absent")
ENGINE_STATES = ("uit", "draait", "maakt_niet_uit")
PARAM_TYPES = ("hex", "int", "choice")
MAX_ACTUATOR_S, MAX_IO_STEP_S, MAX_SERVICE_S, MAX_SERVICE_LONG_S = 60, 10, 1800, 1800
LONG_SERVICE_CATEGORIES = ("uitlaat", "adas")       # only these may run longer than 300 s
LONG_SERVICE_FROM_S = 300

_ID = re.compile(r"^[a-z0-9_]{3,60}$")
_STEP_ID = re.compile(r"^[a-z0-9_]{1,24}$")
_PARAM = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_HEX_ID = re.compile(r"^0x[0-9A-Fa-f]{4}$")
_HEX_DATA = re.compile(r"^([0-9A-Fa-f]{2})*$")
_REQUIRED = ("id", "kind", "category", "name_nl", "what_nl", "explain_nl", "makes", "models", "platform", "sim_only",
             "module", "critical", "confidence", "sources", "security", "session", "preconditions", "max_seconds",
             "params", "steps", "verify", "on_stop", "target_board_nl", "learn_hint_nl", "status", "risk", "warnings_nl")
_FALLBACK_ROLES = ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera", "bcm", "ipc", "rfhub", "hvac",
                   "radio", "door", "seat", "tpms", "sgw", "immo", "keyless", "wcm", "peps", "other")
_FALLBACK_CRITICAL = frozenset({"ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera"})

_STEP_TEXT = {
    "ask": "Bevestig de stap.", "session": "Servicesessie openen.", "routine": "Routine in de module uitvoeren.",
    "io": "Onderdeel kort aansturen.", "write": "Waarde schrijven (eerst back-up).", "wait": "Even wachten.",
    "poll": "Voortgang volgen.", "reset": "Module herstarten.",
    "security": "Toegang vrijgeven met je eigen sleutelbestand.",
}


class RecipeV2Error(ValueError):
    """A recipe that breaks the schema or the forbidden list (the message is Dutch and says which rule)."""


def _roles() -> tuple[tuple[str, ...], frozenset[str]]:
    try:
        from . import roles
        return tuple(roles.ROLES), frozenset(roles.CRITICAL_ROLES)
    except ImportError:
        return _FALLBACK_ROLES, _FALLBACK_CRITICAL


def _fail(msg: str) -> None:
    raise RecipeV2Error(msg)


def _need(cond: Any, msg: str) -> None:
    if not cond:
        _fail(msg)


def _text(d: dict, key: str, where: str, *, optional: bool = False) -> str | None:
    v = d.get(key)
    if v is None and optional:
        return None
    _need(isinstance(v, str) and v.strip(), f"{where}: {key} ontbreekt of is leeg")
    return v


def _hex_id(v: Any, where: str, *, nullable: bool = True) -> int | None:
    """'0x....' string -> int; None allowed (unknown id)."""
    if v is None:
        _need(nullable, f"{where}: id mag niet leeg zijn")
        return None
    _need(isinstance(v, str) and _HEX_ID.match(v), f"{where}: id moet een tekst '0x....' zijn (kreeg {v!r})")
    return int(v, 16)


def _data_ref(v: Any, where: str, params: set[str]) -> None:
    if v in (None, ""):
        return
    _need(isinstance(v, str), f"{where}: data moet tekst zijn")
    if v.startswith("param:"):
        _need(v[6:] in params, f"{where}: onbekende parameter {v[6:]!r}")
    else:
        _need(_HEX_DATA.match(v) is not None, f"{where}: data moet hex zijn of 'param:<naam>' (kreeg {v!r})")


def _positive(v: Any, where: str, maximum: float | None = None) -> float:
    _need(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0, f"{where}: moet een positief getal zijn")
    if maximum is not None:
        _need(v <= maximum, f"{where}: te hoog (max {maximum})")
    return float(v)


def _check_sources(item: dict, source: str) -> None:
    srcs = item["sources"]
    _need(isinstance(srcs, list) and srcs and all(isinstance(s, str) and s for s in srcs),
          "sources moet een lijst met teksten zijn (niet leeg)")
    for s in srcs:
        if s.startswith("repo:"):
            rel = s[5:].split("#", 1)[0]
            p = (REPO_ROOT / rel).resolve()
            _need(rel and p.is_file() and REPO_ROOT in p.parents, f"bron {s!r}: het bestand bestaat niet in de AutoCAN-map")
        elif s.startswith("https://") or (source == "eigen" and s.startswith("eigen:")):
            _need(len(s) > 8, f"bron {s!r} is leeg")
        else:
            _fail(f"bron {s!r} moet beginnen met 'repo:' of 'https://'")
    if item["confidence"] == "bevestigd":
        _need(any(s.startswith("repo:") for s in srcs), "confidence 'bevestigd' vraagt een 'repo:'-bron die bestaat")


def _check_params(item: dict) -> set[str]:
    names: set[str] = set()
    _need(isinstance(item["params"], list), "params moet een lijst zijn")
    for p in item["params"]:
        _need(isinstance(p, dict), "parameter moet een object zijn")
        name = p.get("name")
        _need(isinstance(name, str) and _PARAM.match(name), f"parameternaam ongeldig: {name!r}")
        _need(name not in names, f"parameter {name} komt dubbel voor")
        _text(p, "label_nl", f"parameter {name}")
        _need(p.get("type") in PARAM_TYPES, f"parameter {name}: type moet {PARAM_TYPES} zijn")
        if p["type"] == "hex":
            try:
                re.compile(str(p.get("pattern", "")))
            except re.error:
                _fail(f"parameter {name}: pattern is geen geldige uitdrukking")
            _need(p.get("pattern"), f"parameter {name}: pattern ontbreekt")
        elif p["type"] == "int":
            _need(all(isinstance(p.get(k), int) for k in ("min", "max")) and p["min"] <= p["max"],
                  f"parameter {name}: min en max (gehele getallen) ontbreken")
        else:
            _need(isinstance(p.get("choices"), list) and p["choices"], f"parameter {name}: choices ontbreekt")
        names.add(name)
    return names


def _check_step(step: dict, item: dict, params: set[str], null_ids: list[str]) -> None:
    sid = step.get("id")
    _need(isinstance(sid, str) and _STEP_ID.match(sid), f"stap-id ongeldig: {sid!r}")
    where = f"stap {sid}"
    typ = step.get("type")
    _need(typ in STEP_TYPES, f"{where}: onbekend staptype {typ!r}")
    if typ == "ask":
        _text(step, "text_nl", where)
    elif typ == "session":
        _need(step.get("session") in (1, 3), f"{where}: session moet 1 of 3 zijn")
    elif typ in ("routine", "poll"):
        if typ == "routine":
            _need(step.get("op") in ROUTINE_OPS, f"{where}: op moet start, stop of result zijn")
            _data_ref(step.get("data", ""), where, params)
            _need(step.get("expect") is None or _HEX_DATA.match(str(step["expect"])), f"{where}: expect moet hex zijn")
            _positive(step.get("timeout_s"), f"{where}: timeout_s", 60)
        else:
            _need(step.get("routine") == "result", f"{where}: poll.routine moet 'result' zijn")
            _need(step.get("until_hex") is None or _HEX_DATA.match(str(step["until_hex"])), f"{where}: until_hex moet hex zijn")
            _positive(step.get("every_s"), f"{where}: every_s", 30)
            _positive(step.get("max_s"), f"{where}: max_s", item["max_seconds"])
        if _hex_id(step.get("rid"), f"{where} rid") is None:
            null_ids.append(f"{sid}.rid")
        if typ == "poll" and step.get("until_hex") is None:
            null_ids.append(f"{sid}.until_hex")
        if typ == "routine" and step.get("op") == "result" and step.get("expect") is None:
            null_ids.append(f"{sid}.expect")
    elif typ == "io":
        _need(step.get("control") in IO_CONTROLS, f"{where}: control moet {tuple(IO_CONTROLS)} zijn")
        _need(item["kind"] == "actuator" or step["control"] == "return_control",
              f"{where}: IO-sturing hoort bij een actuatortest")
        if _hex_id(step.get("did"), f"{where} did") is None:
            null_ids.append(f"{sid}.did")
        _data_ref(step.get("state", ""), where, params)
        _need(step.get("hold_s") is None or 0 < step["hold_s"] <= MAX_IO_STEP_S,
              f"{where}: hold_s moet tussen 0 en {MAX_IO_STEP_S} s liggen")
        if step["control"] in ("freeze", "short_term_adjust"):
            _need("state" in step and step["state"] != "", f"{where}: state ontbreekt")
            if step["state"] is None:
                null_ids.append(f"{sid}.state")
    elif typ == "write":
        _need(item["kind"] == "service", f"{where}: schrijven mag alleen in een servicerecept")
        _need(step.get("backup") is True, f"{where}: een schrijfstap vraagt backup: true")
        if _hex_id(step.get("did"), f"{where} did") is None:
            null_ids.append(f"{sid}.did")
        _need(step.get("data") not in (None, ""), f"{where}: data ontbreekt")
        _data_ref(step["data"], where, params)
    elif typ == "wait":
        _positive(step.get("seconds"), f"{where}: seconds", 60)
    elif typ == "reset":
        _need(step.get("reset") == 1, f"{where}: alleen reset 1 (11 01) is toegestaan")
    elif typ == "security":
        lvl = step.get("level")
        _need(isinstance(lvl, int) and lvl % 2 == 1 and 1 <= lvl <= 0x41, f"{where}: level moet oneven zijn (bijv. 1)")
        _need(item["security"].get("level") == lvl and item["security"].get("needs_key_file") is True,
              f"{where}: security.level en needs_key_file moeten bij deze stap passen")


def _check_verify(v: dict, params: set[str], null_ids: list[str], idx: int) -> None:
    where = f"controle {idx + 1}"
    typ = v.get("type")
    _need(typ in VERIFY_TYPES, f"{where}: onbekend type {typ!r}")
    _text(v, "text_nl", where) if typ != "dtc_absent" else None
    if typ == "read_did":
        if _hex_id(v.get("did"), f"{where} did") is None:
            null_ids.append(f"verify{idx}.did")
        if v.get("expect") is None:
            null_ids.append(f"verify{idx}.expect")
        else:
            _data_ref(v["expect"], where, params)
    elif typ == "routine_result":
        if _hex_id(v.get("rid"), f"{where} rid") is None:
            null_ids.append(f"verify{idx}.rid")
        if v.get("expect") is None:
            null_ids.append(f"verify{idx}.expect")
        else:
            _need(_HEX_DATA.match(str(v["expect"])), f"{where}: expect moet hex zijn")
    else:
        _need(isinstance(v.get("codes"), list), f"{where}: codes moet een lijst zijn")


def validate_recipe(item: dict, *, source: str) -> dict:
    """Return a normalized copy of `item` or raise RecipeV2Error. `source` is 'bundled' or 'eigen'."""
    _need(source in ("bundled", "eigen"), "source moet 'bundled' of 'eigen' zijn")
    _need(isinstance(item, dict), "recept moet een object zijn")
    for k in _REQUIRED:
        _need(k in item, f"veld {k!r} ontbreekt")
    r = copy.deepcopy(item)
    _need(isinstance(r["id"], str) and _ID.match(r["id"]), f"id {r['id']!r} moet ^[a-z0-9_]{{3,60}}$ zijn")
    where = f"recept {r['id']}"
    _need(r["kind"] in KINDS, f"{where}: kind moet {KINDS} zijn")
    _need(r["category"] in CATEGORIES, f"{where}: onbekende categorie {r['category']!r}")
    for k in ("name_nl", "what_nl", "explain_nl", "platform"):
        _text(r, k, where)
    _need(all(isinstance(r[k], list) and all(isinstance(x, str) for x in r[k]) for k in ("makes", "models")),
          f"{where}: makes en models moeten lijsten met tekst zijn")
    _need(isinstance(r["sim_only"], bool), f"{where}: sim_only moet true of false zijn")
    _need(r["status"] in STATUSES, f"{where}: status moet {STATUSES} zijn")
    _need(r["risk"] in RISKS, f"{where}: risk moet {RISKS} zijn")
    _need(r["confidence"] in CONFIDENCES, f"{where}: confidence moet {CONFIDENCES} zijn")
    _need((r["confidence"] == "eigen") == (source == "eigen"),
          f"{where}: confidence 'eigen' hoort alleen bij een eigen recept (en een eigen recept is altijd 'eigen')")
    _need(all(isinstance(r[k], list) for k in ("warnings_nl", "target_board_nl")),
          f"{where}: warnings_nl en target_board_nl moeten lijsten zijn")
    _check_sources(r, source)
    # module + critical
    m = r["module"]
    _need(isinstance(m, dict), f"{where}: module moet een object zijn")
    roles, critical_roles = _roles()
    _need(m.get("role") in roles, f"{where}: module.role {m.get('role')!r} is onbekend")
    _need(isinstance(m.get("names"), list) and m["names"] and all(isinstance(n, str) for n in m["names"]),
          f"{where}: module.names ontbreekt")
    for k in ("tx_id", "rx_id"):
        _need(m.get(k) is None or (isinstance(m[k], int) and not isinstance(m[k], bool)), f"{where}: module.{k} moet een getal of null zijn")
    _need(isinstance(r["critical"], bool) and r["critical"] == (m["role"] in critical_roles),
          f"{where}: critical klopt niet met de rol {m['role']!r}")
    # security / preconditions / time
    sec = r["security"]
    _need(isinstance(sec, dict) and isinstance(sec.get("needs_key_file"), bool), f"{where}: security ongeldig")
    _need(sec.get("level") is None or (isinstance(sec["level"], int) and sec["level"] % 2 == 1), f"{where}: security.level moet oneven zijn")
    _need((sec.get("level") is not None) == sec["needs_key_file"], f"{where}: security.level en needs_key_file horen bij elkaar")
    _need(r["session"] in (1, 3), f"{where}: session moet 1 of 3 zijn")
    pre = r["preconditions"]
    _need(isinstance(pre, dict), f"{where}: preconditions ongeldig")
    _need(pre.get("speed_zero") is True and pre.get("wired") is True and pre.get("estop_off") is True,
          f"{where}: stilstand, kabel en noodstop-uit zijn altijd verplicht (preconditions mag niet soepeler)")
    _need(pre.get("engine") in ENGINE_STATES, f"{where}: preconditions.engine moet {ENGINE_STATES} zijn")
    _need(isinstance(pre.get("battery_min_v"), (int, float)) and pre["battery_min_v"] >= 12.0, f"{where}: accu minimaal 12,0 V")
    _need(isinstance(pre.get("extra_nl", []), list), f"{where}: preconditions.extra_nl moet een lijst zijn")
    ms = r["max_seconds"]
    _need(isinstance(ms, int) and not isinstance(ms, bool) and ms > 0, f"{where}: max_seconds moet een positief geheel getal zijn")
    if r["kind"] == "actuator":
        _need(ms <= MAX_ACTUATOR_S, f"{where}: een actuatortest duurt maximaal {MAX_ACTUATOR_S} s")
    else:
        _need(ms <= MAX_SERVICE_S, f"{where}: een servicefunctie duurt maximaal {MAX_SERVICE_S} s")
        _need(ms <= LONG_SERVICE_FROM_S or r["category"] in LONG_SERVICE_CATEGORIES,
              f"{where}: boven {LONG_SERVICE_FROM_S} s alleen voor roetfilter/ADAS")
    # params, steps, verify, on_stop
    params = _check_params(r)
    _need(isinstance(r["steps"], list) and r["steps"], f"{where}: steps ontbreekt")
    null_ids: list[str] = []
    seen: set[str] = set()
    for st in r["steps"]:
        _need(isinstance(st, dict), f"{where}: stap moet een object zijn")
        _check_step(st, r, params, null_ids)
        _need(st["id"] not in seen, f"{where}: stap-id {st['id']} komt dubbel voor")
        seen.add(st["id"])
    has_sec = any(s["type"] == "security" for s in r["steps"])
    _need(has_sec == (sec.get("level") is not None), f"{where}: een security-stap hoort bij security.level (en andersom)")
    _need(isinstance(r["verify"], list) and r["verify"], f"{where}: verify ontbreekt (elke run eindigt met een controle)")
    for i, v in enumerate(r["verify"]):
        _need(isinstance(v, dict), f"{where}: controle moet een object zijn")
        _check_verify(v, params, null_ids, i)
    _need(isinstance(r["on_stop"], list), f"{where}: on_stop moet een lijst zijn")
    for i, o in enumerate(r["on_stop"]):
        _need(isinstance(o, dict) and o.get("type") == "routine" and o.get("op") == "stop",
              f"{where}: on_stop mag alleen routine-stop bevatten (terugzetten doet de motor zelf)")
        if _hex_id(o.get("rid"), f"{where} on_stop rid") is None:
            null_ids.append(f"on_stop{i}.rid")
    for s in r["steps"]:
        if s["type"] == "io" and s.get("hold_s") is not None:
            _need(s["hold_s"] <= ms, f"{where}: hold_s langer dan max_seconds")
    # ids vs status
    if r["status"] == "klaar":
        _need(not null_ids, f"{where}: status 'klaar' maar er ontbreken nummers: {', '.join(null_ids)}")
    else:
        _text(r, "learn_hint_nl", where)
    if r["confidence"] == "bevestigd":
        _need(r["status"] == "klaar", f"{where}: 'bevestigd' vraagt status 'klaar'")
    # forbidden list (package a)
    try:
        from . import forbidden
    except ImportError as e:
        _fail(f"{where}: verbodenlijst (autocan.service.forbidden) niet beschikbaar ({e}); fail closed")
    problems = forbidden.recipe_problems(r, learned=(source == "eigen"))
    _need(not problems, f"{where}: " + "; ".join(problems))
    # normalize
    r["source"] = source
    for st in r["steps"]:
        if "did" in st:
            st["_did"] = _hex_id(st["did"], "did")
        if "rid" in st:
            st["_rid"] = _hex_id(st["rid"], "rid")
    for v in r["verify"]:
        if "did" in v:
            v["_did"] = _hex_id(v["did"], "did")
        if "rid" in v:
            v["_rid"] = _hex_id(v["rid"], "rid")
    for o in r["on_stop"]:
        o["_rid"] = _hex_id(o.get("rid"), "rid")
    r["_null_ids"] = null_ids
    r.setdefault("confidence_nl", CONFIDENCE_NL[r["confidence"]])
    return r


def _load_dir(directory: Path) -> tuple[list[dict], list[tuple[str, str]]]:
    out: list[dict] = []
    errors: list[tuple[str, str]] = []
    ids: set[str] = set()
    for f in sorted(directory.glob("*.json")):
        try:
            doc = safe_loads(f.read_text(encoding="utf-8"))
            _need(isinstance(doc, dict) and doc.get("schema") == SCHEMA and isinstance(doc.get("items"), list),
                  f"{f.name}: verwacht schema {SCHEMA} met een lijst 'items'")
        except (OSError, ValueError) as e:
            log.warning("recepten: %s niet geladen: %s", f.name, e)
            errors.append((f.name, str(e)))
            continue
        for raw in doc["items"]:
            rid = raw.get("id", "?") if isinstance(raw, dict) else "?"
            try:
                item = validate_recipe(raw, source="bundled")
                _need(item["id"] not in ids, f"id {item['id']} komt dubbel voor")
            except RecipeV2Error as e:
                log.warning("recept %s uit %s geweigerd: %s", rid, f.name, e)
                errors.append((str(rid), str(e)))
                continue
            ids.add(item["id"])
            item["group"] = doc.get("group", f.stem)
            out.append(item)
    return out, errors


def load_bundled_report(directory: Path | None = None) -> tuple[list[dict], list[tuple[str, str]]]:
    """(valid items, [(id, reason)] of dropped items). `load_bundled()` is the same without the report."""
    return _load_dir(directory or RECIPE_DIR)


def load_bundled() -> list[dict]:
    return load_bundled_report()[0]


def _step_text(st: dict) -> str:
    return st.get("text_nl") or _STEP_TEXT[st["type"]]


def recipe_public(item: dict) -> dict:
    """The API shape (RecipePublic). No internal fields, no ids the person did not ask for beyond module tx_id."""
    why: list[str] = []
    if item["status"] != "klaar":
        why.append("De nummers voor jouw auto zijn nog niet bekend. Laat een garage het één keer doen terwijl AutoCAN "
                   "meeluistert (Leren). Lukt dat, dan kan AutoCAN het daarna zelf.")
    pub = {
        "id": item["id"], "kind": item["kind"], "category": item["category"], "name_nl": item["name_nl"], "makes": list(item["makes"]),
        "what_nl": item["what_nl"], "explain_nl": item["explain_nl"],
        "module": {"role": item["module"]["role"], "names": list(item["module"]["names"]),
                   "tx_id": item["module"].get("tx_id")},
        "critical": item["critical"], "confidence": item["confidence"],
        "confidence_nl": item.get("confidence_nl") or CONFIDENCE_NL[item["confidence"]],
        "sources": list(item["sources"]),
        "security": {"level": item["security"].get("level"), "needs_key_file": item["security"]["needs_key_file"]},
        "preconditions": copy.deepcopy(item["preconditions"]), "max_seconds": item["max_seconds"],
        "params": copy.deepcopy(item["params"]),
        "steps": [{"id": s["id"], "type": s["type"], "text_nl": _step_text(s)} for s in item["steps"]],
        "verify": [{"type": v["type"], "text_nl": v.get("text_nl") or "Controle achteraf."} for v in item["verify"]],
        "target_board_nl": list(item["target_board_nl"]), "learn_hint_nl": item.get("learn_hint_nl"),
        "status": item["status"], "risk": item["risk"], "warnings_nl": list(item["warnings_nl"]),
        "source": item.get("source", "bundled"), "sim_only": item["sim_only"],
        "runnable": item["status"] == "klaar", "why_not_nl": why,
    }
    if "tested_by_owner" in item:
        pub["tested_by_owner"] = bool(item["tested_by_owner"])
    return pub
