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

v8 (docs/V8.md, area flashtools): named blocks, resuming after an interruption (regions that read back equal are skipped), the
optional method attributes of UdsMethod, a transfer log per job and the adapter's voltage during the transfer. Once something
has been erased only the computer itself, the link or the human can stop a job: a full disk or a failing side feature cannot.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from ..core.model import AdapterError, Blocked
from ..flashtools.buslog import JobLog, JobUds
from ..protocols.uds import UdsNegative
from .families import get_family
from .model import EcuIdent

log = logging.getLogger("autocan.tune.flash")

PHASES = ("sessie", "beveiliging", "wissen", "download", "overdracht", "controle", "reset")
READ_PHASES = ("sessie", "beveiliging", "lezen")
_ERASING = {"wissen", "download", "overdracht", "controle"}
JOURNAL_NAME = "flash.inflight.json"
_JOURNAL_DIDS = ("F187", "F188", "F18A", "F18C", "F191", "F192", "F194", "F195", "F197")     # never the VIN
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
_BLOCK_ID = re.compile(r"^[a-z0-9_-]{1,40}$")
# The only identifiers a fingerprint may be written to (ISO 14229-1 fingerprint, workshop code and programming date DIDs). Never a
# VIN, a serial number or anything else: whatever a plug-in declares, another DID is refused.
FINGERPRINT_DIDS = frozenset({0xF15A, 0xF15B, 0xF183, 0xF184, 0xF185, 0xF198, 0xF199})
Regions = tuple[tuple[int, int], ...]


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


