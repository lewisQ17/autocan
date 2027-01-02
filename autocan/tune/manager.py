"""TuneManager: the one object behind /api/tune/* (docs/V4.md). It glues the owners' modules together and holds the
small amount of state that belongs to none of them: the identified computer, the confirmed drivetrain limit, the
human-only plug-in toggle, which definition an edited image was made with, and agent proposals.

Who may do what is decided twice: the routes pass `human=` (only the app's own UI token counts), and every method that
changes something refuses `human is not True` itself, so the rule holds however the manager is called (docs/V4.md T4, T6).
Nothing here has been tested on a real car or a real engine computer.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import hashlib
import io
import json
import logging
import math
import re
import time
import uuid
import zipfile
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from ..core.model import AdapterError, Blocked, Busy, Capability, NotConnected, Unsupported
from ..protocols.uds import Uds, UdsNegative
from ..session import paths
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from . import checksum as ck
from . import families as fam
from . import plugins as plg
from . import profiles as prof
from .datalog import (COLUMN_KEYS, COLUMN_LABELS, COLUMN_UNITS, EXTRA_COL_RE, HZ_MAX, HZ_MIN, LOG_ID_RE, DatalogError,
                      TuneLogger, analyse, compare_logs, health_json, load_log, logs_dir, query_log, wot_json)
from .defs import DefError, load_def
from .defs.project import open_project, to_definition
from .flash import (PHASES, FlashAborted, FlashError, FlashJob, blocks_of, dismiss_interrupted_flash, inside,
                    interrupted_flash)
from .ident import identify, ident_json
from .image import ImageError, ImageStore, apply_editset, diff_images
from .logimport import MAX_IMPORT_BYTES, parse_csv, save_import
from .model import ROLES, AxisEdit, CalDef, CalImage, Edit, EcuIdent, EditSet, LimitIssue
from . import policy
from .policy import Limits, OIL_ADVICE, blocking, check_editset, classify
from .requests import TuneRequests
from .sessions import SessionStore
from .tables import TableError, axis_span, is_editable, read_table, table_span

log = logging.getLogger("autocan.tune.manager")
# The rules for forbidden tables as they are now: what was worked out with other rules is worked out again.
FORBIDDEN_RULES = hashlib.sha256(json.dumps(["places-2", policy.FORBIDDEN, policy.LAMBDA_WORDS, policy.LAMBDA_CONTEXT, policy.MONITOR_WORDS,
                                             policy.SWITCH_WORDS], sort_keys=True).encode()).hexdigest()[:16]

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_EDITS = 5000
MAX_PROPOSALS = 50
LOG_DID_MAX = 8                            # extra manufacturer DIDs per log (each read at most once a second, service 0x22)
LIVE_WAIT_MAX = 10.0                       # s a live read may wait for new rows (the agent loopback times out at 25 s)
_BUS_KEY_RE = re.compile(r"^[a-z][a-z0-9_.]{0,119}$")
_DID_RE = re.compile(r"^(0[xX])?[0-9a-fA-F]{4}$")
MAX_SERIES = 1500
ENGINE_TX_DEFAULT = 0x7E0                  # OBD engine request id (11-bit); the human can pick another computer
HAND_MIN_V, HAND_MAX_V = 9.0, 16.0         # a typed battery voltage outside this is a typing error for a 12 V car
DRIVETRAIN_MAX_NM = 5000.0                 # sanity bound for a typed value, not a fact about any gearbox

LOG_ACTIVE_NL = "Er loopt een log of extra uitlezing; stop die eerst (bij het schrijven stopt AutoCAN ze zelf)."
NOT_TESTED_NL = "Niet getest op een echte auto of een echte motorcomputer."
HUMAN_ONLY_NL = "Dit kan alleen een mens, in de AutoCAN-app zelf. Agents, scripts en AI kunnen dit nooit."
LEGAL_NL = (
    "Meer vermogen of koppel: meld de aanpassing aan je verzekeraar.",
    "Aanpassingen aan uitlaat- of emissiesystemen zijn verboden; AutoCAN weigert die tabellen altijd.",
    "Een aangepaste auto kan bij de keuring afgekeurd worden. Dat blijft jouw verantwoordelijkheid.",
)
HONESTY_NL = (
    NOT_TESTED_NL,
    "Voor een Magneti Marelli MM10JA (Alfa Romeo Giulia/Stelvio 2.0) bestaat geen openbare, open manier om via OBD te "
    "schrijven. Lees het beeld met een tool (bv. Autotuner of KESS3), importeer het hier, en schrijf het aangepaste beeld "
    "terug met die tool.",
    "AutoCAN schrijft zelf alleen een computer waarvoor een methode-plug-in bestaat; vandaag is dat enkel de simulator.",
    "Checksums, beveiligingssleutels en handtekeningen van echte motorcomputers zitten niet in AutoCAN.",
)
_STATE_MAP = {"klaar": "idle", "bezig": "running", "gelukt": "done", "mislukt": "failed", "afgebroken": "aborted"}


class TuneBlocked(Blocked):
    """A refusal that carries the limit issues (shown by the UI next to the cells)."""

    def __init__(self, message: str, issues: list[dict] | None = None, problems: list[str] | None = None):
        super().__init__(message)
        self.issues = issues or []
        self.problems = problems or []

    def to_json(self) -> dict:
        out: dict = {}
        if self.issues:
            out["issues"] = self.issues
        if self.problems:
            out["problems"] = self.problems
        return out


def _require_human(human: Any, what: str = "") -> None:
    if human is not True:
        raise Blocked((what + ": " if what else "") + HUMAN_ONLY_NL)


def _wrap(e: Exception) -> BadRequest:
    return BadRequest(str(e) or "Ongeldige invoer.")


def issue_json(i: LimitIssue) -> dict:
    return {"severity": i.severity, "table": i.table, "message": i.message, "cells": [list(c) for c in i.cells],
            "rule": i.rule}


def image_json(img: CalImage) -> dict:
    d = {k: v for k, v in asdict(img).items() if k != "data"}
    d["family"] = family_of_key(img.ecu_key)
    return d


def family_of_key(ecu_key: str | None) -> str | None:
    if not isinstance(ecu_key, str) or not ecu_key:
        return None
    head = ecu_key.split(":", 1)[0]
    return None if head in ("", "onbekend") else head


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _parse_addr(v: Any) -> int:
    if isinstance(v, bool):
        raise BadRequest(_t("Ongeldig diagnose-adres."))
    if isinstance(v, int):
        n = v
    elif isinstance(v, str) and re.fullmatch(r"(0[xX])?[0-9a-fA-F]{1,8}", v.strip()):
        n = int(v.strip(), 16)
    else:
        raise BadRequest(_t("Het diagnose-adres moet hex zijn, bv. 7E0."))
    if not 0 <= n <= 0x1FFFFFFF:
        raise BadRequest(_t("Ongeldig diagnose-adres."))
    return n


def parse_edits(raw: Any) -> list[Edit]:
    if not isinstance(raw, list):
        raise BadRequest(_t("'edits' moet een lijst zijn."))
    if len(raw) > MAX_EDITS:
        raise BadRequest(_t("Te veel wijzigingen in één keer (max {MAX_EDITS}).", MAX_EDITS=MAX_EDITS))
    out = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            raise BadRequest(_t("Wijziging {v} is geen object.", v=i + 1))
        table, row, col, value = e.get("table"), e.get("row"), e.get("col"), e.get("value")
        if not isinstance(table, str) or not table or len(table) > 200:
            raise BadRequest(_t("Wijziging {v}: tabelnaam ontbreekt.", v=i + 1))
        if isinstance(row, bool) or isinstance(col, bool) or not isinstance(row, int) or not isinstance(col, int):
            raise BadRequest(_t("Wijziging {v}: rij en kolom moeten gehele getallen zijn.", v=i + 1))
        if _num(value) is None:
            raise BadRequest(_t("Wijziging {v}: de waarde moet een getal zijn.", v=i + 1))
        reason = e.get("reason")
        out.append(Edit(table=table, row=row, col=col, value=float(value),
                        reason=str(reason)[:300] if isinstance(reason, str) else ""))
    return out


def edit_json(e: Edit) -> dict:
    return {"table": e.table, "row": e.row, "col": e.col, "value": e.value, "reason": e.reason}


def parse_axis_edits(raw: Any) -> list[AxisEdit]:
    """Axis edits (docs/V5.md): [{table, axis: "x"|"y", index, value, reason?}]. Missing = none."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BadRequest(_t("'axis_edits' moet een lijst zijn."))
    if len(raw) > MAX_EDITS:
        raise BadRequest(_t("Te veel as-wijzigingen in één keer (max {MAX_EDITS}).", MAX_EDITS=MAX_EDITS))
    out = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            raise BadRequest(_t("As-wijziging {v} is geen object.", v=i + 1))
        table, axis, index, value = e.get("table"), e.get("axis"), e.get("index"), e.get("value")
        if not isinstance(table, str) or not table or len(table) > 200:
            raise BadRequest(_t("As-wijziging {v}: tabelnaam ontbreekt.", v=i + 1))
        if axis not in ("x", "y"):
            raise BadRequest(_t("As-wijziging {v}: 'axis' moet x of y zijn.", v=i + 1))
        if isinstance(index, bool) or not isinstance(index, int):
            raise BadRequest(_t("As-wijziging {v}: 'index' moet een geheel getal zijn.", v=i + 1))
        if _num(value) is None:
            raise BadRequest(_t("As-wijziging {v}: de waarde moet een getal zijn.", v=i + 1))
        reason = e.get("reason")
        out.append(AxisEdit(table=table, axis=axis, index=index, value=float(value),
                            reason=str(reason)[:300] if isinstance(reason, str) else ""))
    return out


def axis_edit_json(e: AxisEdit) -> dict:
    return {"table": e.table, "axis": e.axis, "index": e.index, "value": e.value, "reason": e.reason}


def axis_needs_confirm(issues: list[LimitIssue]) -> bool:
    return any(i.rule == "T3-as-bevestig" for i in issues)


