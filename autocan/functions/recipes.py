"""Recipe files (recipes/*.json): loading, validation, make/model matching, merge with the Giulia catalog.

The recipes hold only what docs/research/features.md (and the pages opened while writing it) state. Every item carries
its sources, a confidence level, the car/year it was reported for, the hardware needed, the risk and whether it touches
safety. The loader refuses an item that lacks any of that: an unsourced recipe never reaches the UI.

The proxi bytes of the Giulia catalog (kb/coding_giulia.py, owner's notes) stay in that file; they are merged in here
so there is one list for the person, but the single source of truth for those bytes remains the catalog.
"""
from __future__ import annotations

import copy
import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from ..safejson import loads as safe_loads
from .. import ownfiles
from ..kb import coding_giulia as giulia_cat

log = logging.getLogger("autocan.functions.recipes")

RECIPE_DIR = Path(__file__).resolve().parent / "recipes"
KB_DATA = RECIPE_DIR.parent.parent / "kb" / "data"
CONFIDENCE = ("fabrikant", "meerdere_bronnen", "een_bron", "onbevestigd")
CONFIDENCE_LABEL_NL = {"fabrikant": "Fabrikant of handleiding", "meerdere_bronnen": "Meerdere bronnen",
                       "een_bron": "Eén bron", "onbevestigd": "Niet bevestigd"}
RISK = ("laag", "middel", "hoog")
APPLY_MODES = ("autocan_catalog", "autocan_bits", "tool", "none")
CATEGORIES = ("comfort", "verlichting", "spiegels", "rijden", "rijhulp", "veiligheid", "info", "methode")
CATALOG_MODELS = ["giulia", "stelvio"]
# Optional recipe field `head_unit_family` (v4): which infotainment generation a recipe was reported for, so the UI does not show
# a route that belongs to another generation. Value on a recipe: one token or a list of tokens; normalized to a sorted list ([] = generic).
# "uconnect_onbekend" / "onbekend" say honestly that the generation of the car is not confirmed; they never imply a match.
HEAD_UNIT_FAMILIES = ("uconnect_5", "uconnect_7", "uconnect_8_4", "uconnect_8_8", "uconnect_onbekend",
                      "mib2", "mib3", "nbt", "evo", "mgu", "ntg5", "ntg6", "onbekend")
HEAD_UNIT_LABEL_NL = {"uconnect_5": "Uconnect 5", "uconnect_7": "Uconnect 7", "uconnect_8_4": "Uconnect 8.4",
                      "uconnect_8_8": "Uconnect 8.8", "uconnect_onbekend": "Uconnect (generatie onbekend)",
                      "mib2": "MIB2", "mib3": "MIB3", "nbt": "BMW NBT", "evo": "BMW EVO", "mgu": "BMW MGU",
                      "ntg5": "Mercedes NTG5", "ntg6": "Mercedes NTG6", "onbekend": "Onbekende hoofdeenheid"}

_REQUIRED = ("id", "name_nl", "what_nl", "category", "makes", "models", "reported_for", "confidence", "confidence_nl",
             "sources", "hardware_needed", "tool", "risk", "safety_relevant", "apply_mode", "steps_nl")
_URL = re.compile(r"^https://[^\s]+$")
_ID = re.compile(r"^[a-z0-9_]{3,60}$")


class RecipeError(ValueError):
    pass


# ---- make / model matching -----------------------------------------------------------------------------
MAKE_ALIASES: dict[str, str] = {
    "alfa romeo": "alfa_romeo", "alfa": "alfa_romeo", "fiat": "fiat", "jeep": "jeep", "ram": "ram", "dodge": "dodge",
    "chrysler": "chrysler", "volkswagen": "volkswagen", "vw": "volkswagen", "audi": "audi", "skoda": "skoda",
    "seat": "seat", "cupra": "cupra", "bmw": "bmw", "mini": "mini", "mercedes": "mercedes", "ford": "ford",
    "toyota": "toyota", "lexus": "lexus", "hyundai": "hyundai", "kia": "kia", "renault": "renault", "dacia": "dacia",
    "peugeot": "peugeot", "citroen": "citroen", "volvo": "volvo", "tesla": "tesla",
}
_ALIAS_RE = re.compile(r"\b(" + "|".join(sorted((re.escape(a) for a in MAKE_ALIASES), key=len, reverse=True)) + r")\b")


