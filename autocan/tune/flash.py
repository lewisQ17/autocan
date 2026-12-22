"""Generic UDS reprogramming of an engine/gearbox computer (docs/V4.md T4/T5). Human-only, never agents/scripts/AI.

What is generic (ISO 14229-1 message shapes, docs/research/tune-ecu.md section 2): sessions (0x10), SecurityAccess
message exchange (0x27), RoutineControl (0x31), RequestDownload/Upload (0x34/0x35), TransferData (0x36),
RequestTransferExit (0x37), ECUReset (0x11). What is NOT generic and therefore comes from a method plug-in
(autocan/tune/plugins.py): the memory layout, routine ids, address/length format and the security key. This repository
ships such a plug-in only for the simulator family "sim"; for real computers none is shipped (T1). Since v7 (docs/V7.md §4)
the OWNER's own method plug-in (user file, sha256-pinned, human-approved) may drive a real family, human-only; a computer that
asks for a key or signature the plug-in cannot give is reported, never bypassed. Nothing here has been tested on a real car
or a real ECU.

Flow of a FlashJob:
    read_backup()  -> full image of exactly this ECU, stored with sha256 + HMAC (<home>/tune/backups/)
    dry_run(image) -> no bus traffic: size, checksum plug-in, plug-in match, what would be erased/written
    preflight(...) -> every T4 condition as a Dutch problem list (guard + flasher-side)
    run(...)       -> phases sessie, beveiliging, wissen, download, overdracht, controle, reset; journal
                      <home>/tune/flash.inflight.json (fsync) per phase; read-back verify before the reset;
                      abort() between blocks; on failure Dutch recovery steps.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Protocol

from ..core.model import AdapterError, Blocked
from .model import EcuIdent

log = logging.getLogger("autocan.tune.flash")

PHASES = ("sessie", "beveiliging", "wissen", "download", "overdracht", "controle", "reset")
READ_PHASES = ("sessie", "beveiliging", "lezen")
_ERASING = {"wissen", "download", "overdracht", "controle"}
JOURNAL_NAME = "flash.inflight.json"
DRY_RUN_MAX_AGE = 3600.0          # s; a dry-run older than this no longer counts for preflight
MAX_IMAGE = 16 * 1024 * 1024      # docs/V4.md: image size cap
# v7 (docs/V7.md §4): what the dry run and preflight say when a computer asks for something only the owner's plug-in can give.
NEEDS_OWN_PLUGIN_NL = ("Deze computer vraagt een sleutel / een handtekening: dat kan AutoCAN niet zonder jouw eigen plug-in. "
                       "AutoCAN bevat geen sleutel-algoritmes en omzeilt geen handtekening. Je kunt ook het extern-toestel-pad "
                       "gebruiken: exporteer het beeld voor een extern toestel.")
NEEDS_KEY_NL = ("Deze computer vraagt een sleutel (SecurityAccess) en jouw eigen plug-in levert er geen (security_key ontbreekt): "
                "dat kan AutoCAN niet zonder jouw eigen plug-in.")
NEEDS_SIGNATURE_NL = ("Deze computer vraagt een handtekening op het beeld en jouw eigen plug-in levert er geen (sign ontbreekt): "
                      "dat kan AutoCAN niet zonder jouw eigen plug-in. AutoCAN omzeilt nooit een handtekening.")
HONESTY_NL = "Dit schrijfpad is alleen getest met de simulator, nooit op een echte auto of echte motorcomputer."
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class FlashError(AdapterError):
    """A Dutch, user-facing reason why reading or writing the computer stopped."""


class FlashAborted(FlashError):
    pass


class UdsLike(Protocol):
    async def request(self, payload: bytes, timeout: float = 1.0) -> bytes: ...


ProgressFn = Callable[[str, float, str], None]   # (phase, fraction 0..1 within the phase, Dutch text); may raise


def _noop(phase: str, frac: float, text: str) -> None:
    return None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- generic UDS reprogramming steps ---------------------------------------------------------------
def _be(value: int, n: int) -> bytes:
    return int(value).to_bytes(n, "big")


class UdsMethod:
    """Generic UDS reprogramming, parameterised by a method plug-in. Subclasses (plug-ins) must declare everything that
    is OEM-specific; the base class has no defaults for those and refuses when one is missing."""

    name = "uds"
    families: tuple[str, ...] = ()
    source = "ingebouwd"
    image_size: int | None = None
    memory_base: int = 0                                  # memory address of image offset 0
    write_regions: tuple[tuple[int, int], ...] = ()       # image offsets [start, end) erased + written
    read_regions: tuple[tuple[int, int], ...] = ()        # image offsets read for backup / read-back (default: all)
    programming_session = 0x02
    security_level: int | None = None                     # requestSeed sub-function; None = no SecurityAccess
    erase_routine: int | None = None
    check_routine: int | None = None
    alfid = 0x44                                          # addressAndLengthFormatIdentifier
    data_format = 0x00
    timeout = 2.0

    # ---- what the plug-in says about itself ----
    def declares(self, ident: EcuIdent, adapter_kind: str) -> bool:
        return bool(ident.family) and ident.family in self.families

    def security_key(self, seed: bytes, level: int) -> bytes:
        raise FlashError(_t("Deze methode heeft geen sleutel voor SecurityAccess. AutoCAN bevat geen sleutel-algoritmes voor echte motorcomputers."))

    def _regions(self, which: str) -> tuple[tuple[int, int], ...]:
        regs = self.write_regions if which == "write" else (self.read_regions or ((0, self.image_size or 0),))
        if not regs or not self.image_size:
            raise FlashError(_t("Methode '{name}' beschrijft geen geheugengebieden; schrijven/lezen wordt geweigerd.", name=self.name))
        for s, e in regs:
            if not 0 <= s < e <= self.image_size:
                raise FlashError(_t("Methode '{name}' heeft een ongeldig geheugengebied.", name=self.name))
        return regs

    def _addr_len(self, start: int, end: int) -> bytes:
        alen, slen = self.alfid & 0x0F, self.alfid >> 4
        return _be(self.memory_base + start, alen) + _be(end - start, slen)

    # ---- steps ----
    async def _req(self, uds: UdsLike, payload: bytes) -> bytes:
        return await uds.request(payload, timeout=self.timeout)

    async def enter(self, uds: UdsLike, progress: ProgressFn) -> None:
        progress("sessie", 0.0, "Programmeersessie openen")
        await self._req(uds, bytes([0x10, self.programming_session]))
        progress("sessie", 1.0, "Programmeersessie open")
        if self.security_level is None:
            return
        progress("beveiliging", 0.0, "Beveiliging ontgrendelen")
        lvl = self.security_level
        resp = await self._req(uds, bytes([0x27, lvl]))
        seed = bytes(resp[2:])
        if seed and any(seed):
            key = self.security_key(seed, lvl)
            await self._req(uds, bytes([0x27, lvl + 1]) + bytes(key))
        progress("beveiliging", 1.0, "Beveiliging ontgrendeld")

    async def _transfer_size(self, resp: bytes) -> int:
        n = resp[1] >> 4 if len(resp) > 1 else 0
        if not 1 <= n <= 4 or len(resp) < 2 + n:
            raise FlashError(_t("De computer gaf een ongeldige blokgrootte terug."))
        max_len = int.from_bytes(resp[2:2 + n], "big")
        if max_len < 3:
            raise FlashError(_t("De computer gaf een te kleine blokgrootte terug."))
        return min(max_len - 2, 4093)        # ISO-TP payload cap of the classic CAN path

    async def read(self, uds: UdsLike, progress: ProgressFn | None = None, *, enter: bool = True,
                   leave: bool = True) -> bytes | None:
        """The image as read from the computer (regions not read stay 0xFF)."""
        progress = progress or _noop
        regs = self._regions("read")
        if enter:
            await self.enter(uds, progress)
        out = bytearray(b"\xff" * int(self.image_size or 0))
        total = sum(e - s for s, e in regs)
        done = 0
        for s, e in regs:
            resp = await self._req(uds, bytes([0x35, self.data_format, self.alfid]) + self._addr_len(s, e))
            chunk = await self._transfer_size(resp)
            pos, seq = s, 1
            while pos < e:
                progress("lezen", done / total, f"Lezen: {done // 1024} van {total // 1024} kB")
                r = await self._req(uds, bytes([0x36, seq]))
                if len(r) < 2 or r[1] != seq:
                    raise FlashError(_t("De computer antwoordde met een verkeerd bloknummer tijdens het lezen."))
                data = r[2:]
                if not data or len(data) > chunk or pos + len(data) > e:
                    raise FlashError(_t("De computer stuurde een blok met een onverwachte lengte."))
                out[pos:pos + len(data)] = data
                pos += len(data)
                done += len(data)
                seq = (seq + 1) & 0xFF
            await self._req(uds, b"\x37")
        progress("lezen", 1.0, "Lezen klaar")
        if leave:
            try:
                await self._req(uds, b"\x10\x01")
            except AdapterError:
                log.info("terug naar standaardsessie na lezen mislukte (de computer valt vanzelf terug)")
        return bytes(out)

    async def write(self, uds: UdsLike, data: bytes, progress: ProgressFn | None = None) -> None:
        """sessie -> beveiliging -> wissen -> download -> overdracht -> controle. No reset (the job does that after the
        read-back verify)."""
        progress = progress or _noop
        regs = self._regions("write")
        if self.erase_routine is None or self.check_routine is None:
            raise FlashError(_t("Methode '{name}' beschrijft geen wis- of controleroutine; schrijven wordt geweigerd.", name=self.name))
        if len(data) != self.image_size:
            raise FlashError(_t("Het beeld heeft niet de grootte die deze computer verwacht."))
        await self.enter(uds, progress)
        for i, (s, e) in enumerate(regs):
            progress("wissen", i / len(regs), f"Wissen gebied {i + 1} van {len(regs)}")
            r = await self._req(uds, b"\x31\x01" + _be(self.erase_routine, 2) + self._addr_len(s, e))
            if len(r) > 4 and r[4] != 0:
                raise FlashError(_t("De computer meldt dat wissen niet gelukt is."))
        progress("wissen", 1.0, "Wissen klaar")
        total = sum(e - s for s, e in regs)
        done = 0
        for i, (s, e) in enumerate(regs):
            progress("download", i / len(regs), f"Download aanvragen voor gebied {i + 1}")
            resp = await self._req(uds, bytes([0x34, self.data_format, self.alfid]) + self._addr_len(s, e))
            chunk = await self._transfer_size(resp)
            pos, seq = s, 1
            while pos < e:
                progress("overdracht", done / total, f"Schrijven: {done // 1024} van {total // 1024} kB")
                block = data[pos:min(e, pos + chunk)]
                r = await self._req(uds, bytes([0x36, seq]) + block)
                if len(r) < 2 or r[1] != seq:
                    raise FlashError(_t("De computer bevestigde een verkeerd bloknummer."))
                pos += len(block)
                done += len(block)
                seq = (seq + 1) & 0xFF
            await self._req(uds, b"\x37")
        progress("overdracht", 1.0, "Overdracht klaar")
        progress("controle", 0.0, "Controleroutine van de computer")
        r = await self._req(uds, b"\x31\x01" + _be(self.check_routine, 2))
        if len(r) > 4 and r[4] != 0:
            raise FlashError(_t("De computer keurt het geschreven beeld af (eigen controle mislukt)."))

    async def reset(self, uds: UdsLike) -> None:
        await self._req(uds, b"\x11\x01")


# ---- backups of full images (sha256 + HMAC) ------------------------------------------------------
def _write_durable(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    try:
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


class FlashBackups:
    """Full-image backups at <home>/tune/backups/<id>.bin + <id>.json; HMAC key <home>/tune/backups.key (0600)."""

    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self.dir = Path(home) / "tune" / "backups"
        self._key_path = Path(home) / "tune" / "backups.key"
        self._clock = clock

    def _key(self) -> bytes:
        try:
            raw = self._key_path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError as e:
            raise FlashError(_t("De sleutel van de back-ups is niet leesbaar ({e}); zonder geldige back-up schrijft AutoCAN niet.", e=e)) from e
        if raw is not None:
            if len(raw) >= 16:
                return raw
            raise FlashError(_t("De sleutel van de back-ups is beschadigd. AutoCAN maakt geen nieuwe aan; zet hem terug uit een kopie."))
        raw = os.urandom(32)
        try:
            self._key_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self._key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as e:
            raise FlashError(_t("De sleutel voor de back-ups kon niet bewaard worden ({e}).", e=e)) from e
        return raw

    def _mac(self, rec: dict) -> str:
        fields = {k: rec.get(k) for k in ("id", "ecu_key", "serial", "hardware", "software", "family", "size", "sha256")}
        body = json.dumps(fields, sort_keys=True, separators=(",", ":"))
        return hmac.new(self._key(), body.encode(), hashlib.sha256).hexdigest()

    def save(self, ident: EcuIdent, data: bytes, source: str = "autocan_read") -> dict:
        bid = f"{int(self._clock() * 1000)}_{_SAFE.sub('_', ident.serial or 'onbekend')[:32]}_{uuid.uuid4().hex[:8]}"
        rec = {"id": bid, "ecu_key": ident.key, "serial": ident.serial, "hardware": ident.hardware,
               "software": ident.software, "family": ident.family, "size": len(data), "sha256": sha256(data),
               "created": self._clock(), "source": source}
        rec["mac"] = self._mac(rec)
        _write_durable(self.dir / f"{bid}.bin", data)
        _write_durable(self.dir / f"{bid}.json", json.dumps(rec, indent=1).encode())
        log.info("volledige back-up %s bewaard (%d bytes)", bid, len(data))
        return rec

    def _record(self, backup_id: str) -> dict | None:
        if not isinstance(backup_id, str) or not backup_id or _SAFE.sub("_", backup_id) != backup_id:
            return None
        try:
            rec = json.loads((self.dir / f"{backup_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return rec if isinstance(rec, dict) and rec.get("id") == backup_id else None

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json")):
            rec = self._record(p.stem)
            if rec:
                out.append({k: v for k, v in rec.items() if k != "mac"})
        return out

    def problem(self, backup_id: Any, ident: EcuIdent, size: int | None = None) -> str | None:
        """None when `backup_id` is a complete, untampered backup of exactly this computer; else a Dutch reason."""
        rec = self._record(backup_id)
        if rec is None:
            return "De gekozen back-up bestaat niet (meer)."
        try:
            data = (self.dir / f"{backup_id}.bin").read_bytes()
        except OSError:
            return "Het bestand van de back-up ontbreekt of is niet leesbaar."
        if sha256(data) != rec.get("sha256") or len(data) != rec.get("size"):
            return "De back-up is beschadigd (de controlesom klopt niet)."
        if not hmac.compare_digest(str(rec.get("mac") or ""), self._mac(rec)):
            return "De back-up is niet door AutoCAN gemaakt of is achteraf veranderd (HMAC klopt niet)."
        if not ident.serial or rec.get("serial") != ident.serial:
            return "De back-up hoort bij een andere computer (serienummer verschilt)."
        if rec.get("hardware") != ident.hardware or rec.get("software") != ident.software:
            return ("De back-up past niet meer bij de computer zoals die nu antwoordt (hardware- of softwarenummer "
                    "verschilt). Lees een nieuwe back-up.")
        if size is not None and len(data) != size:
            return "De back-up is geen volledig beeld van deze computer (grootte klopt niet)."
        return None

    def load(self, backup_id: str) -> bytes:
        if self._record(backup_id) is None:
            raise FlashError(_t("De gekozen back-up bestaat niet (meer)."))
        return (self.dir / f"{backup_id}.bin").read_bytes()


# ---- in-flight journal ---------------------------------------------------------------------------
def journal_path(home: Path) -> Path:
    return Path(home) / "tune" / JOURNAL_NAME


def interrupted_flash(home: Path) -> dict | None:
    """The flash that was in progress when AutoCAN last stopped (report at start), or None."""
    try:
        data = json.loads(journal_path(home).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"unreadable": True, "recovery": recovery_steps("wissen", None)}
    if not isinstance(data, dict):
        return {"unreadable": True, "recovery": recovery_steps("wissen", None)}
    data["recovery"] = recovery_steps(str(data.get("phase") or "wissen"), data.get("backup_id"))
    return data


def dismiss_interrupted_flash(home: Path) -> None:
    try:
        journal_path(home).unlink()
    except FileNotFoundError:
        pass


def recovery_steps(phase: str, backup_id: str | None) -> list[str]:
    """What the human should do after a stop in `phase` (Dutch, plain language)."""
    b = f"back-up {backup_id}" if backup_id else "je volledige back-up"
    if phase in ("sessie", "beveiliging", "", None):
        return ["Er is nog niets gewist of geschreven: de motorcomputer is onveranderd.",
                "Zet het contact uit, wacht 30 seconden en zet het weer aan.",
                "Lees daarna de foutcodes (Diagnose) en wis ze alleen als ze door deze poging komen.",
                HONESTY_NL]
    if phase == "reset":
        return ["Schrijven en terugleescontrole zijn gelukt; alleen de herstart van de computer antwoordde niet.",
                "Zet het contact uit, wacht 30 seconden en zet het weer aan.",
                "Lees de identificatie opnieuw (Tunen > Overzicht) en controleer de foutcodes.",
                HONESTY_NL]
    return ["Zet het contact NIET uit en koppel de adapter en de lader niet los.",
            "Het geheugen van de motorcomputer is mogelijk (deels) gewist of onvolledig: start de motor niet.",
            f"Schrijf meteen opnieuw, met {b} als beeld (Tunen > Schrijven > Terugzetten). De computer blijft "
            "normaal in de programmeermodus of start daarin op.",
            "Lukt dat niet: laat de auto staan en laat een specialist de computer via bench/boot herstellen met het "
            "back-upbestand (bv. met Autotuner of KESS3 voor een Marelli MM10JA).",
            HONESTY_NL]


# ---- the job -------------------------------------------------------------------------------------
class FlashJob:
    """One flash of one computer. Create it per attempt; `status()` is what the UI polls."""

    def __init__(self, home: Path, *, uds_factory: Callable[[], UdsLike], ident: EcuIdent, plugin: Any,
                 guard: Any, checksum: Any = None, adapter_kind: str = "", wired: bool = False,
                 clock: Callable[[], float] = time.time):
        self.home = Path(home)
        self._uds_factory = uds_factory
        self.ident = ident
        self.plugin = plugin
        self.guard = guard
        self.checksum = checksum if checksum is not None else self._lookup_checksum(ident.family)
        self.adapter_kind = str(adapter_kind or "")
        self.wired = wired is True
        self._clock = clock
        self.backups = FlashBackups(self.home, clock)
        self._dry_runs: dict[str, float] = {}
        self._abort = False
        self.state = "klaar"              # klaar | bezig | gelukt | mislukt | afgebroken
        self.phase: str | None = None
        self.fraction = 0.0
        self.events: list[dict] = []
        self.result: dict | None = None
        self.recovery: list[str] = []
        self._listeners: list[Callable[[dict], None]] = []
        self._journal: dict | None = None

    @staticmethod
    def _lookup_checksum(family: str | None) -> Any:
        try:
            from . import checksum as ck      # CAL-owned; may be absent in a partial install
        except ImportError:
            return None
        try:
            return ck.for_family(family) if family else None
        except Exception:  # noqa: BLE001 - a broken checksum module means "no verified checksum"
            log.exception("checksum-plug-in opzoeken faalde")
            return None

    # ---- events ----
    def subscribe(self, fn: Callable[[dict], None]) -> None:
        self._listeners.append(fn)

    def _emit(self, phase: str, frac: float, text: str) -> None:
        self.phase, self.fraction = phase, max(0.0, min(1.0, frac))
        ev = {"t": self._clock(), "phase": phase, "fraction": round(self.fraction, 4), "text": text}
        if not self.events or self.events[-1]["phase"] != phase or frac in (0.0, 1.0):
            self.events.append(ev)
            del self.events[:-200]
        for fn in list(self._listeners):
            try:
                fn(ev)
            except Exception:  # noqa: BLE001
                log.exception("flash-luisteraar faalde")

    def _progress(self, phase: str, frac: float, text: str) -> None:
        if self._abort:
            raise FlashAborted(_t("Afgebroken op jouw verzoek."))
        if self._journal is not None and self._journal.get("phase") != phase:
            self._journal["phase"] = phase
            self._journal_write()
        self._emit(phase, frac, text)

    def abort(self) -> None:
        """Stop at the next block. Never mid-request; what that means for the computer is in `recovery`."""
        self._abort = True

    def status(self) -> dict:
        return {"state": self.state, "phase": self.phase, "fraction": self.fraction, "events": self.events[-50:],
                "result": self.result, "recovery": list(self.recovery), "honesty": HONESTY_NL,
                "ecu": {"serial": self.ident.serial, "family": self.ident.family, "address": self.ident.address}}

    # ---- journal ----
    def _journal_write(self) -> None:
        p = journal_path(self.home)
        try:
            _write_durable(p, json.dumps(self._journal).encode())
        except OSError as e:
            raise FlashError(_t("Het schrijfjournaal kon niet bewaard worden ({e}); AutoCAN schrijft niet.", e=e)) from e

    def _journal_close(self) -> None:
        self._journal = None
        dismiss_interrupted_flash(self.home)

    # ---- checks ----
    def _ecu_dict(self) -> dict:
        return {"tx_id": self.ident.address, "extended": self.ident.extended, "name": self.ident.dids.get("F197"),
                "serial": self.ident.serial}

    def _plugin_problem(self) -> str | None:
        if self.plugin is None:
            return ("Er is geen methode-plug-in voor deze computer. AutoCAN kan hem dus niet zelf schrijven: exporteer "
                    "het beeld voor je tool.")
        try:
            ok = self.plugin.declares(self.ident, self.adapter_kind) is True
        except Exception:  # noqa: BLE001
            log.exception("plug-in declares() faalde")
            ok = False
        if not ok:
            return f"De methode-plug-in '{getattr(self.plugin, 'name', '?')}' is niet voor deze computer (of deze adapter)."
        return None

    def _method_problems(self) -> list[str]:
        """v7: a computer that asks for a key or a signature the method cannot give. Never worked around (no bypass)."""
        if self.plugin is None:
            return [NEEDS_OWN_PLUGIN_NL]
        out: list[str] = []
        if getattr(self.plugin, "security_level", None) is not None:
            fn = getattr(type(self.plugin), "security_key", None)
            if not callable(getattr(self.plugin, "security_key", None)) or fn is UdsMethod.security_key:
                out.append(NEEDS_KEY_NL)
        if getattr(self.plugin, "signature_required", False) is True and not callable(getattr(self.plugin, "sign", None)):
            out.append(NEEDS_SIGNATURE_NL)
        return out

    def _image_problems(self, image: Any) -> list[str]:
        out: list[str] = []
        if not isinstance(image, (bytes, bytearray)) or not image:
            return ["Er is geen beeld gekozen om te schrijven."]
        if len(image) > MAX_IMAGE:
            out.append("Het beeld is groter dan 16 MB.")
        size = getattr(self.plugin, "image_size", None)
        if size is not None and len(image) != size:
            out.append(f"Het beeld is {len(image)} bytes; deze computer verwacht {size} bytes.")
        if self.checksum is None:
            out.append("Er is geen checksum-plug-in voor deze computerfamilie, dus AutoCAN kan het beeld niet "
                       "controleren en schrijft niet (geen blind flashen).")
        else:
            try:
                ok = self.checksum.verify(bytes(image)) is True
            except Exception:  # noqa: BLE001
                log.exception("checksum-verify faalde")
                ok = False
            if not ok:
                out.append("De checksum-plug-in keurt het beeld af. Laat de checksums eerst corrigeren.")
        return out

    def _guard_problems(self, battery_v: Any, charger_confirmed: Any, backup_ok: bool) -> list[str]:
        if self.guard is None:
            return ["De veiligheidscontrole (guard) ontbreekt; schrijven wordt geweigerd."]
        return list(self.guard.tune_write_problems(self._ecu_dict(), battery_v, charger_confirmed is True,
                                                   self.wired, backup_ok))

    def _backup_problem(self, backup_id: Any) -> str | None:
        if not backup_id:
            return "Er is geen volledige back-up van deze computer gekozen. Lees eerst een back-up."
        return self.backups.problem(backup_id, self.ident, getattr(self.plugin, "image_size", None))

    def preflight(self, image: Any, *, battery_v: Any, charger_confirmed: Any, typed_serial: Any, backup_id: Any,
                  human: Any) -> list[str]:
        """Every T4 condition; [] means allowed. Dutch, one sentence per problem, in checklist order."""
        out: list[str] = []
        if human is not True:
            out.append("Een motorcomputer schrijven kan alleen een mens, in de app. Agents, scripts en AI mogen dit nooit.")
        backup_problem = self._backup_problem(backup_id)
        out += self._guard_problems(battery_v, charger_confirmed, backup_problem is None)
        if backup_problem and backup_problem not in out:
            out.append(backup_problem)
        p = self._plugin_problem()
        if p:
            out.append(p)
        out += [m for m in self._method_problems() if m not in out]
        out += self._image_problems(image)
        if isinstance(image, (bytes, bytearray)) and image:
            at = self._dry_runs.get(sha256(bytes(image)))
            if at is None or self._clock() - at > DRY_RUN_MAX_AGE:
                out.append("Doe eerst een proefrun (dry-run) met precies dit beeld.")
        if not self.ident.serial:
            out.append("De computer meldt geen serienummer, dus je kunt niet bevestigen welke computer je schrijft.")
        elif not isinstance(typed_serial, str) or typed_serial.strip() != self.ident.serial:
            out.append("Typ het serienummer van de computer exact over om te bevestigen dat je deze computer wil schrijven.")
        if self.state == "bezig":
            out.append("Er loopt al een schrijfactie.")
        return out

    async def dry_run(self, image: Any) -> dict:
        """No bus traffic at all: what a write of `image` would do. Records the image for preflight when it is fine."""
        problems = []
        p = self._plugin_problem()
        if p:
            problems.append(p)
        problems += [m for m in self._method_problems() if m not in problems]
        problems += self._image_problems(image)
        result: dict = {"ok": False, "problems": problems, "honesty": HONESTY_NL}
        if problems:
            return result
        img = bytes(image)
        regs = list(getattr(self.plugin, "write_regions", ()) or ())
        chunk = 256
        blocks = sum((e - s + chunk - 1) // chunk for s, e in regs)
        result.update({"ok": True, "sha256": sha256(img), "size": len(img), "phases": list(PHASES),
                       "regions": [{"start": s, "end": e, "bytes": e - s} for s, e in regs],
                       "blocks_estimate": blocks, "method": getattr(self.plugin, "name", "?")})
        self._dry_runs[sha256(img)] = self._clock()
        return result

    # ---- reading a backup ----
    async def read_backup(self, *, battery_v: Any, charger_confirmed: Any, human: Any,
                          progress: Callable[[dict], None] | None = None) -> dict:
        """Read the full image of this computer and store it as a verified backup. Same physical conditions as a write
        (it opens the programming session), except that no backup exists yet."""
        problems = []
        if human is not True:
            problems.append("Een back-up via de programmeersessie start alleen een mens, in de app.")
        problems += self._guard_problems(battery_v, charger_confirmed, True)
        p = self._plugin_problem()
        if p:
            problems.append(p)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems      # type: ignore[attr-defined]
            raise exc
        if progress:
            self.subscribe(progress)
        uds = self._uds_factory()
        try:
            data = await self.plugin.read(uds, self._progress_read)
        except FlashError:
            raise
        except AdapterError as e:
            raise FlashError(_t("Lezen van de back-up mislukte: {e}", e=e)) from e
        if not data:
            raise FlashError(_t("AutoCAN kan deze computer met deze methode nog niet lezen. Heb je al een back-up als bestand, importeer die dan."))
        size = getattr(self.plugin, "image_size", None)
        if size is not None and len(data) != size:
            raise FlashError(_t("De gelezen back-up is onvolledig."))
        return self.backups.save(self.ident, bytes(data))

    def _progress_read(self, phase: str, frac: float, text: str) -> None:
        if self._abort:
            raise FlashAborted(_t("Afgebroken op jouw verzoek."))
        self._emit(phase, frac, text)

    # ---- writing ----
    async def run(self, image: Any, *, battery_v: Any, charger_confirmed: Any, typed_serial: Any, backup_id: Any,
                  human: Any) -> dict:
        problems = self.preflight(image, battery_v=battery_v, charger_confirmed=charger_confirmed,
                                  typed_serial=typed_serial, backup_id=backup_id, human=human)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems      # type: ignore[attr-defined]
            raise exc
        # The guard once more, as its own call, right before anything leaves (T5: the only door for an ECM write).
        self.guard.check_tune_write(self._ecu_dict(), battery_v, charger_confirmed is True, self.wired, True)
        img = bytes(image)
        self.state, self._abort, self.recovery, self.result, self.events = "bezig", False, [], None, []
        self._journal = {"at": self._clock(), "ecu_key": self.ident.key, "serial": self.ident.serial,
                         "address": self.ident.address, "family": self.ident.family,
                         "method": getattr(self.plugin, "name", "?"), "image_sha256": sha256(img),
                         "backup_id": backup_id, "phase": "sessie"}
        self._journal_write()
        log.warning("tune-flash gestart: computer %s, beeld %s", self.ident.serial, sha256(img)[:12])
        uds = self._uds_factory()
        try:
            await self.plugin.write(uds, img, self._progress)
            self._progress("controle", 0.5, "Terugleescontrole: beeld teruglezen")
            back = await self.plugin.read(uds, self._progress_readback, enter=False, leave=False)
            if back is None:
                raise FlashError(_t("Deze methode kan niet teruglezen; het resultaat is niet gecontroleerd."))
            wr = tuple(getattr(self.plugin, "write_regions", ()) or ())
            rr = tuple(getattr(self.plugin, "read_regions", ()) or ())
            regions = wr or rr or ((0, len(img)),)          # verify what was WRITTEN, not just what is read back
            if rr and any(not any(a <= s and e <= b for a, b in rr) for s, e in regions):
                raise FlashError(_t("Deze methode kan een deel van wat ze schrijft niet teruglezen; het resultaat is niet volledig gecontroleerd."))
            if any(bytes(back[s:e]) != img[s:e] for s, e in regions):
                raise FlashError(_t("Terugleescontrole mislukt: wat in de computer staat is niet wat AutoCAN schreef."))
            self._progress("controle", 1.0, "Terugleescontrole klopt")
            self._progress("reset", 0.0, "Computer herstarten")
            reset_ok = True
            try:
                await self.plugin.reset(uds) if hasattr(self.plugin, "reset") else await uds.request(b"\x11\x01")
            except AdapterError as e:
                reset_ok = False
                log.warning("herstart na flash antwoordde niet: %s", e)
            self._emit("reset", 1.0, "Klaar" if reset_ok else "Herstart antwoordde niet")
        except asyncio.CancelledError:
            self._fail("afgebroken", "De schrijfactie werd onderbroken.")
            raise
        except FlashAborted as e:
            self._fail("afgebroken", str(e))
            return self.status()
        except (AdapterError, OSError) as e:
            self._fail("mislukt", str(e))
            return self.status()
        except Exception as e:  # noqa: BLE001 - a bug in the owner's plug-in; never its text (could hold key material)
            log.error("methode-plug-in gaf een fout: %s", type(e).__name__)
            self._fail("mislukt", f"De methode-plug-in gaf een fout ({type(e).__name__}).")
            return self.status()
        self._journal_close()
        self.state = "gelukt"
        self.result = {"ok": True, "image_sha256": sha256(img), "reset_ok": reset_ok, "verified": True}
        if not reset_ok:
            self.recovery = recovery_steps("reset", backup_id)
        log.warning("tune-flash gelukt en teruggelezen (computer %s)", self.ident.serial)
        return self.status()

    def _progress_readback(self, phase: str, frac: float, text: str) -> None:
        self._progress("controle", 0.5 + frac / 2, "Terugleescontrole: " + text.lower())

    def _fail(self, state: str, message: str) -> None:
        phase = self.phase or "sessie"
        self.state = state
        self.result = {"ok": False, "message": message, "phase": phase}
        backup_id = self._journal.get("backup_id") if self._journal else None
        self.recovery = recovery_steps(phase, backup_id)
        if phase in ("sessie", "beveiliging"):
            self._journal_close()          # nothing was erased: nothing to report at the next start
        elif self._journal is not None:
            self._journal["phase"] = phase
            self._journal["failed"] = message
            try:
                self._journal_write()
            except FlashError:
                log.exception("journaal bijwerken na fout mislukt")
        log.error("tune-flash %s in fase %s: %s", state, phase, message)
