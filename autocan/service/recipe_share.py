"""Sharing owner recipes (docs/V7.md policy): export a selection to one `.autocan-recipes.json` pack and import such a pack.

JSON only, size limited, no code is ever executed. An import goes through the SAME checks as a learned recipe
(forbidden.recipe_problems with learned=True, catalog.validate_recipe(source="eigen"), looks_like_vin). One bad recipe rejects
the WHOLE pack (nothing is stored). Accepted recipes land in `<home>/service/imported/` with import_status "onbevestigd": they
are NOT in the engine catalogue and cannot run. Only a human can confirm one (-> OwnerRecipeStore.add_confirmed, which
re-validates); even then every run still needs the owner's per-run approval. Never "klaar" on import.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import copy
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from ..session.errors import BadRequest, NotFound

FORMAT = "autocan-recipes"
PACK_SCHEMA = 1
MAX_PACK_BYTES = 256 * 1024
MAX_RECIPES = 50
MAX_STEPS = 40
MAX_PENDING = 100
IMPORT_STATUS = "onbevestigd"
_ID = re.compile(r"^[a-z0-9_]{3,60}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
# keys AutoCAN adds itself; never exported, ignored on import
_VOLATILE = frozenset({"source", "confidence_nl", "group", "confirmed_at", "tested_by_owner", "tested_run_id", "tested_at",
                       "mac", "confidence"})
_RECIPE_KEYS = frozenset({"id", "kind", "category", "name_nl", "what_nl", "explain_nl", "makes", "models", "platform", "sim_only",
                          "module", "critical", "sources", "security", "session", "preconditions", "max_seconds", "params",
                          "steps", "verify", "on_stop", "target_board_nl", "learn_hint_nl", "status", "risk", "warnings_nl",
                          "bron", "diesel_only"})
_STEP_KEYS = frozenset({"id", "type", "text_nl", "session", "op", "rid", "data", "expect", "timeout_s", "routine", "until_hex",
                        "every_s", "max_s", "control", "did", "state", "hold_s", "backup", "level", "seconds", "reset", "sid",
                        "key_file"})
_VERIFY_KEYS = frozenset({"type", "text_nl", "did", "rid", "expect", "codes"})
_TEXT_FIELDS = ("id", "name_nl", "what_nl", "explain_nl", "learn_hint_nl", "platform", "bron")


def _strip(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_strip(v) for v in obj]
    return obj


def _canon(recipe: dict) -> bytes:
    return json.dumps(recipe, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def recipe_sha256(recipe: dict) -> str:
    return hashlib.sha256(_canon(recipe)).hexdigest()


def _clean_author(a: Any) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(a or "")).strip()[:80]
    return s


# ---- export -------------------------------------------------------------------------------------------------
def export_pack(recipes: list[dict], author: Any = "", *, clock=time.time) -> dict:
    """A pack of owner/learned recipes (normalized store items). Raises BadRequest on an empty or too large selection."""
    if not recipes:
        raise BadRequest(_t("Kies minstens één eigen recept om te delen."))
    if len(recipes) > MAX_RECIPES:
        raise BadRequest(_t("Een pakket heeft hoogstens {MAX_RECIPES} recepten.", MAX_RECIPES=MAX_RECIPES))
    from . import forbidden as fb
    auth = _clean_author(author)
    why = fb.text_forbidden(auth)
    if why:
        raise BadRequest(_t("De naam van de maker mag dit niet bevatten. {why}", why=why))
    entries = []
    for r in recipes:
        body = {k: v for k, v in _strip(copy.deepcopy(r)).items() if k not in _VOLATILE}
        entries.append({"sha256": recipe_sha256(body), "status": body.get("status"), "recipe": body})
    pack = {"format": FORMAT, "schema": PACK_SCHEMA, "author": auth,
            "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock())), "recipes": entries}
    if len(json.dumps(pack).encode()) > MAX_PACK_BYTES:
        raise BadRequest(_t("Het pakket wordt te groot om te delen. Kies minder recepten."))
    return pack


# ---- import -------------------------------------------------------------------------------------------------
def parse_pack(raw: Any) -> dict:
    """bytes / str / dict -> pack dict. JSON only; size and shape limits. Raises BadRequest (Dutch)."""
    if isinstance(raw, (bytes, bytearray)):
        if len(raw) > MAX_PACK_BYTES:
            raise BadRequest(_t("Dit pakket is te groot."))
        try:
            raw = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            raise BadRequest(_t("Dit pakket is geen geldige tekst.")) from None
    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_PACK_BYTES:
            raise BadRequest(_t("Dit pakket is te groot."))
        try:
            raw = json.loads(raw)
        except ValueError:
            raise BadRequest(_t("Dit pakket is geen geldig JSON-bestand.")) from None
    if not isinstance(raw, dict):
        raise BadRequest(_t("Dit pakket heeft de verkeerde vorm."))
    if len(json.dumps(raw).encode()) > MAX_PACK_BYTES:
        raise BadRequest(_t("Dit pakket is te groot."))
    if raw.get("format") != FORMAT or raw.get("schema") != PACK_SCHEMA:
        raise BadRequest(_t("Dit is geen AutoCAN-receptenpakket (of een nieuwere versie dan deze)."))
    recs = raw.get("recipes")
    if not isinstance(recs, list) or not recs:
        raise BadRequest(_t("Het pakket bevat geen recepten."))
    if len(recs) > MAX_RECIPES:
        raise BadRequest(_t("Een pakket heeft hoogstens {MAX_RECIPES} recepten.", MAX_RECIPES=MAX_RECIPES))
    return raw


def _vin_problem(recipe: dict) -> str | None:
    from . import forbidden as fb
    for step in recipe.get("steps") or []:
        if isinstance(step, dict) and step.get("type") == "write":
            d = step.get("data")
            if isinstance(d, str) and d and not d.startswith("param:"):
                try:
                    if fb.looks_like_vin(bytes.fromhex(d)):
                        return "Een schrijfstap bevat een chassisnummer (VIN). Dat schrijft AutoCAN nooit."
                except ValueError:
                    pass
    for key in _TEXT_FIELDS:
        for tok in str(recipe.get(key) or "").split():
            if len(tok) == 17 and any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok) and fb.looks_like_vin(tok.upper().encode()):
                return "In de tekst staat een chassisnummer (VIN). Haal dat weg."
    return None


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [t for v in obj.values() for t in _strings(v)]
    if isinstance(obj, list):
        return [t for v in obj for t in _strings(v)]
    return []


def _extra_text_problem(recipe: dict) -> str | None:
    """Forbidden words and VINs in the free text that recipe_problems does not read: warnings, target boards, parameters and
    verify texts of an imported pack."""
    from . import forbidden as fb
    texts = _strings([recipe.get("warnings_nl"), recipe.get("target_board_nl"), recipe.get("params"),
                      [v.get("text_nl") for v in recipe.get("verify") or [] if isinstance(v, dict)]])
    for t in texts:
        why = fb.text_forbidden(t)
        if why:
            return why
        for tok in t.split():
            if len(tok) == 17 and any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok) \
                    and fb.looks_like_vin(tok.upper().encode()):
                return "In de tekst staat een chassisnummer (VIN). Haal dat weg."
    return None


def _shape_problem(recipe: dict) -> str | None:
    extra = set(recipe) - _RECIPE_KEYS - _VOLATILE
    if extra:
        return "Onbekende velden in het recept: " + ", ".join(sorted(str(k)[:20] for k in extra)[:5])
    for lst, allowed, what in ((recipe.get("steps"), _STEP_KEYS, "stap"), (recipe.get("on_stop"), _STEP_KEYS, "stop-stap"),
                               (recipe.get("verify"), _VERIFY_KEYS, "controle")):
        if lst is None:
            continue
        if not isinstance(lst, list) or len(lst) > MAX_STEPS:
            return f"De lijst met {what}pen is ongeldig of te lang."
        for s in lst:
            if not isinstance(s, dict):
                return f"Een {what} is ongeldig."
            bad = set(s) - allowed
            if bad:
                return f"Een {what} bevat velden die AutoCAN niet kent ({', '.join(sorted(str(k)[:20] for k in bad)[:3])}). Er wordt nooit code uitgevoerd."
    return None


def check_pack(pack: dict, *, taken_ids: set[str] | None = None) -> list[dict]:
    """Validate every recipe of a parsed pack. Returns the accepted items [{id, sha256, recipe}] or raises BadRequest naming the
    first reasons (the whole pack is refused)."""
    from . import catalog, forbidden as fb
    taken = taken_ids or set()
    out, seen, reasons = [], set(), []
    for n, entry in enumerate(pack["recipes"], 1):
        tag = f"Recept {n}"
        if not isinstance(entry, dict) or not isinstance(entry.get("recipe"), dict):
            reasons.append(f"{tag}: ongeldig.")
            continue
        rec = _strip(copy.deepcopy(entry["recipe"]))
        rid = rec.get("id")
        tag = f"Recept {n} ({str(rid)[:40]})"
        sha = entry.get("sha256")
        body = {k: v for k, v in rec.items() if k not in _VOLATILE}
        if not isinstance(sha, str) or not _SHA.match(sha) or sha != recipe_sha256(body):
            reasons.append(f"{tag}: de controlesom klopt niet; het recept is aangepast of beschadigd.")
            continue
        if not isinstance(rid, str) or not _ID.match(rid):
            reasons.append(f"{tag}: ongeldig id.")
            continue
        if rid in seen or rid in taken:
            reasons.append(f"{tag}: dit id bestaat al in AutoCAN of komt dubbel voor.")
            continue
        seen.add(rid)
        prob = _shape_problem(rec) or _vin_problem(rec) or _extra_text_problem(rec)
        if prob:
            reasons.append(f"{tag}: {prob}")
            continue
        cand = copy.deepcopy(rec)
        for k in _VOLATILE:
            cand.pop(k, None)
        cand["source"] = "eigen"
        cand["confidence"] = "eigen"
        probs = list(fb.recipe_problems(cand, learned=True))
        if probs:
            reasons.append(f"{tag}: " + " ".join(probs))
            continue
        try:
            catalog.validate_recipe(cand, source="eigen")
        except Exception as e:  # noqa: BLE001 - RecipeV2Error or anything odd: refuse
            reasons.append(f"{tag}: {e}")
            continue
        out.append({"id": rid, "sha256": sha, "recipe": body, "pack_status": entry.get("status")})
    if reasons:
        raise BadRequest("Het pakket wordt niet geïmporteerd. " + " ".join(reasons[:5]))
    return out


class ImportStore:
    """Imported recipes waiting for the owner's confirmation. Not part of the engine catalogue."""

    def __init__(self, home: Path | str, clock=time.time):
        self.dir = Path(home) / "service" / "imported"
        self._clock = clock

    def _path(self, rid: str) -> Path:
        if not isinstance(rid, str) or not _ID.match(rid):
            raise NotFound(_t("Dit geïmporteerde recept bestaat niet."))
        return self.dir / f"{rid}.json"

    def add_pack(self, pack: dict, items: list[dict]) -> list[dict]:
        from ..session.durable import write_text_durable
        have = len(list(self.dir.glob("*.json"))) if self.dir.is_dir() else 0
        new = [i for i in items if not self._path(i["id"]).exists()]
        if have + len(new) > MAX_PENDING:
            raise BadRequest(_t("Er wachten al veel geïmporteerde recepten. Bevestig of verwijder er eerst een paar."))
        self.dir.mkdir(parents=True, exist_ok=True)
        for it in items:
            rec = {"import_status": IMPORT_STATUS, "imported_at": self._clock(), "author": _clean_author(pack.get("author")),
                   "pack_created": str(pack.get("created") or "")[:30], "sha256": it["sha256"], "recipe": it["recipe"]}
            write_text_durable(self._path(it["id"]), json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True))
        return self.list()

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []:
            try:
                rec = safe_loads(p.read_text("utf-8"))
                r = rec["recipe"]
                out.append({"id": r["id"], "name_nl": r.get("name_nl"), "what_nl": r.get("what_nl"),
                            "status": IMPORT_STATUS, "author": rec.get("author"), "runnable": False,
                            "needs_ids": r.get("status") != "klaar"})
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return out

    def get(self, rid: str) -> dict:
        p = self._path(rid)
        try:
            return safe_loads(p.read_text("utf-8"))["recipe"]
        except (OSError, ValueError, KeyError):
            raise NotFound(_t("Dit geïmporteerde recept bestaat niet.")) from None

    def delete(self, rid: str) -> None:
        p = self._path(rid)
        if not p.exists():
            raise NotFound(_t("Dit geïmporteerde recept bestaat niet."))
        p.unlink()