def accepts(fn: Any, name: str) -> bool:
    """True when an (owner's) method takes this keyword: older plug-ins keep their short signature."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def merged(regions: Any) -> list[tuple[int, int]]:
    """Sorted, with touching regions joined."""
    out: list[tuple[int, int]] = []
    for s, e in sorted((int(a), int(b)) for a, b in regions):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(e, out[-1][1]))
        else:
            out.append((s, e))
    return out


def inside(region: tuple[int, int], cover: Any) -> bool:
    return any(a <= region[0] and region[1] <= b for a, b in merged(cover))


def without(regions: Any, taken: Any) -> list[tuple[int, int]]:
    """What is left of `regions` after taking `taken` away."""
    out: list[tuple[int, int]] = []
    for s, e in merged(regions):
        pos = s
        for a, b in merged(taken):
            if b <= pos or a >= e:
                continue
            if a > pos:
                out.append((pos, a))
            pos = max(pos, b)
        if pos < e:
            out.append((pos, e))
    return out


def blocks_of(plugin: Any) -> list[dict]:
    """The named blocks a method declares: [{"id", "name", "regions"}]. One wrong block and none is offered (fail closed)."""
    raw = getattr(plugin, "blocks", None) or ()
    write = tuple(getattr(plugin, "write_regions", ()) or ())
    out: list[dict] = []
    try:
        for b in raw:
            regs = tuple((int(s), int(e)) for s, e in b["regions"])
            name = b.get("name")
            if not _BLOCK_ID.match(str(b["id"])) or not isinstance(name, str) or not name.strip() or not regs:
                raise ValueError("id, naam of gebieden ontbreken")
            if any(not s < e or not inside((s, e), write) for s, e in regs):
                raise ValueError("gebied buiten het schrijfgebied")
            out.append({"id": str(b["id"]), "name": name.strip()[:60], "regions": tuple(sorted(regs))})
        flat = sorted(r for b in out for r in b["regions"])
        if any(a[1] > b[0] for a, b in zip(flat, flat[1:])) or len({b["id"] for b in out}) != len(out):
            raise ValueError("blokken overlappen of hebben dezelfde id")
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        log.warning("blokken van methode %s genegeerd: %s", getattr(plugin, "name", "?"), e)
        return []
    return out


# ---- generic UDS reprogramming steps ---------------------------------------------------------------
def _be(value: int, n: int) -> bytes:
    return int(value).to_bytes(n, "big")


class UdsMethod:
    """Generic UDS reprogramming, parameterised by a method plug-in. Subclasses (plug-ins) must declare everything that
    is OEM-specific; the base class has no defaults for those and refuses when one is missing.

    Optional attributes (v8), all off by default:
        blocks                 ({"id", "name", "regions": ((start, end), ...)}, ...): parts of write_regions that this computer
                               accepts on their own (its own erase and download)
        fault_storage_off      True: 85 02 before the programming session, 85 01 afterwards
        comm_control           (control type 1-3, communication type): 28 before the programming session, 28 00 afterwards
        pre_session            the session those two are sent in (0x03)
        fingerprint_did        one of FINGERPRINT_DIDS + fingerprint() -> bytes, written after the security step
        check_routine_params   bytes after the check routine id, or override check_params(regions, data) -> bytes
        keep_alive_s           TesterPresent after this many silent seconds
        encode_block(start, end, data) -> bytes   the owner's own packing or encryption; data_format then says so to the computer
        read_data_format       data format for reading back; default 0x00 with encode_block, else data_format
    28 and 85 go to this one computer only (never to the functional address) and are undone after every outcome."""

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
    blocks: tuple[dict, ...] = ()
    fault_storage_off = False
    comm_control: tuple[int, int] | None = None
    pre_session = 0x03
    fingerprint_did: int | None = None
    check_routine_params = b""
    keep_alive_s: float | None = None
    read_data_format: int | None = None

    # ---- what the plug-in says about itself ----
    def declares(self, ident: EcuIdent, adapter_kind: str) -> bool:
        return bool(ident.family) and ident.family in self.families

    def security_key(self, seed: bytes, level: int) -> bytes:
        raise FlashError(_t("Deze methode heeft geen sleutel voor SecurityAccess. AutoCAN bevat geen sleutel-algoritmes voor echte motorcomputers."))

    def fingerprint(self) -> bytes:
        raise FlashError(_t("Methode '{name}' noemt een vingerafdruk maar levert er geen.", name=self.name))

    def check_params(self, regions: Regions, data: bytes) -> bytes:
        return bytes(self.check_routine_params)

    def encode_block(self, start: int, end: int, data: bytes) -> bytes:
        return data

    def _encodes(self) -> bool:
        return getattr(type(self), "encode_block", None) is not UdsMethod.encode_block

    def declaration_problems(self) -> list[str]:
        """What is wrong with the optional attributes, before anything is sent."""
        out: list[str] = []
        cc = self.comm_control
        if cc is not None and not (isinstance(cc, (tuple, list)) and len(cc) == 2 and cc[0] in (1, 2, 3) and cc[1] in (1, 2, 3)):
            out.append(_t("Methode '{name}' beschrijft een ongeldige communicatieregeling.", name=self.name))
        if self.fingerprint_did is not None and self.fingerprint_did not in FINGERPRINT_DIDS:
            out.append(_t("Methode '{name}' wil een vingerafdruk schrijven op een plaats die daar niet voor dient. AutoCAN weigert dat.", name=self.name))
        return out

    def prepare_data(self, regions: Regions, data: bytes) -> tuple[dict[tuple[int, int], bytes], bytes, bytes]:
        """(packed data per region, check parameters, fingerprint). The owner's code runs here, before anything is sent, so a bug
        in it can never interrupt a write. Its own error text is not shown: it could hold key material."""
        packed: dict[tuple[int, int], bytes] = {}
        try:
            for s, e in regions:
                part = self.encode_block(s, e, bytes(data[s:e]))
                if not isinstance(part, (bytes, bytearray)) or not part or len(part) > 2 * MAX_IMAGE:
                    raise FlashError(_t("De methode-plug-in leverde geen geldige gegevens voor een blok."))
                packed[(s, e)] = bytes(part)
            params = bytes(self.check_params(regions, data))
            mark = bytes(self.fingerprint()) if self.fingerprint_did is not None else b""
        except FlashError:
            raise
        except Exception as e:  # noqa: BLE001 - see docstring
            raise FlashError(_t("De methode-plug-in gaf een fout ({name__}).", name__=type(e).__name__)) from None
        if self.fingerprint_did is not None and not 1 <= len(mark) <= 64:
            raise FlashError(_t("De vingerafdruk van methode '{name}' heeft een ongeldige lengte.", name=self.name))
        return packed, params, mark

    def _regions(self, which: str) -> tuple[tuple[int, int], ...]:
        regs = self.write_regions if which == "write" else (self.read_regions or ((0, self.image_size or 0),))
        if not regs or not self.image_size:
            raise FlashError(_t("Methode '{name}' beschrijft geen geheugengebieden; schrijven/lezen wordt geweigerd.", name=self.name))
        for s, e in regs:
            if not 0 <= s < e <= self.image_size:
                raise FlashError(_t("Methode '{name}' heeft een ongeldig geheugengebied.", name=self.name))
        return regs

    def _some(self, which: str, regions: Any) -> tuple[tuple[int, int], ...]:
        """`regions` when every one of them lies in what the method declares, else a refusal."""
        declared = self._regions(which)
        if regions is None:
            return declared
        regs = tuple(sorted((int(s), int(e)) for s, e in regions))
        if not regs or any(not s < e or not inside((s, e), declared) for s, e in regs) \
                or any(a[1] > b[0] for a, b in zip(regs, regs[1:])):
            raise FlashError(_t("Het gevraagde gebied valt buiten wat methode '{name}' beschrijft.", name=self.name))
        return regs

    def _addr_len(self, start: int, end: int) -> bytes:
        alen, slen = self.alfid & 0x0F, self.alfid >> 4
        return _be(self.memory_base + start, alen) + _be(end - start, slen)

    # ---- steps ----
    async def _req(self, uds: UdsLike, payload: bytes) -> bytes:
        return await uds.request(payload, timeout=self.timeout)

    async def quiet(self, uds: UdsLike, progress: ProgressFn) -> None:
        """Fault storage and normal messages off, when the method declares it. What must be undone is noted before it is sent: a
        computer whose answer got lost may still have done it."""
        self._undo: list[tuple[bytes, str]] = []
        if not self.fault_storage_off and self.comm_control is None:
            return
        progress("sessie", 0.0, "Foutopslag en gewone berichten van deze computer pauzeren")
        await self._req(uds, bytes([0x10, self.pre_session]))
        if self.fault_storage_off:
            self._undo.insert(0, (b"\x85\x01", "foutopslag"))
            await self._req(uds, b"\x85\x02")
        if self.comm_control is not None:
            how, what = self.comm_control
            self._undo.insert(0, (bytes([0x28, 0x00, what]), "gewone berichten"))
            await self._req(uds, bytes([0x28, how, what]))

    async def restore(self, uds: UdsLike) -> list[str]:
        """Undo quiet(). Returns what the computer did not confirm. Never raises an AdapterError and never changes the session: a
        half-written computer must stay in its programming session."""
        undo, self._undo = getattr(self, "_undo", []), []
        missed: list[str] = []
        for payload, what in undo:
            try:
                await self._req(uds, payload)
            except (AdapterError, OSError) as e:
                log.warning("%s herstellen niet bevestigd: %s", what, e)
                missed.append(what)
        return missed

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

    def _read_format(self) -> int:
        if self.read_data_format is not None:
            return self.read_data_format
        return 0x00 if self._encodes() else self.data_format

    async def read(self, uds: UdsLike, progress: ProgressFn | None = None, *, enter: bool = True,
                   leave: bool = True, regions: Any = None) -> bytes | None:
        """The image as read from the computer (regions not read stay 0xFF). `regions`: only these."""
        progress = progress or _noop
        regs = self._some("read", regions)
        if enter:
            await self.enter(uds, progress)
        out = bytearray(b"\xff" * int(self.image_size or 0))
        total = sum(e - s for s, e in regs)
        done = 0
        for s, e in regs:
            resp = await self._req(uds, bytes([0x35, self._read_format(), self.alfid]) + self._addr_len(s, e))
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

    async def _same(self, uds: UdsLike, data: bytes, region: tuple[int, int], progress: ProgressFn, text: str) -> bool | None:
        """Does the computer already hold data[region]? None when it refuses to read it back. Only while nothing is erased by
        this job, so this counts as the security phase."""
        s, e = region
        try:
            back = await self.read(uds, lambda _phase, f, _text: progress("beveiliging", f, text), enter=False, leave=False,
                                   regions=(region,))
        except UdsNegative as err:
            log.info("gebied %X..%X niet teruggelezen: %s", s, e, err)
            return None
        return back is not None and bytes(back[s:e]) == bytes(data[s:e])

    async def write(self, uds: UdsLike, data: bytes, progress: ProgressFn | None = None, *, regions: Any = None,
                    resume: bool = False, report: Callable[[str, int, int], None] | None = None) -> None:
        """sessie -> beveiliging -> wissen -> download -> overdracht -> controle. No reset (the job does that after the
        read-back verify). `regions`: only these; the rest of the computer must then already equal `data`, which is read and
        compared before anything is erased. `resume`: a region that already reads back equal is skipped. `report(what, start, end)`
        is told about every region that is done ("geschreven" or "overgeslagen")."""
        progress = progress or _noop
        report = report or (lambda _w, _s, _e: None)
        self._undo = []
        regs = self._some("write", regions)
        if self.erase_routine is None or self.check_routine is None:
            raise FlashError(_t("Methode '{name}' beschrijft geen wis- of controleroutine; schrijven wordt geweigerd.", name=self.name))
        if len(data) != self.image_size:
            raise FlashError(_t("Het beeld heeft niet de grootte die deze computer verwacht."))
        wrong = self.declaration_problems()
        if wrong:
            raise FlashError(wrong[0])
        packed, params, mark = await asyncio.to_thread(self.prepare_data, regs, bytes(data))
        await self.quiet(uds, progress)
        await self.enter(uds, progress)
        for r in without(self._regions("write"), regs):
            same = await self._same(uds, data, r, progress, "Vergelijken wat niet geschreven wordt")
            if same is not True:
                raise FlashError(_t("Buiten de gekozen blokken staat in de computer iets anders dan in dit beeld (of het is niet te lezen). Kies ook die blokken, of een beeld dat daar gelijk is. Er is nu niets gewist."))
        if resume:
            todo = []
            for r in regs:
                if await self._same(uds, data, r, progress, "Vergelijken wat er al goed staat"):
                    report("overgeslagen", *r)
                else:
                    todo.append(r)
            regs = tuple(todo)
        if regs and self.fingerprint_did is not None:
            await self._req(uds, b"\x2e" + _be(self.fingerprint_did, 2) + mark)
        for i, (s, e) in enumerate(regs):
            progress("wissen", i / len(regs), f"Wissen gebied {i + 1} van {len(regs)}")
            r = await self._req(uds, b"\x31\x01" + _be(self.erase_routine, 2) + self._addr_len(s, e))
            if len(r) > 4 and r[4] != 0:
                raise FlashError(_t("De computer meldt dat wissen niet gelukt is."))
        if regs:
            progress("wissen", 1.0, "Wissen klaar")
        total = sum(len(packed[r]) for r in regs)
        done = 0
        for i, (s, e) in enumerate(regs):
            progress("download", i / len(regs), f"Download aanvragen voor gebied {i + 1}")
            resp = await self._req(uds, bytes([0x34, self.data_format, self.alfid]) + self._addr_len(s, e))
            chunk = await self._transfer_size(resp)
            body = packed[(s, e)]
            pos, seq = 0, 1
            while pos < len(body):
                progress("overdracht", done / total, f"Schrijven: {done // 1024} van {total // 1024} kB")
                block = body[pos:pos + chunk]
                r = await self._req(uds, bytes([0x36, seq]) + block)
                if len(r) < 2 or r[1] != seq:
                    raise FlashError(_t("De computer bevestigde een verkeerd bloknummer."))
                pos += len(block)
                done += len(block)
                seq = (seq + 1) & 0xFF
            await self._req(uds, b"\x37")
            report("geschreven", s, e)
        if regs:
            progress("overdracht", 1.0, "Overdracht klaar")
        progress("controle", 0.0, "Controleroutine van de computer")
        r = await self._req(uds, b"\x31\x01" + _be(self.check_routine, 2) + params)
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

    def _mac_ok(self, rec: dict) -> bool:
        return self._key_path.is_file() and hmac.compare_digest(str(rec.get("mac") or ""), self._mac(rec))

    def sign(self, purpose: str, obj: dict) -> str:
        """Seal for the journal: it decides which computer and which back-up a recovery is about."""
        body = purpose + "\n" + json.dumps(obj, sort_keys=True, separators=(",", ":"))
        return hmac.new(self._key(), body.encode(), hashlib.sha256).hexdigest()

    def check(self, purpose: str, obj: dict, mac: Any) -> bool:
        if not isinstance(mac, str) or not self._key_path.is_file():      # never make a new key just to check something
            return False
        try:
            return hmac.compare_digest(mac, self.sign(purpose, obj))
        except FlashError:
            return False

    def integrity(self, backup_id: Any) -> str | None:
        """None when the file still is what AutoCAN read, else a Dutch reason. Reads and hashes the whole file again."""
        rec = self._record(backup_id)
        if rec is None:
            return "De gekozen back-up bestaat niet (meer)."
        try:
            data = (self.dir / f"{backup_id}.bin").read_bytes()
        except OSError:
            return "Het bestand van de back-up ontbreekt of is niet leesbaar."
        if sha256(data) != rec.get("sha256") or len(data) != rec.get("size"):
            return "De back-up is beschadigd (de controlesom klopt niet)."
        try:
            ok = self._mac_ok(rec)
        except FlashError as e:
            return str(e)
        return None if ok else "De back-up is niet door AutoCAN gemaakt of is achteraf veranderd (HMAC klopt niet)."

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
            rec = safe_loads((self.dir / f"{backup_id}.json").read_text(encoding="utf-8"))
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


_JOURNAL_PURPOSE = "flash-journal"


def journal_incomplete(j: dict | None) -> bool:
    """True when the computer of this journal may hold half an image."""
    return bool(j) and (j.get("unreadable") is True or j.get("dirty") is True or str(j.get("phase") or "wissen") in _ERASING)


def interrupted_flash(home: Path) -> dict | None:
    """The flash that was in progress when AutoCAN last stopped (report at start), or None. `trusted`: written by AutoCAN and not
    changed since; only then is it used to recover."""
    try:
        data = safe_loads(journal_path(home).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return {"unreadable": True, "incomplete": True, "trusted": False, "recovery": recovery_steps("wissen", None)}
    mac = data.pop("mac", None)
    data["trusted"] = FlashBackups(home).check(_JOURNAL_PURPOSE, {k: v for k, v in data.items() if k != "trusted"}, mac)
    data["incomplete"] = journal_incomplete(data)
    phase = str(data.get("phase") or "wissen")
    data["recovery"] = recovery_steps(phase if phase in _ERASING or not data["incomplete"] else "wissen", data.get("backup_id"))
    return data


def dismiss_interrupted_flash(home: Path) -> None:
    journal_path(home).unlink(missing_ok=True)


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
                 clock: Callable[[], float] = time.time, battery: Callable[[], Any] | None = None):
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
        self._cut_off = False              # this write leans on the person's word that the car stands still (engine_cut_off)
        self._erasing = False              # True from the moment the first erase may have been sent
        self._battery = battery            # async () -> volts from the adapter itself, or None when it cannot measure
        self.battery: dict | None = None   # {"v", "lowest", "low", "at"} during a transfer
        self.log_id: str | None = None
        self.notes: list[str] = []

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
        if phase == "wissen" and not self._erasing and self.battery is not None and self.battery["low"]:
            # comparing can take minutes: last moment to stop without harm; after the first erase only going on is safe
            raise FlashError(_t("De accu zakte naar {v} V voordat er iets gewist was. AutoCAN begint niet: controleer de lader.",
                                v=str(self.battery["v"]).replace(".", ",")))
        if phase == "wissen" and not self._erasing and self._cut_off:      # the person's word is minutes old by now: did anything move?
            why = self.guard.contradiction()
            if why:
                raise FlashError(why)
        if self._journal is not None and self._journal.get("phase") != phase:
            self._journal["phase"] = phase
            self._journal_note()
            self._erasing = self._erasing or phase in _ERASING
        self._emit(phase, frac, text)

    def abort(self) -> None:
        """Stop at the next block. Never mid-request; what that means for the computer is in `recovery`."""
        self._abort = True

    def status(self) -> dict:
        return {"state": self.state, "phase": self.phase, "fraction": self.fraction, "events": self.events[-50:],
                "result": self.result, "recovery": list(self.recovery), "honesty": HONESTY_NL,
                "battery": self.battery, "log": self.log_id, "notes": list(self.notes),
                "ecu": {"serial": self.ident.serial, "family": self.ident.family, "address": self.ident.address}}

    # ---- journal ----
    def _journal_write(self) -> None:
        p = journal_path(self.home)
        body = {k: v for k, v in (self._journal or {}).items() if k != "mac"}
        try:
            _write_durable(p, json.dumps({**body, "mac": self.backups.sign(_JOURNAL_PURPOSE, body)}).encode())
        except OSError as e:
            raise FlashError(_t("Het schrijfjournaal kon niet bewaard worden ({e}); AutoCAN schrijft niet.", e=e)) from e

    def _journal_note(self) -> None:
        """Update the journal. Before the first erase a failure stops the job; after it, going on is the only safe way."""
        try:
            self._journal_write()
        except FlashError:
            if not self._erasing:
                raise
            log.exception("journaal bijwerken mislukte tijdens het schrijven; het schrijven gaat door")

    def _journal_close(self) -> None:
        self._journal = None
        try:
            dismiss_interrupted_flash(self.home)
        except OSError:
            log.exception("journaal opruimen mislukte")

    def _region_done(self, what: str, start: int, end: int) -> None:
        if self._journal is None:
            return
        self._journal.setdefault("done", []).append([int(start), int(end)])
        if what == "overgeslagen":
            self._journal["skipped"] = int(self._journal.get("skipped") or 0) + 1
        self._journal_note()

    # ---- what goes along with a transfer ----
    def _battery_seen(self, volts: float) -> None:
        from ..session.guard import TUNE_MIN_BATTERY_V
        lowest = min(volts, (self.battery or {}).get("lowest", volts))
        self.battery = {"v": round(volts, 1), "lowest": round(lowest, 1), "low": volts < TUNE_MIN_BATTERY_V,
                        "min": TUNE_MIN_BATTERY_V, "at": self._clock()}

    def _open_uds(self, kind: str, extra: dict, start_v: Any) -> tuple[JobUds, JobLog]:
        i = self.ident
        joblog = JobLog(self.home, kind, {"soort": kind, "computer": f"{i.serial or 'onbekend'} op {i.address:X}",
                                          "familie": i.family, "hardware": i.hardware, "software": i.software,
                                          "methode": getattr(self.plugin, "name", "?"), "adapter": self.adapter_kind,
                                          "accu bij de start": start_v, **extra}, self._clock)
        self.log_id = joblog.id
        self.battery = None
        if isinstance(start_v, (int, float)) and not isinstance(start_v, bool):
            self._battery_seen(float(start_v))
        uds = JobUds(self._uds_factory(), joblog, battery=self._battery, on_battery=self._battery_seen)
        every = getattr(self.plugin, "keep_alive_s", None)
        if isinstance(every, (int, float)) and not isinstance(every, bool) and every > 0:
            uds.keep_alive(every)
        return uds, joblog

    async def _restore_quiet(self, uds: Any) -> None:
        """Fault storage and messages of the computer back on, whatever happened."""
        fn = getattr(self.plugin, "restore", None)
        if not callable(fn):
            return
        try:
            missed = await fn(uds)
        except Exception as e:  # noqa: BLE001 - never the text of the owner's plug-in, never a second failure
            log.error("herstellen na de overdracht gaf een fout: %s", type(e).__name__)
            missed = ["foutopslag en gewone berichten"]
        for what in missed or []:
            self.notes.append(_t("De computer bevestigde niet dat {what} weer aan staat. Dat herstelt zich als het contact een halve minuut uit is geweest.", what=_t(what)))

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
        fn = getattr(self.plugin, "declaration_problems", None)
        if callable(fn):
            out += [str(p) for p in fn()]
        return out

    # ---- named blocks ----
    def _selection(self, blocks: Any) -> Regions | None:
        """The regions of the chosen blocks; None = everything the method writes. FlashError for a block that does not exist."""
        if blocks is None:
            return None
        known = {b["id"]: b for b in blocks_of(self.plugin)}
        if not isinstance(blocks, (list, tuple)) or not blocks or any(b not in known for b in blocks):
            raise FlashError(_t("Kies een blok dat deze methode kent."))
        if not accepts(self.plugin.write, "regions") or not accepts(self.plugin.read, "regions"):
            raise FlashError(_t("Deze methode kan geen losse blokken schrijven."))
        return tuple(sorted({r for b in blocks for r in known[b]["regions"]}))

    def _block_problems(self, blocks: Any) -> list[str]:
        try:
            self._selection(blocks)
        except FlashError as e:
            return [str(e)]
        return []

    @staticmethod
    def _dry_key(image: bytes, blocks: Any) -> str:
        return sha256(image) + ("" if blocks is None else ":" + ",".join(sorted(str(b) for b in blocks)))

    def _pending_problem(self) -> str | None:
        """One journal: another computer's interrupted write is settled (or dismissed by the human) first."""
        j = interrupted_flash(self.home)
        if j is None or not j["incomplete"] or j.get("unreadable") or j.get("serial") == self.ident.serial:
            return None
        return (f"Het schrijven van een andere computer (serienummer {j.get('serial') or 'onbekend'}) is niet afgemaakt. Maak dat "
                "eerst af, of klik die melding weg als het opgelost is.")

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

    def engine_cut_off(self) -> bool:
        """Is this the engine computer that AutoCAN itself left half-written? It normally reports speed, engine speed and voltage to every
        tool, and may no longer do so. Judged here on the sealed journal, never on what a caller says."""
        j = interrupted_flash(self.home)
        if j is None or not j["trusted"] or not j["incomplete"]:
            return False
        fam, i = get_family(self.ident.family), self.ident
        engine = fam.kind == "motor" if fam is not None else i.address in ((0x18DA10F1,) if i.extended else (0x7E0,))
        return engine and bool(i.serial) and j.get("serial") == i.serial and j.get("address") == i.address and j.get("ecu_key") == i.key

    def _guard_problems(self, battery_v: Any, charger_confirmed: Any, backup_ok: bool, standstill: Any = False) -> list[str]:
        if self.guard is None:
            return ["De veiligheidscontrole (guard) ontbreekt; schrijven wordt geweigerd."]
        return list(self.guard.tune_write_problems(self._ecu_dict(), battery_v, charger_confirmed is True,
                                                   self.wired, backup_ok,
                                                   engine_cut_off=standstill is True and self.engine_cut_off()))

    def _backup_problem(self, backup_id: Any) -> str | None:
        if not backup_id:
            return "Er is geen volledige back-up van deze computer gekozen. Lees eerst een back-up."
        return self.backups.problem(backup_id, self.ident, getattr(self.plugin, "image_size", None))

    def preflight(self, image: Any, *, battery_v: Any, charger_confirmed: Any, typed_serial: Any, backup_id: Any,
                  human: Any, blocks: Any = None, standstill: Any = False) -> list[str]:
        """Every T4 condition; [] means allowed. Dutch, one sentence per problem, in checklist order. `standstill`: the person saw that
        the car stands still with the engine off; it only counts while finishing an interrupted write (engine_cut_off)."""
        out: list[str] = []
        if human is not True:
            out.append("Een motorcomputer schrijven kan alleen een mens, in de app. Agents, scripts en AI mogen dit nooit.")
        backup_problem = self._backup_problem(backup_id)
        out += self._guard_problems(battery_v, charger_confirmed, backup_problem is None, standstill)
        if backup_problem and backup_problem not in out:
            out.append(backup_problem)
        p = self._plugin_problem()
        if p:
            out.append(p)
        out += [m for m in self._method_problems() if m not in out]
        out += self._image_problems(image)
        out += self._block_problems(blocks)
        pending = self._pending_problem()
        if pending:
            out.append(pending)
        if isinstance(image, (bytes, bytearray)) and image and not (blocks is not None and not isinstance(blocks, (list, tuple))):
            at = self._dry_runs.get(self._dry_key(bytes(image), blocks))
            if at is None or self._clock() - at > DRY_RUN_MAX_AGE:
                out.append("Doe eerst een proefrun (dry-run) met precies dit beeld.")
        if not self.ident.serial:
            out.append("De computer meldt geen serienummer, dus je kunt niet bevestigen welke computer je schrijft.")
        elif not isinstance(typed_serial, str) or typed_serial.strip() != self.ident.serial:
            out.append("Typ het serienummer van de computer exact over om te bevestigen dat je deze computer wil schrijven.")
        if self.state == "bezig":
            out.append("Er loopt al een schrijfactie.")
        return out

    async def dry_run(self, image: Any, blocks: Any = None) -> dict:
        """No bus traffic at all: what a write of `image` would do. Records the image for preflight when it is fine."""
        problems = []
        p = self._plugin_problem()
        if p:
            problems.append(p)
        problems += [m for m in self._method_problems() if m not in problems]
        problems += self._image_problems(image)
        problems += self._block_problems(blocks)
        prepare = getattr(self.plugin, "prepare_data", None)
        if not problems and callable(prepare):         # the owner's own packing runs here too: no surprise at the real write
            try:
                regs_ = self._selection(blocks) or self.plugin._regions("write")
                await asyncio.to_thread(prepare, regs_, bytes(image))
            except FlashError as e:
                problems.append(str(e))
        result: dict = {"ok": False, "problems": problems, "honesty": HONESTY_NL}
        if problems:
            return result
        img = bytes(image)
        regs = list(self._selection(blocks) or getattr(self.plugin, "write_regions", ()) or ())
        chunk = 256
        count = sum((e - s + chunk - 1) // chunk for s, e in regs)
        result.update({"ok": True, "sha256": sha256(img), "size": len(img), "phases": list(PHASES),
                       "regions": [{"start": s, "end": e, "bytes": e - s} for s, e in regs],
                       "blocks_estimate": count, "method": getattr(self.plugin, "name", "?")})
        result["blocks"] = list(blocks) if blocks is not None else None
        self._dry_runs[self._dry_key(img, blocks)] = self._clock()
        return result

    # ---- reading a backup ----
    def backup_problems(self, *, battery_v: Any, charger_confirmed: Any, human: Any) -> list[str]:
        problems = []
        if human is not True:
            problems.append("Een back-up via de programmeersessie start alleen een mens, in de app.")
        problems += self._guard_problems(battery_v, charger_confirmed, True)
        p = self._plugin_problem()
        if p:
            problems.append(p)
        j = interrupted_flash(self.home)
        if j is not None and j["incomplete"] and (j.get("unreadable") or j.get("serial") == self.ident.serial):
            problems.append("Het schrijven van deze computer is niet afgemaakt: wat er nu in staat is geen goede back-up. Maak "
                            "eerst het herstel af.")
        return problems

    async def read_backup(self, *, battery_v: Any, charger_confirmed: Any, human: Any,
                          progress: Callable[[dict], None] | None = None,
                          same: Callable[[], Awaitable[None]] | None = None) -> dict:
        """Read the full image of this computer and store it as a verified backup. Same physical conditions as a write
        (it opens the programming session), except that no backup exists yet."""
        problems = self.backup_problems(battery_v=battery_v, charger_confirmed=charger_confirmed, human=human)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems      # type: ignore[attr-defined]
            raise exc
        if progress:
            self.subscribe(progress)
        self._abort, self.notes = False, []
        uds, joblog = self._open_uds("backup", {}, battery_v)
        try:
            if same is not None:
                await same()                       # else it could carry the serial number of another computer
            data = await self.plugin.read(uds, self._progress_read)
            if not data:
                raise FlashError(_t("AutoCAN kan deze computer met deze methode nog niet lezen. Heb je al een back-up als bestand, importeer die dan."))
            size = getattr(self.plugin, "image_size", None)
            if size is not None and len(data) != size:
                raise FlashError(_t("De gelezen back-up is onvolledig."))
            rec = await asyncio.to_thread(self.backups.save, self.ident, bytes(data))
            why = await asyncio.to_thread(self.backups.problem, rec["id"], self.ident, size)
            if why:
                raise FlashError(why)
            joblog.line(f"klaar: back-up {rec['id']}, {rec['size']} bytes, sha256 {rec['sha256']}")
            return {**rec, "log": joblog.id}
        except BaseException as e:
            joblog.line(f"gestopt: {type(e).__name__}")
            if not isinstance(e, asyncio.CancelledError):
                try:
                    await uds.request(b"\x10\x01", timeout=1.0)        # nothing was erased: leave the programming session
                except (AdapterError, OSError):
                    pass
            if isinstance(e, FlashError) or not isinstance(e, AdapterError):
                raise
            raise FlashError(_t("Lezen van de back-up mislukte: {e}", e=e)) from e
        finally:
            await uds.stop()
            joblog.close()

    def _progress_read(self, phase: str, frac: float, text: str) -> None:
        if self._abort:
            raise FlashAborted(_t("Afgebroken op jouw verzoek."))
        self._emit(phase, frac, text)

    # ---- writing ----
    def _units(self, regions: Regions) -> Regions:
        """The pieces a resumed write compares one by one: the declared blocks when they cover exactly these regions."""
        fine = tuple(sorted(r for b in blocks_of(self.plugin) for r in b["regions"] if inside(r, regions)))
        return fine if fine and merged(fine) == merged(regions) else regions

    async def run(self, image: Any, *, battery_v: Any, charger_confirmed: Any, typed_serial: Any, backup_id: Any,
                  human: Any, blocks: Any = None, resume: bool = False, def_id: str | None = None,
                  same: Callable[[], Awaitable[None]] | None = None, standstill: Any = False, by_hand: bool = False) -> dict:
        problems = self.preflight(image, battery_v=battery_v, charger_confirmed=charger_confirmed, standstill=standstill,
                                  typed_serial=typed_serial, backup_id=backup_id, human=human, blocks=blocks)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems      # type: ignore[attr-defined]
            raise exc
        # The guard once more, as its own call, right before anything leaves (T5: the only door for an ECM write).
        cut_off = self._cut_off = standstill is True and self.engine_cut_off()
        self.guard.check_tune_write(self._ecu_dict(), battery_v, charger_confirmed is True, self.wired, True, engine_cut_off=cut_off)
        img = bytes(image)
        chosen = self._selection(blocks)
        resume = resume is True and accepts(self.plugin.write, "resume")
        declared = tuple(getattr(self.plugin, "write_regions", ()) or ())
        units = self._units(chosen or declared) if resume else chosen
        i = self.ident
        prior = interrupted_flash(self.home)
        self.state, self._abort, self.recovery, self.result, self.events = "bezig", False, [], None, []
        self._erasing, self.notes = False, []
        self._journal = {"v": 2, "at": self._clock(), "ecu_key": i.key, "serial": i.serial, "address": i.address,
                         "family": i.family, "method": getattr(self.plugin, "name", "?"), "image_sha256": sha256(img),
                         "backup_id": backup_id, "phase": "sessie", "def": def_id,
                         "blocks": list(blocks) if blocks is not None else None, "resume": resume,
                         "ident": {"extended": i.extended, "hardware": i.hardware, "software": i.software,
                                   "supplier": i.supplier, "dids": {k: i.dids[k] for k in _JOURNAL_DIDS if k in i.dids}},
                         "regions": [list(r) for r in (units or declared)], "done": [],
                         # An earlier write was cut off: this computer is incomplete until one write finishes, also when this
                         # one stops before it has erased anything.
                         "dirty": bool(prior and prior["incomplete"])}
        try:
            self._journal_write()
        except FlashError:
            self.state, self._journal = "mislukt", None
            raise
        log.warning("tune-flash gestart: computer %s, beeld %s", self.ident.serial, sha256(img)[:12])
        uds, joblog = self._open_uds("schrijven", {"beeld": sha256(img), "back-up": backup_id, "blokken": blocks or "alles",
                                                   "vervolg": "ja" if resume else "nee",
                                                   **({"stilstand": "bevestigd door de gebruiker"} if cut_off else {}),
                                                   **({"accu": "gemeten door de gebruiker"} if by_hand else {})}, battery_v)
        self._journal["log"] = joblog.id
        extra: dict = {}
        if accepts(self.plugin.write, "report"):
            extra["report"] = self._region_done
        if units is not None:
            extra["regions"] = units
        if resume:
            extra["resume"] = True
        try:
            if same is not None:
                self._emit("sessie", 0.0, "Nakijken of dit nog dezelfde computer is")
                await same()
            await self.plugin.write(uds, img, self._progress, **extra)
            self._progress("controle", 0.5, "Terugleescontrole: beeld teruglezen")
            only = {"regions": chosen} if chosen is not None else {}
            back = await self.plugin.read(uds, self._progress_readback, enter=False, leave=False, **only)
            if back is None:
                raise FlashError(_t("Deze methode kan niet teruglezen; het resultaat is niet gecontroleerd."))
            wr = chosen or declared
            rr = tuple(getattr(self.plugin, "read_regions", ()) or ())
            regions = wr or rr or ((0, len(img)),)          # verify what was WRITTEN, not just what is read back
            if rr and any(not inside(r, rr) for r in regions):
                raise FlashError(_t("Deze methode kan een deel van wat ze schrijft niet teruglezen; het resultaat is niet volledig gecontroleerd."))
            if any(bytes(back[s:e]) != img[s:e] for s, e in regions):
                raise FlashError(_t("Terugleescontrole mislukt: wat in de computer staat is niet wat AutoCAN schreef."))
            self._progress("controle", 1.0, "Terugleescontrole klopt")
            self._progress("reset", 0.0, "Computer herstarten")
            await self._restore_quiet(uds)
            reset_ok = True
            try:
                await self.plugin.reset(uds) if hasattr(self.plugin, "reset") else await uds.request(b"\x11\x01")
            except AdapterError as e:
                reset_ok = False
                log.warning("herstart na flash antwoordde niet: %s", e)
            self._emit("reset", 1.0, "Klaar" if reset_ok else "Herstart antwoordde niet")
        except asyncio.CancelledError:
            await self._after_failure(uds)
            self._fail("afgebroken", "De schrijfactie werd onderbroken.")
            raise
        except FlashAborted as e:
            await self._after_failure(uds)
            self._fail("afgebroken", str(e))
            return self.status()
        except (AdapterError, OSError) as e:
            await self._after_failure(uds)
            self._fail("mislukt", str(e))
            return self.status()
        except Exception as e:  # noqa: BLE001 - a bug in the owner's plug-in; never its text (could hold key material)
            log.error("methode-plug-in gaf een fout: %s", type(e).__name__)
            await self._after_failure(uds)
            self._fail("mislukt", f"De methode-plug-in gaf een fout ({type(e).__name__}).")
            return self.status()
        finally:
            await uds.stop()
            joblog.line(f"einde: {self.state if self.state != 'bezig' else 'gelukt en teruggelezen'}, fase {self.phase}")
            joblog.close()
        skipped = int((self._journal or {}).get("skipped") or 0)
        self._journal_close()
        self.state = "gelukt"
        self.result = {"ok": True, "image_sha256": sha256(img), "reset_ok": reset_ok, "verified": True}
        if skipped:
            self.result["skipped"] = skipped
        if blocks is not None:
            self.result["blocks"] = list(blocks)
        if not reset_ok:
            self.recovery = recovery_steps("reset", backup_id)
        log.warning("tune-flash gelukt en teruggelezen (computer %s)", self.ident.serial)
        return self.status()

    async def _after_failure(self, uds: Any) -> None:
        """Undo what was switched off. Only a computer on which nothing was ever erased also leaves the programming session."""
        await self._restore_quiet(uds)
        if not self._erasing and self._journal is not None and not self._journal.get("dirty"):
            try:
                await uds.request(b"\x10\x01", timeout=1.0)
            except (AdapterError, OSError):
                pass

    def _progress_readback(self, phase: str, frac: float, text: str) -> None:
        self._progress("controle", 0.5 + frac / 2, "Terugleescontrole: " + text.lower())

    def _fail(self, state: str, message: str) -> None:
        phase = self.phase or "sessie"
        self.state = state
        self.result = {"ok": False, "message": message, "phase": phase}
        backup_id = self._journal.get("backup_id") if self._journal else None
        early = phase in ("sessie", "beveiliging") and not self._erasing
        dirty = bool(self._journal and self._journal.get("dirty"))
        self.recovery = recovery_steps("wissen" if early and dirty else phase, backup_id)
        if early and not dirty:
            self._journal_close()          # nothing was erased, now or before: nothing to report at the next start
        elif self._journal is not None:
            self._journal["phase"] = phase
            self._journal["failed"] = message
            if self._journal.get("resume") and phase == "controle":
                self._journal["full_next"] = True      # skipping what looked fine did not work: write everything next time
            try:
                self._journal_write()
            except FlashError:
                log.exception("journaal bijwerken na fout mislukt")
        log.error("tune-flash %s in fase %s: %s", state, phase, message)
