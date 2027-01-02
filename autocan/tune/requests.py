"""v4.2 "AI vraagt, jij keurt goed" (docs/V4.md, section v4.2): an agent may REQUEST a human-only tune action; only the human's
approval in the app (UI token) executes it.

A request is data, never a command: it stores the exact parameters, the agent's name and reason, and the policy check at request
time. The agent cannot change it afterwards (no field is agent-editable; every record carries its own HMAC next to the file HMAC).
On approval everything is checked again (policy, stock, limits, T4 for a flash) and the action runs with exactly the stored
parameters through the same human method the app's own buttons use (`TuneManager.apply`, `export`, `mark_stock`, `set_limits`,
`set_role`, `flash_start`). Requests expire after 24 h and run at most once.

Never requestable: the user plug-in toggle (it runs user code, T1), deleting an image, a backup read, abort/dismiss. T2 (forbidden
tables: emissions, odometer, immobilizer, VIN) is refused when the request is made, and again at approval.
Nothing here has been tested on a real car or a real engine computer.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import hashlib
import json
import logging
import math
import re
import secrets
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..core.model import Blocked, Busy
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from .image import ImageError
from .model import ROLES, EditSet
from .policy import blocking, classify

if TYPE_CHECKING:
    from .manager import TuneManager

log = logging.getLogger("autocan.tune.requests")

KINDS = ("apply", "export", "mark_stock", "set_limits", "set_roles", "flash", "mapfind_save", "checksum_fix")
KIND_NL = {"apply": "Wijzigingen toepassen (nieuw beeld)", "export": "Beeld exporteren", "mark_stock": "Stock-beeld aanwijzen",
           "set_limits": "Koppelgrens of profiel zetten", "set_roles": "Rollen van tabellen zetten",
           "flash": "De motorcomputer schrijven",
           "mapfind_save": "Gevonden kaarten als definitie bewaren",       # v5 (docs/V5.md): Kaartzoeker
           "checksum_fix": "Checksums corrigeren (nieuw beeld)"}            # v5: Checksums
NOT_REQUESTABLE = {
    "plugins": "Eigen plug-ins aanzetten voert code uit op deze computer: dat beslist alleen een mens, zonder verzoek.",
    "user_plugins": "Eigen plug-ins aanzetten voert code uit op deze computer: dat beslist alleen een mens, zonder verzoek.",
    "delete_image": "Een beeld verwijderen doet alleen een mens, zonder verzoek.",
    "backup": "Een back-up via de programmeersessie start alleen een mens, zonder verzoek.",
    "abort": "Afbreken doet de mens die het schrijven volgt.",
    "dismiss": "Een melding over een onderbroken schrijfactie wegklikken doet alleen een mens.",
}
PARAMS = {"apply": ("image", "def", "edits", "axis_edits", "profile", "note", "proposal"), "export": ("image", "def"),
          "mark_stock": ("image", "ecu"), "set_limits": ("drivetrain_limit_nm", "profile"), "set_roles": ("def", "roles"),
          "flash": ("image", "def"), "mapfind_save": ("image", "name", "maps"), "checksum_fix": ("image", "plugin")}
MAX_FOUND_MAPS = 200
TTL = 24 * 3600.0
MAX_OPEN = 20
MAX_KEPT = 200
MAX_ROLES = 50
REQ_ID_RE = re.compile(r"^tr_[0-9a-f]{12}$")
_AGENT_RE = re.compile(r"[^\w .\-]+")
PURPOSE_FILE = "tune-requests"
PURPOSE_ITEM = "tune-request"
FROZEN = ("id", "kind", "params", "agent", "reason", "session", "created", "expires", "check")
STATE_NL = {"wacht": "wacht op jou", "bezig": "wordt uitgevoerd", "uitgevoerd": "uitgevoerd", "mislukt": "mislukt",
            "geweigerd": "geweigerd door jou", "verlopen": "verlopen (na 24 uur)"}
TAMPERED_NL = ("Het bestand met verzoeken is buiten AutoCAN gewijzigd (de handtekening klopt niet). AutoCAN voert er niets "
               "uit; vraag je AI om het verzoek opnieuw te doen.")


def agent_label(raw: Any) -> str:
    name = _AGENT_RE.sub("", raw if isinstance(raw, str) else "").strip()[:60]
    return f"agent:{name or 'onbekend'}"


class RequestStore:
    """<home>/tune/requests.json: {"items": [...], "mac"}; each item also carries "mac" over its frozen fields."""

    def __init__(self, home: Path, images: Any, clock: Callable[[], float] = time.time):
        self.path = Path(home) / "tune" / "requests.json"
        self._images = images
        self._clock = clock

    # ---- file ----
    def _item_mac(self, item: dict) -> str:
        return self._images.sign(PURPOSE_ITEM, {k: item.get(k) for k in FROZEN})

    def _item_ok(self, item: dict) -> bool:
        return isinstance(item, dict) and self._images.check_sig(PURPOSE_ITEM, {k: item.get(k) for k in FROZEN},
                                                                 item.get("mac"))

    def read(self) -> tuple[list[dict], bool]:
        """(items, trusted). An unsigned or altered file is never trusted; its items are shown but nothing runs."""
        try:
            raw = safe_loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], True
        except (OSError, ValueError):
            return [], False
        if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
            return [], False
        items = [i for i in raw["items"] if isinstance(i, dict) and isinstance(i.get("id"), str)]
        ok = self._images.check_sig(PURPOSE_FILE, {"items": raw["items"]}, raw.get("mac")) and all(map(self._item_ok, items))
        if not ok:
            log.warning("tune: %s heeft geen geldige handtekening; verzoeken niet uitvoerbaar", self.path)
        return items, ok

    def _write(self, items: list[dict]) -> None:
        try:
            mac = self._images.sign(PURPOSE_FILE, {"items": items})
        except ImageError as e:
            raise BadRequest(str(e)) from None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.path, json.dumps({"items": items, "mac": mac}, ensure_ascii=False, default=str))

    def _expire(self, items: list[dict]) -> bool:
        now, changed = self._clock(), False
        for it in items:
            if it.get("state") == "wacht" and now > float(it.get("expires") or 0):
                it.update(state="verlopen", decided=now, decided_by=None)
                changed = True
        return changed

    def items(self) -> tuple[list[dict], bool]:
        items, ok = self.read()
        if ok and self._expire(items):
            self._write(items)
        return items, ok

    # ---- api ----
    def create(self, rec: dict) -> dict:
        items, ok = self.items()
        if not ok:
            bad = self.path.with_name("requests.untrusted.json")
            try:
                self.path.replace(bad)
            except OSError:
                pass
            log.warning("tune: ongeldig verzoekenbestand verplaatst naar %s; nieuwe lijst", bad)
            items = []
        if sum(1 for i in items if i.get("state") == "wacht") >= MAX_OPEN:
            raise Busy(_t("Er wachten al {MAX_OPEN} verzoeken op de mens. Wacht tot die beslist.", MAX_OPEN=MAX_OPEN))
        now = self._clock()
        item = {"id": "tr_" + secrets.token_hex(6), **rec, "created": now, "expires": now + TTL,
                "state": "wacht", "decided": None, "decided_by": None, "result": None, "error": None, "recheck": None}
        item["mac"] = self._item_mac(item)
        items.append(item)
        done = sorted((i for i in items if i.get("state") != "wacht"), key=lambda i: i.get("created") or 0)
        while len(items) > MAX_KEPT and done:
            items.remove(done.pop(0))
        self._write(items)
        return dict(item)

    def get(self, rid: Any) -> tuple[dict, bool]:
        if not isinstance(rid, str) or not REQ_ID_RE.match(rid):
            raise BadRequest(_t("Ongeldige verzoek-id."))
        items, ok = self.items()
        it = next((i for i in items if i["id"] == rid), None)
        if it is None:
            raise NotFound(_t("Dit verzoek bestaat niet (meer)."))
        return dict(it), ok and self._item_ok(it)

    def _update(self, rid: str, need_state: str | None, **fields: Any) -> dict:
        items, ok = self.items()
        it = next((i for i in items if i["id"] == rid), None)
        if it is None:
            raise NotFound(_t("Dit verzoek bestaat niet (meer)."))
        if not ok or not self._item_ok(it):
            raise Blocked(TAMPERED_NL)
        if need_state is not None and it.get("state") != need_state:
            raise Blocked(_t("Dit verzoek is al afgehandeld (status: {v}). Een verzoek wordt hoogstens één keer uitgevoerd.", v=STATE_NL.get(it.get('state'), it.get('state'))))
        it.update(fields)
        self._write(items)
        return dict(it)

    def claim(self, rid: str) -> dict:
        """wacht -> bezig, written to disk before anything runs, so a second approval (double click, replay) is refused."""
        return self._update(rid, "wacht", state="bezig", decided=self._clock(), decided_by="mens")

    def finish(self, rid: str, *, result: Any = None, error: str | None = None, recheck: Any = None) -> dict:
        return self._update(rid, "bezig", state="mislukt" if error else "uitgevoerd", result=result, error=error,
                            recheck=recheck, decided=self._clock())

    def reject(self, rid: str, reason: str = "") -> dict:
        return self._update(rid, "wacht", state="geweigerd", decided=self._clock(), decided_by="mens",
                            error=reason[:300] or None)


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


class TuneRequests:
    """The request flow on top of a TuneManager (it owns the store; the manager owns every action)."""

    def __init__(self, mgr: "TuneManager"):
        self.mgr = mgr
        self.store = RequestStore(mgr.home, mgr.store, lambda: mgr._clock())
        self.on_audit: Callable[..., None] | None = None          # server wiring: the agent log (Agents screen)

    # ---- helpers ----
    def _audit(self, outcome: str, rec: dict, by: str, detail: str = "") -> None:
        log.warning("tune-verzoek %s (%s) %s door %s %s", rec.get("id"), rec.get("kind"), outcome, by, detail[:200])
        if self.on_audit is not None:
            try:
                self.on_audit(kind="tune_verzoek", by="mens" if by == "mens" else "agent", tool="tune_request_action",
                              outcome=outcome, detail=f"{KIND_NL.get(rec.get('kind'), rec.get('kind'))}: {detail}"[:200],
                              request_id=rec.get("id"), agent=rec.get("agent"))
            except Exception:  # noqa: BLE001 - the agent log is best effort; the request itself is on disk
                log.exception("agentlogboek bijwerken faalde")

    def _step(self, rec: dict, kind: str, text: str, *, ref: str | None = None, author: str = "mens") -> dict | None:
        sid = rec.get("session")
        if not sid:
            return None
        try:
            return self.mgr.sessions.add_step(sid, {"kind": kind, "ref": ref or rec["id"], "text": text[:2000]},
                                              author=author, human=author == "mens")
        except (BadRequest, NotFound) as e:
            log.warning("tune: werkboekstap bij verzoek niet bewaard: %s", e)
            return None

    @staticmethod
    def _params(kind: Any, raw: Any) -> dict:
        if kind not in KINDS:
            why = NOT_REQUESTABLE.get(kind) if isinstance(kind, str) else None
            if why:
                raise Blocked(why)
            raise BadRequest(_t("Onbekend soort verzoek. Kies uit: {v}.", v=', '.join(KINDS)))
        if not isinstance(raw, dict):
            raise BadRequest(_t("'params' moet een object zijn."))
        extra = sorted(set(raw) - set(PARAMS[kind]))
        if extra:
            # charger_connected, serial, confirm ... never come from an agent: the human gives them when approving.
            raise BadRequest(_t("Onbekend veld in 'params' voor {kind}: {v}. Toegelaten: {v2}.", kind=kind, v=', '.join(str(x)[:40] for x in extra[:5]), v2=', '.join(PARAMS[kind])))
        return {k: v for k, v in raw.items() if v is not None}

    # ---- checks per kind (request time and approval time) ----
    def _check(self, kind: str, p: dict) -> tuple[dict, dict]:
        """(normalised params, check). Raises TuneBlocked (T2 or a blocking limit) / BadRequest / NotFound."""
        return getattr(self, f"_check_{kind}")(p)

    def _base_check(self, stock: Any, **extra: Any) -> dict:
        return {"stock": stock.id if stock is not None else None, "limits": self.mgr.limits_json(), "at": self.mgr._clock(),
                **extra}

    def _check_apply(self, p: dict) -> tuple[dict, dict]:
        from .manager import TuneBlocked, axis_edit_json, axis_needs_confirm, issue_json, parse_axis_edits, parse_edits
        mgr = self.mgr
        if p.get("proposal") is not None:
            pid = p["proposal"]
            prop = next((x for x in mgr.proposals if x["id"] == pid), None) if isinstance(pid, str) else None
            if prop is None:
                raise NotFound(_t("Dit voorstel bestaat niet (meer)."))
            if prop.get("applied_image"):
                raise BadRequest(_t("Dit voorstel is al toegepast."))
            src = {"image": prop["image"], "def": prop["def"], "profile": prop.get("profile"),
                   "note": p.get("note") or prop.get("note") or "",
                   "edits": [{k: e.get(k) for k in ("table", "row", "col", "value", "reason")}
                             for e in prop["editset"]["edits"]]}
            if prop["editset"].get("axis_edits"):
                src["axis_edits"] = [{k: e.get(k) for k in ("table", "axis", "index", "value", "reason")}
                                     for e in prop["editset"]["axis_edits"]]
            for k in ("image", "def", "edits", "axis_edits"):
                if k in p and p[k] != src[k]:
                    raise BadRequest(_t("'{k}' hoort niet bij voorstel {pid}: geef alleen het voorstel, of alleen de wijzigingen.", k=k, pid=pid))
            p = {**src, "proposal": pid}
        img, d = mgr._pair(p.get("image"), p.get("def"))
        edits = parse_edits(p.get("edits") if p.get("edits") is not None else [])
        axis_edits = parse_axis_edits(p.get("axis_edits"))
        if not edits and not axis_edits:
            raise BadRequest(_t("Er zijn geen wijzigingen om toe te passen."))
        tables = {t.name: t for t in d.tables}
        for i, e in enumerate(edits, 1):
            t = tables.get(e.table)
            if t is None:
                raise BadRequest(_t("Wijziging {i}: tabel '{v}' staat niet in deze definitie.", i=i, v=e.table[:80]))
            _cat, why = classify(t)
            if why is not None:
                raise TuneBlocked(_t("Verzoek geweigerd: '{name}' is een verboden tabel. {why}", name=t.name, why=why))
            if not e.reason.strip():
                raise BadRequest(_t("Wijziging {i}: geef een reden (waarom deze cel, wat verwacht je te meten).", i=i))
        for i, e in enumerate(axis_edits, 1):
            t = tables.get(e.table)
            if t is None:
                raise BadRequest(_t("As-wijziging {i}: tabel '{v}' staat niet in deze definitie.", i=i, v=e.table[:80]))
            _cat, why = classify(t)
            if why is not None:
                raise TuneBlocked(_t("Verzoek geweigerd: '{name}' is een verboden tabel. {why}", name=t.name, why=why))
            if not e.reason.strip():
                raise BadRequest(_t("As-wijziging {i}: geef een reden (waarom dit aspunt, wat verwacht je te meten).", i=i))
        profile = mgr._profile_arg(p)
        note = p.get("note")
        es = EditSet(edits=edits, profile=profile, author="mens", note=str(note)[:200] if isinstance(note, str) else "",
                     axis_edits=axis_edits)
        # An axis shift > 10 % is not refused here: the human confirms it when approving (needs: confirm_axis).
        issues = mgr._issues(d, img, es, axis_confirmed=True)
        issues_j = [issue_json(i) for i in issues]
        if blocking(issues):
            first = next(i for i in issues if i.severity == "blok")
            raise TuneBlocked(_t("Verzoek geweigerd: {message}", message=first.message), issues_j)
        stock = mgr._stock(img)
        norm = {"image": img.id, "def": d.id, "profile": profile, "note": es.note,
                "edits": [{"table": e.table, "row": e.row, "col": e.col, "value": e.value, "reason": e.reason} for e in edits]}
        if axis_edits:
            norm["axis_edits"] = [axis_edit_json(e) for e in axis_edits]
        if p.get("proposal"):
            norm["proposal"] = p["proposal"]
        diff = mgr._edits_with_context(d, img, edits, stock)
        n_tab = len({e.table for e in edits} | {e.table for e in axis_edits})
        extra = {"axis_edits": norm["axis_edits"], "axis_needs_confirm": axis_needs_confirm(issues)} if axis_edits else {}
        return norm, self._base_check(stock, issues=issues_j, diff=diff, **extra,
                                      summary=f"{len(edits)} wijziging(en)"
                                              + (f" en {len(axis_edits)} aspunt(en)" if axis_edits else "")
                                              + f" in {n_tab} kaart(en) op beeld {img.id[:12]}; een nieuw beeld, niets "
                                                "naar de auto.")

    def _check_export(self, p: dict) -> tuple[dict, dict]:
        mgr = self.mgr
        img = mgr._image(p.get("image"))
        d = mgr._def_for(img, p.get("def") if isinstance(p.get("def"), str) and p.get("def") else None)
        stock, diff, issues = mgr._edited_check(img, d)
        cells = sum(len(it.get("cells") or []) for it in diff if it.get("kind") == "tabel")
        return {"image": img.id, "def": d.id if d else None}, self._base_check(
            stock, issues=issues, diff=[{k: it.get(k) for k in ("kind", "table", "forbidden")} | {"count": len(it.get("cells") or [])}
                                        for it in diff[:100]],
            summary=f"Beeld {img.label or img.id[:12]} als zip (beeld + manifest) met {cells} gewijzigde cel(len) t.o.v. stock.")

    def _check_mark_stock(self, p: dict) -> tuple[dict, dict]:
        mgr = self.mgr
        img = mgr._image(p.get("image"))
        if img.source == "edited" or img.parent:
            raise BadRequest(_t("Een bewerkt beeld kan nooit stock worden; stock is het originele beeld van de ECU."))
        key = img.ecu_key
        norm: dict = {"image": img.id}
        if p.get("ecu") is not None:
            typed = mgr._typed_ecu_key(p["ecu"])
            if key and typed != key:
                raise BadRequest(_t("Dit beeld hoort bij een andere ECU dan opgegeven."))
            key = typed
            norm["ecu"] = {k: p["ecu"].get(k) for k in ("family", "hardware", "software", "serial") if p["ecu"].get(k)}
        cur = mgr.store.stock_for(key) if key else None
        if cur is not None and cur.id != img.id and cur.data != img.data:
            # Replacing the reference moves every later limit and T2 check; without a diff against the old stock a
            # forbidden change (immobilizer, emissions) could become "stock". Only the human does this, in the app.
            raise BadRequest(_t("Er is al een stock-beeld voor deze computer en dit beeld is er anders dan. Een AI kan het stock-beeld niet laten vervangen: doe dat zelf bij Beelden (Markeer als stock)."))
        replaced_id = cur.id if cur is not None and cur.id != img.id else None
        return norm, self._base_check(cur, ecu_key=key, replaces=replaced_id,
                                      summary=f"Beeld {img.label or img.id[:12]} wordt het stock-beeld"
                                              + (f" van {key}" if key else "")
                                              + (f" (in plaats van {cur.id[:12]})" if cur is not None and cur.id != img.id else "")
                                              + ". Elke grens wordt daarna tegen dit beeld gemeten.")

    def _check_set_limits(self, p: dict) -> tuple[dict, dict]:
        from . import profiles as prof
        from .manager import DRIVETRAIN_MAX_NM
        norm: dict = {}
        if "drivetrain_limit_nm" in p:
            n = _num(p["drivetrain_limit_nm"])
            if n is None or not 0 < n <= DRIVETRAIN_MAX_NM:
                raise BadRequest(_t("De koppelgrens moet een getal tussen 0 en {DRIVETRAIN_MAX_NM} Nm zijn.", DRIVETRAIN_MAX_NM=format(DRIVETRAIN_MAX_NM, ".0f")))
            norm["drivetrain_limit_nm"] = n
        if "profile" in p:
            if p["profile"] not in prof.PROFILES:
                raise BadRequest(_t("Onbekend profiel. Kies zuinig, koppel, levensduur of standaard."))
            norm["profile"] = p["profile"]
        if not norm:
            raise BadRequest(_t("Geef een koppelgrens (drivetrain_limit_nm) en/of een profiel."))
        now = self.mgr.limits_json()
        parts = []
        if "drivetrain_limit_nm" in norm:
            parts.append(f"koppelgrens van {now['drivetrain_limit_nm'] or 'geen'} naar {norm['drivetrain_limit_nm']:g} Nm")
        if "profile" in norm:
            parts.append(f"profiel van {now['profile']} naar {norm['profile']}")
        return norm, self._base_check(None, summary=" en ".join(parts).capitalize()
                                      + ". De koppelgrens komt uit de gegevens van je versnellingsbak: controleer ze zelf.")

    def _check_set_roles(self, p: dict) -> tuple[dict, dict]:
        mgr = self.mgr
        d = mgr._def(p.get("def"))
        roles = p.get("roles")
        if not isinstance(roles, dict) or not roles or len(roles) > MAX_ROLES:
            raise BadRequest(_t("'roles' moet een object {tabel: rol} zijn met 1 tot {MAX_ROLES} tabellen.", MAX_ROLES=MAX_ROLES))
        from .manager import TuneBlocked
        tables = {t.name: t for t in d.tables}
        current = mgr.defs.roles(d.id)
        diff = []
        for name, role in roles.items():
            t = tables.get(name)
            if t is None:
                raise BadRequest(_t("Tabel '{v}' staat niet in deze definitie.", v=str(name)[:80]))
            _cat, why = classify(t)
            if why is not None:
                raise TuneBlocked(_t("Verzoek geweigerd: '{name}' is een verboden tabel. {why}", name=t.name, why=why))
            if role is not None and role not in ROLES:
                raise BadRequest(_t("Onbekende rol '{v}'. Kies een van: {v2}.", v=str(role)[:40], v2=', '.join(ROLES)))
            diff.append({"table": name, "from": current.get(name, t.role), "to": role})
        return {"def": d.id, "roles": dict(roles)}, self._base_check(
            None, diff=diff, summary=f"{len(diff)} rol(len) in definitie {d.name[:60]}. De rol bepaalt hoeveel een "
                                     "tabel mag veranderen (T3).")

    def _check_flash(self, p: dict) -> tuple[dict, dict]:
        from .manager import TuneBlocked
        mgr = self.mgr
        img = mgr._image(p.get("image"))
        def_id = p.get("def") if isinstance(p.get("def"), str) and p.get("def") else None
        problem, issues = mgr._policy_problem(img, def_id)
        if problem:
            raise TuneBlocked(_t("Verzoek geweigerd: {problem}", problem=problem), issues)
        d = mgr._def_for(img, def_id)
        _stock, fdiff, _iss = mgr._edited_check(img, d)        # cannot raise here: _policy_problem ran the same check
        notes = [f"Bron van het beeld: {img.source or 'onbekend'}."]
        if mgr.ident is None:
            notes.append("De motorcomputer is nog niet herkend.")
        elif img.ecu_key != mgr.ident.key:
            notes.append("Het beeld is niet aan de herkende computer gekoppeld.")
        return {"image": img.id, "def": d.id if d else None}, self._base_check(
            mgr._stock(img), issues=issues, notes=notes,
            diff=[{k: it.get(k) for k in ("kind", "table", "forbidden")} | {"count": len(it.get("cells") or [])}
                  for it in fdiff[:100]],
            summary=f"Beeld {img.label or img.id[:12]} naar de motorcomputer schrijven. Bij goedkeuren geef jij de "
                    "bevestiging van de acculader en typ je het serienummer; alle schrijfvoorwaarden worden opnieuw gecontroleerd.")

    def _check_mapfind_save(self, p: dict) -> tuple[dict, dict]:
        """v5: found maps -> a new AutoCAN JSON definition. Never with roles (that is set_roles, its own request) and never a
        forbidden table (mapfind refuses those names, T2)."""
        svc = (getattr(self.mgr, "pro", None) or {}).get("mapfind")
        if not svc or svc is True:
            raise Blocked(_t("De kaartzoeker is niet beschikbaar in deze AutoCAN."))
        maps = p.get("maps")
        if not isinstance(maps, list) or not maps or len(maps) > MAX_FOUND_MAPS:
            raise BadRequest(_t("'maps' moet een lijst van 1 tot {MAX_FOUND_MAPS} gevonden kaarten zijn ({id, name, ...}).", MAX_FOUND_MAPS=MAX_FOUND_MAPS))
        clean = []
        for m in maps:
            if not isinstance(m, dict):
                raise BadRequest(_t("Elke kaart in 'maps' is een object {id, name, scale?, unit?}."))
            clean.append({k: v for k, v in m.items() if k != "role"})
        name = p.get("name") if isinstance(p.get("name"), str) else ""
        raw, warnings, img = svc._export({"image": p.get("image"), "name": name, "maps": clean}, False)
        tables = json.loads(raw).get("tables") or []
        norm = {"image": img.id, "name": name[:160], "maps": clean}
        return norm, self._base_check(None, warnings=warnings[:20], tables=[t.get("name") for t in tables][:MAX_FOUND_MAPS],
                                      summary=f"{len(tables)} gevonden kaart(en) uit beeld {img.label or img.id[:12]} als nieuwe "
                                              "kaartdefinitie bewaren (categorie 'overig', zonder rol). Niets aan het beeld "
                                              "of de auto verandert.")

    def _check_checksum_fix(self, p: dict) -> tuple[dict, dict]:
        from .pro.checksums_routes import fix_preview
        norm, info = fix_preview(self.mgr, p)
        if info["already_ok"]:
            raise BadRequest(_t("De checksums van dit beeld kloppen al: er valt niets te corrigeren."))
        img = self.mgr._image(norm["image"])
        return norm, self._base_check(None, plugin=info["plugin"],
                                      summary=f"Checksums van beeld {img.label or img.id[:12]} corrigeren met {info['plugin']}. "
                                              "Dat geeft een nieuw beeld; het origineel blijft zoals het is. Niets gaat "
                                              "naar de auto.")

    # ---- agent side ----
    def create(self, body: Any, *, human: Any, author: str) -> dict:
        if not isinstance(body, dict):
            raise BadRequest(_t("Stuur een object {kind, params, reason}."))
        kind = body.get("kind")
        reason = body.get("reason")
        if not isinstance(reason, str) or len(reason.strip()) < 10:
            raise BadRequest(_t("Geef een reden van minstens 10 tekens: waarom dit, en wat je daarna meet."))
        params = self._params(kind, body.get("params"))
        sid = body.get("session")
        if sid is not None:
            self.mgr.sessions.check_writable(sid)
        norm, check = self._check(kind, params)
        who = "mens" if human is True else agent_label(author)
        rec = self.store.create({"kind": kind, "params": norm, "agent": who, "reason": reason.strip()[:1000],
                                 "session": sid, "check": check})
        self._step(rec, "proposal", f"Verzoek: {KIND_NL[kind]}. {rec['reason']}", author=who)
        self._audit("verzoek", rec, who, check.get("summary", ""))
        return {"request": self.public(rec, True),
                "text": "Niets uitgevoerd. Dit is een verzoek: alleen een mens kan het in de app goedkeuren (Tunen > AI > "
                        "Verzoeken). Volg het met tune_request_status."}

    def public(self, rec: dict, trusted: bool) -> dict:
        out = {k: v for k, v in rec.items() if k != "mac"}
        out["kind_nl"] = KIND_NL.get(rec.get("kind"), rec.get("kind"))
        out["state_nl"] = STATE_NL.get(rec.get("state"), rec.get("state"))
        out["trusted"] = trusted
        if not trusted:
            out["warning"] = TAMPERED_NL
        out["needs"] = (["confirm", "charger_connected", "serial"] if rec.get("kind") == "flash" else
                        ["confirm", "drivetrain_limit_nm"] if rec.get("kind") == "set_limits"
                        and "drivetrain_limit_nm" in (rec.get("params") or {}) else
                        ["confirm", "confirm_axis"] if rec.get("kind") == "apply"
                        and (rec.get("check") or {}).get("axis_needs_confirm") else ["confirm"])
        return out

    def list(self) -> dict:
        items, ok = self.store.items()
        out = [self.public(i, ok and self.store._item_ok(i)) for i in sorted(items, key=lambda i: i.get("created") or 0,
                                                                               reverse=True)]
        return {"items": out, "open": sum(1 for i in items if i.get("state") == "wacht"), "trusted": ok,
                "warning": None if ok else TAMPERED_NL,
                "text": "Verzoeken doen niets tot een mens ze in de app goedkeurt. Ze vervallen na 24 uur."}

    def get(self, rid: str) -> dict:
        rec, ok = self.store.get(rid)
        return self.public(rec, ok)

    # ---- the human's side ----
    def reject(self, rid: str, body: Any, *, human: Any) -> dict:
        from .manager import _require_human
        _require_human(human, "Een verzoek weigeren")
        reason = body.get("reason") if isinstance(body, dict) and isinstance(body.get("reason"), str) else ""
        rec = self.store.reject(rid, reason)
        self._step(rec, "note", f"Verzoek {rec['id']} ({KIND_NL[rec['kind']]}) geweigerd door de mens"
                                + (f": {reason[:300]}" if reason else "."))
        self._audit("geweigerd", rec, "mens", reason)
        return self.public(rec, True)

    async def approve(self, rid: str, body: Any, *, human: Any) -> dict:
        from .manager import TuneBlocked, _require_human
        _require_human(human, "Een verzoek goedkeuren")
        if not isinstance(body, dict) or body.get("confirm") is not True:
            raise BadRequest(_t("Bevestig dat je dit verzoek wilt uitvoeren (confirm: true)."))
        rec, ok = self.store.get(rid)
        if not ok:
            raise Blocked(TAMPERED_NL)
        if rec.get("state") != "wacht":
            raise Blocked(_t("Dit verzoek is al afgehandeld (status: {v}). Een verzoek wordt hoogstens één keer uitgevoerd.", v=STATE_NL.get(rec.get('state'), rec.get('state'))))
        kind, params = rec["kind"], rec["params"]
        if kind == "set_limits" and "drivetrain_limit_nm" in params and \
                _num(body.get("drivetrain_limit_nm")) != params["drivetrain_limit_nm"]:
            raise BadRequest(_t("Typ de koppelgrens van het verzoek zelf over (uit de gegevens van je versnellingsbak) om te bevestigen."))
        if kind == "apply" and (rec.get("check") or {}).get("axis_needs_confirm") and body.get("confirm_axis") is not True:
            raise BadRequest(_t("Een aspunt verschuift meer dan 10 % t.o.v. stock. Bevestig dat apart (confirm_axis: true) als je dat zeker wilt."))
        if kind == "flash":
            if body.get("charger_connected") is not True:
                raise BadRequest(_t("Bevestig dat de acculader aangesloten is en aanstaat (charger_connected: true)."))
            if not isinstance(body.get("serial"), str) or not body["serial"].strip():
                raise BadRequest(_t("Typ het serienummer van de motorcomputer over."))
        # Re-check with the current state of stock, limits and policy. A changed stock image ends the request.
        try:
            norm, check = self._check(kind, dict(params))
            if norm != params:
                raise TuneBlocked(_t("Het verzoek past niet meer bij de huidige gegevens (beeld, definitie of voorstel veranderd)."))
            if rec["check"].get("stock") != check.get("stock"):
                raise TuneBlocked(_t("Het stock-beeld is veranderd sinds dit verzoek: AutoCAN voert het niet meer uit. Vraag je AI om een nieuw verzoek tegen het huidige stock-beeld."))
        except (Blocked, BadRequest, NotFound) as e:
            self.store.claim(rid)
            self.store.finish(rid, error=f"Hercontrole bij goedkeuren: {e}")
            self._step(rec, "note", f"Verzoek {rid} niet uitgevoerd: de hercontrole bij goedkeuren blokkeerde ({e}).")
            self._audit("geblokkeerd", rec, "mens", str(e))
            raise
        if kind == "flash":
            await self._flash_ready(params, body)        # T4 problems keep the request waiting (fix, then approve again)
        self.store.claim(rid)
        try:
            result = await self._execute(kind, params, body, rec)
        except Exception as e:
            msg = str(e) or type(e).__name__
            self.store.finish(rid, error=msg[:500], recheck=check)
            self._step(rec, "note", f"Verzoek {rid} ({KIND_NL[kind]}) goedgekeurd maar mislukt: {msg[:300]}")
            self._audit("fout", rec, "mens", msg)
            raise
        done = self.store.finish(rid, result=result, recheck=check)
        ref = None
        if kind in ("apply", "checksum_fix") and isinstance(result, dict) and isinstance(result.get("image"), dict):
            ref = result["image"].get("id")
        self._step(rec, "applied" if kind in ("apply", "flash") else "note",
                   f"Verzoek {rid} ({KIND_NL[kind]}) goedgekeurd en uitgevoerd door de mens."
                   + (" Het schrijven loopt; volg het bij Schrijven." if kind == "flash" else ""),
                   ref=ref or params.get("image") or rid)
        self._audit("uitgevoerd", rec, "mens", check.get("summary", ""))
        return self.public(done, True)

    async def _flash_ready(self, params: dict, body: dict) -> None:
        """The human's T4 confirmation for exactly this image: a dry-run (no bus traffic) and the full preflight with the
        human's charger confirmation and typed serial. Problems raise before the request is claimed."""
        from .manager import TuneBlocked
        mgr = self.mgr
        img = mgr._image(params["image"])
        # Always run it fresh: it sends nothing on the bus, and an older dry-run may have expired (max 1 h) or belong to a
        # rebuilt job.
        st = await mgr.flash_start({"image": img.id, "def": params.get("def"), "dry_run": True}, human=True)
        if mgr._view.get("dry_run_done_for") != img.id:
            probs = (st.get("dry_result") or {}).get("problems") or ["De proefrun lukte niet."]
            raise TuneBlocked(_t("Proefrun mislukt: {v}", v=probs[0]), problems=probs)
        pre = await mgr.preflight({"image": img.id, "def": params.get("def"), "charger_connected": True,
                                   "serial": body["serial"].strip()}, human=True)
        if not pre["ok"]:
            raise TuneBlocked(pre["problems"][0], pre.get("issues"), pre["problems"])

    async def _execute(self, kind: str, params: dict, body: dict, rec: dict) -> Any:
        mgr = self.mgr
        if kind == "apply":
            # the werkboek step is written by approve() (one "applied" step that names the request)
            res = mgr.apply({**params, "note": params.get("note") or f"verzoek {rec['id']}",
                             "confirm_axis": body.get("confirm_axis") is True}, human=True)
            return {"image": res["image"], "issues": res["issues"], "checksum": res["checksum"],
                    "checksum_fixed": res["checksum_fixed"]}
        if kind == "export":
            name, data = mgr.export(params["image"], params.get("def"), human=True)
            out = mgr.home / "tune" / "exports"
            out.mkdir(parents=True, exist_ok=True)
            path = out / name
            path.write_bytes(data)
            return {"file": name, "path": str(path), "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "download": f"/api/tune/export/{params['image']}" + (f"?def={params['def']}" if params.get("def") else "")}
        if kind == "mark_stock":
            return {"image": mgr.mark_stock(params["image"], {"confirm": True, **({"ecu": params["ecu"]} if params.get("ecu")
                                                                                   else {})}, human=True)}
        if kind == "set_limits":
            return {"limits": mgr.set_limits({**params, "confirm": True}, human=True)}
        if kind == "set_roles":
            roles = {}
            for table, role in params["roles"].items():
                roles = mgr.set_role(params["def"], {"table": table, "role": role}, human=True)["roles"]
            return {"roles": roles}
        if kind == "mapfind_save":
            svc = (getattr(mgr, "pro", None) or {}).get("mapfind")
            raw, warnings, img = svc._export(params, False)
            return {"def": mgr.import_def(raw, f"autocan-kaarten-{img.id[:8]}.json"), "warnings": warnings}
        if kind == "checksum_fix":
            from .pro.checksums_routes import fix_image
            return fix_image(mgr, params, author="mens")
        if kind == "flash":
            return {"flash": await mgr.flash_start({"image": params["image"], "def": params.get("def"),
                                                    "serial": body["serial"].strip(), "charger_connected": True},
                                                   human=True)}
        raise BadRequest(_t("Onbekend soort verzoek."))

    # ---- read-only checks an agent may run itself (never a write, never counted as the human's dry-run) ----
    async def agent_preflight(self, body: Any) -> dict:
        mgr = self.mgr
        b = body if isinstance(body, dict) else {}
        img = mgr._image(b.get("image"))
        job = mgr._flash_job()
        battery = await mgr._refresh()
        backup_id = mgr._backup_id(job)
        problem, issues = mgr._policy_problem(img, b.get("def"))
        problems = job.preflight(img.data, battery_v=battery, charger_confirmed=False, typed_serial=None,
                                 backup_id=backup_id, human=False)
        if img.ecu_key != job.ident.key:
            problems.append("Het gekozen beeld is niet aan deze computer gekoppeld.")
        if problem:
            problems.append(problem)
        checks = mgr._checks(job, img, battery, False, False, backup_id, problem)
        # Structured, not word matching: only checks that are the human's own count as "except human". A dry-run is the
        # human's step at approval (AutoCAN does it then); a battery that is too low is not.
        blocking_checks = [c for c in checks if c["ok"] is not True and not c["human"] and c["id"] != "dry_run"]
        return {"ok_except_human": not blocking_checks,
                "problems": problems, "issues": issues, "backup_id": backup_id,
                "checks": checks,
                "text": "Alleen gecontroleerd, niets gewijzigd. De acculader bevestigen, het serienummer overtypen en het "
                        "schrijven starten doet alleen de mens, bij het goedkeuren van een verzoek."}

    async def agent_dry_run(self, body: Any) -> dict:
        mgr = self.mgr
        b = body if isinstance(body, dict) else {}
        img = mgr._image(b.get("image"))
        job = mgr._flash_job()
        saved = dict(job._dry_runs)
        try:
            res = await job.dry_run(img.data)          # FlashJob.dry_run sends nothing on the bus
        finally:
            job._dry_runs.clear()                      # an agent's dry-run never counts as the human's (T4)
            job._dry_runs.update(saved)
        problem, issues = mgr._policy_problem(img, b.get("def"))
        if problem:
            res = {**res, "ok": False, "problems": [*res.get("problems", []), problem]}
        return {**res, "issues": issues, "counts_for_flash": False,
                "text": "Proefrun zonder busverkeer: er is niets naar de motorcomputer gestuurd. Bij het goedkeuren doet "
                        "AutoCAN een eigen proefrun voor de mens."}