def _plain(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# Words that make a manufacturer string a different product than the passenger car (trucks, motorcycles, joint-venture badges).
_NOT_A_CAR_WORDS = frozenset({"trucks", "truck", "motorrad", "motorfiets", "motorfietsen", "motorcycle", "motorcycles", "motorbike",
                              "fuso", "samsung", "yueda", "gac", "changan", "dongfeng"})


def normalize_makes(text: Any) -> list[str]:
    """All canonical makes named in a manufacturer string ("Chrysler / Jeep / Dodge" gives three). Unknown gives [].
    A string that is a truck, a motorcycle or a badge of two makes together ("GAC Toyota", "Renault Samsung") gives []."""
    seen: list[str] = []
    for segment in str(text or "").split("/"):
        plain = _plain(segment)
        words = set(plain.split())
        if (_NOT_A_CAR_WORDS - ({"truck", "trucks"} if "ram" in words else set())) & words:     # "Ram Trucks" is Ram's own name
            return []
        found = {MAKE_ALIASES[m] for m in _ALIAS_RE.findall(plain)}
        if len(found) >= 2:
            return []
        seen.extend(k for k in found if k not in seen)
    return seen


def model_level(item_models: Iterable[str], car_model: Any) -> str:
    """"merk_algemeen" (recipe is for the whole make), "dit_model", "ander_model" or "model_onbekend"."""
    models = [_plain(m) for m in item_models]
    if not models:
        return "merk_algemeen"
    car = _plain(car_model)
    if not car:
        return "model_onbekend"
    words = car.split()
    for m in models:
        if m and (m in words or m in car.replace(" ", "")):
            return "dit_model"
    return "ander_model"


# ---- fields (proxi bytes) --------------------------------------------------------------------------------
def _hex(v: Any, where: str) -> int:
    try:
        n = int(str(v), 16)
    except (TypeError, ValueError) as e:
        raise RecipeError(f"{where}: '{v}' is geen hex-waarde") from e
    if not 0 <= n <= 0xFF:
        raise RecipeError(f"{where}: {v} ligt buiten 00-FF")
    return n


def _norm_field(f: dict, where: str) -> dict:
    byte = f.get("byte")
    if isinstance(byte, bool) or not isinstance(byte, int) or not 0 <= byte <= 4095:
        raise RecipeError(f"{where}: ongeldig bytenummer")
    mask = _hex(f["mask"], where) if f.get("mask") is not None else 0xFF
    values = {_hex(k, where): str(v) for k, v in (f.get("values") or {}).items()}
    on = [_hex(f["aan"], where)] if f.get("aan") is not None else [_hex(x, where) for x in f.get("aan_values") or []]
    off = [_hex(f["uit"], where)] if f.get("uit") is not None else [_hex(x, where) for x in f.get("uit_values") or []]
    if any(v & ~mask for v in (*on, *off, *values)):
        raise RecipeError(f"{where}: een waarde heeft bits buiten het masker {mask:02X}")
    return {"byte": byte, "mask": mask, "on": on, "off": off, "values": values, "label_nl": str(f.get("label_nl") or "")}


def field_json(f: dict) -> dict:
    return {"byte": f["byte"], "mask": f"{f['mask']:02x}", "on": [f"{v:02x}" for v in f["on"]],
            "off": [f"{v:02x}" for v in f["off"]], "values": {f"{k:02x}": v for k, v in f["values"].items()},
            "label_nl": f["label_nl"]}


# ---- validation --------------------------------------------------------------------------------------------
def normalize_item(raw: Any, origin: str) -> dict:
    """Validate and complete one recipe item. Raises RecipeError with a plain reason."""
    if not isinstance(raw, dict):
        raise RecipeError(f"{origin}: item is geen object")
    item = copy.deepcopy(raw)
    rid = item.get("id")
    where = f"{origin} [{rid}]"
    for k in _REQUIRED:
        if k not in item:
            raise RecipeError(f"{where}: veld '{k}' ontbreekt")
    if not isinstance(rid, str) or not _ID.match(rid):
        raise RecipeError(f"{where}: ongeldige id")
    for k in ("name_nl", "what_nl", "reported_for", "confidence_nl", "hardware_needed", "tool"):
        if not isinstance(item[k], str) or not item[k].strip():
            raise RecipeError(f"{where}: '{k}' moet tekst zijn")
    if item["category"] not in CATEGORIES:
        raise RecipeError(f"{where}: onbekende categorie")
    if item["confidence"] not in CONFIDENCE:
        raise RecipeError(f"{where}: onbekend vertrouwen")
    if item["risk"] not in RISK:
        raise RecipeError(f"{where}: onbekend risico")
    if item["apply_mode"] not in APPLY_MODES:
        raise RecipeError(f"{where}: onbekende apply_mode")
    if not isinstance(item["safety_relevant"], bool):
        raise RecipeError(f"{where}: safety_relevant moet true of false zijn")
    if not isinstance(item["makes"], list) or not item["makes"] or not all(m in MAKE_ALIASES.values() for m in item["makes"]):
        raise RecipeError(f"{where}: 'makes' moet bekende merken bevatten")
    if not isinstance(item["models"], list) or not all(isinstance(m, str) for m in item["models"]):
        raise RecipeError(f"{where}: 'models' moet een lijst tekst zijn")
    srcs = item["sources"]
    if not isinstance(srcs, list) or not all(isinstance(s, str) and _URL.match(s) for s in srcs):
        raise RecipeError(f"{where}: 'sources' moet een lijst https-adressen zijn")
    if not srcs and not str(item.get("source_note_nl") or "").strip():
        raise RecipeError(f"{where}: zonder bron-adres is 'source_note_nl' verplicht")
    if not isinstance(item["steps_nl"], list) or not all(isinstance(s, str) for s in item["steps_nl"]):
        raise RecipeError(f"{where}: 'steps_nl' moet een lijst tekst zijn")
    # AutoCAN's own writer handles catalog bytes and exact recipes (autocan_bits); safety items additionally need a human's extra confirmation (manager.plan)
    item["fields"] = [_norm_field(f, where) for f in item.get("fields") or []]
    item["requires_alignment"] = item.get("requires_alignment")
    item["reading_only"] = bool(item.get("reading_only"))
    item["warnings_nl"] = [str(w) for w in item.get("warnings_nl") or []]
    item["safety_note_nl"] = str(item.get("safety_note_nl") or "")
    item["source_note_nl"] = str(item.get("source_note_nl") or "")
    item["check_nl"] = str(item.get("check_nl") or "")          # how the owner can see whether it is on now (menu or behaviour); empty when unknown
    item["head_unit_family"] = _norm_head_unit(item.get("head_unit_family"), where)
    item["autocan_key"] = item.get("autocan_key")
    if item["apply_mode"] == "autocan_catalog" and not item["autocan_key"]:
        raise RecipeError(f"{where}: apply_mode autocan_catalog vraagt een catalogus-sleutel")
    if item["apply_mode"] == "autocan_bits":
        _check_bits_recipe(item, where)
    item["why_not_autocan_nl"] = str(item.get("why_not_autocan_nl") or "")
    return item


def _norm_head_unit(value: Any, where: str) -> list[str]:
    """Optional `head_unit_family`: absent/null/[] = generic recipe; otherwise one or more known family tokens."""
    if value is None:
        return []
    tokens = [value] if isinstance(value, str) else value
    if not isinstance(tokens, list) or not all(isinstance(t, str) for t in tokens):
        raise RecipeError(f"{where}: 'head_unit_family' moet een tekst of een lijst teksten zijn")
    bad = [t for t in tokens if t not in HEAD_UNIT_FAMILIES]
    if bad:
        raise RecipeError(f"{where}: onbekende hoofdeenheid-familie {bad[0]!r}")
    return sorted(set(tokens))


def matches_head_unit(item: dict, family: str | None) -> bool:
    """Should a recipe be shown for a car whose head unit family is `family` (None = not known)?
    A generic recipe (no family) always matches. An unknown car family never hides a recipe, but a recipe for a known family is
    hidden for a car with another known family. Tokens ending in 'onbekend' never exclude."""
    fams = item.get("head_unit_family") or []
    if not fams or not family or family in ("onbekend", "uconnect_onbekend"):
        return True
    return family in fams or any(f in ("onbekend", "uconnect_onbekend") for f in fams)


def _check_bits_recipe(item: dict, where: str) -> None:
    """AutoCAN only writes a recipe when the source gives exact values: one field, one byte, one on-value and one off-value
    inside the mask. Anything vaguer stays 'tool' (explanation only)."""
    if item["reading_only"]:
        raise RecipeError(f"{where}: apply_mode autocan_bits kan niet samen met reading_only")
    if len(item["fields"]) != 1:
        raise RecipeError(f"{where}: apply_mode autocan_bits vraagt precies één byte (één wijziging per plan)")
    f = item["fields"][0]
    if len(f["on"]) != 1 or len(f["off"]) != 1 or f["on"][0] == f["off"][0] or not f["mask"]:
        raise RecipeError(f"{where}: apply_mode autocan_bits vraagt exact één aan-waarde en één uit-waarde")
    if f["byte"] in giulia_cat.FORBIDDEN_BYTES or f["byte"] in giulia_cat.BY_BYTE:
        raise RecipeError(f"{where}: byte {f['byte']} hoort bij de catalogus of is verboden: geen apply_mode autocan_bits")
    if item["requires_alignment"] is not True:
        raise RecipeError(f"{where}: apply_mode autocan_bits vraagt requires_alignment true (de uitlijning doet AutoCAN niet)")


def _catalog_items(meta: dict) -> list[dict]:
    """The Giulia catalog as recipe items. Bytes, masks, values, risk and notes come straight from the catalog."""
    out = []
    for fn in giulia_cat.CATALOG:
        m = meta.get(fn.key)
        if m is None:
            raise RecipeError(f"catalogus-item '{fn.key}' heeft geen bron-gegevens in alfa_romeo.json (catalog_meta)")
        if fn.mask is not None:
            field = {"byte": fn.byte, "mask": f"{fn.mask:02x}", "aan": f"{fn.mask:02x}", "uit": "00",
                     "label_nl": f"bits {', '.join(str(b) for b in range(8) if fn.mask & (1 << b))} op 1 = aan"}
        else:
            field = {"byte": fn.byte, "values": {f"{k:02x}": v for k, v in fn.values.items()},
                     "aan_values": [f"{k:02x}" for k in (0xCC, 0xEC)], "uit_values": ["ac"],
                     "label_nl": "hele byte: AC = fabriek, CC = race met weergave, EC = race zonder weergave"}
        steps: list[str] = []
        item = {
            "id": f"alfa_{fn.key}", "name_nl": fn.name_nl, "what_nl": fn.effect_nl, "category": m["category"],
            "makes": ["alfa_romeo"], "models": list(CATALOG_MODELS), "reported_for": m["reported_for"],
            "confidence": m["confidence"], "confidence_nl": m["confidence_nl"], "sources": list(m["sources"]),
            "source_note_nl": m.get("source_note_nl", ""), "hardware_needed": m["hardware_needed"],
            "tool": ("AutoCAN (schrijft met back-up, daarna afstemmen)" if m["apply_mode"].startswith("autocan") else "AutoCAN kan dit nog niet"),
            "risk": fn.risk, "safety_relevant": m["safety_relevant"], "apply_mode": m["apply_mode"],
            "requires_alignment": m["requires_alignment"], "fields": [field], "steps_nl": steps,
            "warnings_nl": [*fn.prerequisites_nl, *fn.notes_nl],
            "safety_note_nl": ("Dit raakt de rijhulpsystemen of de rij-eigenschappen van de auto." if m["safety_relevant"] else ""),
            "autocan_key": fn.key if m["apply_mode"] == "autocan_catalog" else None,
            "reading_only": False,
            "refusal_nl": fn.refusal_nl,
        }
        out.append(normalize_item(item, "kb/coding_giulia.py"))
        out[-1]["refusal_nl"] = fn.refusal_nl
        out[-1]["catalog_key"] = fn.key
    return out


def _reading(r: Any, where: str) -> dict:
    """What one setting in the block means: only to explain a read-out. Nothing here can be written."""
    try:
        byte, mask = r["byte"], int(r["mask"], 16)
        values = {int(k, 16): str(v) for k, v in r["values"].items()}
        good = (isinstance(byte, int) and not isinstance(byte, bool) and 1 <= byte <= 255 and 1 <= mask <= 0xFF and r["name_nl"] and values
                and all(v & ~mask == 0 for v in values) and r["confidence"] in CONFIDENCE and _URL.match(str(r["source"])))
    except (KeyError, TypeError, ValueError, AttributeError):
        good = False
    if not good:
        raise RecipeError(f"{where}: ongeldige byte_reading {r!r}")
    return {"byte": byte, "mask": mask, "name_nl": str(r["name_nl"]), "values": values, "confidence": r["confidence"], "source": r["source"],
            "note_nl": str(r.get("note_nl") or "")}


def _own_readings(group: str) -> dict:
    """What bytes mean, from the person's own folder (ownfiles): text only. Recipes never come from there, they go through the import with its checks."""
    f = ownfiles.path(KB_DATA / f"readings_{group}.json")
    try:
        d = safe_loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        return {k: d[k] for k in ("byte_hints", "byte_readings") if isinstance(d.get(k), list)}
    except (OSError, ValueError, AttributeError):
        log.exception("eigen uitleg bij %s niet leesbaar", group)
        return {}


def load_group(path: Path) -> dict:
    """One recipe file. Raises RecipeError."""
    try:
        data = safe_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RecipeError(f"{path.name}: niet leesbaar ({e})") from e
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("items"), list):
        raise RecipeError(f"{path.name}: onbekend formaat")
    group = {"group": str(data.get("group") or path.stem), "label": str(data.get("label") or path.stem),
             "hardware_nl": str(data.get("hardware_nl") or ""),
             "byte_hints": [], "byte_readings": [], "items": []}
    data = {**data, **_own_readings(group["group"])}
    for h in data.get("byte_hints") or []:
        if isinstance(h, dict) and isinstance(h.get("byte"), int) and h.get("topic_nl") and _URL.match(str(h.get("source"))):
            group["byte_hints"].append({"byte": h["byte"], "topic_nl": str(h["topic_nl"]), "source": h["source"]})
        else:
            raise RecipeError(f"{path.name}: ongeldige byte_hint {h!r}")
    group["byte_readings"] = [_reading(r, path.name) for r in data.get("byte_readings") or []]
    items = [normalize_item(i, path.name) for i in data["items"]]
    if "catalog_meta" in data:
        items = _catalog_items(data["catalog_meta"]) + items
    group["items"] = items
    return group


def load_all(directory: Path | None = None) -> dict:
    """{groups: [...], items: {id: item}, errors: [str]}. A broken file is skipped and reported, never fatal."""
    d = Path(directory) if directory is not None else RECIPE_DIR
    groups: list[dict] = []
    items: dict[str, dict] = {}
    errors: list[str] = []
    for path in sorted(d.glob("*.json")):
        try:
            g = load_group(path)
        except RecipeError as e:
            log.error("recept-bestand overgeslagen: %s", e)
            errors.append(str(e))
            continue
        ok_items = []
        for it in g["items"]:
            if it["id"] in items:
                errors.append(f"{path.name}: dubbele id {it['id']}")
                continue
            it["group"] = g["group"]
            items[it["id"]] = it
            ok_items.append(it)
        g["items"] = ok_items
        groups.append(g)
    return {"groups": groups, "items": items, "errors": errors}
