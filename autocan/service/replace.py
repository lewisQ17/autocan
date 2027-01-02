"""Module vervangen (ABRITES-stijl, zonder startonderbreker): oude module vastleggen, nieuwe lezen, verschil, plan.

Comfortmodule: variantcodering kopieren via het bestaande codeerpad (session.coding: back-up, teruglezen, ongedaan maken).
Rijkritische module: alleen recepten (proxi-uitlijning, adaptaties) die de UI in de wizard opent. Startonderbreker, sleutel, RF-hub,
VIN en serienummer worden nooit gekopieerd.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ..functions import learn as fl
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from ..core.model import AdapterError, Blocked

ID_RE = re.compile(r"^[a-f0-9]{12}$")
RECIPE_CATS = {"module", "adas", "stuur", "bak", "motor", "remmen", "accu"}
IDENT_RANGE = range(0xF180, 0xF1A0)      # standaard identificatie-DID's: nooit kopieren
MAX_DIDS = 8


def _fallback_never() -> tuple[frozenset, frozenset]:
    return frozenset({"immo", "keyless", "wcm", "peps", "sgw"}), frozenset({0xF190, 0xF18C})


def _rules():
    try:
        from . import forbidden
        return frozenset(forbidden.NEVER_ROLES), frozenset(forbidden.FORBIDDEN_WRITE_DIDS), forbidden.text_forbidden
    except ImportError:
        n, d = _fallback_never()
        return n, d, (lambda t: None)


def _role(ecu: dict) -> tuple[str | None, bool]:
    try:
        from . import roles
        r = roles.role_of(ecu)
        return r, roles.is_critical_role(r)
    except ImportError:
        return None, True


def _did(v: Any) -> int:
    try:
        n = int(v, 16) if isinstance(v, str) else int(v)
    except (TypeError, ValueError):
        raise BadRequest(_t("Ongeldige DID."))
    if isinstance(v, bool) or not 0 <= n <= 0xFFFF:
        raise BadRequest(_t("Ongeldige DID."))
    return n


class ModuleReplacement:
    def __init__(self, session: Any, home: Path | str | None = None, clock=time.time):
        self.s = session
        if home is None:
            from ..session.paths import home as _home
            home = _home()
        self.dir = Path(home) / "service" / "replace"
        self._clock = clock

    # ---- helpers ------------------------------------------------------------------------------------------
    def _ecus(self) -> list[dict]:
        return list(((getattr(self.s, "vehicle", None) or {}).get("ecus") or []))

    def _ecu(self, key: str) -> dict:
        for e in self._ecus():
            if e.get("key") == key:
                return e
        raise NotFound(_t("Deze module staat niet in de laatste scan."))

    def _file(self, kind: str, rid: str) -> Path:
        if not isinstance(rid, str) or not ID_RE.match(rid):
            raise NotFound(_t("Dit bestaat niet."))
        return self.dir / kind / f"{rid}.json"

    def _put(self, kind: str, rid: str, obj: dict) -> None:
        p = self._file(kind, rid)
        p.parent.mkdir(parents=True, exist_ok=True)
        write_text_durable(p, json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True))

    def _get(self, kind: str, rid: str) -> dict:
        try:
            return safe_loads(self._file(kind, rid).read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise NotFound(_t("Dit bestaat niet (meer).")) from e

    def _classify(self, ecu: dict) -> dict:
        never, _, text_forbidden = _rules()
        role, critical = _role(ecu)
        name = ecu.get("name") or ecu.get("key")
        base = {"key": ecu.get("key"), "name": name, "role": role, "critical": critical, "offered": True, "mode": "coderen", "reason_nl": None}
        if role in never or role == "rfhub":
            return {**base, "offered": False, "mode": "geweigerd",
                    "reason_nl": "Startonderbreker, sleutels, RF-hub en keyless vervangt AutoCAN niet: dat kan alleen een erkende werkplaats."}
        if role is None or text_forbidden(str(name or "")):
            return {**base, "offered": False, "mode": "geweigerd",
                    "reason_nl": "AutoCAN herkent deze module niet goed genoeg om hem veilig te vervangen."}
        if critical:
            return {**base, "mode": "alleen_recepten",
                    "reason_nl": "Rijkritische module: alleen via recepten (proxi-uitlijning, adaptaties), geen vrije codering."}
        return base

    def candidates(self) -> dict:
        items = [self._classify(e) for e in self._ecus() if e.get("tx_id") is not None]
        return {"items": items, "note_nl": "Module vervangen werkt alleen voor modules zonder startonderbreker. Niet op een echte auto getest."}

    # ---- snapshot -----------------------------------------------------------------------------------------
    def _default_dids(self, key: str) -> list[int]:
        try:
            blk = self.s.coding.catalog().get("block")
        except Exception:  # noqa: BLE001
            blk = None
        if blk and blk.get("ecu") == key and blk.get("did") is not None:
            return [int(blk["did"])]
        return []

    def _usable_dids(self, dids: list[int]) -> list[int]:
        _, bad, _ = _rules()
        return [d for d in dids if d not in bad and d not in IDENT_RANGE]

    async def snapshot(self, key: str, dids: Any = None) -> dict:
        ecu = self._ecu(key)
        info = self._classify(ecu)
        if not info["offered"]:
            raise BadRequest(info["reason_nl"])
        wanted = [_did(d) for d in dids] if dids else self._default_dids(key)
        if len(wanted) > MAX_DIDS:
            raise BadRequest(_t("Maximaal {MAX_DIDS} codeblokken tegelijk.", MAX_DIDS=MAX_DIDS))
        use = self._usable_dids(wanted)
        skipped = [d for d in wanted if d not in use]
        if not use:
            raise BadRequest(_t("Geef op welk codeblok je wilt vastleggen (lees het eerst bij Coderen), of kies een ander blok. Identificatie-nummers, VIN en serienummer worden nooit gekopieerd."))
        blocks = {}
        for d in use:
            r = await self.s.coding.read(key, d)        # alleen lezen
            blocks[f"{d:04X}"] = r["hex"]
        sid = uuid.uuid4().hex[:12]
        self._put("snapshots", sid, {"id": sid, "key": key, "name": ecu.get("name"), "role": info["role"], "created": self._clock(),
                                     "blocks": blocks, "skipped": [f"{d:04X}" for d in skipped]})
        return {"snapshot_id": sid, "dids": list(blocks), "skipped_nl": [f"Blok {d:04X} wordt nooit gekopieerd." for d in skipped]}

    # ---- plan ---------------------------------------------------------------------------------------------
    def _recipes_for(self, key: str) -> list[str]:
        eng = getattr(getattr(self.s, "v6", None), "engine", None)
        if eng is None:
            return []
        try:
            items = eng.recipes(key, "service")
        except Exception:  # noqa: BLE001
            return []
        return [r["id"] for r in items if r.get("category") in RECIPE_CATS]

    async def plan(self, key: str, snapshot_id: str, index_base: Any = None) -> dict:
        ecu = self._ecu(key)
        info = self._classify(ecu)
        if not info["offered"]:
            raise BadRequest(info["reason_nl"])
        snap = self._get("snapshots", snapshot_id)
        if snap.get("key") != key:
            raise BadRequest(_t("Deze momentopname hoort bij een andere module."))
        pid = uuid.uuid4().hex[:12]
        plan = {"id": pid, "snapshot_id": snapshot_id, "key": key, "mode": info["mode"], "coding_changes": [], "recipes": [],
                "refused_nl": [], "applied": False, "backups": [], "created": self._clock(), "index_base": index_base}
        if info["critical"]:
            plan["recipes"] = self._recipes_for(key)
            plan["refused_nl"].append("Een rijkritische module codeert AutoCAN niet. Gebruik de recepten hieronder in de wizard.")
        else:
            plan["coding_changes"], refused = await self._diff(key, snap, index_base)
            plan["refused_nl"] += refused
            plan["recipes"] = self._recipes_for(key)
        self._put("plans", pid, plan)
        return {"plan_id": pid, "coding_changes": plan["coding_changes"], "recipes": plan["recipes"], "refused_nl": plan["refused_nl"]}

    async def _diff(self, key: str, snap: dict, index_base: Any) -> tuple[list[dict], list[str]]:
        changes: list[dict] = []
        refused: list[str] = []
        for did_s, old_hex in snap["blocks"].items():
            did = int(did_s, 16)
            new = await self.s.coding.read(key, did)
            try:
                d = fl.diff_dumps(old_hex, new["hex"], index_base)
            except BadRequest as e:
                refused.append(f"Blok {did_s}: {e}")
                continue
            if d["identical"]:
                continue
            for c in d["changes"]:
                if c["byte_no"] is None:
                    refused.append(f"Blok {did_s}, byte {c['byte_no_als_0']} of {c['byte_no_als_1']}: de nummering is niet te bewijzen. Geef zelf op of je vanaf 0 of 1 telt.")
                    continue
                ch = {"byte": c["byte_no"], "value": int(c["before"], 16)}
                try:
                    await self.s.coding.plan(key, did, [ch], index_base=index_base if index_base in (0, 1) else d["index_base"]["base"])
                except (Blocked, BadRequest) as e:
                    refused.append(f"Blok {did_s}, byte {c['byte_no']}: {e}")
                    continue
                changes.append({"did": did_s, "byte": c["byte_no"], "before": c["after"], "after": c["before"], "change": ch})
        return changes, refused

    # ---- apply / undo (mens) ------------------------------------------------------------------------------
    async def apply(self, plan_id: str, *, human: bool, charger_connected: bool = False) -> dict:
        if not human:
            raise BadRequest(_t("Alleen een mens kan een vervangingsplan toepassen."))
        plan = self._get("plans", plan_id)
        if plan.get("applied"):
            raise BadRequest(_t("Dit plan is al toegepast. Maak een nieuw plan of zet het ongedaan."))
        if not plan["coding_changes"]:
            raise BadRequest(_t("Dit plan heeft geen codering om toe te passen. Gebruik de recepten in de wizard."))
        by_did: dict[str, list[dict]] = {}
        for c in plan["coding_changes"]:
            by_did.setdefault(c["did"], []).append(c["change"])
        results: list[dict] = []
        backups = [b for b in plan["backups"] if b]
        problem: str | None = None
        for did_s, chs in by_did.items():
            did = int(did_s, 16)
            try:
                p = await self.s.coding.plan(plan["key"], did, chs, index_base=plan.get("index_base") if plan.get("index_base") in (0, 1) else None)
                r = await self.s.coding.apply(p["plan_id"], True, charger_connected)
            except AdapterError as e:
                if not results:
                    raise                               # nothing written yet: the plain error says it all
                problem = f"Blok {did_s}: {e}"
                results.append({"did": did_s, "verified": False, "written": False})
                break
            if r.get("backup") and r.get("written") is not False:
                backups.append(r["backup"])
                plan["backups"] = backups
                self._put("plans", plan_id, plan)       # after every block: undo keeps working whatever happens next
            good = r.get("ok") is True and r.get("verified") is True
            results.append({"did": did_s, "verified": good, "written": True if good else r.get("written")})
            if not good:
                problem = f"Blok {did_s}: {r.get('explain') or 'de module bevestigde de wijziging niet.'}"
                break
        if problem is not None:
            todo = [d for d in by_did if d not in {r["did"] for r in results if r["verified"]}]
            text = f"Niet (volledig) toegepast. {problem} Niet overgenomen: {', '.join(todo)}."
            if backups:
                text += " Wat al geschreven is kun je ongedaan maken."
            return {"applied": False, "results": results, "backups": backups, "text_nl": text}
        plan["applied"] = True
        self._put("plans", plan_id, plan)
        return {"applied": True, "results": results, "backups": backups,
                "text_nl": "Toegepast, teruggelezen en back-up gemaakt. Je kunt dit ongedaan maken."}

    async def undo(self, plan_id: str, *, human: bool, charger_connected: bool = False) -> dict:
        if not human:
            raise BadRequest(_t("Alleen een mens kan een vervangingsplan ongedaan maken."))
        plan = self._get("plans", plan_id)
        if not plan.get("backups"):
            raise BadRequest(_t("Dit plan is niet toegepast: er valt niets ongedaan te maken."))
        out: list[dict] = []
        for b in reversed([b for b in plan["backups"] if b]):
            r = await self.s.coding.restore(b, True, charger_connected)
            good = r.get("ok") is True and r.get("verified") is True
            out.append({"backup": b, "verified": good})
            if not good:
                return {"undone": False, "results": out,
                        "text_nl": f"Terugzetten is niet (volledig) gelukt. {r.get('explain') or ''} De back-up blijft bewaard: probeer het opnieuw.".replace("  ", " ")}
            plan["backups"] = [x for x in plan["backups"] if x != b]
            self._put("plans", plan_id, plan)
        plan["applied"] = False
        plan["backups"] = []
        self._put("plans", plan_id, plan)
        return {"undone": True, "results": out, "text_nl": "Teruggezet naar de toestand van vóór het toepassen."}