# ---- definitions on disk ---------------------------------------------------------------------------------------------
class DefStore:
    """Imported definition files at <home>/tune/defs/<sha256>.def (+ .json meta, + .roles.json human role tags)."""

    def __init__(self, home: Path, store: ImageStore | None = None):
        self.dir = Path(home) / "tune" / "defs"
        self._cache: dict[str, CalDef] = {}
        self._store = store          # signs the human role tags (HMAC); without it role tags are never trusted

    def _path(self, def_id: str, ext: str) -> Path:
        if not isinstance(def_id, str) or not _HEX64.match(def_id):
            raise BadRequest(_t("Ongeldige definitie-id."))
        return self.dir / f"{def_id}.{ext}"

    def import_def(self, data: bytes, filename: str, base_address: int | None = None) -> dict:
        try:
            d = load_def(data, filename, base_address=base_address)
        except DefError as e:
            raise _wrap(e) from None
        # The id is the file's sha256 (CalDef.id); a base address makes it a different definition.
        def_id = hashlib.sha256(bytes(data) + (b"" if base_address is None else f"@{base_address}".encode())).hexdigest()
        d = replace(d, id=def_id)
        meta = {"id": def_id, "name": (filename or d.name or "definitie")[:120], "fmt": d.fmt, "tables": len(d.tables),
                "family": d.family, "warnings": list(d.warnings)[:200], "base_address": base_address,
                "image_size": d.image_size, "ecu_match": d.ecu_match, "created": time.time()}
        self.dir.mkdir(parents=True, exist_ok=True)
        self._path(def_id, "def").write_bytes(bytes(data))
        write_text_durable(self._path(def_id, "json"), json.dumps(meta, indent=1, default=str))
        self._cache.pop(def_id, None)
        self._forbidden_file(d)
        return meta

    def _forbidden_file(self, d: CalDef) -> list[list]:
        """The places of the forbidden tables of a definition, kept next to it: the check of an image that is about to be written
        looks at every stored definition and must not parse them all again."""
        spans = []
        for t in d.tables:
            if classify(t)[1] is None:
                continue
            places = [table_span(t)] + [axis_span(ax) for ax in (t.x_axis, t.y_axis) if ax is not None]
            spans += [[a, b, t.name] for a, b in (p for p in places if p is not None)]
        write_text_durable(self._path(d.id, "forbidden.json"), json.dumps({"rules": FORBIDDEN_RULES, "spans": spans}))
        return spans

    def forbidden_places(self, def_id: str) -> list[list]:
        """[[from, to, table name]] in the image, the axes of the table included."""
        try:
            kept = safe_loads(self._path(def_id, "forbidden.json").read_text(encoding="utf-8"))
            if isinstance(kept, dict) and kept.get("rules") == FORBIDDEN_RULES and isinstance(kept.get("spans"), list):
                return kept["spans"]
        except (OSError, ValueError):
            pass
        return self._forbidden_file(self.get(def_id))             # never made, or made with other rules

    def meta(self, def_id: str) -> dict:
        try:
            m = safe_loads(self._path(def_id, "json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFound(_t("Deze definitie bestaat niet (meer).")) from None
        except (OSError, ValueError) as e:
            raise BadRequest(_t("De gegevens van deze definitie zijn onleesbaar ({e}).", e=e)) from None
        m["roles"] = self.roles(def_id)
        return m

    def ids(self) -> set[str]:
        """Every stored definition, also one whose data can not be read."""
        return {p.name.split(".")[0] for p in self.dir.glob("*") if _HEX64.match(p.name.split(".")[0]) and p.suffix in (".def", ".json")
                and p.name.count(".") == 1} if self.dir.is_dir() else set()

    def list(self) -> list[dict]:
        if not self.dir.is_dir():
            return []
        out = []
        for def_id in sorted(self.ids()):
            try:
                out.append(self.meta(def_id))
            except (BadRequest, NotFound):              # shown, so that it can be deleted: it blocks writing (_other_definitions_agree)
                out.append({"id": def_id, "name": f"Onleesbare definitie {def_id[:8]}", "fmt": "?", "tables": 0, "family": None, "roles": {},
                            "warnings": ["Dit bestand is beschadigd. Verwijder het en importeer de definitie opnieuw."], "base_address": None,
                            "image_size": None, "ecu_match": {}, "created": 0})
        out.sort(key=lambda m: m.get("created") or 0)
        return out

    def roles(self, def_id: str) -> dict:
        """The human's role tags. They pick the T3 delta per table, so the file carries an HMAC (like images); a file
        that was written or edited by hand fails closed to {} (no role = the strictest reading)."""
        try:
            doc = safe_loads(self._path(def_id, "roles.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(doc, dict) or not isinstance(doc.get("roles"), dict) or self._store is None or \
                not self._store.check_sig("tune-roles:" + def_id, doc["roles"], doc.get("mac")):
            if isinstance(doc, dict):
                log.warning("rollen van definitie %s hebben geen geldige handtekening en worden genegeerd", def_id[:12])
            return {}
        r = doc["roles"]
        return {k: v for k, v in r.items() if isinstance(k, str) and (v in ROLES or v is None)}

    def set_role(self, def_id: str, table: str, role: str | None) -> dict:
        d = self.get(def_id)
        if table not in {t.name for t in d.tables}:
            raise BadRequest(_t("Deze tabel staat niet in de definitie."))
        if role is not None and role not in ROLES:
            raise BadRequest(_t("Onbekende rol. Kies een van: {v}.", v=', '.join(ROLES)))
        r = self.roles(def_id)
        r[table] = role
        if self._store is None:
            raise BadRequest(_t("Rollen kunnen hier niet veilig bewaard worden."))
        try:
            mac = self._store.sign("tune-roles:" + def_id, r)
        except ImageError as e:
            raise _wrap(e) from None
        write_text_durable(self._path(def_id, "roles.json"), json.dumps({"roles": r, "mac": mac}, indent=1))
        self._cache.pop(def_id, None)
        return r

    def get(self, def_id: str) -> CalDef:
        if def_id in self._cache:
            return self._cache[def_id]
        meta = self.meta(def_id)
        try:
            data = self._path(def_id, "def").read_bytes()
        except OSError:
            raise NotFound(_t("Het bestand van deze definitie ontbreekt.")) from None
        base = meta.get("base_address")
        if hashlib.sha256(data + (b"" if base is None else f"@{base}".encode())).hexdigest() != def_id:
            raise BadRequest(_t("Het bestand van deze definitie komt niet overeen met zijn sha256: gewijzigd buiten AutoCAN. Importeer de definitie opnieuw."))
        try:
            d = load_def(data, meta.get("name") or "", base_address=base)
        except DefError as e:
            raise _wrap(e) from None
        roles = meta.get("roles") or {}
        tables = [replace(t, role=roles[t.name]) if t.name in roles else t for t in d.tables]
        d = replace(d, id=def_id, tables=tables)
        if len(self._cache) > 8:
            self._cache.clear()
        self._cache[def_id] = d
        return d

    def delete(self, def_id: str) -> None:
        for ext in ("def", "json", "roles.json", "forbidden.json"):
            try:
                self._path(def_id, ext).unlink()
            except FileNotFoundError:
                pass
        self._cache.pop(def_id, None)


# ---- the manager ------------------------------------------------------------------------------------------------------
class TuneManager:
    _recovery: dict | None = None

    def __init__(self, session: Any = None, home: Path | None = None, store: ImageStore | None = None, *,
                 clock=time.time):
        self.session = session
        self.home = Path(home) if home is not None else Path(getattr(session, "home", None) or paths.home())
        self.store = store or ImageStore(self.home)
        self.defs = DefStore(self.home, self.store)
        self._plugin_cache = plg.UserPluginCache()
        self._clock = clock
        self._state_path = self.home / "tune" / "manager.json"
        self._state = self._load_state()
        self.ident: EcuIdent | None = None
        self._logger: TuneLogger | None = None
        self._proposals_path = self.home / "tune" / "proposals.json"
        self.proposals: list[dict] = self._load_proposals()
        self.sessions = SessionStore(self.home, self.store, clock)
        self.requests = TuneRequests(self)       # v4.2: an agent asks, the human approves (docs/V4.md "v4.2")
        self._log_cfg: dict = {"columns": None, "hz": 10.0, "extra": {}, "extra_units": {}, "dids": [], "by": None}
        self._poll_restore: dict | None = None
        self._bg_tasks: set[asyncio.Task] = set()
        self._job: FlashJob | None = None
        self._job_key: tuple | None = None
        self._task: asyncio.Task | None = None
        self._view: dict = {"dry_run": False, "dry_run_done_for": None, "dry_result": None, "image": None}
        self._backup_view: dict | None = None     # the running or last back-up read of this session
        self._recovery = None                     # set by flashtools/service.py after the human confirmed the serial number
        self.owner_checksum_errors: list[str] = []
        self.reload_owner_checksums()

    def reload_owner_checksums(self) -> list[str]:
        """Register the owner's confirmed checksum definitions (tune/owner_checksum.py) whose sha256 the human approved, so
        status/report/verify/fix use them for their family. A changed or unapproved file is not loaded. Called at start
        and after every owner change (tune/owner.py)."""
        from . import owner_checksum as oc
        approved = self._state.get("checksum_digests") or None
        try:
            loaded, self.owner_checksum_errors = oc.load_all(self.home, approved)
        except Exception:  # noqa: BLE001 - a broken owner file must not stop Tunen
            log.exception("tune: eigen checksumdefinities konden niet geladen worden")
            loaded, self.owner_checksum_errors = [], ["Eigen checksumdefinities konden niet geladen worden."]
        return loaded

    # ---- small persistent state ----
    def _load_state(self) -> dict:
        """The human-only state (torque ceiling, profile, user plug-ins on/off + approved digests). It carries an HMAC
        (images.key); an unsigned or altered file fails closed to the defaults: no ceiling, plug-ins off."""
        self.state_warning: str | None = None
        try:
            raw = safe_loads(self._state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raw = {}
        except (OSError, ValueError):
            raw = None
        s: dict = {}
        if raw is None or (isinstance(raw, dict) and raw and not self._state_signed(raw)):
            self.state_warning = ("De bewaarde Tunen-instellingen (koppelgrens, profiel, eigen plug-ins) hebben geen geldige "
                                  "handtekening en zijn genegeerd. Stel ze opnieuw in.")
            log.warning("tune: %s heeft geen geldige handtekening; standaardwaarden gebruikt", self._state_path)
        elif isinstance(raw, dict):
            s = {k: v for k, v in raw.items() if k != "mac"}
        s.setdefault("drivetrain_limit_nm", None)
        s.setdefault("profile", "standaard")
        s.setdefault("user_plugins", False)
        s.setdefault("plugin_digests", {})
        s.setdefault("edited_def", {})
        if _num(s["drivetrain_limit_nm"]) is None:
            s["drivetrain_limit_nm"] = None
        if s["profile"] not in prof.PROFILES:
            s["profile"] = "standaard"
        s["user_plugins"] = s["user_plugins"] is True
        if not isinstance(s["edited_def"], dict):
            s["edited_def"] = {}
        ac = s.get("axis_confirmed", {})
        s["axis_confirmed"] = {k: True for k, v in ac.items() if isinstance(k, str) and v is True} \
            if isinstance(ac, dict) else {}
        for key in ("plugin_digests", "checksum_digests"):
            dig = s.get(key)
            s[key] = {k: v for k, v in dig.items() if isinstance(k, str) and isinstance(v, str)} \
                if isinstance(dig, dict) else {}
        meta = s.get("owner_meta")
        s["owner_meta"] = {k: v for k, v in meta.items() if isinstance(k, str) and isinstance(v, dict)} \
            if isinstance(meta, dict) else {}
        return s

    def _state_signed(self, raw: dict) -> bool:
        body = {k: v for k, v in raw.items() if k != "mac"}
        return self.store.check_sig("tune-state", body, raw.get("mac"))

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            mac = self.store.sign("tune-state", self._state)
        except ImageError as e:
            raise _wrap(e) from None
        write_text_durable(self._state_path, json.dumps({**self._state, "mac": mac}, indent=1))
        self.state_warning = None

    def limits(self) -> Limits:
        return Limits(drivetrain_limit_nm=self._state["drivetrain_limit_nm"], profile=self._state["profile"])

    def limits_json(self) -> dict:
        return {"drivetrain_limit_nm": self._state["drivetrain_limit_nm"], "profile": self._state["profile"],
                "warning": self.state_warning, "text": None if self._state["drivetrain_limit_nm"] else
                ("Zonder een koppelgrens die jij intypt en bevestigt (uit de gegevens van je versnellingsbak) weigert "
                 "AutoCAN elke wijziging die koppel of turbodruk verhoogt.")}

    def set_limits(self, body: dict, *, human: Any) -> dict:
        _require_human(human, "Grenzen instellen")
        if body.get("confirm") is not True:
            raise BadRequest(_t("Bevestig de koppelgrens (confirm: true)."))
        if "drivetrain_limit_nm" in body:
            v = body["drivetrain_limit_nm"]
            if v is not None:
                n = _num(v)
                if n is None or not 0 < n <= DRIVETRAIN_MAX_NM:
                    raise BadRequest(_t("De koppelgrens moet een getal tussen 0 en {DRIVETRAIN_MAX_NM} Nm zijn.", DRIVETRAIN_MAX_NM=format(DRIVETRAIN_MAX_NM, ".0f")))
                v = n
            self._state["drivetrain_limit_nm"] = v
        if "profile" in body:
            if body["profile"] not in prof.PROFILES:
                raise BadRequest(_t("Onbekend profiel. Kies zuinig, koppel, levensduur of standaard."))
            self._state["profile"] = body["profile"]
        self._save_state()
        log.warning("tune-grenzen gewijzigd door de mens: %s", self.limits_json())
        return self.limits_json()

    def on_the_bus(self) -> bool:
        """A flash, a backup read or an own-method read is running."""
        own = getattr(getattr(self, "ownread", None), "_task", None)
        return any(t is not None and not t.done() for t in (self._task, own))

    def _refuse_while_writing(self) -> None:
        """Nothing may touch the bus, the plug-in set or the job while a write or a backup read is running (T4)."""
        if (self._task is not None and not self._task.done()) or self._write_lock().locked():
            raise Busy(_t("Er loopt een schrijfactie of back-up: wacht tot die klaar is."))

    def set_user_plugins(self, body: dict, *, human: Any) -> dict:
        _require_human(human, "Eigen plug-ins aanzetten")
        self._refuse_while_writing()
        enabled = body.get("enabled")
        if not isinstance(enabled, bool):
            raise BadRequest(_t("'enabled' moet true of false zijn."))
        if enabled and body.get("confirm") is not True:
            raise BadRequest(_t("Bevestig dat je de plug-ins in je eigen map vertrouwt (confirm: true)."))
        self._state["user_plugins"] = enabled
        # Approving = pinning the exact files present now; a file added or swapped later is not executed (T1).
        self._state["plugin_digests"] = plg.plugin_digests(self.home) if enabled else {}
        self._save_state()
        self._plugin_cache.clear()
        self._job, self._job_key = None, None
        return self.plugins_json()

    def _user_plugins(self) -> tuple[list[Any], list[str]]:
        return self._plugin_cache.get(self.home, enabled=self._state["user_plugins"],
                                      approved=self._state["plugin_digests"])

    def _available_plugins(self) -> list[Any]:
        return plg.builtin_plugins() + self._user_plugins()[0]

    def plugins_json(self) -> dict:
        user, warnings = self._user_plugins()
        return {"enabled": self._state["user_plugins"], "dir": str(plg.plugin_dir(self.home)),
                "items": [plg.plugin_json(p) for p in plg.builtin_plugins() + user], "warnings": warnings,
                "checksum": ck.plugins(),
                "text": "Eigen plug-ins draaien met de rechten van AutoCAN: zet ze alleen aan voor code die je vertrouwt."}

    # ---- overview ----
    def _logger_or_none(self) -> TuneLogger | None:
        if self._logger is None:
            bus = getattr(self.session, "bus", None)
            if bus is None:
                return None
            self._logger = TuneLogger(bus, self.home)
            self._logger.on_finish = self._log_finished
        return self._logger

    def _reading_active(self) -> bool:
        lg = self._logger
        return (lg is not None and lg.active) or self._poll_restore is not None

    def _log_finished(self, _log_id: str) -> None:
        """A log ended by itself (full, interrupted) or by stop: give the poller back to what it read before."""
        if self._poll_restore is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        t = loop.create_task(self._restore_polling(), name="tune-restore-polling")
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)

    async def _quiet_for_write(self) -> None:
        """Stop a running log and hand the poller back before a backup read or flash (no 0x22 traffic between steps)."""
        lg = self._logger_or_none()
        if lg is not None and lg.active:
            lg.stop()
        if self._poll_restore is not None:
            await self._restore_polling()

    def _sim(self) -> bool:
        fn = getattr(self.session, "_is_simulation", None)
        try:
            return bool(fn()) if callable(fn) else False
        except Exception:  # noqa: BLE001
            return False

    def status(self) -> dict:
        ident = self.ident
        family = fam.get_family(ident.family) if ident else None
        logger = self._logger_or_none()
        logs = logger.list_logs() if logger is not None else []
        return {
            "sim": self._sim(),
            "ident": ident_json(ident) if ident else None,
            "family": fam.family_json(family) if family else None,
            "family_confidence": ident.family_confidence if ident else "onbekend",
            "notes": list(HONESTY_NL), "legal": list(LEGAL_NL), "oil_advice": OIL_ADVICE,
            "plugins": [plg.plugin_json(p) for p in plg.builtin_plugins()],
            "user_plugins_enabled": self._state["user_plugins"],
            "limits": self.limits_json(),
            "profiles": self.profiles_json(),
            "journal_pending": interrupted_flash(self.home),
            "images": len(self.store.list()), "defs": len(self.defs.list()), "logs": len(logs),
            "agent_proposals": [self._proposal_brief(p) for p in self.proposals],
            "sessions": len(self.sessions.list()), "log_config": self.log_config_json(),
            "can_flash": bool(ident and self._plugin_for(ident) is not None),
        }

    @staticmethod
    def profiles_json() -> list[dict]:
        out = []
        for p in prof.describe():
            deltas = p.get("deltas") or {}
            out.append({"id": p["key"], "title_nl": p["title"],
                        "explain_nl": " ".join([p.get("summary") or "", *(p.get("does") or [])]).strip(),
                        "not_promised_nl": " ".join(p.get("not_promised") or []),
                        "max_delta": {r: max(abs(v.get("min") or 0.0), abs(v.get("max") or 0.0)) for r, v in deltas.items()},
                        "detail": p})
        return out

    @staticmethod
    def families() -> dict:
        return {"items": [fam.family_json(f) for f in fam.FAMILIES]}

    # ---- identification ----
    def _adapter(self) -> Any:
        diag = getattr(self.session, "_diag", None)
        if not callable(diag):
            raise NotConnected(_t("Er is geen verbinding met de auto."))
        return diag()

    def _adapter_kind(self, ad: Any) -> str:
        return str(getattr(ad, "kind", None) or getattr(getattr(ad, "info", None), "kind", None) or "")

    def _wired(self, ad: Any) -> bool:
        from ..session.core import WIRELESS_TRANSPORTS
        transport = getattr(getattr(ad, "info", None), "transport", None)
        # Fail closed (T4): an adapter that does not say how it is connected does not count as wired.
        return isinstance(transport, str) and bool(transport) and transport not in WIRELESS_TRANSPORTS

    def _default_address(self, ad: Any) -> int:
        car = getattr(ad, "car", None)
        if self._adapter_kind(ad) == "simulator" and car is not None and \
                any(getattr(e, "key", None) == "TUNE" for e in getattr(car, "ecus", []) or []):
            from ..sim.tune_ecu import TUNE_ECU_TX_ID
            return TUNE_ECU_TX_ID
        return ENGINE_TX_DEFAULT

    async def identify(self, body: dict) -> dict:
        """Read-only (0x22 only). Allowed for agents (docs/V4.md T6 level 1)."""
        from ..protocols.uds import Uds
        self._refuse_while_writing()
        ad = self._adapter()
        addr = _parse_addr(body["address"]) if body.get("address") is not None else self._default_address(ad)
        try:
            async with self._write_lock():          # no 0x22 traffic between the steps of a write
                ident = await identify(lambda a: Uds(ad, a, extended=a > 0x7FF), addr)
        except NotConnected:
            raise
        except AdapterError as e:
            raise Unsupported(str(e)) from None
        if self.ident is None or self.ident.key != ident.key:
            if self._task is None or self._task.done():     # never drop the job of a running write
                self._job, self._job_key = None, None
                self._view = {"dry_run": False, "dry_run_done_for": None, "dry_result": None, "image": None}
        self.ident = ident
        self._recovery = None
        family = fam.get_family(ident.family)
        return {"ident": ident_json(ident), "family": fam.family_json(family) if family else None,
                "confidence": ident.family_confidence, "can_flash": self._plugin_for(ident) is not None,
                "notes": list(HONESTY_NL)}

    # ---- images ----
    def list_images(self) -> dict:
        return {"items": [image_json(i) for i in self.store.list()]}

    def import_image(self, data: bytes, label: str = "", *, attach_ident: bool = False) -> dict:
        ecu = self.ident if attach_ident else None
        try:
            img = self.store.import_image(data, ecu=ecu, source="import", label=label)
        except ImageError as e:
            raise _wrap(e) from None
        out = image_json(img)
        out["checksum"] = ck.status(img.data, family_of_key(img.ecu_key))
        return out

    def _image(self, image_id: Any) -> CalImage:
        if not isinstance(image_id, str) or not _HEX64.match(image_id):
            raise BadRequest(_t("Kies een beeld (ongeldige beeld-id)."))
        try:
            return self.store.get(image_id)
        except ImageError as e:
            if "bestaat niet" in str(e):
                raise NotFound(str(e)) from None
            raise _wrap(e) from None

    @staticmethod
    def _typed_ecu_key(raw: Any) -> str:
        """ECU key from values the human typed (family, hardware, software, serial): the offline path for an image that was
        imported without a live identification. It is the same key a live identification of that computer produces."""
        if not isinstance(raw, dict):
            raise BadRequest(_t("'ecu' moet een object zijn met familie, serienummer en eventueel hardware en software."))
        vals: dict[str, str | None] = {}
        for k in ("family", "hardware", "software", "serial"):
            v = raw.get(k)
            if v in (None, ""):
                vals[k] = None
                continue
            if not isinstance(v, str) or len(v.strip()) > 64 or not re.fullmatch(r"[\w .\-/+]+", v.strip()):
                raise BadRequest(_t("Ongeldige waarde voor '{k}' (letters, cijfers, spatie, punt, streepje; max 64 tekens).", k=k))
            vals[k] = v.strip()
        if not vals["family"] or not vals["serial"]:
            raise BadRequest(_t("Geef minstens de familie (bv. mm10ja) en het serienummer van de motorcomputer op; dat staat op het label of in de uitlezing van je tool."))
        return EcuIdent(address=0, family=vals["family"], hardware=vals["hardware"], software=vals["software"],
                        serial=vals["serial"]).key

    def mark_stock(self, image_id: str, body: dict, *, human: Any) -> dict:
        _require_human(human, "Stock markeren")
        if body.get("confirm") is not True:
            raise BadRequest(_t("Bevestig dat dit het originele beeld van de motorcomputer is (confirm: true)."))
        self._image(image_id)
        ecu_key = None
        if body.get("attach_ident") is True and self.ident is not None:
            ecu_key = self.ident.key
        elif body.get("ecu") is not None:
            ecu_key = self._typed_ecu_key(body["ecu"])      # offline path: the human types what the image belongs to
        try:
            return image_json(self.store.mark_stock(image_id, human=True, ecu_key=ecu_key))
        except ImageError as e:
            raise _wrap(e) from None

    def delete_image(self, image_id: str, *, human: Any) -> dict:
        _require_human(human, "Een beeld verwijderen")
        self._image(image_id)
        try:
            self.store.delete(image_id)
        except ImageError as e:
            raise _wrap(e) from None
        self._state["edited_def"].pop(image_id, None)
        self._save_state()
        return {"deleted": image_id}

    def _stock(self, img: CalImage) -> CalImage | None:
        return self.store.stock_for(img.ecu_key) if img.ecu_key else (img if img.stock else None)

    # ---- definitions ----
    def import_def(self, data: bytes, filename: str, base_address: Any = None) -> dict:
        base = None
        if base_address not in (None, ""):
            base = _parse_addr(base_address) if not isinstance(base_address, int) else base_address
        return self.defs.import_def(data, filename, base)

    def import_project(self, data: bytes, filename: str) -> dict:
        """A tuning project (.ols) or map pack (.kp): every memory image in it, and its maps as a definition. The images belong to no
        computer until the person says so: the file may be about another car."""
        stem = (filename or "").rsplit(".", 1)[0][:80] or "Project"
        try:
            p = open_project(data)
            doc, warnings = to_definition(p, stem) if p.maps else (None, [])
            images = [self.store.import_image(b, source="import", label=stem if len(p.images) == 1 else f"{stem} · versie {i + 1}")
                      for i, b in enumerate(p.images)]
            meta = self.defs.import_def(doc, filename) if doc is not None else None
        except (DefError, ImageError) as e:
            raise _wrap(e) from None
        if meta is not None:
            meta = {**meta, "warnings": [*warnings, *meta["warnings"]]}
        return {"images": [image_json(i) for i in images], "definition": meta}

    def list_defs(self) -> dict:
        return {"items": self.defs.list()}

    def set_role(self, def_id: str, body: dict, *, human: Any) -> dict:
        _require_human(human, "Een rol geven")
        table, role = body.get("table"), body.get("role")
        if not isinstance(table, str):
            raise BadRequest(_t("'table' ontbreekt."))
        return {"roles": self.defs.set_role(def_id, table, role)}

    def _def(self, def_id: Any) -> CalDef:
        if not isinstance(def_id, str) or not def_id:
            raise BadRequest(_t("Kies een kaartdefinitie."))
        return self.defs.get(def_id)

    @staticmethod
    def _def_fits(d: CalDef, *images: CalImage | None) -> None:
        """A definition only reads and edits the image it was written for; a different size means other offsets."""
        for img in images:
            if img is not None and d.image_size and d.image_size != img.size:
                raise BadRequest(_t("Deze kaartdefinitie is voor een beeld van {image_size} bytes; het gekozen beeld heeft er {size}. Kies de definitie die bij deze software hoort.", image_size=d.image_size, size=img.size))

    @staticmethod
    def _other_computer(match: dict | None, img: CalImage) -> tuple[str, Any, str] | None:
        """(field, what the definition says, what the image says) when a definition names another hardware or software version."""
        if not match or not img.ecu_key:
            return None
        parts = img.ecu_key.split(":", 3) + ["?"] * 4
        have = {"hardware": parts[1], "software": parts[2]}
        for k, v in match.items():
            h = have.get(k)
            if h and h != "?" and str(v).strip() and str(v).strip().lower() != h.strip().lower():
                return k, v, h
        return None

    @staticmethod
    def _match_issue(d: CalDef, img: CalImage) -> LimitIssue | None:
        """let_op when the definition names a software/hardware version that differs from the image's computer."""
        other = TuneManager._other_computer(d.ecu_match, img)
        if other:
            k, v, h = other
            return LimitIssue("let_op", "", f"De definitie is voor {k} '{v}', maar dit beeld hoort bij {k} '{h}'. "
                                            "Controleer dat de definitie klopt, anders staan de kaarten op de verkeerde plek.",
                              [], "def-versie")
        return None

    def _pair(self, image_id: Any, def_id: Any) -> tuple[CalImage, CalDef]:
        img, d = self._image(image_id), self._def(def_id)
        self._def_fits(d, img)
        return img, d

    # ---- tables ----
    def tables(self, image_id: str, def_id: str) -> dict:
        img, d = self._pair(image_id, def_id)
        stock = self._stock(img)
        match = self._match_issue(d, img)
        items = []
        for t in d.tables:
            cat, reason = classify(t)
            editable, why = is_editable(t)
            changed = None
            if stock is not None and stock.id != img.id:
                try:
                    changed = read_table(stock, t).raw != read_table(img, t).raw
                except TableError:
                    changed = None
            items.append({"name": t.name, "title": t.name, "category": cat, "role": t.role,
                          "forbidden": reason is not None, "forbidden_reason": reason, "unit": t.unit, "rows": t.rows,
                          "cols": t.cols, "description": t.description, "editable": editable and reason is None,
                          "editable_reason": reason or why, "changed": changed})
        return {"items": items, "warnings": [*d.warnings, *([match.message] if match else [])],
                "stock": stock.id if stock else None}

    def _table_def(self, d: CalDef, name: Any):
        t = next((t for t in d.tables if t.name == name), None)
        if t is None:
            raise NotFound(_t("Deze tabel staat niet in de definitie."))
        return t

    def table(self, image_id: str, def_id: str, name: str) -> dict:
        img, d = self._pair(image_id, def_id)
        t = self._table_def(d, name)
        try:
            tv = read_table(img, t)
        except TableError as e:
            raise _wrap(e) from None
        stock = self._stock(img)
        stock_vals = None
        if stock is not None:
            try:
                stock_vals = read_table(stock, t).values
            except TableError:
                stock_vals = None
        cat, reason = classify(t)
        editable, why = is_editable(t)
        ax = lambda a: {"name": a.name, "unit": a.unit} if a is not None else None  # noqa: E731
        return {"name": t.name, "title": t.name, "description": t.description, "category": cat, "role": t.role,
                "forbidden": reason is not None, "forbidden_reason": reason, "unit": t.unit, "rows": t.rows,
                "cols": t.cols, "x": tv.x, "y": tv.y, "x_axis": ax(t.x_axis), "y_axis": ax(t.y_axis),
                "values": tv.values, "raw": tv.raw, "stock": stock_vals, "stock_id": stock.id if stock else None,
                "phys_min": t.phys_min, "phys_max": t.phys_max, "editable": editable and reason is None,
                "editable_reason": reason or why}

    # ---- check / apply / propose ----
    def _issues(self, d: CalDef, img: CalImage, es: EditSet, *, axis_confirmed: bool = False) -> list[LimitIssue]:
        stock = self._stock(img)
        self._def_fits(d, stock)
        issues = check_editset(d, stock, es, self.limits(), axis_confirmed=axis_confirmed)
        match = self._match_issue(d, img)
        return ([match] if match else []) + issues

    def check(self, body: dict) -> dict:
        img, d = self._pair(body.get("image"), body.get("def"))
        es = EditSet(edits=parse_edits(body.get("edits") if body.get("edits") is not None else []),
                     profile=self._profile_arg(body), axis_edits=parse_axis_edits(body.get("axis_edits")))
        issues = self._issues(d, img, es, axis_confirmed=body.get("confirm_axis") is True)
        return {"issues": [issue_json(i) for i in issues], "blocking": blocking(issues),
                "profile": es.profile or self._state["profile"], "axis_needs_confirm": axis_needs_confirm(issues)}

    @staticmethod
    def _profile_arg(body: dict) -> str | None:
        p = body.get("profile")
        if p is None:
            return None
        if p not in prof.PROFILES:
            raise BadRequest(_t("Onbekend profiel. Kies zuinig, koppel, levensduur of standaard."))
        return p

    def apply(self, body: dict, *, human: Any) -> dict:
        _require_human(human, "Wijzigingen toepassen")
        img, d = self._pair(body.get("image"), body.get("def"))
        edits = parse_edits(body.get("edits") if body.get("edits") is not None else [])
        axis_edits = parse_axis_edits(body.get("axis_edits"))
        if not edits and not axis_edits:
            raise BadRequest(_t("Er zijn geen wijzigingen om toe te passen."))
        note = body.get("note")
        sid = body.get("session")
        if sid is not None:
            self.sessions.get(sid)
        prop = None
        pid = body.get("proposal")
        if pid is not None:
            prop = next((p for p in self.proposals if p["id"] == pid), None) if isinstance(pid, str) else None
            if prop is None:
                raise NotFound(_t("Dit voorstel bestaat niet (meer)."))
            if prop.get("applied_image"):
                raise BadRequest(_t("Dit voorstel is al toegepast; er bestaat al een nieuw beeld van."))
        es = EditSet(edits=edits, profile=self._profile_arg(body), author="mens",
                     note=str(note)[:200] if isinstance(note, str) else "", axis_edits=axis_edits)
        confirmed = body.get("confirm_axis") is True        # only a human reaches this (see _require_human above)
        issues = self._issues(d, img, es, axis_confirmed=confirmed)
        issues_j = [issue_json(i) for i in issues]
        if blocking(issues):
            first = next(i for i in issues if i.severity == "blok")
            raise TuneBlocked(_t("Niet toegepast: {message}", message=first.message), issues_j)
        try:
            data = apply_editset(img, d, es)
        except ImageError as e:
            raise _wrap(e) from None
        family = family_of_key(img.ecu_key)
        cks = ck.for_family(family)
        fixed = False
        if cks is not None and getattr(cks, "verifies", True) and cks.verify(img.data):
            try:
                data = cks.fix(data)        # the base image was valid: keep it valid (only the plug-in's own bytes)
            except ck.ChecksumError as e:
                # A plug-in that cannot fix this layout must not crash the apply: refuse with its reason, write nothing.
                raise TuneBlocked(_t("Niet toegepast: de checksum kon niet gecorrigeerd worden ({e}). Er is niets bewaard.", e=e)) from None
            fixed = True
        try:
            new = self.store.save_edited(img.id, es, data)
        except ImageError as e:
            raise _wrap(e) from None
        self._state["edited_def"][new.id] = d.id
        if axis_edits and confirmed:
            # The human's axis confirmation travels with the image, so export/flash re-checks honour it (T8).
            self._state.setdefault("axis_confirmed", {})[new.id] = True
        self._save_state()
        if prop is not None:
            prop["applied_image"] = new.id
            self._save_proposals()
        log.info("tune: %d wijzigingen (+%d as) toegepast -> beeld %s", len(edits), len(axis_edits), new.id[:12])
        step = None
        if sid is not None:
            try:
                step = self.sessions.add_step(sid, {"kind": "applied", "ref": new.id, "text": (
                    f"{len(edits)} wijziging(en)" + (f" en {len(axis_edits)} aspunt(en)" if axis_edits else "")
                    + " toegepast door de mens"
                    + (f" (voorstel {prop['id']})" if prop is not None else "")
                    + (f": {es.note}" if es.note else "."))}, author="mens", human=True)
            except (BadRequest, NotFound) as e:
                log.warning("tune: werkboekstap niet bewaard: %s", e)
        return {"image": image_json(new), "issues": issues_j, "checksum": ck.status(data, family),
                "checksum_fixed": fixed, "session_step": step}

    def _at(self, t, x: list[float] | None, y: list[float] | None, r: int, c: int) -> str:
        parts = []
        if y is not None and t.y_axis is not None and r < len(y):
            parts.append(f"{t.y_axis.name} {y[r]:g} {t.y_axis.unit}".strip())
        if x is not None and t.x_axis is not None and c < len(x):
            parts.append(f"{t.x_axis.name} {x[c]:g} {t.x_axis.unit}".strip())
        return ", ".join(parts) or "enkele waarde"

    def propose(self, body: dict, *, human: Any, author: str = "") -> dict:
        profile = body.get("profile")
        if profile not in prof.PROFILES:
            raise BadRequest(_t("Onbekend profiel. Kies zuinig, koppel, levensduur of standaard."))
        img, d = self._pair(body.get("image"), body.get("def"))
        stock = self._stock(img)
        self._def_fits(d, stock)
        es = prof.propose(profile, d, stock, self.limits())
        issues = check_editset(d, stock, es, self.limits()) if es.edits else []
        edits = self._edits_with_context(d, img, es.edits, stock)
        p = prof.PROFILES[profile]
        out = {"editset": {"edits": edits, "profile": es.profile, "author": es.author, "note": es.note},
               "issues": [issue_json(i) for i in issues], "explanation_nl": es.note or p.summary_nl,
               "not_promised_nl": list(p.not_promised_nl), "stock": stock.id if stock else None,
               "base": img.id, "base_is_stock": stock is None or stock.id == img.id, "applied": False}
        if not edits:
            out["empty_reason_nl"] = es.note or "Er valt niets voor te stellen."
        if human is not True:
            # docs/V4.md T6/T7: an agent's proposal is only stored; a human must apply exactly this diff in the app.
            rec = {"id": uuid.uuid4().hex[:12], "at": self._clock(), "author": f"agent:{author or 'onbekend'}"[:80],
                   "profile": profile, "image": img.id, "def": d.id, "editset": out["editset"], "issues": out["issues"],
                   "stock": stock.id if stock else None}
            self._keep_proposal(rec)
            out["proposal"] = {"id": rec["id"], "text": "Dit is een voorstel. Alleen een mens kan het in de app bekijken "
                                                        "en toepassen (Tunen > Profielen)."}
        return out

    @staticmethod
    def _proposal_brief(p: dict) -> dict:
        return {"id": p["id"], "at": p["at"], "author": p["author"], "profile": p.get("profile"), "image": p["image"],
                "def": p["def"], "edits": len(p["editset"]["edits"]), "editset": p["editset"], "issues": p["issues"],
                "kind": p.get("kind", "profiel"), "note": p.get("note", ""), "session": p.get("session"),
                "axis_edits": len(p["editset"].get("axis_edits") or []),
                "axis_needs_confirm": bool(p.get("axis_needs_confirm")),
                "stock": p.get("stock"), "applied_image": p.get("applied_image")}

    def _edits_with_context(self, d: CalDef, base: CalImage | None, edits: list[Edit],
                            stock: CalImage | None = None) -> list[dict]:
        """Each edit as JSON plus the value in the image it is proposed on ('old'), the stock value when that image is
        an edited one ('stock_old') and where it sits on the axes ('at'), for a human to judge (T7)."""
        stock_tv: dict[str, Any] = {}
        tables = {t.name: t for t in d.tables}
        cache: dict[str, Any] = {}
        out = []
        for e in edits:
            t = tables.get(e.table)
            item = edit_json(e)
            if t is not None and base is not None:
                if e.table not in cache:
                    try:
                        cache[e.table] = read_table(base, t)
                    except TableError:
                        cache[e.table] = None
                tv = cache[e.table]
                if tv is not None and 0 <= e.row < len(tv.values) and 0 <= e.col < len(tv.values[e.row]):
                    item["old"] = tv.values[e.row][e.col]
                    item["at"] = self._at(t, tv.x, tv.y, e.row, e.col)
                    if stock is not None and stock.id != base.id:
                        if e.table not in stock_tv:
                            try:
                                stock_tv[e.table] = read_table(stock, t)
                            except TableError:
                                stock_tv[e.table] = None
                        sv = stock_tv[e.table]
                        if sv is not None and 0 <= e.row < len(sv.values) and 0 <= e.col < len(sv.values[e.row]):
                            item["stock_old"] = sv.values[e.row][e.col]
            out.append(item)
        return out

    # ---- stored proposals (signed like manager.json, so a file edited outside AutoCAN is not shown as an agent's) ----
    def _load_proposals(self) -> list[dict]:
        try:
            raw = safe_loads(self._proposals_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            log.warning("tune: voorstellen niet leesbaar; lijst start leeg")
            return []
        if not isinstance(raw, dict) or not isinstance(raw.get("items"), list) or \
                not self.store.check_sig("tune-proposals", {"items": raw["items"]}, raw.get("mac")):
            log.warning("tune: %s heeft geen geldige handtekening; genegeerd", self._proposals_path)
            return []
        return [p for p in raw["items"] if isinstance(p, dict) and isinstance(p.get("id"), str)
                and isinstance(p.get("editset"), dict)][-MAX_PROPOSALS:]

    def _keep_proposal(self, rec: dict) -> None:
        self.proposals.append(rec)
        del self.proposals[:-MAX_PROPOSALS]
        self._save_proposals()

    def _save_proposals(self) -> None:
        try:
            mac = self.store.sign("tune-proposals", {"items": self.proposals})
            self._proposals_path.parent.mkdir(parents=True, exist_ok=True)
            write_text_durable(self._proposals_path, json.dumps({"items": self.proposals, "mac": mac}, default=str))
        except (ImageError, OSError) as e:
            log.error("tune: voorstellen bewaren mislukt: %s", e)

    def list_proposals(self) -> dict:
        return {"items": [self._proposal_brief(p) for p in reversed(self.proposals)],
                "text": "Voorstellen doen niets tot een mens ze in de app bekijkt en toepast (Tunen)."}

    def propose_edits(self, body: dict, *, human: Any, author: str = "") -> dict:
        """A free-form edit proposal (docs/V4.md v4.1, T6/T7): checked now, stored, never applied here. A change to a
        forbidden table is refused at once with the reason."""
        img, d = self._pair(body.get("image"), body.get("def"))
        edits = parse_edits(body.get("edits") if body.get("edits") is not None else [])
        axis_edits = parse_axis_edits(body.get("axis_edits"))
        if not edits and not axis_edits:
            raise BadRequest(_t("Er zijn geen wijzigingen om voor te stellen."))
        if len(edits) > 2000:
            raise BadRequest(_t("Hoogstens 2000 wijzigingen per voorstel."))
        tables = {t.name: t for t in d.tables}
        for i, e in enumerate(edits, 1):
            t = tables.get(e.table)
            if t is None:
                raise BadRequest(_t("Wijziging {i}: tabel '{v}' staat niet in deze definitie.", i=i, v=e.table[:80]))
            _cat, why = classify(t)
            if why is not None:
                raise TuneBlocked(_t("Voorstel geweigerd: '{name}' is een verboden tabel. {why}", name=t.name, why=why))
            if not e.reason.strip():
                raise BadRequest(_t("Wijziging {i}: geef een reden (waarom deze cel, wat verwacht je te meten).", i=i))
        for i, e in enumerate(axis_edits, 1):
            t = tables.get(e.table)
            if t is None:
                raise BadRequest(_t("As-wijziging {i}: tabel '{v}' staat niet in deze definitie.", i=i, v=e.table[:80]))
            _cat, why = classify(t)
            if why is not None:
                raise TuneBlocked(_t("Voorstel geweigerd: '{name}' is een verboden tabel. {why}", name=t.name, why=why))
            if not e.reason.strip():
                raise BadRequest(_t("As-wijziging {i}: geef een reden (waarom dit aspunt, wat verwacht je te meten).", i=i))
        note = body.get("note")
        note = str(note)[:500] if isinstance(note, str) else ""
        sid = body.get("session")
        if sid is not None:
            self.sessions.check_writable(sid)                        # exists, signed and not full, before anything is stored
        es = EditSet(edits=edits, profile=self._profile_arg(body),
                     author="mens" if human is True else f"agent:{author or 'onbekend'}"[:80], note=note,
                     axis_edits=axis_edits)
        # A proposal is never applied here: an axis shift > 10 % is shown as "needs the human's confirmation", not refused.
        issues = self._issues(d, img, es, axis_confirmed=True)
        needs = axis_needs_confirm(issues)
        stock = self._stock(img)
        items = self._edits_with_context(d, img, edits, stock)
        rec = {"id": uuid.uuid4().hex[:12], "at": self._clock(), "author": es.author, "kind": "vrij",
               "profile": es.profile, "image": img.id, "def": d.id, "note": note, "session": sid,
               "stock": stock.id if stock else None, "axis_needs_confirm": needs,
               "editset": {"edits": items, "profile": es.profile, "author": es.author, "note": note,
                           "axis_edits": [axis_edit_json(e) for e in axis_edits]},
               "issues": [issue_json(i) for i in issues]}
        self._keep_proposal(rec)
        step = None
        if sid is not None:
            step = self.sessions.add_step(sid, {"kind": "proposal", "ref": rec["id"],
                                                "text": note or f"{len(items)} wijziging(en) voorgesteld."},
                                          author=es.author, human=human is True)
        return {"proposal": {"id": rec["id"], "text": "Dit is een voorstel. Alleen een mens kan het in de app bekijken en "
                                                      "toepassen (Tunen). Er is niets gewijzigd."},
                "editset": rec["editset"], "issues": rec["issues"], "blocking": blocking(issues),
                "axis_needs_confirm": needs, "stock": stock.id if stock else None, "applied": False,
                "session_step": step}

    # ---- diff ----
    def diff(self, a: str, b: str, def_id: str | None) -> dict:
        ia, ib = self._image(a), self._image(b)
        d = self._def(def_id) if def_id else None
        if d is not None:
            self._def_fits(d, ia, ib)
        items = diff_images(ia, ib, d)
        for it in items:
            if it.get("kind") == "tabel":
                it["title"] = it["table"]
                it["count"] = len(it["cells"])
        return {"items": items}

    # ---- export (T8) ----
    def _edited_check(self, img: CalImage, d: CalDef | None) -> tuple[CalImage | None, list[dict], list[dict]]:
        """(stock, diff, issues) for an image that is about to leave AutoCAN or go to the ECU. Raises TuneBlocked when
        it changes a forbidden table or breaks a limit."""
        stock = self._stock(img)
        if stock is None or stock.id == img.id:
            if img.parent or img.source == "edited":
                raise TuneBlocked(_t("Er is geen stock-beeld voor deze ECU: AutoCAN kan de wijzigingen niet controleren."))
            return stock, [], []
        if d is None:
            raise TuneBlocked(_t("Kies de kaartdefinitie waarmee dit beeld bewerkt is; zonder definitie kan AutoCAN de wijzigingen niet controleren."))
        self._def_fits(d, img, stock)
        diff = diff_images(stock, img, d)
        bad = [it for it in diff if it.get("kind") == "tabel" and it.get("forbidden")]
        if bad:
            raise TuneBlocked(_t("Dit beeld wijzigt een verboden tabel ('{v}'): {v2}", v=bad[0]['table'], v2=bad[0]['forbidden']))
        self._other_definitions_agree(img, stock, d)
        # Everything that differs from stock must be a table the definition covers (checked below) or the bytes the
        # checksum plug-in itself rewrites. A changed byte AutoCAN cannot see in a table (another definition, a third-party
        # file with an extra patch, a different size) can hide a forbidden change, so it is refused (T2, fail closed).
        spans = ck.output_spans(family_of_key(img.ecu_key), img.size)
        for it in diff:
            kind = it.get("kind")
            if kind in ("grootte", "bytes_afgekapt"):
                raise TuneBlocked(_t("Dit beeld verschilt op te veel plekken of in grootte van het stock-beeld: AutoCAN kan de wijzigingen niet controleren en weigert het."))
            if kind == "bytes":
                a, b = it["offset"], it["offset"] + it["length"]
                if not any(x <= a and b <= y for x, y in spans):
                    raise TuneBlocked(_t("Dit beeld wijzigt bytes op offset 0x{a} ({v} bytes) die in geen enkele tabel van de gekozen definitie staan en geen checksum zijn: AutoCAN kan dat niet controleren en weigert exporteren en schrijven. Kies de definitie die ook dat gebied beschrijft, of lees het beeld opnieuw met de originele tool.", a=format(a, "X"), v=it['length']))
        ax_bad = [it for it in diff if it.get("kind") == "as" and it.get("forbidden")]
        if ax_bad:
            raise TuneBlocked(_t("Dit beeld wijzigt een as van verboden tabel ('{v}'): {v2}", v=ax_bad[0]['table'], v2=ax_bad[0]['forbidden']))
        edits = [Edit(table=it["table"], row=c["row"], col=c["col"], value=c["b"])
                 for it in diff if it.get("kind") == "tabel" for c in it["cells"]]
        # A shared axis shows once per table that uses it; check it once (the first table) to avoid a false "dubbel".
        axis_edits, seen_ax = [], set()
        tables = {t.name: t for t in d.tables}
        for it in diff:
            if it.get("kind") != "as":
                continue
            ax = getattr(tables.get(it["table"]), f"{it['axis']}_axis", None)
            key = (ax.address, ax.count) if ax is not None else (it["table"], it["axis"])
            if key in seen_ax:
                continue
            seen_ax.add(key)
            axis_edits += [AxisEdit(table=it["table"], axis=it["axis"], index=p_["index"], value=p_["b"])
                           for p_ in it["points"]]
        meta = self.store.meta(img.id)
        es = EditSet(edits=edits, profile=meta.get("profile") if meta.get("profile") in prof.PROFILES else None,
                     axis_edits=axis_edits)
        confirmed = self._axis_confirmed(img)
        issues = check_editset(d, stock, es, self.limits(), axis_confirmed=confirmed) if (edits or axis_edits) else []
        issues_j = [issue_json(i) for i in issues]
        if blocking(issues):
            first = next(i for i in issues if i.severity == "blok")
            raise TuneBlocked(_t("Dit beeld overschrijdt de grenzen: {message}", message=first.message), issues_j)
        return stock, diff, issues_j

    def _other_definitions_agree(self, img: CalImage, stock: CalImage, chosen: CalDef) -> None:
        """A neutral name in the chosen definition does not make a table allowed: every other stored definition for this kind of
        image is asked whether a changed byte belongs to a forbidden table (T2, fail closed)."""
        for def_id in self.defs.ids():
            try:
                meta = self.defs.meta(def_id)
            except (BadRequest, NotFound):
                raise TuneBlocked(_t("Een bewaarde definitie ({name}) is onleesbaar, dus AutoCAN kan niet nagaan of je wijziging een verboden tabel raakt. Verwijder die definitie of importeer ze opnieuw.", name=def_id[:12])) from None
            if meta["id"] == chosen.id or (meta.get("image_size") and meta["image_size"] != img.size):
                continue
            if self._other_computer(meta.get("ecu_match"), img):
                continue
            try:
                places = self.defs.forbidden_places(meta["id"])
            except (BadRequest, NotFound):
                raise TuneBlocked(_t("Een bewaarde definitie ({name}) is onleesbaar, dus AutoCAN kan niet nagaan of je wijziging een verboden tabel raakt. Verwijder die definitie of importeer ze opnieuw.", name=str(meta.get("name"))[:80])) from None
            for a, b, name in places:
                if stock.data[a:b] != img.data[a:b]:
                    raise TuneBlocked(_t("Dit beeld wijzigt bytes die volgens je definitie '{file}' bij een verboden tabel horen ('{table}'). Hoort die definitie bij een andere computer, verwijder ze dan eerst.", file=str(meta.get("name"))[:80], table=str(name)[:80]))

    def _axis_confirmed(self, img: CalImage) -> bool:
        """True when a human confirmed the axis shift of this image or of an image in its edit chain (manager.json is
        signed, so a hand-edited file does not count)."""
        conf = self._state.get("axis_confirmed") or {}
        cur, hops = img, 0
        while cur is not None and hops < 64:
            if conf.get(cur.id):
                return True
            if not cur.parent:
                return False
            try:
                cur = self._image(cur.parent)
            except Exception:
                return False
            hops += 1
        return False

    def _def_for(self, img: CalImage, def_id: str | None) -> CalDef | None:
        did = def_id or self._state["edited_def"].get(img.id)
        return self._def(did) if did else None

    def export(self, image_id: str, def_id: str | None, *, human: Any) -> tuple[str, bytes]:
        _require_human(human, "Exporteren")
        img = self._image(image_id)
        d = self._def_for(img, def_id)
        stock, diff, issues = self._edited_check(img, d)
        meta = self.store.meta(img.id)
        family = family_of_key(img.ecu_key)
        manifest = {
            "format": "autocan-tune-export", "version": 1,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self._clock())),
            "image": {"id": img.id, "sha256": img.id, "size": img.size, "label": img.label, "source": img.source,
                      "parent": img.parent},
            "edited_sha256": img.id if (img.parent or img.source == "edited") else None,
            "stock_sha256": stock.id if stock else None,
            "ecu_key": img.ecu_key, "family": family,
            "definition": {"id": d.id, "name": d.name, "fmt": d.fmt} if d else None,
            "edits": meta.get("edits") or [e for it in diff if it.get("kind") == "tabel" for e in
                                           ({"table": it["table"], "row": c["row"], "col": c["col"], "value": c["b"],
                                             "reason": ""} for c in it["cells"])],
            "edits_source": "bewerkt in AutoCAN" if meta.get("edits") else "afgeleid uit het verschil met het stock-beeld",
            "checked_against_stock": stock is not None and stock.id != img.id,
            "profile": meta.get("profile"), "author": meta.get("author"),
            "diff": diff[:500], "issues": issues, "limits": self.limits_json(),
            "checksum": ck.status(img.data, family),
            "test_status": "niet getest op een echte auto",
            "legal_nl": list(LEGAL_NL), "honesty_nl": list(HONESTY_NL),
        }
        base = re.sub(r"[^A-Za-z0-9_.-]+", "_", img.label or "")[:40].strip("_") or "beeld"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{base}_{img.id[:12]}.bin", img.data)
            z.writestr("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False, default=str))
        log.warning("tune-export van beeld %s door de mens", img.id[:12])
        return f"autocan-tune-{img.id[:12]}.zip", buf.getvalue()

    # ---- datalogs ----
    def _need_logger(self) -> TuneLogger:
        lg = self._logger_or_none()
        if lg is None:
            raise Unsupported(_t("Loggen kan hier niet: er is geen signaalbron."))
        return lg

    def log_start(self, body: dict) -> dict:
        name = body.get("name") or "tune-log"
        hz = body.get("hz", 10)
        if not isinstance(name, str) or _num(hz) is None:
            raise BadRequest(_t("Geef een naam en een frequentie (hz)."))
        self._refuse_while_writing()        # no polling of the bus during a write
        try:
            log_id = self._need_logger().start(name[:80], float(hz))
        except DatalogError as e:
            raise _wrap(e) from None
        return {"id": log_id, "status": self._need_logger().status()}

    def log_stop(self) -> dict:
        try:
            log_id = self._need_logger().stop()
        except DatalogError as e:
            raise _wrap(e) from None
        return {"id": log_id, "status": self._need_logger().status()}

    def logs(self) -> dict:
        lg = self._logger_or_none()
        if lg is None:
            return {"items": [], "running": None}
        st = lg.status()
        return {"items": lg.list_logs(), "running": st if st.get("active") else None}

    def _load_log(self, log_id: Any):
        if not isinstance(log_id, str) or not LOG_ID_RE.match(log_id) or ".." in log_id:
            raise BadRequest(_t("Ongeldige log-naam."))
        try:
            return load_log(log_id, self.home)
        except DatalogError as e:
            if not (logs_dir(self.home) / f"{log_id}.csv").exists():
                raise NotFound(_t("Deze log bestaat niet.")) from None
            raise _wrap(e) from None

    def health(self, log_id: str, baseline: str | None) -> dict:
        lg = self._load_log(log_id)
        base = self._load_log(baseline) if baseline else None
        h = analyse(lg, base)
        wot = wot_json(lg)
        n = len(lg.t)
        step = max(1, math.ceil(n / MAX_SERIES))
        t0 = lg.t[0] if n else 0.0
        keys = {}
        for col in ("rpm", "boost", "map", "lambda", "iat", "advance", "retard", "pedal", "throttle", "load", "speed"):
            c = lg.col(col)
            if c is not None:
                keys[col] = c[::step]
        return {"health": health_json(h), "wot": wot,
                "series": {"t": [round(x - t0, 3) for x in lg.t[::step]], "keys": keys,
                           "wot": [[w["t_from"] - t0, w["t_to"] - t0] for w in wot]},
                "baseline": baseline}

    # ---- v4.1 AI loop: logger config, live read, import, query, compare, notes (docs/V4.md "v4.1 AI-lus") ----
    def _vehicles(self) -> Any:
        return getattr(self.session, "vehicles", None)

    def log_config_json(self) -> dict:
        c = self._log_cfg
        return {"columns": c["columns"], "hz": c["hz"], "extra": dict(c["extra"]), "extra_units": dict(c["extra_units"]),
                "dids": [{k: v for k, v in d.items() if k != "entry"} for d in c["dids"]], "by": c["by"],
                "available": [{"column": col, "unit": COLUMN_UNITS[col], "label": COLUMN_LABELS[col]} for col in COLUMN_KEYS],
                "hz_range": [HZ_MIN, HZ_MAX], "max_dids": LOG_DID_MAX,
                "text": "Extra fabrikantwaarden worden alleen gelezen (dienst 0x22, fysiek adres, hoogstens 1 keer per seconde). "
                        "Een formule komt van jou of je bron; AutoCAN verzint er geen. Wat niet antwoordt blijft leeg."}

    @staticmethod
    def _physical_addr(raw: Any) -> int:
        n = _parse_addr(raw)
        if 0x700 <= n <= 0x7FF and n != 0x7DF:
            return n
        if n > 0x7FF and (n >> 16) == 0x18DA:
            return n
        raise BadRequest(_t("Gebruik een fysiek diagnose-adres (11-bit 700-7FF behalve 7DF, of 29-bit 18DAxxxx). Een functioneel adres (7DF, 18DB...) bereikt alle computers tegelijk en is hier niet toegestaan."))

    def set_log_config(self, body: dict, *, author: str = "") -> dict:
        """Choose what the next log records (docs/V4.md v4.1, agent level 2). Only reads; nothing is sent now."""
        if not isinstance(body, dict):
            raise BadRequest(_t("Stuur een object."))
        cfg = {"columns": None, "hz": 10.0, "extra": {}, "extra_units": {}, "dids": [], "by": str(author or "mens")[:80]}
        cols = body.get("columns")
        if cols is not None:
            if not isinstance(cols, list) or not cols or not all(isinstance(c, str) for c in cols):
                raise BadRequest(_t("'columns' moet een lijst kolomnamen zijn (of weglaten voor alle)."))
            bad = [c for c in cols if c not in COLUMN_KEYS]
            if bad:
                raise BadRequest(_t("Onbekende kolom '{v}'. Kies uit: {v2}.", v=bad[0][:40], v2=', '.join(COLUMN_KEYS)))
            cfg["columns"] = list(dict.fromkeys(cols))
        hz = body.get("hz", 10.0)
        n = _num(hz)
        if n is None or not HZ_MIN <= n <= HZ_MAX:
            raise BadRequest(_t("De frequentie moet tussen {HZ_MIN} en {HZ_MAX} Hz liggen.", HZ_MIN=format(HZ_MIN, "g"), HZ_MAX=format(HZ_MAX, "g")))
        cfg["hz"] = n
        extra = body.get("extra") or {}
        if not isinstance(extra, dict) or len(extra) > 16:
            raise BadRequest(_t("'extra' moet een object {kolom: signaalsleutel} zijn (hoogstens 16)."))
        for col, key in extra.items():
            if not EXTRA_COL_RE.match(str(col)) or col in COLUMN_KEYS or not isinstance(key, str) or not _BUS_KEY_RE.match(key):
                raise BadRequest(_t("Extra kolom '{v}' is ongeldig (kolom: kleine letters/cijfers/_; sleutel zoals mfr.x, geleerd.y of afgeleid.z).", v=str(col)[:30]))
            cfg["extra"][col] = key
        dids = body.get("dids") or []
        if not isinstance(dids, list) or len(dids) > LOG_DID_MAX:
            raise BadRequest(_t("'dids' moet een lijst zijn van hoogstens {LOG_DID_MAX}.", LOG_DID_MAX=LOG_DID_MAX))
        from ..vehicles.custom_pids import entry_to_command
        for i, d in enumerate(dids, 1):
            if not isinstance(d, dict):
                raise BadRequest(_t("DID {i} is geen object.", i=i))
            col = d.get("name")
            if not isinstance(col, str) or not EXTRA_COL_RE.match(col) or col in COLUMN_KEYS or col in cfg["extra"]:
                raise BadRequest(_t("DID {i}: 'name' wordt de kolomnaam (kleine letters, cijfers, _; uniek).", i=i))
            did = d.get("did")
            if not isinstance(did, str) or not _DID_RE.match(did.strip()):
                raise BadRequest(_t("DID {i}: 'did' moet 4 hex-tekens zijn, bv. 1A2B.", i=i))
            if "service" in d and d["service"] not in (0x22, "22", "0x22"):
                raise BadRequest(_t("DID {i}: alleen lezen met dienst 0x22 is toegestaan.", i=i))
            addr = self._physical_addr(d.get("address"))
            expr = d.get("expression")
            if not isinstance(expr, str) or not expr.strip() or len(expr) > 200:
                raise BadRequest(_t("DID {i}: geef de formule ('expression', bv. A*256+B) uit je bron. AutoCAN verzint er geen.", i=i))
            unit = str(d.get("unit") or "")[:16]
            entry = {"id": f"tune_{col}", "name": f"tune_{col}", "header": f"{addr:X}",
                     "command": "22" + did.strip().upper().removeprefix("0X"), "expression": expr.strip(), "unit": unit,
                     "source": str(d.get("source") or f"tune-logconfig ({cfg['by']})")[:200], "confidence": "unverified",
                     "note": str(d.get("note") or "")[:300]}
            cmd = entry_to_command(entry)                         # validates (BadRequest, Dutch); service 22 only
            if cmd.service != 0x22:
                raise BadRequest(_t("DID {i}: alleen lezen met dienst 0x22 is toegestaan.", i=i))
            key = cmd.signals[0].key
            cfg["dids"].append({"name": col, "address": f"{addr:X}", "did": entry["command"][2:], "expression": entry["expression"],
                                "unit": unit, "key": key, "source": entry["source"], "entry": entry})
            cfg["extra"][col] = key
            cfg["extra_units"][col] = unit
        self._log_cfg = cfg
        log.info("tune: logconfig gezet door %s (%d kolommen extra, %d DIDs)", cfg["by"], len(cfg["extra"]), len(cfg["dids"]))
        return self.log_config_json()

    async def _start_did_polling(self) -> list[str]:
        """Add the configured DIDs to the manufacturer poller (keeping what it already read). Returns Dutch warnings."""
        dids = self._log_cfg["dids"]
        if not dids:
            return []
        veh = self._vehicles()
        poller = getattr(veh, "poller", None)
        if poller is None:
            return ["Extra fabrikantwaarden kunnen hier niet gelezen worden (geen voertuigmodule); die kolommen blijven leeg."]
        from ..vehicles.custom_pids import entry_to_command
        if self._poll_restore is not None:                  # a previous log left our DIDs behind: keep the user's original
            prev = list(self._poll_restore["cmds"])
        else:
            prev = list(getattr(poller, "_cmds", []) or []) if getattr(poller, "running", False) else []
        ours = [entry_to_command(d["entry"]) for d in dids]
        keys = {s.key for c in ours for s in c.signals}
        merged = [c for c in prev if not any(s.key in keys for s in c.signals)] + ours
        try:
            await poller.start(merged)
        except (AdapterError, BadRequest) as e:
            return [f"Extra fabrikantwaarden niet gestart: {e}. Die kolommen blijven leeg."]
        if self._poll_restore is None:
            self._poll_restore = {"was_running": bool(prev), "cmds": prev}
        return []

    async def _restore_polling(self) -> None:
        r, self._poll_restore = self._poll_restore, None
        poller = getattr(self._vehicles(), "poller", None)
        if r is None or poller is None:
            return
        try:
            if r["was_running"] and r["cmds"]:
                await poller.start(r["cmds"])
            else:
                await poller.stop()
        except (AdapterError, BadRequest) as e:
            log.warning("tune: fabrikantwaarden niet hersteld: %s", e)

    async def start_log(self, body: dict, *, author: str = "") -> dict:
        """Start a log with the configured columns/rate/DIDs (body name, hz, role, note override)."""
        body = body if isinstance(body, dict) else {}
        name = body.get("name") or "tune-log"
        hz = body.get("hz", self._log_cfg["hz"])
        if not isinstance(name, str) or _num(hz) is None:
            raise BadRequest(_t("Geef een naam en een frequentie (hz)."))
        self._refuse_while_writing()
        lg = self._need_logger()
        if lg.active:
            raise BadRequest(_t("Er loopt al een log; stop die eerst."))
        note = body.get("note")
        warnings = await self._start_did_polling()
        try:
            log_id = lg.start(name[:80], float(hz), columns=self._log_cfg["columns"], extra=self._log_cfg["extra"] or None,
                              extra_units=self._log_cfg["extra_units"], note=str(note)[:500] if isinstance(note, str) else "",
                              context={"by": str(author or "mens")[:80], "dids": [{k: v for k, v in d.items() if k != "entry"}
                                                                               for d in self._log_cfg["dids"]]})
        except DatalogError as e:
            await self._restore_polling()
            raise _wrap(e) from None
        return {"id": log_id, "status": lg.status(), "warnings": warnings}

    async def stop_log(self) -> dict:
        try:
            log_id = self._need_logger().stop()
        except DatalogError as e:
            raise _wrap(e) from None
        await self._restore_polling()
        return {"id": log_id, "status": self._need_logger().status()}

    async def live(self, since: Any = 0, max_rows: Any = 200, wait: Any = 0) -> dict:
        lg = self._logger_or_none()
        if lg is None:
            return {"active": False, "cursor": 0, "rows": [], "events": [], "columns": [],
                    "text": "Er is geen signaalbron: live lezen kan hier niet."}
        try:
            since_i = int(since or 0)
            max_i = int(max_rows or 200)
            w = float(wait or 0)
        except (TypeError, ValueError):
            raise BadRequest(_t("since, max en wait moeten getallen zijn.")) from None
        if not math.isfinite(w):
            raise BadRequest(_t("wait moet een getal zijn."))
        w = max(0.0, min(LIVE_WAIT_MAX, w))
        if w > 0 and lg.active and lg.seq <= since_i:
            deadline = time.monotonic() + w
            while lg.active and lg.seq <= since_i and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
        return lg.live_read(since_i, max_i)

    def live_now(self) -> dict:
        lg = self._logger_or_none()
        if lg is None:
            return {"active": False, "values": {}, "text": "Er is geen signaalbron."}
        return lg.snapshot()

    def _annot_logger(self) -> TuneLogger:
        return self._logger_or_none() or TuneLogger(None, self.home)  # type: ignore[arg-type]  (stored logs only)

    def import_log(self, data: bytes | str, filename: str, fields: dict, *, human: Any, author: str = "",
                   started: float | None = None, max_bytes: int = MAX_IMPORT_BYTES) -> dict:
        def obj(v: Any, what: str) -> dict | None:
            if v is None or v == "":
                return None
            if isinstance(v, str):
                try:
                    v = json.loads(v)
                except ValueError:
                    raise BadRequest(_t("'{what}' moet JSON zijn, bv. {\"Kolomkop\": \"rpm\"}.", what=what)) from None
            if not isinstance(v, dict) or len(v) > 100:
                raise BadRequest(_t("'{what}' moet een object zijn.", what=what))
            return v
        hz = fields.get("hz")
        hz_n = None
        if hz not in (None, ""):
            try:
                hz_n = float(hz)
            except (TypeError, ValueError):
                raise BadRequest(_t("hz moet een getal zijn.")) from None
        role = fields.get("role") or ""
        if role and human is not True:
            raise BadRequest(_t("Een log als stock-basis markeren doet alleen een mens."))
        if role not in ("", "stock", "tune"):
            raise BadRequest(_t("Onbekende rol; kies stock of tune."))
        tc = fields.get("time_column")
        sid0 = fields.get("session")
        if isinstance(sid0, str) and sid0:
            self.sessions.check_writable(sid0)               # before anything is stored (a retry must not duplicate)
        try:
            res = parse_csv(data, mapping=obj(fields.get("mapping"), "mapping"), units=obj(fields.get("units"), "units"),
                            time_column=str(tc)[:120] if tc else None, hz=hz_n, max_bytes=max_bytes)
            who = "mens" if human is True else f"agent:{author or 'onbekend'}"
            meta = save_import(res, name=str(fields.get("name") or "")[:80], home=self.home, filename=filename,
                               role=role, author=who, clock=self._clock, started=started)
        except DatalogError as e:
            raise _wrap(e) from None
        old = fields.get("replace")
        if human is True and isinstance(old, str) and old and old != meta["id"]:
            # the human re-imports the same file with another mapping: drop their previous import, nothing else
            try:
                prev = self._load_log(old)
                if (prev.meta or {}).get("source") == "import":
                    self._annot_logger().delete(old)
            except (BadRequest, NotFound, DatalogError):
                pass
        sid = fields.get("session")
        step = None
        if isinstance(sid, str) and sid:
            step = self.sessions.add_step(sid, {"kind": "log", "ref": meta["id"],
                                                "text": f"Log ingelezen uit {filename or 'tekst'} ({meta['rows']} regels)."},
                                          author=who, human=human is True)
        return {"id": meta["id"], "rows": meta["rows"], "duration_s": meta["duration_s"], "columns": meta["columns"],
                "mapping": meta["import"]["mapping"], "warnings": meta["import"]["warnings"], "session_step": step}

    def query(self, log_id: str, q: dict) -> dict:
        lg = self._load_log(log_id)
        cols = q.get("columns")
        if isinstance(cols, str):
            cols = [c.strip() for c in cols.split(",") if c.strip()]
        def f(k: str) -> float | None:
            v = q.get(k)
            if v in (None, ""):
                return None
            try:
                x = float(v)
            except (TypeError, ValueError):
                raise BadRequest(_t("{k} moet een getal zijn.", k=k)) from None
            return x if math.isfinite(x) else None
        mp = q.get("max_points") or q.get("downsample") or 500
        try:
            mp_i = int(mp)
        except (TypeError, ValueError):
            raise BadRequest(_t("max_points moet een geheel getal zijn.")) from None
        try:
            return query_log(lg, cols or None, f("t_from"), f("t_to"), mp_i, q.get("where"))
        except DatalogError as e:
            raise _wrap(e) from None

    def compare(self, a: str, b: str) -> dict:
        return compare_logs(self._load_log(a), self._load_log(b))

    def annotate(self, log_id: str, body: dict, *, author: str = "") -> dict:
        if not isinstance(log_id, str) or not LOG_ID_RE.match(log_id) or ".." in log_id:
            raise BadRequest(_t("Ongeldige log-naam."))
        try:
            return self._annot_logger().annotate(log_id, body.get("t"), body.get("text"), author or "mens")
        except DatalogError as e:
            if not (logs_dir(self.home) / f"{log_id}.csv").exists():
                raise NotFound(_t("Deze log bestaat niet.")) from None
            raise _wrap(e) from None

    # ---- werkboek (tune sessions) ----
    def session_create(self, body: dict, *, human: Any, author: str = "") -> dict:
        who = "mens" if human is True else f"agent:{author or 'onbekend'}"
        if isinstance(body, dict) and body.get("ecu_key") is None and self.ident is not None:
            body = {**body, "ecu_key": self.ident.key}
        return self.sessions.create(body if isinstance(body, dict) else {}, author=who)

    def session_list(self) -> dict:
        return {"items": self.sessions.list()}

    def session_get(self, sid: str) -> dict:
        return self.sessions.get(sid)

    def session_step(self, sid: str, body: dict, *, human: Any, author: str = "") -> dict:
        who = "mens" if human is True else f"agent:{author or 'onbekend'}"
        return self.sessions.add_step(sid, body if isinstance(body, dict) else {}, author=who, human=human is True)

    def session_markdown(self, sid: str) -> str:
        return self.sessions.markdown(sid)

    # ---- flash ----
    def _plugin_for(self, ident: EcuIdent) -> Any:
        try:
            ad = self._adapter()
        except AdapterError:
            return None
        return plg.for_ident(ident, self._adapter_kind(ad), self._available_plugins())

    def _flash_job(self) -> FlashJob:
        if self.ident is None:
            raise Blocked(_t("Herken eerst de motorcomputer (Tunen > Overzicht > Herkennen)."))
        ad = self._adapter()
        key = (self.ident.key, id(ad), self._state["user_plugins"], tuple(sorted(self._state["plugin_digests"].items())))
        if self._job is not None and self._job_key == key:
            return self._job
        if self._task is not None and not self._task.done():
            raise Busy(_t("Er loopt al een schrijfactie."))
        from ..protocols.uds import Uds
        ident = self.ident
        plugin = plg.for_ident(ident, self._adapter_kind(ad), self._available_plugins())
        self._job = FlashJob(self.home, uds_factory=lambda: Uds(ad, ident.address, extended=ident.extended),
                             ident=ident, plugin=plugin, guard=getattr(self.session, "guard", None),
                             adapter_kind=self._adapter_kind(ad), wired=self._wired(ad), clock=self._clock,
                             battery=self._adapter_voltage(ad))
        self._job_key = key
        return self._job

    def _adapter_voltage(self, ad: Any) -> Any:
        """async () -> volts measured by the adapter itself (never a question to a module), or None when it cannot."""
        has = getattr(ad, "has", None)
        if callable(has) and has(Capability.BATTERY):
            return ad.battery_voltage
        car = getattr(ad, "car", None)
        if self._adapter_kind(ad) == "simulator" and car is not None:
            async def simulated() -> float:
                return float(car.battery_voltage)
            return simulated
        return None

    def recovering(self) -> dict | None:
        """The recovery the human started, while its journal is still there and it is still about the chosen computer."""
        ctx = self._recovery
        if ctx is None or self.ident is None or self.ident.key != ctx["key"]:
            return None
        j = interrupted_flash(self.home)
        return ctx if j is not None and j["trusted"] and j["incomplete"] else None

    def _blocks_arg(self, job: FlashJob, body: dict) -> list[str] | None:
        """The chosen blocks; None = the whole image (also when every byte the method writes is chosen)."""
        raw = body.get("blocks")
        if raw is None:
            return None
        known = {b["id"]: b for b in blocks_of(job.plugin)}
        if not isinstance(raw, list) or not raw or any(not isinstance(b, str) or b not in known for b in raw):
            raise BadRequest(_t("Kies een blok dat deze methode kent."))
        ids = sorted(set(raw))
        chosen = [r for b in ids for r in known[b]["regions"]]
        return None if all(inside(r, chosen) for r in job.plugin.write_regions) else ids

    async def _refresh(self) -> float | None:
        fn = getattr(self.session, "_refresh_safety_signals", None)
        if callable(fn):
            await fn()
        bat = getattr(self.session, "_battery_v", None)
        return bat() if callable(bat) else None

    def _silent_recovery(self, job: FlashJob, img: CalImage) -> bool:
        """Finishing the interrupted write to the engine computer, with the very image that recovery is about."""
        ctx = self.recovering()
        return ctx is not None and ctx["image"] == img.id and job.engine_cut_off()

    async def _look(self, job: FlashJob, img: CalImage) -> float | None:
        """_refresh, and during such a recovery also one round of "does the car still say that it moves?" for the guard. It only counts when
        the half-written computer itself answers in the same round: then the cable, the bus and the ignition are fine."""
        ask = getattr(self.session, "ask_if_moving", None)
        if not callable(ask) or job.guard is None or not self._silent_recovery(job, img):
            return await self._refresh()
        silent = await ask()
        if silent:
            try:
                await Uds(self._adapter(), job.ident.address, extended=job.ident.extended).tester_present()
            except UdsNegative:
                pass
            except AdapterError as e:
                log.info("de half beschreven computer antwoordt niet: %s", e)
                silent = False
        job.guard.motion_round(silent)
        bat = getattr(self.session, "_battery_v", None)
        return bat() if callable(bat) else None

    def _typed_voltage_allowed(self, job: FlashJob) -> bool:
        return job.guard is not None and self._adapter_voltage(self._adapter()) is None and not job.guard.voltage_seen()

    def _by_hand(self, job: FlashJob, img: CalImage, body: dict, battery: float | None) -> tuple[bool, float | None, bool]:
        """What the person may answer instead of the car, only while finishing an interrupted write to the engine computer: that the car
        stands still, and the voltage they measured when nothing else can. -> (standstill, voltage, voltage came from the person)"""
        if not self._silent_recovery(job, img):
            return False, battery, False
        v = body.get("battery_measured")
        if battery is None and not isinstance(v, bool) and isinstance(v, (int, float)) and HAND_MIN_V <= v <= HAND_MAX_V and self._typed_voltage_allowed(job):
            return body.get("standstill") is True, float(v), True
        return body.get("standstill") is True, battery, False

    def _write_lock(self) -> Any:
        lock = getattr(getattr(self.session, "coding", None), "write_lock", None)
        return lock if lock is not None else asyncio.Lock()

    def _backup_id(self, job: FlashJob) -> str | None:
        """The newest backup of exactly this computer that still verifies, or None. During a recovery: the one of that write."""
        ctx = self.recovering()
        if ctx is not None:
            size = getattr(job.plugin, "image_size", None)
            return ctx["backup_id"] if job.backups.problem(ctx["backup_id"], job.ident, size) is None else None
        for rec in sorted(job.backups.list(), key=lambda r: r.get("created") or 0, reverse=True):
            if rec.get("serial") == job.ident.serial and \
                    job.backups.problem(rec["id"], job.ident, getattr(job.plugin, "image_size", None)) is None:
                return rec["id"]
        return None

    async def read_backup(self, body: dict, *, human: Any) -> dict:
        _require_human(human, "Een back-up via de programmeersessie lezen")
        job = self._flash_job()
        if self._task is not None and not self._task.done():
            raise Busy(_t("Er loopt al een schrijfactie."))
        await self._quiet_for_write()
        battery = await self._refresh()
        return await self._read_backup(job, battery, body.get("charger_connected") is True)

    def _same_check(self, job: FlashJob, recovering: bool) -> Any:
        """Asked by the job as its first request: is the computer on the cable still the one that was identified?"""
        from ..flashtools.service import still_the_same
        return lambda: still_the_same(self._adapter(), job.ident, recovering)

    async def _read_backup(self, job: FlashJob, battery: float | None, charger: bool) -> dict:
        async with self._write_lock():
            rec = await job.read_backup(battery_v=battery, charger_confirmed=charger, human=True, same=self._same_check(job, False))
        img = await asyncio.to_thread(self.backup_image, job, rec["id"])
        return {"backup": {k: v for k, v in rec.items() if k != "mac"}, "image": image_json(img),
                "checksum": ck.status(img.data, job.ident.family)}

    def backup_image(self, job: FlashJob, backup_id: str) -> CalImage:
        """The back-up as an image tied to this computer, so the ordinary checklist can write it."""
        try:
            return self.store.import_image(job.backups.load(backup_id), ecu=job.ident,
                                           source="sim" if job.ident.family == "sim" else "autocan_read",
                                           label="Back-up gelezen met AutoCAN")
        except ImageError as e:
            raise _wrap(e) from None

    async def backup_start(self, body: dict, *, human: Any) -> dict:
        """The same read as read_backup, as a job with progress: a real computer takes many minutes."""
        _require_human(human, "Een back-up via de programmeersessie lezen")
        job = self._flash_job()
        self._refuse_while_writing()
        await self._quiet_for_write()
        battery = await self._refresh()
        charger = body.get("charger_connected") is True
        problems = job.backup_problems(battery_v=battery, charger_confirmed=charger, human=True)
        if problems:
            raise TuneBlocked(problems[0], problems=problems)
        self._refuse_while_writing()             # again: the lines above gave another request a chance to start
        view = self._backup_view = {"state": "running", "message": None, "backup": None, "image": None, "checksum": None}

        async def run() -> None:
            try:
                view.update(await self._read_backup(job, battery, charger), state="done")
            except FlashAborted as e:
                view.update(state="aborted", message=str(e))
            except asyncio.CancelledError:
                view.update(state="aborted", message="Het lezen werd onderbroken.")
                raise
            except Exception as e:  # noqa: BLE001 - the job ends with a Dutch sentence; never the text of the owner's plug-in
                log.error("back-up lezen mislukte: %s", type(e).__name__)
                view.update(state="failed", message=str(e) if isinstance(e, AdapterError) else
                            f"De methode-plug-in gaf een fout ({type(e).__name__}).")

        self._task = asyncio.get_running_loop().create_task(run())
        await asyncio.sleep(0)
        return self.backup_status()

    def backup_status(self) -> dict:
        view = self._backup_view
        if view is None:
            return {"state": "idle"}
        st = self._job.status() if self._job is not None else {}
        out = {**view, "log": st.get("log"), "battery": st.get("battery")}
        if view["state"] == "running":
            out["progress"] = st.get("fraction") if st.get("phase") == "lezen" else 0.0
            out["message"] = (st.get("events") or [{}])[-1].get("text")
        return out

    def _checks(self, job: FlashJob, img: CalImage | None, battery: float | None, charger: bool, human: bool,
                backup_id: str | None, policy_problem: str | None, *, typed: Any = None,
                blocks: list[str] | None = None, standstill: bool = False, by_hand: bool = False) -> list[dict]:
        guard = job.guard
        speed = guard._known_speed() if guard is not None else None
        rpm = guard._fresh_rpm() if guard is not None else None
        from ..session.guard import ENGINE_RUNNING_RPM, TUNE_MIN_BATTERY_V
        settings = getattr(guard, "_settings", None)
        allow = settings.get("allow_write") is True if settings is not None else False
        plugin_problem = job._plugin_problem()
        backup_problem = job._backup_problem(backup_id)
        cks = job._image_problems(img.data) if img is not None else ["Kies een beeld."]
        dry = img is not None and self._dry_done(img, blocks)
        serial_ok = None if not isinstance(typed, str) or not typed.strip() else typed.strip() == job.ident.serial
        ecu_ok = img is not None and img.ecu_key == job.ident.key

        def c(cid, label, ok, detail="", human_only=False):
            return {"id": cid, "label": label, "ok": ok, "detail": detail, "human": human_only}

        def moving(cid, label, value, ok, unknown, shown):
            if value is not None or img is None or not self._silent_recovery(job, img):
                return c(cid, label, ok, unknown if value is None else shown)
            why = guard.silence_problem() if guard is not None else unknown
            return c(cid, label, False if why else True if standstill else None,
                     why or ("Niet gemeten: jij bevestigde het." if standstill else "De motorcomputer meldt dit nu niet. Bevestig het zelf."), not why)
        return [
            c("human", "Een mens bedient de app", human, "" if human else HUMAN_ONLY_NL, True),
            c("estop", "Noodstop staat uit", None if guard is None else not guard.estop),
            c("allow_write", "Schrijven staat aan (Instellingen)", allow),
            c("wired", "Adapter met kabel", job.wired),
            moving("speed", "Auto staat stil", speed, None if speed is None else speed == 0, "Snelheid onbekend",
                   "" if speed is None else f"{speed:.0f} km/u"),
            moving("rpm", "Motor staat uit (contact aan)", rpm, None if rpm is None else rpm <= ENGINE_RUNNING_RPM, "Toerental onbekend",
                   "" if rpm is None else f"{rpm:.0f} tpm"),
            c("battery", f"Accu minstens {TUNE_MIN_BATTERY_V:.1f} V".replace(".", ","),
              None if battery is None else battery >= TUNE_MIN_BATTERY_V,
              "Spanning onbekend" if battery is None else f"{battery:.1f} V".replace(".", ",") + (" (jouw meting)" if by_hand else ""), by_hand),
            c("charger", "Acculader hangt aan (jouw bevestiging)", charger, "", True),
            c("backup", "Gecontroleerde volledige back-up van precies deze computer", backup_problem is None,
              backup_problem or ""),
            c("plugin", "Methode-plug-in voor deze computer", plugin_problem is None, plugin_problem or ""),
            c("image_ecu", "Het beeld hoort bij deze computer", ecu_ok,
              "" if ecu_ok else "Het gekozen beeld is niet aan deze computer gekoppeld."),
            c("checksum", "Checksum gecontroleerd", not cks, " ".join(cks)),
            c("policy", "Wijzigingen binnen de grenzen en geen verboden tabellen", policy_problem is None,
              policy_problem or ""),
            c("dry_run", "Proefrun met precies dit beeld", dry, "" if dry else "Doe eerst een proefrun."),
            c("serial", "Serienummer overgetypt", serial_ok,
              "" if serial_ok else "Het getypte serienummer is anders dan dat van deze computer." if serial_ok is False else
              "Typ het serienummer bij het starten.", True),
        ]

    def _dry_done(self, img: CalImage, blocks: list[str] | None) -> bool:
        return self._view.get("dry_run_done_for") == img.id and self._view.get("dry_blocks") == blocks

    def _policy_problem(self, img: CalImage, def_id: Any) -> tuple[str | None, list[dict]]:
        # Putting back what AutoCAN itself read from this very computer right before the interrupted write changes nothing: that
        # sealed back-up is allowed without a comparison to stock, only while that write is still unfinished.
        ctx = self.recovering()
        if ctx is not None and ctx["action"] == "backup" and img.id == ctx["image"]:
            return None, []
        # Flash only what AutoCAN could check against the stock image of this ECU, or the stock image itself (back to
        # stock). An imported file without a stock reference (e.g. a third-party file) is never written (T2/T3, fail closed).
        if not img.stock and self._stock(img) is None:
            return ("Er is geen stock-beeld voor deze ECU: AutoCAN schrijft alleen een beeld dat het tegen het originele "
                    "beeld kon controleren. Markeer eerst het originele beeld als stock."), []
        try:
            d = self._def_for(img, def_id if isinstance(def_id, str) and def_id else None)
            _stock, _diff, issues = self._edited_check(img, d)
        except TuneBlocked as e:
            return str(e), e.issues
        return None, issues

    async def preflight(self, body: dict, *, human: Any) -> dict:
        _require_human(human, "De schrijfcontrole")
        job = self._flash_job()
        img = self._image(body.get("image"))
        measured = await self._look(job, img)
        standstill, battery, by_hand = self._by_hand(job, img, body, measured)
        charger = body.get("charger_connected") is True
        backup_id = self._backup_id(job)
        policy_problem, issues = self._policy_problem(img, body.get("def"))
        blocks = self._blocks_arg(job, body)
        serial = body.get("serial")
        problems = job.preflight(img.data, battery_v=battery, charger_confirmed=charger,
                                 typed_serial=serial if isinstance(serial, str) else job.ident.serial,
                                 backup_id=backup_id, human=True, blocks=blocks, standstill=standstill)
        if img.ecu_key != job.ident.key:
            problems.append("Het gekozen beeld is niet aan deze computer gekoppeld.")
        if policy_problem:
            problems.append(policy_problem)
        if self._reading_active():
            problems.append(LOG_ACTIVE_NL)
        return {"ok": not problems, "problems": problems, "issues": issues, "backup_id": backup_id,
                "checks": self._checks(job, img, battery, charger, True, backup_id, policy_problem, typed=serial,
                                       blocks=blocks, standstill=standstill, by_hand=by_hand)
                + [{"id": "no_log", "label": "Er loopt geen log of extra uitlezing", "ok": not self._reading_active(),
                    "detail": LOG_ACTIVE_NL if self._reading_active() else "", "human": False}],
                "ask": self._ask(job, img, measured), "honesty": NOT_TESTED_NL}

    def _ask(self, job: FlashJob, img: CalImage, measured: float | None) -> dict:
        """What the write screen must ask the person because the half-written engine computer cannot say it any more."""
        cut, g = self._silent_recovery(job, img), job.guard
        return {"standstill": cut and g is not None and (g.known_speed() is None or g.fresh_rpm() is None),
                "battery": cut and measured is None and self._typed_voltage_allowed(job), "link": g.link if g is not None else None}

    async def flash_start(self, body: dict, *, human: Any) -> dict:
        _require_human(human, "Een motorcomputer schrijven")
        job = self._flash_job()
        if self._task is not None and not self._task.done():
            raise Busy(_t("Er loopt al een schrijfactie."))
        img = self._image(body.get("image"))
        blocks = self._blocks_arg(job, body)
        await self._quiet_for_write()
        if body.get("dry_run") is True:
            res = await job.dry_run(img.data, blocks)
            policy_problem, _ = self._policy_problem(img, body.get("def"))
            if policy_problem:
                res = {**res, "ok": False, "problems": [*res.get("problems", []), policy_problem]}
            self._view = {"dry_run": True, "dry_run_done_for": img.id if res.get("ok") else None, "dry_result": res,
                          "image": img.id, "dry_blocks": blocks}
            return self.flash_status()
        if not self._dry_done(img, blocks):
            raise TuneBlocked(_t("Doe eerst een proefrun (dry-run) met precies dit beeld."),
                              problems=["Doe eerst een proefrun (dry-run) met precies dit beeld."])
        standstill, battery, by_hand = self._by_hand(job, img, body, await self._look(job, img))
        charger = body.get("charger_connected") is True
        backup_id = self._backup_id(job)
        policy_problem, issues = self._policy_problem(img, body.get("def"))
        problems = job.preflight(img.data, battery_v=battery, charger_confirmed=charger, standstill=standstill,
                                 typed_serial=body.get("serial"), backup_id=backup_id, human=True, blocks=blocks)
        if img.ecu_key != job.ident.key:
            problems.append("Het gekozen beeld is niet aan deze computer gekoppeld.")
        if policy_problem:
            problems.append(policy_problem)
        if problems:
            raise TuneBlocked(problems[0], issues, problems)
        self._refuse_while_writing()             # again: the lines above gave another request a chance to start
        self._view = {"dry_run": False, "dry_run_done_for": img.id, "dry_result": None, "image": img.id, "dry_blocks": blocks}
        data, serial = img.data, body.get("serial")
        ctx, prior = self.recovering(), interrupted_flash(self.home)
        resume = ctx is not None and not (prior or {}).get("full_next")
        d_id = body.get("def") if isinstance(body.get("def"), str) else self._state["edited_def"].get(img.id)

        async def run() -> None:
            try:
                async with self._write_lock():
                    await job.run(data, battery_v=battery, charger_confirmed=charger, typed_serial=serial,
                                  backup_id=backup_id, human=True, blocks=blocks, resume=resume, def_id=d_id,
                                  same=self._same_check(job, ctx is not None), standstill=standstill, by_hand=by_hand)
            except Blocked as e:
                job.state, job.result = "mislukt", {"ok": False, "message": str(e), "phase": "sessie"}
            except (FlashError, AdapterError) as e:
                log.error("tune-flash faalde: %s", e)
                if job.state != "gelukt" and not job.result:
                    job.state, job.result = "mislukt", {"ok": False, "message": str(e), "phase": "sessie"}

        self._task = asyncio.get_running_loop().create_task(run())
        await asyncio.sleep(0)
        return self.flash_status()

    def flash_abort(self, *, human: Any) -> dict:
        _require_human(human, "Afbreken")
        if self._job is None:
            raise BadRequest(_t("Er loopt geen schrijfactie."))
        self._job.abort()
        return self.flash_status()

    def dismiss_journal(self, *, human: Any) -> dict:
        _require_human(human, "De melding wegklikken")
        self._refuse_while_writing()
        self._recovery = None
        dismiss_interrupted_flash(self.home)
        return {"journal_pending": None}

    def flash_status(self) -> dict:
        job = self._job
        base = {"state": "idle", "phase": None, "progress": 0.0, "message": None, "events": [], "recovery": [],
                "verify": None, "honesty": NOT_TESTED_NL, "journal_pending": interrupted_flash(self.home),
                **{k: self._view.get(k) for k in ("dry_run", "dry_run_done_for", "dry_result", "image")},
                "blocks": self._view.get("dry_blocks"), "backup_job": self.backup_status(),
                "recovering": (self.recovering() or {}).get("action")}
        if job is None:
            return base
        st = job.status()
        if self._view.get("dry_run") and st["state"] != "bezig":      # a new dry run hides an older job's state
            res = self._view.get("dry_result") or {}
            base.update({"state": "done" if res.get("ok") else "failed", "progress": 1.0,
                         "message": None if res.get("ok") else " ".join(res.get("problems") or [])})
            return base
        state = _STATE_MAP.get(st["state"], st["state"])
        phase = st.get("phase")
        idx = PHASES.index(phase) if phase in PHASES else 0
        progress = 1.0 if state == "done" else (idx + float(st.get("fraction") or 0.0)) / len(PHASES)
        result = st.get("result") or {}
        base.update({"state": state, "phase": phase, "progress": round(progress, 4), "events": st.get("events") or [],
                     "recovery": st.get("recovery") or [], "ecu": st.get("ecu"),
                     "message": result.get("message"), "result": result or None, "battery": st.get("battery"),
                     "log": st.get("log"), "notes": st.get("notes") or []})
        if state == "done":
            base["verify"] = {"ok": result.get("verified") is True,
                              "text": "De computer is teruggelezen en komt overeen met het beeld." if
                              result.get("verified") else "Niet teruggelezen."}
        return base