# ---- HTTP (human only) --------------------------------------------------------------------------------------
def add_routes(app: Any, session: Any) -> None:
    from aiohttp import web
    from ..core.model import Blocked
    from ..server.app import body_json, ok, ui_token_ok

    v6 = session.v6
    store = ImportStore(session.home)
    v6.imports = store

    def human(r: web.Request) -> None:
        # same rule as service/routes.is_human; the server fence _UI_ONLY_V6 refuses agents first
        if not ui_token_ok(r) or r.headers.get("Origin") is None:
            raise Blocked(_t("Recepten delen of importeren kan alleen een mens, in de AutoCAN-app zelf."))

    async def h_export(r):
        human(r)
        body = await body_json(r)
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise BadRequest(_t("ids is een lijst met de id's van je eigen recepten."))
        owner = v6.owner
        if owner is None:
            raise BadRequest(_t("Eigen recepten zijn niet beschikbaar."))
        picked = []
        for i in dict.fromkeys(ids):
            rec = owner.get(i)
            if rec is None:
                raise NotFound(_t("Eigen recept {v} bestaat niet.", v=i[:40]))
            picked.append(rec)
        return ok({"pack": export_pack(picked, body.get("author")), "filename": "recepten.autocan-recipes.json"})

    async def h_import(r):
        human(r)
        body = await body_json(r)
        pack = parse_pack(body.get("pack") if "pack" in body else body)
        # a recipe that is already waiting may be replaced by the same id; everything else must be new
        pending = {i["id"] for i in store.list()}
        items = check_pack(pack, taken_ids={str(x.get("id")) for x in v6.engine.recipes()} - pending)
        store.add_pack(pack, items)
        return ok({"imported": [{"id": i["id"], "status": IMPORT_STATUS} for i in items], "pending": store.list(),
                   "note_nl": "Geïmporteerd als 'onbevestigd'. Niets kan draaien tot jij een recept bevestigt, en elke run vraagt "
                              "daarna nog steeds jouw goedkeuring. Niets hiervan is op een echte auto getest."})

    async def h_pending(r):
        return ok({"items": store.list()})

    async def h_confirm(r):
        human(r)
        rid = r.match_info["id"]
        rec = store.get(rid)
        if rid in {str(x.get("id")) for x in v6.engine.recipes()}:
            raise BadRequest(_t("Dit id bestaat al in AutoCAN."))
        norm = v6.owner.add_confirmed(rec)       # same checks again; raises BadRequest with Dutch reasons
        store.delete(rid)
        return ok({"id": norm["id"], "confidence": "eigen", "tested_by_owner": False})

    async def h_discard(r):
        human(r)
        store.delete(r.match_info["id"])
        return ok({"ok": True})

    p = "/api/v6/share"
    app.router.add_post(f"{p}/export", h_export)
    app.router.add_post(f"{p}/import", h_import)
    app.router.add_get(f"{p}/pending", h_pending)
    app.router.add_post(f"{p}/pending/{{id}}/confirm", h_confirm)
    app.router.add_delete(f"{p}/pending/{{id}}", h_discard)
