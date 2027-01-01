"""LibraryManager: the script library for one app. Injected collaborators only, so it is testable without a Session.

    engine   the ScriptEngine (or a fake with the same three members): `create(text) -> dict`, `store.all()`, and
             `store.get(id)`. Installing means `engine.create(text)`: it parses strictly and saves the script OFF; only a
             human switches a script on (docs/V3.md, agent_level 3).
    context  `() -> Context`: what is known about the car right now (see compat.py). `context_from_session` builds one from
             a real Session by duck typing, and every missing collaborator simply means "unknown".

Everything the library says about a script is derived from its own text and the evidence in the Context; nothing here talks
to the car.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from ...kb import pids as kb_pids
from ...session.errors import BadRequest, NotFound
from .. import bundles, packs
from ..errors import ScriptError
from .catalog import Library, LibraryScript, marker_id, with_marker
from .compat import Context, action_slug, analyze, check, check_text
from .header import category_label, clean_text, parse_header

log = logging.getLogger("autocan.script.library.manager")

SEEN_MAX_AGE = 15 * 60.0         # a signal older than this is not evidence that it works now
_PID_KEY = {p.pid: p.key for p in kb_pids.all()}


# ---- evidence from a live Session -------------------------------------------------------------------------------------
def context_from_session(session: Any, now: float | None = None) -> Context:
    """Evidence from a Session, by duck typing. Anything that is missing or raises is simply left unknown."""
    now = time.time() if now is None else now
    seen: set[str] = set()
    try:
        for key, s in session.bus.snapshot().items():
            if s.get("v") is not None and now - float(s.get("t") or 0) <= SEEN_MAX_AGE:
                seen.add(key)
    except Exception:  # noqa: BLE001 - evidence is optional
        log.debug("signalen ophalen voor de bibliotheek mislukt", exc_info=True)

    supported: set[str] | None = None
    try:
        pids: set[int] = set()
        have_list = False
        for ecu in (getattr(session, "vehicle", None) or {}).get("ecus") or []:
            lst = ecu.get("supported_pids")
            if lst:
                have_list = True
                pids.update(int(p) for p in lst)
        if have_list:
            supported = {_PID_KEY[p] for p in pids if p in _PID_KEY}
    except Exception:  # noqa: BLE001
        log.debug("PID-lijst ophalen voor de bibliotheek mislukt", exc_info=True)

    actions: dict[str, str] = {}
    try:
        for it in session.learned.list():
            if it.get("kind") == "actie":
                actions[action_slug(it.get("slug") or it.get("name") or "")] = "klaar" if it.get("tested") is True else "niet_getest"
    except Exception:  # noqa: BLE001
        log.debug("geleerde acties ophalen voor de bibliotheek mislukt", exc_info=True)

    profile = None
    try:
        fn = getattr(session, "vehicle_profile", None) or getattr(getattr(session, "vehicles", None), "profile", None)
        res = fn() if callable(fn) else None
        if isinstance(res, dict):
            profile = res
        elif hasattr(res, "close"):
            res.close()                                   # a coroutine: not usable here
        if profile is None:
            info = ((getattr(session, "vehicle", None) or {}).get("vin_info")) or {}
            if info.get("manufacturer"):
                profile = {"make": info.get("manufacturer"), "model": None, "year": info.get("model_year"), "engine": None}
    except Exception:  # noqa: BLE001
        log.debug("voertuigprofiel ophalen voor de bibliotheek mislukt", exc_info=True)

    profile = _with_traits(profile, getattr(session, "vehicle", None))

    connected = bool(seen)
    try:
        connected = session.conn.connected_adapter() is not None or connected
    except Exception:  # noqa: BLE001
        log.debug("adapterstatus niet leesbaar", exc_info=True)
    return Context(frozenset(seen), frozenset(supported) if supported is not None else None, actions, profile, connected)


def _with_traits(profile: dict | None, vehicle: dict | None) -> dict | None:
    """Fill the gaps in the profile from what the car itself answered (the same source /api/car uses): the kind of drive from
    the fuel type (PID 51) and the make/year from the chassis number. Only fills what is missing; unknown stays unknown."""
    try:
        from ...session import carinfo
        t = carinfo.traits(vehicle)
    except Exception:  # noqa: BLE001 - no traits is just "no extra facts"
        return profile
    if not (t["make"] or t["fuel"] or t["powertrain"]):
        return profile
    p = dict(profile) if isinstance(profile, dict) else {"make": None, "model": None, "year": None, "engine": None}
    if not p.get("make") and t["make"]:
        p["make"] = t["make"]
    if not p.get("model") and t["model"]:
        p["model"] = t["model"]
    if not p.get("year") and t["year"]:
        p["year"] = t["year"]
    if not p.get("engine"):
        if t["powertrain"] == "ev":
            p["engine"] = "elektrisch"
        elif t["powertrain"] == "hybrid" and t["fuel"]:
            p["engine"] = f"hybride {t['fuel']}"
        elif t["fuel"] and t["powertrain"] == "ice":
            p["engine"] = str(t["fuel"])
    return p


def car_summary(ctx: Context) -> dict | None:
    p = ctx.profile or {}
    if not any(p.get(k) for k in ("make", "model", "year", "engine")):
        return None
    return {k: p.get(k) for k in ("make", "model", "year", "engine")}


STATE_NL = {
    "klaar": "Aangeleerd en getest: klaar voor gebruik.",
    "niet_getest": "Aangeleerd, maar nog niet getest. Test hem één keer met de auto stil (bij Ontdekken, Geleerde acties).",
    "ontbreekt": "Nog niet aangeleerd. Druk de knop in de auto in terwijl AutoCAN meekijkt, dan onthoudt AutoCAN hem.",
}


def learn_json(actions: dict[str, str]) -> list[dict]:
    """What a beginner still has to do per action a script uses: the slug, a plain name, the state, the next step and the
    link to Ontdekken with the name already filled in. Only actions that exist in the script are listed."""
    out = []
    for slug_, state in actions.items():
        out.append({"slug": slug_, "label_nl": slug_.replace("_", " "), "state": state, "state_nl": STATE_NL.get(state, ""),
                    "ready": state == "klaar", "learn_url": f"#discover?leer={slug_}"})
    return out


def ready_nl(learn: list[dict]) -> str | None:
    """One sentence on whether a script that needs learned buttons is ready; None when it needs none."""
    if not learn:
        return None
    todo = [x for x in learn if not x["ready"]]
    if not todo:
        return "Klaar: alle knoppen die dit script nodig heeft zijn aangeleerd en getest."
    names = ", ".join(x["label_nl"] for x in todo)
    return f"Nog niet klaar: leer eerst {names}. Daarna werkt het script."


class LibraryManager:
    def __init__(self, engine: Any, context: Callable[[], Context] | None = None, library: Library | None = None):
        self.engine = engine
        self._context = context or (lambda: Context())
        self.library = library or Library()

    # ---- evidence -------------------------------------------------------------------------------------------------
    def context(self) -> Context:
        try:
            return self._context()
        except Exception:  # noqa: BLE001 - a broken evidence source must not take the library down
            log.exception("bibliotheekcontext ophalen mislukt")
            return Context()

    def _installed(self) -> dict[str, dict]:
        """library id -> {script_id, enabled} for scripts that carry the marker of an install from the library."""
        out: dict[str, dict] = {}
        try:
            stored = self.engine.store.all()
        except Exception:  # noqa: BLE001
            log.exception("scripts ophalen voor de bibliotheek mislukt")
            return out
        for s in stored:
            lib_id = marker_id(s.text)
            if lib_id and lib_id not in out:
                out[lib_id] = {"script_id": s.id, "enabled": bool(s.enabled)}
        return out

    # ---- listing --------------------------------------------------------------------------------------------------
    def item_json(self, ls: LibraryScript, ctx: Context, installed: dict[str, dict]) -> dict:
        verdict = check(ls.needs, ls.header, ctx)
        inst = installed.get(ls.id)
        learn = learn_json(verdict.actions)
        return {
            "id": ls.id, "name": ls.name, "description": ls.description, "category": ls.category,
            "category_label": category_label(ls.category), "difficulty": ls.difficulty,
            "needs_signals": list(ls.needs.signals), "needs_actions": list(ls.needs.actions),
            "optional_signals": list(ls.needs.optional),
            "compatible": verdict.compatible, "why": verdict.why, "check": verdict.to_json(),
            "notes": list(ls.header.let_op), "sources": list(ls.header.bron),
            "text": ls.text, "installed": inst is not None, "installed_as": inst["script_id"] if inst else None,
            "enabled": bool(inst and inst["enabled"]),
            "learn": learn, "ready_nl": ready_nl(learn),
        }

    def listing(self, category: str | None = None, query: str | None = None, compatible: str | None = None) -> dict:
        ctx = self.context()
        installed = self._installed()
        q = clean_text(query or "", 80).lower()
        items = []
        for ls in self.library.all():
            if category and ls.category != category:
                continue
            if q and q not in f"{ls.name} {ls.description} {category_label(ls.category)}".lower():
                continue
            item = self.item_json(ls, ctx, installed)
            if compatible and item["compatible"] != compatible:
                continue
            items.append(item)
        counts = {"ja": 0, "deels": 0, "nee": 0}
        for it in items:
            counts[it["compatible"]] += 1
        return {"items": items, "categories": self.library.categories(), "counts": counts,
                "car": car_summary(ctx),
                "evidence": {"connected": ctx.connected, "signals_seen": len(ctx.seen),
                             "supported_list_known": ctx.supported is not None,
                             "actions_ready": sorted(a for a, s in ctx.actions.items() if s == "klaar"),
                             "note_nl": _evidence_note(ctx)}}

    def get(self, library_id: str) -> dict:
        ls = self.library.get(library_id)
        if ls is None:
            raise NotFound("Dit script staat niet in de bibliotheek.")
        return self.item_json(ls, self.context(), self._installed())

    # ---- install --------------------------------------------------------------------------------------------------
    def install(self, library_id: str) -> dict:
        ls = self.library.get(library_id)
        if ls is None:
            raise NotFound("Dit script staat niet in de bibliotheek.")
        inst = self._installed().get(ls.id)
        if inst is not None:
            return {"ok": True, "already": True, "script_id": inst["script_id"], "enabled": inst["enabled"],
                    "message_nl": f"'{ls.name}' staat al in je scripts."}
        info = self.engine.create(with_marker(ls.text, ls.id))
        return {"ok": True, "already": False, "script_id": info.get("id"), "enabled": bool(info.get("enabled")),
                "script": info,
                "message_nl": f"'{ls.name}' is toegevoegd aan je scripts en staat nog UIT. Zet hem aan als je hem wilt gebruiken."}

    # ---- packs ----------------------------------------------------------------------------------------------------
    def _pack_json(self, b: "bundles.Bundle", ctx: Context, installed: dict[str, dict]) -> dict:
        items = []
        for sid in b.scripts:
            ls = self.library.get(sid)
            if ls is None:
                continue                          # a pack never lists what the library does not have
            it = self.item_json(ls, ctx, installed)
            items.append({k: it[k] for k in ("id", "name", "description", "compatible", "why", "installed", "enabled", "learn")})
        counts = {"ja": 0, "deels": 0, "nee": 0}
        for it in items:
            counts[it["compatible"]] += 1
        todo = sum(1 for it in items if not it["installed"] and it["compatible"] != "nee")
        return {"id": b.id, "name": b.name, "category": b.category or None, "what_nl": b.what, "icon": b.icon, "note_nl": b.note, "items": items, "counts": counts,
                "installed": sum(1 for it in items if it["installed"]), "to_install": todo,
                "summary_nl": _pack_summary(counts, len(items), ctx)}

    def packs_listing(self) -> dict:
        ctx = self.context()
        installed = self._installed()
        return {"items": [self._pack_json(b, ctx, installed) for b in bundles.BUNDLES], "car": car_summary(ctx),
                "evidence": {"connected": ctx.connected, "signals_seen": len(ctx.seen), "supported_list_known": ctx.supported is not None,
                             "note_nl": _evidence_note(ctx)}}

    def pack(self, pack_id: str) -> dict:
        b = bundles.get(pack_id)
        if b is None:
            raise NotFound("Dit pakket bestaat niet.")
        return self._pack_json(b, self.context(), self._installed())

    def install_pack(self, pack_id: str, include_unfit: bool = False) -> dict:
        """Copy the scripts of a pack that fit this car into the user's scripts, all OFF. A script the check says cannot work
        here ("nee") is left out and named with its reason, unless `include_unfit`. Scripts already installed are left alone."""
        b = bundles.get(pack_id)
        if b is None:
            raise NotFound("Dit pakket bestaat niet.")
        ctx = self.context()
        installed_before = self._installed()
        added: list[dict] = []
        already: list[str] = []
        skipped: list[dict] = []
        failed: list[dict] = []
        for sid in b.scripts:
            ls = self.library.get(sid)
            if ls is None:
                continue
            if sid in installed_before:
                already.append(sid)
                continue
            verdict = check(ls.needs, ls.header, ctx)
            if verdict.compatible == "nee" and not include_unfit:
                skipped.append({"id": sid, "name": ls.name, "why": verdict.why})
                continue
            try:
                r = self.install(sid)
            except (BadRequest, ScriptError) as e:
                failed.append({"id": sid, "name": ls.name, "why": str(e)})
                if "Verwijder" in str(e):
                    break                              # the store is full: the rest would fail the same way
                continue
            added.append({"id": sid, "name": ls.name, "script_id": r.get("script_id"), "compatible": verdict.compatible})
        parts = [f"{len(added)} {'script' if len(added) == 1 else 'scripts'} uit '{b.name}' toegevoegd (ze staan nog uit)"]
        if already:
            parts.append(f"{len(already)} stond al in je scripts")
        if skipped:
            parts.append(f"{len(skipped)} past niet bij deze auto en is overgeslagen")
        if failed:
            parts.append(f"{len(failed)} lukte niet")
        return {"ok": not failed, "pack": b.id, "added": added, "already": already, "skipped": skipped, "failed": failed,
                "summary_nl": ", ".join(parts) + "."}

    # ---- single script as a file --------------------------------------------------------------------------------------
    def library_text(self, library_id: str) -> tuple[str, str]:
        """(file name, text) of a library script as a `.script` file."""
        ls = self.library.get(library_id)
        if ls is None:
            raise NotFound("Dit script staat niet in de bibliotheek.")
        return f"{ls.id}.script", ls.text

    def script_text(self, script_id: str) -> tuple[str, str]:
        """(file name, text) of one of the user's scripts as a `.script` file."""
        try:
            s = self.engine.store.get(script_id)
        except Exception:  # noqa: BLE001 - a missing id is a plain 404, whatever the store raises
            s = None
        if s is None:
            raise NotFound("Dit script bestaat niet.")
        return f"{s.id}.script", s.text

    # ---- upload ---------------------------------------------------------------------------------------------------
    def upload(self, filename: str, data: bytes) -> dict:
        """Install the scripts of an uploaded `.script` or `.zip`. Raises BadRequest for an upload that is refused as a
        whole (too big, unsafe zip, not a zip); everything else is reported per file."""
        return self.install_unpacked(packs.unpack(filename, data))

    async def upload_async(self, filename: str, data: bytes) -> dict:
        """Same as `upload`, with the unpacking (the CPU part) in a thread. Installing stays on the event loop: it touches
        the script engine, which lives there."""
        unpacked = await asyncio.to_thread(packs.unpack, filename, data)
        return self.install_unpacked(unpacked)

    def _libs(self, name: str):
        find = getattr(self.engine.store, "library", None)
        return find(name) if find else None

    def install_unpacked(self, unpacked: "packs.Unpacked") -> dict:
        ctx = self.context()
        existing = {_norm(s.text) for s in self._safe_all()}
        results: list[dict] = [{"file": s["file"], "status": "overgeslagen", "reason": s["reason"]} for s in unpacked.skipped]
        installed_n = 0
        full = False
        for name, text in unpacked.files:
            if full:
                results.append({"file": name, "status": "overgeslagen", "reason": "Niet geprobeerd: er kunnen geen scripts meer bij."})
                continue
            if _norm(text) in existing:
                results.append({"file": name, "status": "al_aanwezig", "reason": "Dit script staat al in je scripts."})
                continue
            try:
                needs = analyze(text, self._libs)
                header = parse_header(text)
            except ScriptError as e:
                results.append({"file": name, "status": "ongeldig", "reason": e.args[0] if e.args else "Dit script is niet geldig.",
                                "errors": [d.to_json() for d in e.errors[:5]]})
                continue
            try:
                info = self.engine.create(text)
            except ScriptError as e:
                results.append({"file": name, "status": "ongeldig", "reason": e.args[0] if e.args else "Dit script is niet geldig.",
                                "errors": [d.to_json() for d in e.errors[:5]]})
                continue
            except BadRequest as e:
                results.append({"file": name, "status": "overgeslagen", "reason": str(e)})
                full = "scripts" in str(e) and "Verwijder" in str(e)      # the store's "you already have N scripts" refusal
                continue
            verdict = check(needs, header, ctx)
            existing.add(_norm(text))
            installed_n += 1
            results.append({"file": name, "status": "geinstalleerd", "id": info.get("id"), "name": info.get("name"),
                            "enabled": bool(info.get("enabled")), "compatible": verdict.compatible, "why": verdict.why,
                            "category": header.categorie, "description": header.beschrijving})
        bad = sum(1 for r in results if r["status"] in ("ongeldig", "overgeslagen"))
        dup = sum(1 for r in results if r["status"] == "al_aanwezig")
        parts = [f"{installed_n} {'script' if installed_n == 1 else 'scripts'} toegevoegd (ze staan nog uit)"]
        if dup:
            parts.append(f"{dup} stond al in je scripts")
        if bad:
            parts.append(f"{bad} niet gelukt of overgeslagen")
        return {"ok": installed_n > 0 or not bad, "installed": installed_n, "kind": unpacked.kind, "results": results,
                "summary_nl": ", ".join(parts) + "."}

    # ---- check an arbitrary text ----------------------------------------------------------------------------------
    def check_text(self, text: Any) -> dict:
        """Compatibility of any script text (the editor, an agent): never raises on bad text."""
        if not isinstance(text, str):
            raise BadRequest("Stuur de scripttekst mee.")
        ctx = self.context()
        header = parse_header(text)
        try:
            needs, verdict = check_text(text, header, ctx, self._libs)
        except ScriptError as e:
            return {"valid": False, "errors": [d.to_json() for d in e.errors[:10]], "header": _header_json(header)}
        learn = learn_json(verdict.actions)
        return {"valid": True, "errors": [], "header": _header_json(header), "needs_signals": list(needs.signals),
                "needs_actions": list(needs.actions), **verdict.to_json(), "learn": learn, "ready_nl": ready_nl(learn)}

    # ---- export ---------------------------------------------------------------------------------------------------
    def export_zip(self) -> bytes:
        items = []
        for s in self._safe_all():
            items.append({"id": s.id, "text": s.text, "name": self._script_name(s.text) or s.id, "enabled": s.enabled})
        return packs.export_zip(items)

    @staticmethod
    def _script_name(text: str) -> str | None:
        from ..parser import parse_syntax
        script, _errors = parse_syntax(text)
        return script.name if script is not None else None

    def _safe_all(self) -> list:
        try:
            return list(self.engine.store.all())
        except Exception:  # noqa: BLE001
            log.exception("scripts ophalen mislukt")
            return []


