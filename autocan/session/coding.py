"""Coding of body/comfort modules: read, automatic backup, plan, guarded write, read-back verify, restore.

Every write goes through Guard.check_coding, twice: before anything starts and right before the write. Changes are bound
to the catalog in kb/coding_giulia.py or to the exact recipe bytes FunctionsManager registers at startup (autocan_bits), so a
plan can only touch the listed bytes and bits. SecurityAccess (0x27) is not implemented. Whether a block is the proxi is never stated as fact; the DID always comes from the human.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, AdapterTimeout, Blocked, Busy, DiagRequest, NoData
from ..kb import coding_giulia as cat
from ..protocols.uds import Uds, UdsNegative
from .errors import BadRequest, NotFound
from .guard import Guard
from .sgw import SgwDetector

log = logging.getLogger("autocan.session.coding")

PLAN_TTL = 900.0
ENGINE_RUNNING_RPM = 50          # above this the engine counts as running: no write, also not a restore
RPM_MAX_AGE = 5.0
READ_TIMEOUT = 2.0
WRITE_TIMEOUT = 5.0
SESSION_RESET_TIMEOUT = 1.0
LATE_COMMIT_WAIT_S = 2.0         # after an unanswered write: wait this long before reading back (slow EEPROM commit)
SGW_BLOCKS = ("aanwezig", "waarschijnlijk")
_BACKUP_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}__[A-Za-z0-9_-]{1,80}$")
_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_NOT_DONE = "Er is niets gewijzigd."
MAX_CRITICAL_CHANGES = 64
_ID_DIDS = range(0xF180, 0xF1A0)                 # standard identification DIDs: never a configuration block
_NEVER_WRITE_DIDS = frozenset({0xF190, 0xF18C, 0xF1A0})   # VIN, serial, VIN-like (same list as service/forbidden.py)
_VIN_TEXT = re.compile(rb"[A-HJ-NPR-Z0-9]{17}")
CRITICAL_AGENT_NL = ("Een rijkritische module (motor, versnellingsbak, ABS/ESC, EPB, stuur, airbag, radar, camera) codeert alleen "
                     "een mens, in de AutoCAN-app zelf. Een agent, script of MCP kan alleen een voorstel maken.")
CRITICAL_CONFIRM_NL = ("Bevestig apart dat deze module rijkritisch is: kies of typ haar naam. Zonder die tweede bevestiging "
                       "schrijft AutoCAN niet.")


def explain_write_failure(exc: Exception, sgw_state: str | None = None) -> dict:
    """Dutch explanation for a refused or unanswered write. Says what AutoCAN cannot do yet."""
    tools = "AutoCAN kan dit nog niet: het heeft de geheime sleutel van je merk niet."
    if sgw_state in ("aanwezig", "waarschijnlijk"):
        tools += " Op deze auto is ook een toegelaten weg langs de Security Gateway nodig (SGW-bypass)."
    if isinstance(exc, UdsNegative) and exc.nrc == 0x33:
        return {"nrc": 0x33, "explain": "De module vraagt beveiligingstoegang (NRC 33). AutoCAN bevat geen sleutels voor "
                                        f"SecurityAccess (0x27). {tools}"}
    if isinstance(exc, UdsNegative) and exc.nrc == 0x22:
        return {"nrc": 0x22, "explain": "De module zegt dat de omstandigheden niet kloppen (NRC 22). Zet het contact aan, "
                                        f"motor uit, en probeer opnieuw. Blijft dit terugkomen? {tools}"}
    if isinstance(exc, UdsNegative):
        return {"nrc": exc.nrc, "explain": f"{exc} {tools}"}
    if isinstance(exc, (NoData, AdapterTimeout)):
        return {"nrc": None, "explain": f"De module antwoordde niet op de schrijfopdracht. Mogelijk houdt een gateway ze tegen. {tools}"}
    return {"nrc": None, "explain": f"{exc}"}


class CodingManager:
    def __init__(self, guard: Guard, adapter: Callable[[], Adapter], backups_dir: Path, find_ecu: Callable[[str], dict],
                 vin: Callable[[], str | None] = lambda: None, battery: Callable[[], float | None] = lambda: None,
                 sgw: SgwDetector | None = None, clock: Callable[[], float] = time.time,
                 make: Callable[[], str | None] = lambda: None, model: Callable[[], str | None] = lambda: None,
                 require_known_car: bool = False):
        self._make = make               # manufacturer of the car from the last scan; None = not known
        self._model = model             # model (from the chassis number or the person's own choice); None = not known
        self._require_known = require_known_car     # True in the app: the Giulia catalogue is only used once the car is known to be a Giulia
        self._guard = guard
        self._adapter = adapter
        self._dir = Path(backups_dir)
        self._find_ecu = find_ecu
        self._vin = vin
        self._battery = battery
        self._sgw = sgw
        self._clock = clock
        self._plans: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._run_task: asyncio.Task | None = None        # the alignment run that owns the car now (align_run)
        self._run_stop: Callable[[], None] | None = None
        self._last_block: dict | None = None
        self.on_result: Callable[[str, int, dict], None] | None = None      # service/contribute.py: how a write ended, no bytes
        # Recipe bytes AutoCAN may write besides the catalog (filled once by FunctionsManager, never by a request)
        self._bit_fields: dict[int, dict] = {}
        self._block_listeners: list[Callable[[str, int, bytes | None], None]] = []
        # Which (module key, did) a human confirmed as the proxi block; set by FunctionsManager, never by a request
        self._block_authority: Callable[[], tuple[str, int] | None] | None = None

    @property
    def write_lock(self) -> asyncio.Lock:
        """The one lock for every request that changes a module (coding, restore, the console): never two at once."""
        return self._lock

    @contextlib.asynccontextmanager
    async def _exclusive(self) -> AsyncIterator[None]:
        """The write lock; inside an alignment run its own steps pass, and anything else is refused instead of queued behind it."""
        if self._run_task is not None:
            if asyncio.current_task() is not self._run_task:
                raise Busy(_t("AutoCAN stemt nu de modules af. Wacht tot dat klaar is: tussendoor iets anders schrijven laat de auto half ingesteld achter."))
            yield
            return
        async with self._lock:
            yield

    @contextlib.asynccontextmanager
    async def align_run(self, stop: Callable[[], None]) -> AsyncIterator[None]:
        """Holds the write lock for a whole alignment, the way back included: no other write, no disconnect in between. `stop` asks the
        run to end after the module it is writing."""
        async with self._lock:
            self._run_task, self._run_stop = asyncio.current_task(), stop
            try:
                yield
            finally:
                self._run_task = self._run_stop = None

    async def settle(self, timeout: float = 90.0) -> bool:
        """Before AutoCAN closes: let the write that is going on finish. False when it did not within `timeout`."""
        if self._run_stop is not None:
            self._run_stop()
        try:
            await asyncio.wait_for(self._lock.acquire(), timeout)
        except asyncio.TimeoutError:
            return False
        self._lock.release()
        return True

    def align_file(self) -> Path:
        """Where an alignment of this car that is not finished is remembered across a restart."""
        return self._dir.with_name(f"{self._dir.name}.afstemmen.{self._vin_dir()}.json")

    # ---- recipe bytes -------------------------------------------------------------------------
    def register_bit_fields(self, fields: dict[int, dict]) -> None:
        """Bytes from the bundled recipes with apply_mode autocan_bits: {byte: {mask, name, risk, safety_relevant, targets}}.
        Only called by code at startup, never from a request; a plan can still only ever touch one of these bytes."""
        self._bit_fields = dict(fields)

    def add_block_listener(self, fn: Callable[[str, int, bytes | None], None]) -> None:
        """`fn(ecu_key, did, block)` when the module's block is known to have changed (read back), so state shown elsewhere
        stays true. `block=None` = the block may have changed but is unknown: drop what was cached about it."""
        self._block_listeners.append(fn)

    def register_block_authority(self, fn: Callable[[], tuple[str, int] | None]) -> None:
        """`fn()` -> (module key, did) of the block a human confirmed right now, or None. Only called by code at startup."""
        self._block_authority = fn

    def drop_bits_plans(self) -> int:
        """Forget every recipe plan: a human revoked, replaced or re-searched the confirmed block they were made on."""
        gone = [p for p, v in self._plans.items() if v.get("bits")]
        for p in gone:
            del self._plans[p]
        return len(gone)

    def _block_written(self, ecu_key: str, did: int, block: bytes | None) -> None:
        for fn in self._block_listeners:
            try:
                fn(ecu_key, did, block)
            except Exception:  # noqa: BLE001 - a listener never undoes a verified write
                log.exception("block-listener faalde")

    # ---- helpers -----------------------------------------------------------------------------
    def _ecu(self, key: Any) -> dict:
        if not isinstance(key, str) or not key:
            raise BadRequest(_t("Kies een module."))
        return self._find_ecu(key)

    @staticmethod
    def _did(did: Any) -> int:
        if isinstance(did, bool) or not isinstance(did, int) or not 0 <= did <= 0xFFFF:
            raise BadRequest(_t("Een DID ligt tussen 0000 en FFFF."))
        return did

    def _uds(self, ecu: dict) -> Uds:
        tx = ecu.get("tx_id")
        if not isinstance(tx, int):
            raise BadRequest(_t("Deze module heeft geen eigen diagnose-adres."))
        return Uds(self._adapter(), tx, ecu.get("rx_id"), bool(ecu.get("extended")), int(ecu.get("bus") or 0))

    def _observe(self, ecu: dict, payload: bytes, resp: Any) -> None:
        if self._sgw is not None:
            self._sgw.observe_uds(DiagRequest(payload=payload, tx_id=ecu.get("tx_id")), resp)

    def _sgw_state(self) -> str | None:
        return self._sgw.status()["effective"] if self._sgw is not None else None

    async def _read_block(self, ecu: dict, did: int) -> bytes:
        req = bytes([0x22, did >> 8, did & 0xFF])
        try:
            data = await self._uds(ecu).read_did(did, timeout=READ_TIMEOUT)
        except UdsNegative as e:
            self._observe(ecu, req, bytes([0x7F, 0x22, e.nrc]))
            raise
        except (NoData, AdapterTimeout):
            self._observe(ecu, req, None)
            raise
        self._observe(ecu, req, bytes([0x62]) + req[1:] + data)
        return data

    # ---- catalog / read ----------------------------------------------------------------------
    def catalog_applies(self) -> bool | None:
        """Is the built-in catalog (kb/coding_giulia.py) meant for this car? It is written for ONE car, the Alfa Romeo Giulia.
        True: an Alfa Romeo Giulia. False: a known other make, or a known other Alfa model (Giulietta, MiTo, Stelvio, ...).
        None: make (or, for an Alfa, the model) not known yet. In the app (require_known_car) None also blocks plan(): the
        catalogue is then not used until a scan or the person's own choice says which car this is."""
        mk = str(self._make() or "").strip().lower()
        if not mk:
            return None
        if not mk.startswith("alfa"):
            return False
        try:
            md = str(self._model() or "").strip().lower()
        except Exception:  # noqa: BLE001 - an unreadable model is an unknown model
            md = ""
        if not md:
            return None
        return md.startswith("giulia") and not md.startswith("giulietta")

    def catalog(self) -> dict:
        last = self._last_block
        block, base = (last["block"], last["index_base"]) if last else (None, None)
        functions = []
        for fn in cat.CATALOG:
            value = None
            if block is not None and base is not None and fn.byte - base < len(block):
                value = block[fn.byte - base]
            functions.append({**fn.to_json(), "state": cat.function_state(fn, value),
                              "current": f"{value:02x}" if value is not None else None})
        return {"functions": functions, "after_steps": list(cat.AFTER_STEPS), "forbidden": {str(k): v for k, v in cat.FORBIDDEN_BYTES.items()},
                "applies": self.catalog_applies(), "for_nl": "Alfa Romeo Giulia",
                "block": {"ecu": last["ecu"], "did": last["did"], "index_base": base} if last else None}

    async def read(self, ecu_key: Any, did: Any) -> dict:
        ecu = self._ecu(ecu_key)
        d = self._did(did)
        async with self._exclusive():
            block = await self._read_block(ecu, d)
            backup = self._backup(ecu, d, block, reason="lezen", dedupe=True)
        info = cat.score_block(block)
        self._last_block = {"ecu": ecu_key, "did": d, "block": block, "index_base": info["index_base"]}
        return {"ecu": ecu_key, "did": d, "hex": block.hex(), "length": len(block), "candidate": info,
                "functions": self.catalog()["functions"], "backup": backup["id"]}

    # ---- backups -----------------------------------------------------------------------------
    def _mac_key(self) -> bytes:
        """Secret outside the backup folder: a backup edited or made by hand (sha256 recomputed) has no valid MAC."""
        kp = self._dir.with_name(self._dir.name + ".key")
        try:
            raw = kp.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError as e:
            # Never replace an existing key that is merely unreadable now: every backup made with it would turn invalid.
            raise AdapterError(_t("De sleutel van de back-ups ({name}) is niet leesbaar ({e}). AutoCAN schrijft niet zonder geldige back-up; los dit eerst op (rechten, schijf).", name=kp.name, e=e)) from e
        if raw is not None:
            if len(raw) >= 16:
                return raw
            raise AdapterError(_t("De sleutel van de back-ups ({name}) is beschadigd. AutoCAN maakt geen nieuwe aan, want dan zou geen enkele bestaande back-up nog terug te zetten zijn. Zet het bestand terug uit een kopie.", name=kp.name))
        raw = os.urandom(32)
        try:
            kp.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # O_EXCL: never overwrite a key that appeared meanwhile
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as e:
            raise AdapterError(_t("De sleutel voor de back-ups kon niet bewaard worden ({e}); zonder geldige back-up schrijft AutoCAN niet.", e=e)) from e
        log.warning("nieuwe sleutel voor back-ups aangemaakt (%s)", kp)
        return raw

    # ---- in-flight journal ---------------------------------------------------------------------
    def _journal_path(self) -> Path:
        return self._dir.with_name(self._dir.name + ".inflight.json")

    def _journal_open(self, ecu: dict, did: int, previous: bytes, target: bytes) -> None:
        """Written to disk right before a write leaves. If AutoCAN, the laptop or the power dies before the outcome is known,
        the next start finds it and says which module and block to check, with the old value to put back."""
        rec = {"at": self._clock(), "vin": self._vin(), "ecu": ecu.get("key"), "ecu_name": ecu.get("name"),
               "tx_id": ecu.get("tx_id"), "did": did, "previous": previous.hex(), "target": target.hex()}
        p = self._journal_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(rec, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, p)
        except OSError as e:
            raise AdapterError(_t("Het schrijfjournaal kon niet bewaard worden ({e}); AutoCAN schrijft niet.", e=e)) from e

    def _journal_close(self) -> None:
        try:
            self._journal_path().unlink()
        except FileNotFoundError:
            pass
        except OSError:
            log.exception("schrijfjournaal kon niet opgeruimd worden")

    def interrupted_write(self) -> dict | None:
        """The write that was in flight when AutoCAN last stopped, or None. Cleared by dismiss_interrupted_write."""
        try:
            data = safe_loads(self._journal_path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return {"unreadable": True}
        return data if isinstance(data, dict) else {"unreadable": True}

    def dismiss_interrupted_write(self) -> None:
        self._journal_close()

    def _mac(self, item: dict) -> str:
        fields = {"id": item.get("id"), "vin": item.get("vin"), "ecu": item.get("ecu"), "did": item.get("did"),
                  "hex": item.get("hex"), "sha256": item.get("sha256")}
        if "index_base" in item:                     # only recipe writes record it; older backups keep their MAC
            fields["index_base"] = item["index_base"]
        body = json.dumps(fields, sort_keys=True, separators=(",", ":"))
        return hmac.new(self._mac_key(), body.encode(), hashlib.sha256).hexdigest()

    def _vin_dir(self) -> str:
        vin = self._vin()
        return _SAFE.sub("_", vin)[:40] if isinstance(vin, str) and vin else "onbekend"

    def _backup(self, ecu: dict, did: int, block: bytes, reason: str, dedupe: bool = False, index_base: int | None = None) -> dict:
        """Durable before it returns; any failure stops the caller, so nothing is ever written without a backup."""
        vin_dir = self._vin_dir()
        folder = self._dir / vin_dir
        sha = hashlib.sha256(block).hexdigest()
        tag = f"{ecu.get('tx_id', 0):x}_{did:04x}"
        if dedupe:
            for item in reversed(self._list_folder(folder)):
                if item.get("tag") == tag:
                    if item.get("sha256") == sha:
                        return item
                    break
        name = f"{int(self._clock() * 1000)}_{tag}_{uuid.uuid4().hex[:6]}"
        item = {"id": f"{vin_dir}__{name}", "vin": self._vin(), "tag": tag, "ecu": {k: ecu.get(k) for k in ("key", "tx_id", "rx_id", "extended", "bus", "name")},
                "did": did, "hex": block.hex(), "sha256": sha, "reason": reason, "created": self._clock()}
        if index_base is not None:
            item["index_base"] = index_base
        item["mac"] = self._mac(item)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f".{name}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(item, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, folder / f"{name}.json")
        except OSError as e:
            log.exception("back-up mislukt")
            raise AdapterError(_t("De verplichte back-up kon niet bewaard worden. Er is niets geschreven.")) from e
        return item

    @staticmethod
    def _list_folder(folder: Path) -> list[dict]:
        items = []
        try:
            paths = sorted(folder.glob("*.json"))
        except OSError as e:
            log.warning("back-upmap niet leesbaar: %s", e)
            return items
        for p in paths:
            try:
                items.append(safe_loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError) as e:
                log.warning("back-up %s niet leesbaar: %s", p.name, e)
        return items

    def backups(self) -> list[dict]:
        out = []
        if not self._dir.is_dir():
            return out
        for folder in sorted(p for p in self._dir.iterdir() if p.is_dir()):
            for it in self._list_folder(folder):
                out.append({k: it.get(k) for k in ("id", "vin", "did", "reason", "created", "ecu", "sha256")} | {"length": len(it.get("hex", "")) // 2,
                                 "critical": self._guard.is_critical_coding_module(it.get("ecu") or {}) or ("index_base" not in it and self._own_car() is True)})
        return sorted(out, key=lambda i: i["created"] or 0, reverse=True)

    def backup_export(self, backup_id: Any) -> dict:
        """One backup as a plain, self-contained record for download/export: the whole block as hex plus where it came from, so it can
        be put back with any UDS tool (service 2E) without AutoCAN. The checksum is included; the local MAC key never leaves."""
        item = self._load_backup(backup_id)
        did = item.get("did") if isinstance(item.get("did"), int) else None
        out = {k: item.get(k) for k in ("id", "vin", "ecu", "did", "hex", "sha256", "reason", "created", "index_base") if k in item}
        out["did_hex"] = f"{did:04X}" if did is not None else None
        out["length"] = len(item.get("hex", "")) // 2
        out["restore_hint_nl"] = (f"Zet dit terug met UDS-dienst 2E: schrijf DID {out['did_hex']} naar module {((item.get('ecu') or {}).get('name') or 'onbekend')} "
                                  "met de bytes uit 'hex'. Een garage kan dit ook zonder AutoCAN terugzetten. "
                                  "Alleen met de auto stil, contact aan, liefst met een acculader.")
        return out

    def _load_backup(self, backup_id: Any) -> dict:
        if not isinstance(backup_id, str) or not _BACKUP_ID.match(backup_id):
            raise NotFound(_t("Deze back-up bestaat niet."))
        vin_dir, name = backup_id.split("__", 1)
        path = self._dir / vin_dir / f"{name}.json"
        try:
            item = safe_loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as e:
            raise NotFound(_t("Deze back-up bestaat niet.")) from e
        except (OSError, ValueError) as e:
            raise AdapterError(_t("Deze back-up is niet leesbaar en wordt niet gebruikt.")) from e
        try:
            block = bytes.fromhex(item["hex"])
        except (KeyError, TypeError, ValueError) as e:
            raise AdapterError(_t("Deze back-up is niet leesbaar en wordt niet gebruikt.")) from e
        if hashlib.sha256(block).hexdigest() != item.get("sha256"):
            raise AdapterError(_t("Deze back-up is beschadigd (controlesom klopt niet) en wordt niet gebruikt."))
        mac = item.get("mac")
        if not isinstance(mac, str) or not hmac.compare_digest(mac, self._mac(item)):
            raise AdapterError(_t("Deze back-up is niet door AutoCAN op deze computer gemaakt of is aangepast, en wordt niet teruggezet."))
        return item

    # ---- plan --------------------------------------------------------------------------------
    def _prune_plans(self) -> None:
        now = self._clock()
        for pid in [p for p, v in self._plans.items() if now - v["created"] > PLAN_TTL]:
            del self._plans[pid]

    @staticmethod
    def _apply_change(ch: dict, base: int, block: bytearray) -> dict:
        byte = ch.get("byte")
        if isinstance(byte, bool) or not isinstance(byte, int):
            raise BadRequest(_t("Elke wijziging heeft een bytenummer nodig."))
        if byte in cat.FORBIDDEN_BYTES:
            raise Blocked(cat.FORBIDDEN_BYTES[byte])
        fn = cat.BY_BYTE.get(byte)
        if fn is None:
            raise Blocked(_t("Byte {byte} staat niet in de catalogus. AutoCAN wijzigt alleen wat in de catalogus staat.", byte=byte))
        if not fn.plannable:
            raise Blocked(fn.refusal_nl or f"{fn.name_nl} voert AutoCAN niet uit.")
        index = byte - base
        if not 0 <= index < len(block):
            raise BadRequest(_t("Byte {byte} ligt buiten dit blok ({v} bytes).", byte=byte, v=len(block)))
        before = block[index]
        ops = [k for k in ("or", "and", "value") if ch.get(k) is not None]
        if len(ops) != 1:
            raise BadRequest(_t("Byte {byte}: geef precies één van or, and of value.", byte=byte))
        op, arg = ops[0], ch[ops[0]]
        if isinstance(arg, bool) or not isinstance(arg, int) or not 0 <= arg <= 0xFF:
            raise BadRequest(_t("Byte {byte}: waarde moet tussen 00 en FF liggen.", byte=byte))
        if op == "value":
            if arg not in fn.values:
                raise Blocked(_t("Byte {byte}: waarde {arg} staat niet in de catalogus.", byte=byte, arg=format(arg, "02X")))
            if before not in fn.values:
                # a whole-byte value replaces everything: only when the byte now holds a value the catalog knows. Anything
                # else means the byte is not what the catalog thinks it is (wrong numbering, another block).
                raise Blocked(_t("Byte {byte} staat nu op {before}, en dat is geen waarde uit de catalogus ({name_nl}). Dan is dit waarschijnlijk niet de byte die AutoCAN bedoelt (verkeerde nummering of ander blok): AutoCAN overschrijft hem niet.", byte=byte, before=format(before, "02X"), name_nl=fn.name_nl))
            after = arg
        elif fn.mask is None:
            raise Blocked(_t("Byte {byte} kan alleen op een volledige catalogwaarde gezet worden.", byte=byte))
        elif op == "or":
            if arg & ~fn.mask:
                raise Blocked(_t("Byte {byte}: de catalogus laat alleen bits {mask} toe.", byte=byte, mask=format(fn.mask, "02X")))
            after = before | arg
        else:
            if (~arg & 0xFF) & ~fn.mask:
                raise Blocked(_t("Byte {byte}: de catalogus laat alleen bits {mask} toe.", byte=byte, mask=format(fn.mask, "02X")))
            after = before & arg
        block[index] = after
        return {"byte": byte, "index": index, "before": f"{before:02x}", "after": f"{after:02x}", "name": fn.name_nl,
                "risk": fn.risk, "function": fn}

    @staticmethod
    def _check_chosen_base(block: bytes, chosen: int) -> None:
        """A numbering the caller picks may not contradict what the block itself proves (OUTPUT-SIT, byte 88): the same rule
        as FunctionsManager.confirm_block. Without any proof the choice stands (and the plan warns about it)."""
        from ..functions import proxi as px              # lazy: functions imports session.errors
        proof = px.resolve_index_base(block)
        if proof["base"] is not None and proof["base"] != chosen:
            raise Blocked(_t("Je koos om vanaf {chosen} te tellen, maar de inhoud van het blok wijst naar {v}. AutoCAN volgt die tegenspraak niet: een byte aan de verkeerde plaats overschrijven kan iets anders wijzigen dan je bedoelt.", chosen=chosen, v=proof['base']))
        if proof["conflict"]:
            raise Blocked(_t("De aanwijzingen in dit blok spreken elkaar tegen. AutoCAN laat niet toe dat je hier een nummering kiest."))

    async def plan(self, ecu_key: Any, did: Any, changes: Any, index_base: Any = None) -> dict:
        ecu = self._ecu(ecu_key)
        d = self._did(did)
        self._guard.check_module_allowed(ecu)
        if 0xF180 <= d <= 0xF19F:
            raise Blocked(_t("Dit is een standaard identificatie-DID, geen configuratieblok."))
        applies = self.catalog_applies()
        if applies is False:
            car = " ".join(str(x) for x in (self._make(), self._model()) if x)
            raise Blocked(_t("De ingebouwde catalogus hoort bij de Alfa Romeo Giulia en past niet bij een {car}: de bytes betekenen daar iets anders. Bij Functies staat wat er voor jouw merk bekend is, met de bron en hoe je het met het juiste programma doet.", car=car))
        if applies is None and self._require_known:
            raise Blocked(_t("AutoCAN weet nog niet welke auto dit is. De ingebouwde catalogus is alleen voor de Alfa Romeo Giulia geschreven en wordt niet op een andere auto losgelaten. Doe eerst een diepe scan (Thuis › Details van de scan); herkent AutoCAN het model niet, kies het dan zelf bij Mijn auto."))
        if not isinstance(changes, list) or not changes or not all(isinstance(c, dict) for c in changes):
            raise BadRequest(_t("Geef minstens één wijziging."))
        if index_base not in (None, 0, 1) or isinstance(index_base, bool):
            raise BadRequest(_t("index_base moet 0 of 1 zijn."))
        async with self._exclusive():
            before = await self._read_block(ecu, d)
        info = cat.score_block(before)
        if index_base is not None:
            self._check_chosen_base(before, index_base)
        base = index_base if index_base is not None else info["index_base"]
        if base is None:
            raise Blocked(_t("AutoCAN kan niet bepalen of de bytenummers in dit blok vanaf 0 of vanaf 1 tellen (byte 88 heeft geen bekende waarde). Controleer dit in je eigen proxi-uitlezing en geef index_base mee."))
        working = bytearray(before)
        results = [self._apply_change(c, base, working) for c in changes]
        after = bytes(working)
        warnings = ["Of dit blok echt de proxi is, is niet zeker: AutoCAN leidt dat alleen af uit lengte en inhoud.", *info["evidence"]]
        if index_base is not None and info["index_base"] != index_base:
            warnings.append(f"Je koos zelf om vanaf {index_base} te tellen; de inhoud van het blok bevestigt dat niet.")
        diff = []
        for r in results:
            fn = r.pop("function")
            warnings += [f"{fn.name_nl}: {n}" for n in (*fn.prerequisites_nl, *fn.notes_nl)]
            if fn.byte == 166:
                stand = (before[r["index"]] >> 4) & 0x03
                if stand == 3:
                    raise Blocked(_t("De rijstrookhulp in byte 166 staat op stand 3. De stuurbekrachtiging van een Giulia uit 2024 weigerde die stand bij het afstemmen (B7), op stand 2 lukte het (AF). AutoCAN zet filepiloot zo niet aan."))
                if stand != 2:
                    warnings.append(f"Let op: bits 4-5 van byte 166 staan nu op stand {stand}, de notities verwachten stand 2. Controleer dit eerst.")
            if r["before"] != r["after"]:
                diff.append(r)
        if not diff:
            warnings.append("Deze wijzigingen veranderen niets: de bits staan al goed.")
        self._prune_plans()
        plan_id = uuid.uuid4().hex[:12]
        self._plans[plan_id] = {"ecu_key": ecu_key, "did": d, "before": before, "after": after, "created": self._clock(), "index_base": base}
        return {"plan_id": plan_id, "ecu": ecu_key, "did": d, "index_base": base, "diff": diff, "warnings": warnings,
                "after_steps": list(cat.AFTER_STEPS), "after_recipes": list(cat.AFTER_RECIPES)}

    # ---- v7: drive-critical modules, human only (docs/V7.md §2) -----------------------------------------------------
    def _vin_spans(self, data: bytes) -> list[tuple[int, int]]:
        """Where a VIN sits in a block: every 17-character VIN pattern and the car's own VIN. Never changed or written."""
        spans = [(m.start(), m.end()) for m in _VIN_TEXT.finditer(bytes(data).upper())]
        vin = self._vin()
        if isinstance(vin, str) and len(vin) == 17:
            raw, needle = bytes(data).upper(), vin.encode("ascii", "ignore").upper()
            i = raw.find(needle)
            while i >= 0:
                spans.append((i, i + 17))
                i = raw.find(needle, i + 1)
        return spans

    def _check_vin_untouched(self, before: bytes, after: bytes) -> None:
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        for lo, hi in self._vin_spans(before):
            if any(lo <= i < hi for i in changed):
                raise Blocked(_t("Deze wijziging raakt het chassisnummer (VIN) in dit blok. Een VIN schrijven is verboden en doet AutoCAN nooit (docs/V7.md §5)."))
        old = set(self._vin_spans(before))
        if any(span not in old for span in self._vin_spans(after)):
            raise Blocked(_t("Na deze wijziging zou het blok een (nieuw) chassisnummer (VIN) bevatten. Een VIN schrijven is verboden en doet AutoCAN nooit (docs/V7.md §5)."))

    def _critical_did(self, d: int) -> None:
        if d in _ID_DIDS or d in _NEVER_WRITE_DIDS:
            raise Blocked(_t("DID {d} is een identificatie (chassisnummer, serienummer, onderdeelnummer). Die schrijft AutoCAN nooit.", d=format(d, "04X")))
        self._check_not_odometer(d)

    def _check_not_odometer(self, d: int) -> None:
        """A DID known to hold the km value (owner-learned in <home>/service/odo_learned.json, or the simulator's) is never
        written or restored, on any module: changing the odometer is illegal."""
        from ..service.forbidden import ODOMETER_NL, odometer_dids
        if d in odometer_dids(self._dir.parent):
            raise Blocked(f"DID {d:04X}: " + ODOMETER_NL)

    async def plan_critical(self, ecu_key: Any, did: Any, changes: Any, *, human: bool = False) -> dict:
        """A coding plan for a drive-critical module (v7). Only a human makes it; an agent gets a refusal that says it can only
        propose. Changes are raw bytes: [{index, value}] or [{index, mask, value}] on a block the human read and chose. AutoCAN
        does not know what these bytes mean on this module: nothing is invented, the human decides."""
        if human is not True:
            raise Blocked(CRITICAL_AGENT_NL)
        ecu = self._ecu(ecu_key)
        d = self._did(did)
        cls, why = self._guard._coding_class(ecu)
        own = cls == "carrosserie"
        if own:
            self._own_allowed(ecu, d)
        elif cls != "rijkritisch":
            raise Blocked(why)
        self._guard.check_module_allowed(ecu, critical_human=True)
        self._critical_did(d)
        if not isinstance(changes, list) or not changes or not all(isinstance(c, dict) for c in changes):
            raise BadRequest(_t("Geef minstens één wijziging: [{index, value}] of [{index, mask, value}]."))
        if len(changes) > MAX_CRITICAL_CHANGES:
            raise BadRequest(_t("Hoogstens {MAX_CRITICAL_CHANGES} bytes per keer.", MAX_CRITICAL_CHANGES=MAX_CRITICAL_CHANGES))
        async with self._exclusive():
            before = await self._read_block(ecu, d)
        working = bytearray(before)
        seen: set[int] = set()
        for ch in changes:
            idx, val, mask = ch.get("index"), ch.get("value"), ch.get("mask", 0xFF)
            for name, v in (("index", idx), ("value", val), ("mask", mask)):
                if isinstance(v, bool) or not isinstance(v, int):
                    raise BadRequest(_t("Elke wijziging heeft een geheel getal als {name}.", name=name))
            if not 0 <= idx < len(before):
                raise BadRequest(_t("Positie {idx} ligt buiten dit blok ({v} bytes).", idx=idx, v=len(before)))
            if not 0 <= val <= 0xFF or not 0 < mask <= 0xFF or val & ~mask:
                raise BadRequest(_t("Positie {idx}: waarde en masker liggen tussen 00 en FF, en de waarde valt binnen het masker.", idx=idx))
            if idx in seen:
                raise BadRequest(_t("Positie {idx} staat twee keer in de wijzigingen.", idx=idx))
            seen.add(idx)
            working[idx] = (working[idx] & ~mask & 0xFF) | val
        after = bytes(working)
        self._check_vin_untouched(before, after)
        diff = [{"index": i, "before": f"{a:02x}", "after": f"{b:02x}"} for i, (a, b) in enumerate(zip(before, after)) if a != b]
        label = str(ecu.get("name") or ecu.get("key") or "module")
        warnings = ["AutoCAN weet niet wat deze bytes in deze module betekenen. Jij beslist; niets hiervan is getest op een echte auto.",
                    "Eerst komt er automatisch een back-up, daarna leest AutoCAN terug. Terugzetten kan bij Coderen > Back-ups."]
        if not diff:
            warnings.append("Deze wijzigingen veranderen niets: de bytes staan al zo.")
        self._prune_plans()
        plan_id = uuid.uuid4().hex[:12]
        self._plans[plan_id] = {"ecu_key": ecu_key, "did": d, "before": before, "after": after, "created": self._clock(),
                                "index_base": None, "critical": True, "own": own, "module_nl": label}
        return {"plan_id": plan_id, "ecu": ecu_key, "did": d, "diff": diff, "warnings": warnings,
                "current_hex": before.hex(" "), "new_hex": after.hex(" "),
                "summary_nl": (f"Nummer {d:04X} op '{label}': {len(diff)} byte(s) anders. Er is nog niets geschreven."
                               if diff else "Deze wijziging verandert niets: de bytes staan al zo."),
                "critical": {"module_nl": label, "own": own,
                             "confirm_nl": (f"Ik weet wat ik in '{label}' verander. " if own else f"Ik weet dat '{label}' rijkritisch is. ") + "Ik doe dit zelf, op eigen risico, aan mijn eigen "
                                           "auto: stilstaand, motor uit, adapter met kabel en accu minstens 12,2 V of een lader.",
                             "needs": ["mens", "stilstand", "motor_uit", "kabel", "accu_of_lader", "noodstop_uit",
                                       "tweede_bevestiging"]},
                "after_steps": ["Lees de foutcodes van deze module en wis ze alleen als je weet waarom ze er staan.",
                                "Rijd pas weg als alles normaal reageert. Twijfel: zet de back-up terug."]}

    def _own_allowed(self, ecu: dict, d: int) -> None:
        """Own bytes on a body or comfort module (docs/V7.md section 2): only where the built-in catalogue says nothing. On the car the catalogue was
        written for, its rules (forbidden bytes, numbering) stay the only way in; of an unknown car nobody can say which of the two it is."""
        from ..service.forbidden import step_problem
        from ..service.roles import names_role, role_of
        mine = self._own_car()
        if mine is None:
            raise Blocked(_t("AutoCAN kent het chassisnummer van deze auto nog niet. Scan je auto eerst."))
        if not mine:
            raise Blocked(_t("Dit is een carrosserie- of comfortmodule: gebruik daarvoor de gewone codering (Functies of Coderen)."))
        # one box can be both ("KOMBI BODY"): anything that also calls itself a dashboard counts as one, because the odometer may be in it
        role = "ipc" if names_role(ecu, "ipc") else role_of(ecu)
        why = step_problem({"type": "write", "did": f"0x{d:04X}", "backup": True}, role, learned=True)
        if why:
            raise Blocked(why)

    def _own_car(self) -> bool | None:
        """True: a car the catalogue and the recipes say nothing about. False: a Giulia, or a Stelvio (same settings block, functions/recipes.py)."""
        applies = self.catalog_applies()
        if applies is False and str(self._make() or "").strip().lower().startswith("alfa"):
            try:
                return not str(self._model() or "").strip().lower().startswith("stelvio")
            except Exception:  # noqa: BLE001 - an unreadable model is an unknown model
                return None
        return None if applies is None else not applies

    def _own_restore(self, ecu: dict, item: dict) -> bool:
        """A backup of a comfort module on a car the catalogue is not about: the catalogue's byte numbers say nothing there, so the way back is the
        same as the way in (a person, the module's name, a cable). A backup of a recipe write keeps its own, older way back."""
        return "index_base" not in item and self._own_car() is True and self._guard._coding_class(ecu)[0] == "carrosserie"

    @staticmethod
    def _names_module(value: Any, label: str) -> bool:
        if not isinstance(value, str) or not value.strip():
            return False
        return " ".join(value.split()).casefold() == " ".join(str(label).split()).casefold()

    def _critical_gate(self, ecu: dict, human: Any, critical_confirm: Any, wired: Any, charger: bool) -> None:
        if human is not True:
            raise Blocked(CRITICAL_AGENT_NL)
        label = str(ecu.get("name") or ecu.get("key") or "module")
        own = self._guard._coding_class(ecu)[0] == "carrosserie"
        if not self._names_module(critical_confirm, label):
            raise Blocked(_t("Typ de naam van de module ('{naam}') om te bevestigen dat je haar wil veranderen.", naam=label) if own
                          else f"'{label}' is rijkritisch. " + CRITICAL_CONFIRM_NL)
        if own and wired is not True:            # the guard asks this only for a drive-critical module
            raise Blocked(_t("Een eigen waarde schrijven gebeurt alleen via een adapter met kabel, niet draadloos."))
        self._guard.check_coding(ecu, self._battery(), charger, critical_human=True, wired=wired)

    def _critical_log_path(self) -> Path:
        return self._dir.with_name(self._dir.name + ".rijkritisch.jsonl")

    def _critical_audit(self, ecu: dict, did: int, what: str, result: dict, backup_id: str | None) -> None:
        """Append-only journal of every write to a drive-critical module (who: the human in the app; what; outcome)."""
        rec = {"at": self._clock(), "what": what, "vin": self._vin(), "module": ecu.get("name"), "tx_id": ecu.get("tx_id"),
               "did": did, "backup": backup_id, "ok": bool(result.get("ok")), "verified": bool(result.get("verified")),
               "written": result.get("written"), "by": "mens"}
        try:
            p = self._critical_log_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            log.exception("journaal rijkritisch coderen kon niet bijgewerkt worden")
        log.warning("v7 rijkritisch %s: module %s DID %04X ok=%s", what, ecu.get("name"), did, rec["ok"])

    def critical_log(self) -> list[dict]:
        try:
            lines = self._critical_log_path().read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    # ---- recipe bytes (autocan_bits) ----------------------------------------------------------------
    @staticmethod
    def _check_block_unchanged(before: bytes, expected: bytes | None, writable: set[int]) -> None:
        """The block in the module may only differ from what the human confirmed in bytes AutoCAN itself may change."""
        if expected is None:
            return
        if len(before) != len(expected):
            raise Blocked(_t("Het blok in de module is anders lang dan het blok dat je bevestigde. Zoek je instellingen opnieuw."))
        changed = [i for i, (a, b) in enumerate(zip(before, expected)) if a != b and i not in writable]
        if changed:
            raise Blocked(_t("Het blok is veranderd op plaatsen die AutoCAN niet wijzigt (positie {v}). Zoek je instellingen opnieuw voor je iets schrijft.", v=changed[0]))

    async def plan_bits(self, ecu_key: Any, did: Any, change: dict, base: Any, *, expected: bytes | None = None,
                        check: Callable[[bytes], None] | None = None, gate: Callable[[dict], Any] | None = None,
                        valid: Callable[[], None] | None = None) -> dict:
        """One recipe byte, one change, both directions. `change` = {byte, mask, target (the new masked value), name, risk}.
        `base` is the numbering the caller has proven (OUTPUT-SIT) or the human confirmed; it is not guessed here.
        `valid()` raises Blocked once the human's confirmation this plan rests on is gone; apply checks it again before it writes."""
        ecu = self._ecu(ecu_key)
        d = self._did(did)
        self._guard.check_module_allowed(ecu)
        if 0xF180 <= d <= 0xF19F:
            raise Blocked(_t("Dit is een standaard identificatie-DID, geen configuratieblok."))
        if base not in (0, 1) or isinstance(base, bool):
            raise Blocked(_t("De nummering van de bytes (vanaf 0 of vanaf 1) is niet bewezen of bevestigd: AutoCAN schrijft niet."))
        if not isinstance(change, dict):
            raise BadRequest(_t("Geef precies één wijziging."))
        byte, mask, target = change.get("byte"), change.get("mask"), change.get("target")
        for v in (byte, mask, target):
            if isinstance(v, bool) or not isinstance(v, int):
                raise BadRequest(_t("Elke wijziging heeft een byte, een masker en een waarde nodig."))
        if byte in cat.FORBIDDEN_BYTES:
            raise Blocked(cat.FORBIDDEN_BYTES[byte])
        if byte in cat.BY_BYTE:
            raise Blocked(_t("Byte {byte} hoort bij de catalogus en wordt niet via een recept gewijzigd.", byte=byte))
        field = self._bit_fields.get(byte)
        if field is None or field["mask"] != mask or target not in field["targets"] or (target & ~mask):
            raise Blocked(_t("Byte {byte} met deze waarde staat niet in de recepten. AutoCAN wijzigt alleen wat in de recepten staat.", byte=byte))
        index = byte - base
        async with self._exclusive():
            before = await self._read_block(ecu, d)
        if not 0 <= index < len(before):
            raise BadRequest(_t("Byte {byte} ligt buiten dit blok ({v} bytes).", byte=byte, v=len(before)))
        writable = {b - base for b in self._bit_fields} | {f.byte - base for f in cat.CATALOG if f.plannable}
        self._check_block_unchanged(before, expected, writable)
        if check is not None:
            check(before)
        after_val = (before[index] & ~mask & 0xFF) | target
        working = bytearray(before)
        working[index] = after_val
        after = bytes(working)
        diff = []
        if before[index] != after_val:
            diff.append({"byte": byte, "index": index, "before": f"{before[index]:02x}", "after": f"{after_val:02x}",
                         "name": change.get("name") or field.get("name"), "risk": change.get("risk") or field.get("risk")})
        warnings = ["Of dit blok echt de proxi is, is niet zeker: AutoCAN leidt dat alleen af uit lengte en inhoud, en jij bevestigde het."]
        if not diff:
            warnings.append("Deze wijziging verandert niets: de bits staan al goed.")
        self._prune_plans()
        plan_id = uuid.uuid4().hex[:12]
        self._plans[plan_id] = {"ecu_key": ecu_key, "did": d, "before": before, "after": after, "created": self._clock(),
                                "index_base": base, "gate": gate, "bits": True, "valid": valid}
        return {"plan_id": plan_id, "ecu": ecu_key, "did": d, "index_base": base, "diff": diff, "warnings": warnings,
                "after_steps": list(cat.AFTER_STEPS), "after_recipes": list(cat.AFTER_RECIPES)}

    # ---- write -------------------------------------------------------------------------------
    async def apply(self, plan_id: Any, confirm: Any, charger_connected: Any = False, *, human: bool = False,
                    critical_confirm: Any = None, wired: Any = None) -> dict:
        """`human`, `critical_confirm` and `wired` matter only for a plan_critical plan (v7) and never come from an agent."""
        if confirm is not True:
            raise Blocked(_t("Bevestig het schrijven eerst: dit wijzigt de configuratie van de module."))
        self._prune_plans()
        plan = self._plans.get(plan_id) if isinstance(plan_id, str) else None
        if plan is None:
            raise NotFound(_t("Dit plan bestaat niet (meer). Maak een nieuw plan."))
        if plan["before"] == plan["after"]:
            raise BadRequest(_t("Dit plan verandert niets."))
        ecu = self._ecu(plan["ecu_key"])
        charger = charger_connected is True
        critical = plan.get("critical") is True
        self._check_plan_valid(plan_id, plan)
        if critical:
            self._critical_gate(ecu, human, critical_confirm, wired, charger)
        else:
            self._guard.check_coding(ecu, self._battery(), charger)
        if plan.get("gate") is not None:
            await plan["gate"](ecu)                        # recipe writes: the preflight is checked again right before the write
        async with self._exclusive():
            self._check_plan_valid(plan_id, plan)
            current = await self._read_block(ecu, plan["did"])
            if current != plan["before"]:
                self._plans.pop(plan_id, None)
                raise Blocked(_t("Het blok is veranderd sinds dit plan gemaakt werd. Maak een nieuw plan."))
            backup = self._backup(ecu, plan["did"], current, reason="voor schrijven (rijkritisch)" if critical else "voor schrijven",
                                  index_base=plan["index_base"] if plan.get("bits") else None)
            self._plans.pop(plan_id, None)
            result = await self._write_verified(ecu, plan["did"], plan["after"], current, charger,
                                                recheck=lambda: self._check_plan_valid(plan_id, plan),
                                                critical_wired=wired if critical else None)
            self._journal_close()
        if critical:
            self._critical_audit(ecu, plan["did"], "coderen", result, backup["id"])
        result.update(backup=backup["id"], after_steps=list(cat.AFTER_STEPS), after_recipes=list(cat.AFTER_RECIPES))
        self._after_write(plan["ecu_key"], plan["did"], result)
        return result

    # ---- alignment (functions/align.py): the body computer's own block, copied to a module seen to hold it ---------------------
    async def read_only(self, ecu_key: Any, did: Any) -> bytes:
        """One block, read. No backup, nothing cached: for looking at many modules."""
        ecu, d = self._ecu(ecu_key), self._did(did)
        async with self._exclusive():
            return await self._read_block(ecu, d)

    def check_align(self, ecu_key: Any, *, charger: bool, wired: Any) -> None:
        self._guard.check_coding(self._ecu(ecu_key), self._battery(), charger, align_human=True, wired=wired)

    def find_backup(self, ecu_key: str, did: int, *, reason: str | None = None, block: bytes | None = None, since: float = 0.0) -> dict | None:
        """The newest backup of this block on this car, optionally only one made for `reason`, holding exactly `block`, or not older than `since`."""
        vin, sha = self._vin(), None if block is None else hashlib.sha256(block).hexdigest()
        for b in self.backups():
            if (b["did"] == did and (b["ecu"] or {}).get("key") == ecu_key and b["vin"] == vin and reason in (None, b["reason"])
                    and sha in (None, b["sha256"]) and (b["created"] or 0) >= since):
                return b
        return None

    async def align_write(self, ecu_key: Any, did: Any, target: bytes, same_kind: Callable[[bytes, bytes], bool], *, charger: bool,
                          wired: Any, human: bool = False) -> dict:
        """Copy `target` (the body computer's block, read just now) to one module. The module must hold the same kind of block at
        this moment; every other coding rule, the backup and the read-back apply unchanged."""
        if human is not True:
            raise Blocked(CRITICAL_AGENT_NL)
        ecu, d = self._ecu(ecu_key), self._did(did)
        self._critical_did(d)
        self.check_align(ecu_key, charger=charger, wired=wired)
        async with self._exclusive():
            current = await self._read_block(ecu, d)
            if not same_kind(current, target):
                raise Blocked(_t("Deze module toont het blok niet meer zoals daarnet. AutoCAN schrijft er niets naartoe."))
            if current == target:
                return {"ok": True, "verified": True, "written": False, "nrc": None, "explain": _t("Deze module had het blok al."), "backup": None}
            self._check_vin_untouched(current, target)
            backup = self._backup(ecu, d, current, reason="voor afstemmen")
            result = await self._write_verified(ecu, d, target, current, charger, align_wired=wired)
            self._journal_close()
        result["known"] = result.get("_block") is not None
        self._critical_audit(ecu, d, "afstemmen", result, backup["id"])
        result["backup"] = backup["id"]
        self._after_write(str(ecu_key), d, result)
        if result["ok"]:
            result["explain"] = _t("Geschreven en teruggelezen: het blok klopt.")
        return result

    async def align_restore(self, backup_id: Any, *, charger: bool, wired: Any, human: bool = False) -> dict:
        """The way back of align_write: a backup AutoCAN itself made for an alignment, on the same car and module."""
        if human is not True:
            raise Blocked(CRITICAL_AGENT_NL)
        item = self._load_backup(backup_id)
        saved = item["ecu"]
        ecu = self._ecu(saved.get("key"))
        if item.get("reason") != "voor afstemmen" or item.get("vin") != self._vin() or ecu.get("tx_id") != saved.get("tx_id"):
            raise Blocked(_t("Deze back-up hoort niet bij deze afstemming."))
        d, target = self._did(item.get("did")), bytes.fromhex(item["hex"])
        self._critical_did(d)
        self.check_align(saved.get("key"), charger=charger, wired=wired)
        async with self._exclusive():
            current = await self._read_block(ecu, d)
            if len(current) != len(target):
                raise Blocked(_t("Het blok in de module is anders lang dan de back-up: terugzetten wordt geweigerd."))
            if current == target:
                return {"ok": True, "written": False, "explain": _t("De module bevat deze back-up al.")}
            result = await self._write_verified(ecu, d, target, current, charger, align_wired=wired)
            self._journal_close()
        self._critical_audit(ecu, d, "terugzetten", result, backup_id)
        self._after_write(str(saved.get("key")), d, result)
        return result

    async def probe_write(self, ecu_key: Any, did: Any, confirm: Any, charger_connected: Any = False) -> dict:
        """Schrijfrecht-proef: write the block's own current bytes back (nothing changes) and report whether the module lets
        AutoCAN write without SecurityAccess. Same gates, backup and read-back as a real write; never sends 0x27."""
        if confirm is not True:
            raise Blocked(_t("Bevestig de proef eerst: AutoCAN schrijft dezelfde waarde terug die er al staat."))
        ecu = self._ecu(ecu_key)
        d = self._did(did)
        self._guard.check_module_allowed(ecu)
        if 0xF180 <= d <= 0xF19F:
            raise Blocked(_t("Dit is een standaard identificatie-DID, geen configuratieblok."))
        charger = charger_connected is True
        self._guard.check_coding(ecu, self._battery(), charger)
        async with self._exclusive():
            current = await self._read_block(ecu, d)
            backup = self._backup(ecu, d, current, reason="voor schrijfrecht-proef")
            result = await self._write_verified(ecu, d, current, current, charger)
            self._journal_close()
        nrc = result.get("nrc")
        if result.get("ok"):
            verdict, text = "mag", ("De module liet schrijven toe zonder beveiligde toegang. AutoCAN schreef dezelfde waarde terug, "
                                    "er is niets veranderd. Instellingen in dit blok kan AutoCAN dus zelf wijzigen.")
        elif nrc == 0x33:
            verdict, text = "beveiliging", ("De module vraagt eerst beveiligde toegang (NRC 33) voor ze schrijven toelaat. Er is niets "
                                            "veranderd. Zonder sleutel voor die toegang kan AutoCAN dit blok niet zelf schrijven.")
        elif result.get("stage") == "sessie":
            verdict, text = "sessie", "De module weigerde de diagnosesessie, dus de proef kon niet gebeuren. " + result.get("explain", "")
        elif nrc is None and result.get("stage") == "schrijven":
            verdict, text = "geen_antwoord", ("De module antwoordde niet op de schrijfproef. Meestal houdt de gateway (SGW) ze tegen: "
                                              "probeer opnieuw met de bypass-kabel. " + result.get("explain", ""))
        else:
            verdict, text = "geweigerd", "De module weigerde de proef. " + result.get("explain", "")
        self._after_write(ecu_key, d, result)
        return {**result, "verdict": verdict, "explain": text, "backup": backup["id"], "probe": True}

    def _check_plan_valid(self, plan_id: str, plan: dict) -> None:
        """A recipe plan is only as good as the human confirmation it was made on: gone, replaced or about another car = refused."""
        valid = plan.get("valid")
        if valid is None:
            return
        try:
            valid()
        except Blocked:
            self._plans.pop(plan_id, None)
            raise

    def _after_write(self, ecu_key: str, did: int, result: dict) -> None:
        """Keep what is cached and shown true after a write: the block read back, or nothing when the outcome is unknown."""
        block = result.pop("_block", None)
        if self.on_result is not None:
            try:
                self.on_result(str(ecu_key), did, result)
            except Exception:  # noqa: BLE001 - telling others how it went never touches the write itself
                log.exception("uitslag doorgeven faalde")
        if result.get("written") is not False:
            self._last_block = None
            self._block_written(ecu_key, did, block)

    async def restore(self, backup_id: Any, confirm: Any, charger_connected: Any = False, *, agent: bool = False,
                      human: bool = False, critical_confirm: Any = None, wired: Any = None) -> dict:
        """`agent=True` (an external agent's call): the same byte policy as plan_coding applies to every byte the restore changes.
        A backup of a drive-critical module (v7) goes back only for a human with the rijkritisch confirmation and a cable."""
        if confirm is not True:
            raise Blocked(_t("Bevestig het terugzetten eerst: dit wijzigt de configuratie van de module."))
        item = self._load_backup(backup_id)
        vin = self._vin()
        if item.get("vin") and vin and item["vin"] != vin:
            raise Blocked(_t("Deze back-up hoort bij een andere auto (ander chassisnummer) en wordt niet teruggezet."))
        saved = item["ecu"]
        ecu = self._ecu(saved.get("key"))
        if (ecu.get("tx_id"), bool(ecu.get("extended"))) != (saved.get("tx_id"), bool(saved.get("extended"))):
            raise Blocked(_t("Deze back-up hoort bij een andere module en wordt niet teruggezet."))
        charger = charger_connected is True
        critical = self._guard.is_critical_coding_module(ecu) or self._own_restore(ecu, item)
        if critical:
            if agent:
                raise Blocked(CRITICAL_AGENT_NL)
            self._critical_gate(ecu, human, critical_confirm, wired, charger)   # also: speed 0, engine off, battery
        else:
            self._guard.check_coding(ecu, self._battery(), charger)          # also: speed 0 and the engine off
        # An agent is held to what a recipe plan is held to (a gateway that is present or likely refuses). A human restore only refuses on a
        # gateway that is certain (detected or chosen): on "waarschijnlijk" the attempt is harmless (the module refuses, nothing is written)
        # and it is the way back after a write that did go through.
        state = self._sgw_state()
        if state == "aanwezig" or (agent and state in SGW_BLOCKS):
            raise Blocked("Deze auto heeft " + ("een" if state == "aanwezig" else "waarschijnlijk een") + " Security Gateway. Die houdt schrijven tegen, "
                          "ook terugzetten: AutoCAN begint er niet aan. Leg je Security Gateway-bypass vast bij Instellingen, of laat een "
                          "garage het terugzetten.")
        target = bytes.fromhex(item["hex"])
        did = self._did(item.get("did"))
        if 0xF180 <= did <= 0xF19F:
            raise Blocked(_t("Dit is een standaard identificatie-DID, geen configuratieblok: terugzetten wordt geweigerd."))
        async with self._exclusive():
            current = await self._read_block(ecu, did)
            if len(current) != len(target):
                raise Blocked(_t("Het blok in de module is anders lang dan de back-up: terugzetten wordt geweigerd."))
            if current == target:
                return {"ok": True, "verified": True, "written": False, "explain": "De module bevat deze back-up al. Er is niets geschreven."}
            recorded = item.get("index_base")
            if critical:
                # the way back of v7: any byte AutoCAN itself backed up on this computer (MAC checked), never a VIN change
                if self._own_restore(ecu, item):
                    self._own_allowed(ecu, did)
                self._critical_did(did)
                self._check_vin_untouched(current, target)
            else:
                try:
                    self._check_restore_diff(current, target, agent=agent, bit_fields=self._bit_fields,
                                             bases=(recorded,) if recorded in (0, 1) else None)
                except Blocked as e:
                    if recorded is None and not agent and self._own_car() is None:   # perhaps a value of your own on another make: a scan then opens the strict way back
                        raise Blocked(f'{e} {_t("AutoCAN kent het chassisnummer van deze auto nog niet. Scan je auto eerst.")}') from None
                    raise
            if agent:
                self._check_agent_restore_block(str(saved.get("key")), did)
            pre = self._backup(ecu, did, current, reason="voor terugzetten", index_base=recorded if recorded in (0, 1) else None)
            result = await self._write_verified(ecu, did, target, current, charger, critical_wired=wired if critical else None)
            self._journal_close()
        if critical:
            self._critical_audit(ecu, did, "terugzetten", result, pre["id"])
        result.update(backup=pre["id"], restored_from=backup_id, after_steps=list(cat.AFTER_STEPS))
        self._after_write(str(saved.get("key")), did, result)
        return result

    def _check_agent_restore_block(self, ecu_key: str, did: int) -> None:
        """An agent restores only the block a human confirmed as the proxi, never any DID it once made a backup of."""
        auth = self._block_authority() if self._block_authority is not None else None
        if auth is None or (str(auth[0]), auth[1]) != (ecu_key, did):
            raise Blocked(_t("Een agent zet alleen het blok terug dat een mens in de app als proxi bevestigde (Functies > Zoek mijn instellingen). Deze back-up hoort daar niet bij, of er is geen bevestigd blok meer. Een mens kan hem wel zelf terugzetten."))

    @staticmethod
    def _restore_bases(current: bytes, target: bytes) -> tuple[int, ...]:
        """The numbering to judge a restore by: what the block itself proves, else both (the check then accepts either)."""
        from ..functions import proxi as px              # lazy: functions imports session.errors
        for data in (current, target):
            base = px.resolve_index_base(data)["base"]
            if base is not None:
                return (base,)
        return (0, 1)

    @staticmethod
    def _check_restore_diff(current: bytes, target: bytes, agent: bool = False, bit_fields: dict[int, dict] | None = None,
                            bases: tuple[int, ...] | None = None) -> None:
        """A restore may only change bytes that a plan could also have changed (catalog or a registered recipe byte, the
        latter only inside its mask), never the forbidden ones."""
        fields = bit_fields or {}
        bases = bases or CodingManager._restore_bases(current, target)
        for i, (a, b) in enumerate(zip(current, target)):
            if a == b:
                continue
            # With an unproven numbering (two candidates) the change must be allowed under EVERY candidate: one base that maps
            # the position to a harmless byte must not let a write through that the other base calls an unlisted byte.
            ok = True
            matched: list[dict] = []
            for bs in bases:
                byte = i + bs
                fn = cat.BY_BYTE.get(byte)
                if byte in cat.FORBIDDEN_BYTES:
                    ok = False
                elif fn is not None and fn.plannable:
                    pass
                elif byte in fields and not ((a ^ b) & ~fields[byte]["mask"] & 0xFF):
                    matched.append(fields[byte])
                else:
                    ok = False
            if not ok:
                raise Blocked(_t("De back-up wijkt op positie {i} af van de module, en dat is geen byte die AutoCAN zelf mag wijzigen (buiten de catalogus of de recepten, of de nummering van de bytes is niet bewezen). AutoCAN zet alleen bytes terug die het zelf mag wijzigen.", i=i))
            if agent:
                # Terugzetten mag voor een agent niet meer wijzigen dan plan_coding: een recept-byte alleen als de functie
                # niet veiligheidsrelevant is, een catalogusbyte alleen als die voor agents is vrijgegeven (nu: geen).
                from ..agent import policy
                if matched:
                    for field in matched:
                        policy.check_recipe_restore(field)
                if len(matched) < len(bases):
                    policy.check_coding_changes([{"byte": i + bs, "value": b} for bs in bases
                                                 if i + bs in cat.BY_BYTE])

    async def _write_verified(self, ecu: dict, did: int, target: bytes, previous: bytes, charger: bool,
                              recheck: Callable[[], None] | None = None, critical_wired: Any = None, align_wired: Any = None) -> dict:
        """Write, read back, compare. The result carries `_block` (private; _after_write pops it): the block as last read from
        the module, or None when that is unknown. `written` is True/False/None = yes/no/unknown, from what was read back."""
        self._check_not_odometer(did)          # the one chokepoint of every coding write
        uds = self._uds(ecu)
        payload = bytes([0x2E, did >> 8, did & 0xFF]) + target
        entered = False
        sent = False
        try:
            try:
                await uds.session(0x03)
                entered = True
            except AdapterError as e:
                # The extended session was refused or unanswered (or the link failed): nothing was written. Not a refusal of the write itself, so it
                # is reported (and shown to the SGW detector) as what it was: a session request.
                if isinstance(e, (UdsNegative, NoData, AdapterTimeout)):
                    self._observe(ecu, b"\x10\x03", bytes([0x7F, 0x10, e.nrc]) if isinstance(e, UdsNegative) else None)
                why = (f"weigerde de diagnosesessie ({e})" if isinstance(e, UdsNegative)
                       else "antwoordde niet op de vraag om een diagnosesessie" if isinstance(e, (NoData, AdapterTimeout))
                       else f"was niet bereikbaar voor er iets geschreven werd ({e})")
                return {"ok": False, "stage": "sessie", "verified": False, "written": False,
                        "nrc": e.nrc if isinstance(e, UdsNegative) else None,
                        "explain": f"De module {why}, dus AutoCAN heeft niets geschreven. Zet het contact aan, motor uit, en "
                                   f"probeer opnieuw. {_NOT_DONE}"}
            try:
                if align_wired is not None:
                    self._guard.check_coding(ecu, self._battery(), charger, align_human=True, wired=align_wired)
                elif critical_wired is not None:
                    self._guard.check_coding(ecu, self._battery(), charger, critical_human=True, wired=critical_wired)
                else:
                    self._guard.check_coding(ecu, self._battery(), charger)
                if recheck is not None:
                    recheck()
                self._journal_open(ecu, did, previous, target)
                sent = True
                await uds.request(payload, timeout=WRITE_TIMEOUT)
            except Blocked:
                raise
            except (UdsNegative, NoData, AdapterTimeout) as e:
                self._observe(ecu, payload, bytes([0x7F, payload[0], e.nrc]) if isinstance(e, UdsNegative) else None)
                info = explain_write_failure(e, self._sgw_state())
                lost = isinstance(e, (NoData, AdapterTimeout))
                if lost:
                    # No answer is not "no": the module may still be committing to its flash/EEPROM. Look again after a pause.
                    await asyncio.sleep(LATE_COMMIT_WAIT_S)
                now = await self._peek(uds, did)
                if now is None:
                    tail, written = "Teruglezen lukte niet: controleer het blok voor je verdergaat.", None
                elif now == previous:
                    tail, written = ((f"Ook {LATE_COMMIT_WAIT_S:.0f} s later is het blok ongewijzigd, maar omdat de module niet "
                                      "antwoordde: lees het blok over een minuut nog eens voor je rijdt.") if lost else _NOT_DONE,
                                     None if lost else False)
                else:
                    # the reply was lost or refused, yet the module holds something else: say what is true
                    tail, written = "Let op: het blok is toch veranderd. Zet de back-up terug.", True
                    info = {**info, "explain": "Het antwoord van de module kwam niet door, maar het blok in de module is wel veranderd."
                            if isinstance(e, (NoData, AdapterTimeout)) else info["explain"]}
                return {"ok": False, "stage": "schrijven", "verified": False, "written": written, "nrc": info["nrc"],
                        "explain": f"{info['explain']} {tail}", "_block": now}
            except AdapterError as e:
                # link trouble (bus error, adapter gone, unexpected answer): once the request is on the wire the outcome is unknown
                log.warning("schrijven verstoord door %s: %s", type(e).__name__, e)
                if not sent:
                    return {"ok": False, "stage": "sessie", "verified": False, "written": False, "nrc": None,
                            "explain": f"De verbinding met de module viel weg voor er iets geschreven werd ({e}). {_NOT_DONE}"}
                now = await self._peek(uds, did)
                unchanged = None if now is None else now == previous
                tail = ("Teruglezen bevestigt dat het blok ongewijzigd is." if unchanged is True else
                        "Het blok is mogelijk veranderd: lees het blok opnieuw en zet zo nodig de back-up terug." if unchanged is None else
                        "Let op: het blok is veranderd. Zet de back-up terug.")
                return {"ok": False, "stage": "schrijven", "verified": False, "written": None if unchanged is None else not unchanged,
                        "nrc": None, "explain": f"De verbinding viel weg tijdens het schrijven ({e}). {tail}", "_block": now}
            try:
                back = await uds.read_did(did, timeout=READ_TIMEOUT)
            except AdapterError as e:              # also a cable that falls out right here: the write itself was accepted
                log.warning("teruglezen na schrijven mislukte: %s", e)
                return {"ok": False, "stage": "controle", "verified": False, "written": True, "nrc": None, "_block": None,
                        "explain": "Geschreven, maar teruglezen lukte niet. Lees het blok opnieuw en zet zo nodig de back-up terug."}
            if back != target:
                return {"ok": False, "stage": "controle", "verified": False, "written": True, "nrc": None, "_block": back,
                        "explain": "Het teruggelezen blok is anders dan wat geschreven werd. Zet de back-up terug voor je rijdt."}
            return {"ok": True, "stage": "klaar", "verified": True, "written": True, "nrc": None, "_block": target,
                    "explain": "Geschreven en teruggelezen: het blok klopt. De uitlijning moet nog gebeuren."}
        finally:
            if entered:
                await self._leave_session(uds)

    @staticmethod
    async def _peek(uds: Uds, did: int) -> bytes | None:
        """The block as the module holds it now, or None when it cannot be read."""
        try:
            return await uds.read_did(did, timeout=READ_TIMEOUT)
        except AdapterError as e:
            log.warning("teruglezen na geweigerd schrijven mislukte: %s", e)
            return None

    @staticmethod
    async def _leave_session(uds: Uds) -> None:
        """Back to the default session, also on cancel."""
        try:
            await asyncio.wait_for(asyncio.shield(uds.request(b"\x10\x01", timeout=SESSION_RESET_TIMEOUT)), SESSION_RESET_TIMEOUT + 0.5)
        except (AdapterError, asyncio.TimeoutError) as e:
            log.warning("terug naar standaardsessie mislukte: %s", e)