def _pack_summary(counts: dict, total: int, ctx: Context) -> str:
    if not total:
        return "Dit pakket is leeg."
    if not ctx.known_anything:
        return f"{total} scripts. Verbind je auto om te zien welke daarvan erbij passen."
    parts = []
    if counts["ja"]:
        parts.append(f"{counts['ja']} passen zeker")
    if counts["deels"]:
        parts.append(f"{counts['deels']} misschien (de auto moet het nog laten zien)")
    if counts["nee"]:
        parts.append(f"{counts['nee']} passen niet bij deze auto")
    return f"Van de {total}: " + ", ".join(parts) + "."


def _norm(text: str) -> str:
    return "\n".join(line.rstrip() for line in (text or "").replace("\r\n", "\n").strip().split("\n"))


def _header_json(h) -> dict:
    return {"description": h.beschrijving, "category": h.categorie, "category_label": category_label(h.categorie),
            "difficulty": h.moeilijkheid, "notes": list(h.let_op), "sources": list(h.bron),
            "requirements": [{"kind": r.kind, "value": r.value} for r in h.vereist], "problems": list(h.problems)}


def _evidence_note(ctx: Context) -> str:
    if not ctx.known_anything:
        return ("Er is nog geen auto verbonden, dus ik kan van geen enkel script met zekerheid zeggen of het werkt. "
                "Verbind de auto en kijk opnieuw.")
    if ctx.supported is None:
        return ("Ik heb de lijst van wat jouw auto doorgeeft nog niet gelezen. Doe een scan (Foutcodes of Verbinden) "
                "voor een duidelijker antwoord.")
    return "Gebaseerd op wat jouw auto doorgeeft, wat AutoCAN al zag en welke acties je hebt geleerd."
