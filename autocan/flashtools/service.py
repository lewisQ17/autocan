"""Back-ups, recovery after an interruption, and turning a file into an image for the identified computer (docs/V8.md, flashtools).

Nothing here writes to a computer. "Terugzetten" and "Verdergaan" only choose the image and, for a recovery, which computer it is
about; the ordinary dry run, checklist and typed serial number of tune/manager.py do the rest.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from ..core.model import AdapterError, Blocked, NotConnected
from ..i18n import t as _t
from ..protocols.uds import Uds, UdsNegative
from ..session.errors import BadRequest, NotFound
from ..tune import checksum as ck
from ..tune.flash import MAX_IMAGE, FlashBackups, blocks_of, interrupted_flash, merged, sha256
from ..tune.ident import identify
from ..tune.manager import TuneBlocked, image_json
from ..tune.model import EcuIdent
from ..tune.pro import formats as fm

log = logging.getLogger("autocan.flashtools")

_BLANK = re.compile(r"(?:FF)+|(?:00)+")
_SAME = {"F18C": "serienummer", "F191": "hardwarenummer", "F192": "hardwarenummer van de leverancier"}


def saved_ident(j: dict) -> EcuIdent:
    """The computer as it was identified before the interrupted write (from the sealed journal)."""
    i = j.get("ident") if isinstance(j.get("ident"), dict) else {}
    dids = i.get("dids") if isinstance(i.get("dids"), dict) else {}
    return EcuIdent(address=int(j["address"]), extended=bool(i.get("extended")), dids=dict(dids), hardware=i.get("hardware"),
                    software=i.get("software"), serial=j.get("serial"), supplier=i.get("supplier"), family=j.get("family"),
                    family_confidence="hoog")


def other_computer(live: EcuIdent, saved: EcuIdent) -> str | None:
    """What the computer now says about itself that contradicts the interrupted write. A half-written computer often answers less;
    silence is not a contradiction, another number is."""
    for did, what in _SAME.items():
        now, then = live.dids.get(did), saved.dids.get(did)
        if now and then and now != then and not _BLANK.fullmatch(now):
            return what
    return None


def _another(what: str) -> Blocked:
    return Blocked(_t("Op dit adres antwoordt een andere computer ({what} verschilt). AutoCAN schrijft er niets naar.", what=_t(what)))


async def ask_half_written(ad: Any, saved: EcuIdent) -> EcuIdent | None:
    """Who answers at the address of an interrupted write (None = it answers, but no longer says). Another computer is refused.
    The caller holds the write lock."""
    try:
        live = await identify(lambda a: Uds(ad, a, extended=saved.extended), saved.address)
    except NotConnected:
        raise
    except AdapterError:
        try:
            await Uds(ad, saved.address, extended=saved.extended).tester_present()
        except UdsNegative:
            pass                                           # it answers: that is what this question is for
        except NotConnected:
            raise
        except AdapterError:
            raise Blocked(_t("De computer antwoordt niet. Zet het contact aan, controleer de kabel en probeer opnieuw.")) from None
        return None
    what = other_computer(live, saved)
    if what:
        raise _another(what)
    return live


async def still_the_same(ad: Any, known: EcuIdent, recovering: bool) -> None:
    """Right before a read or write starts: is the computer on the cable the one the human confirmed? The cable or the unit on the
    bench may have been changed since it was identified. The caller holds the write lock."""
    if recovering:
        await ask_half_written(ad, known)
        return
    try:
        live = await identify(lambda a: Uds(ad, a, extended=known.extended), known.address)
    except NotConnected:
        raise
    except AdapterError:
        raise Blocked(_t("De computer antwoordt niet. Zet het contact aan, controleer de kabel en probeer opnieuw.")) from None
    for now, then, what in ((live.serial, known.serial, "serienummer"), (live.hardware, known.hardware, "hardwarenummer"),
                            (live.software, known.software, "softwarenummer")):
        if now != then:
            raise _another(what)


class FlashTools:
    def __init__(self, session: Any, mgr: Any):
        self.session = session
        self.mgr = mgr

    @property
    def store(self) -> FlashBackups:
        return FlashBackups(self.mgr.home)

    # ---- overview ----
    def status(self) -> dict:
        m = self.mgr
        plugin = m._plugin_for(m.ident) if m.ident is not None else None
        return {"method": getattr(plugin, "name", None), "blocks": [{"id": b["id"], "name": b["name"],
                "bytes": sum(e - s for s, e in b["regions"])} for b in blocks_of(plugin)] if plugin is not None else [],
                "address": m.ident.address if m.ident is not None else None,
                "backup_job": m.backup_status(), "recovery": self.recovery()}

    # ---- back-ups ----
    async def backups(self) -> dict:
        def read() -> list[dict]:
            out = []
            for rec in sorted(self.store.list(), key=lambda r: r.get("created") or 0, reverse=True):
                why = self.store.integrity(rec["id"])
                out.append({**{k: rec.get(k) for k in ("id", "serial", "hardware", "software", "family", "size", "sha256",
                                                       "created")}, "ok": why is None, "why": why})
            return out
        items = await asyncio.to_thread(read)
        me = self.mgr.ident
        for i in items:
            i["this"] = bool(me is not None and me.serial and i["serial"] == me.serial)
        return {"items": items}

    async def backup_file(self, backup_id: Any) -> tuple[str, bytes]:
        why = await asyncio.to_thread(self.store.integrity, backup_id)
        if why:
            raise NotFound(why) if "bestaat niet" in why else Blocked(why)
        return f"autocan-backup-{backup_id}.bin", await asyncio.to_thread(self.store.load, backup_id)

    async def restore(self, backup_id: Any) -> dict:
        """The back-up as the image to write next. The dry run and the checklist follow in the ordinary way."""
        m = self.mgr
        m._refuse_while_writing()
        job = m._flash_job()
        why = await asyncio.to_thread(job.backups.problem, backup_id, job.ident, getattr(job.plugin, "image_size", None))
        if why:
            raise TuneBlocked(why, problems=[why])
        img = await asyncio.to_thread(m.backup_image, job, backup_id)
        if img.ecu_key != job.ident.key:
            raise Blocked(_t("Dit beeld hoort bij een andere ECU."))
        return {"image": image_json(img), "backup": backup_id}

    # ---- recovery ----
    def recovery(self) -> dict | None:
        """What the write screen offers after an interrupted write; None when there is nothing to recover."""
        j = interrupted_flash(self.mgr.home)
        if j is None or not j["incomplete"]:
            return None
        if not j["trusted"]:
            return {"trusted": False, "serial": None, "options": [], "active": None,
                    "text": _t("Het logboek van deze schrijfactie is beschadigd of veranderd. AutoCAN weet niet zeker om welke computer het gaat en kan niet automatisch verdergaan. Herken de computer en zet je back-up terug.")}
        options = []
        if self.mgr.store.verify(str(j.get("image_sha256") or "")):
            options.append("continue")
        if self.store.problem(j.get("backup_id"), saved_ident(j)) is None:
            options.append("backup")
        done, regions = j.get("done") or [], j.get("regions") or []
        total = sum(e - s for s, e in regions)
        return {"trusted": True, "serial": j.get("serial"), "at": j.get("at"), "phase": j.get("phase"), "options": options,
                "method": j.get("method"), "backup": j.get("backup_id"), "image": j.get("image_sha256"),
                "done_bytes": sum(e - s for s, e in merged(done)), "total_bytes": total, "failed": j.get("failed"),
                "log": j.get("log"), "active": (self.mgr.recovering() or {}).get("action"), "text": None}

    async def recover(self, body: dict) -> dict:
        """The human confirmed the serial number: from now on the write screen is about that computer and that image."""
        m = self.mgr
        m._refuse_while_writing()
        info = self.recovery()
        if info is None:
            raise BadRequest(_t("Er is geen onderbroken schrijfactie om te herstellen."))
        action = body.get("action")
        if not info["trusted"] or action not in info["options"]:
            raise Blocked(info["text"] or _t("Dit herstel kan niet: het beeld of de back-up van deze schrijfactie is er niet meer, of klopt niet."))
        typed = body.get("serial")
        if not isinstance(typed, str) or typed.strip() != info["serial"]:
            raise Blocked(_t("Typ het serienummer over van de computer waarvan het schrijven onderbroken werd."))
        j = interrupted_flash(m.home) or {}
        saved = saved_ident(j)
        note = await self._same_computer(saved)
        if m._job is None or m.ident is None or m.ident.key != saved.key:
            m._job, m._job_key = None, None
            m._view = {"dry_run": False, "dry_run_done_for": None, "dry_result": None, "image": None}
        m.ident = saved
        job = m._flash_job()
        if job.plugin is None:
            raise Blocked(_t("De methode-plug-in waarmee geschreven werd ({name}) is niet geladen. Zet je eigen plug-ins aan en probeer opnieuw.", name=j.get("method")))
        if action == "backup":
            why = await asyncio.to_thread(job.backups.problem, j["backup_id"], saved, getattr(job.plugin, "image_size", None))
            if why:
                raise TuneBlocked(why, problems=[why])
            image = (await asyncio.to_thread(m.backup_image, job, j["backup_id"])).id
        else:
            image = str(j["image_sha256"])
        m._recovery = {"key": saved.key, "action": action, "image": image, "backup_id": j["backup_id"]}
        log.warning("herstel van computer %s gestart door de mens: %s", saved.serial, action)
        return {"image": image, "def": j.get("def") if action == "continue" else None,
                "blocks": j.get("blocks") if action == "continue" else None, "note": note, "recovery": self.recovery()}

    async def _same_computer(self, saved: EcuIdent) -> str | None:
        """Ask the computer who it is. A contradiction refuses; a computer that no longer says is allowed on the human's word."""
        m = self.mgr
        async with m._write_lock():
            live = await ask_half_written(m._adapter(), saved)
        if live is None or not live.serial:
            return _t("De computer noemt zijn serienummer niet, wat na een onderbreking normaal is. AutoCAN gaat af op het nummer dat jij bevestigde.")
        return None

    # ---- a file as the image to write ----
    async def image_from_file(self, data: bytes, name: str) -> dict:
        """A file for the identified computer. What the file does not contain is taken from the computer's own back-up, never filled
        with a made-up value; what does not fit the computer's memory is refused."""
        m = self.mgr
        m._refuse_while_writing()
        job = m._flash_job()
        size = getattr(job.plugin, "image_size", None)
        if job.plugin is None or not size:
            raise Blocked(_t("Er is geen methode voor deze computer, dus AutoCAN weet niet waar dit bestand thuishoort."))
        backup_id = m._backup_id(job)
        if backup_id is None:
            raise Blocked(_t("Lees eerst een back-up van deze computer."))

        def build() -> tuple[bytes, dict]:
            base = job.backups.load(backup_id)
            m.backup_image(job, backup_id)                 # the stock reference exists before another image is tied to this computer
            fmt = fm.sniff_image_format(data, name)
            if fmt == "bin":
                if len(data) != size:
                    raise fm.FormatError(_t("Dit bestand is {n} bytes; deze computer verwacht {size} bytes.", n=len(data), size=size))
                return bytes(data), {"format": fmt, "notes": [], "from_backup": 0}
            seg = fm.parse_records(data, name)
            missing = fm.incomplete(seg)
            if missing:
                raise fm.FormatError(missing)
            start = int(getattr(job.plugin, "memory_base", 0) or 0)
            if seg.low < start or seg.high > start + size:
                raise fm.FormatError(_t("De adressen in dit bestand (0x{lo} tot 0x{hi}) vallen buiten het geheugen van deze computer.", lo=format(seg.low, "X"), hi=format(seg.high, "X")))
            piece, info = fm.to_image(seg)                 # refuses overlapping, contradicting records
            off = seg.low - start
            out = bytearray(base)
            out[off:off + len(piece)] = piece
            for s, n in info["all_gaps"]:
                out[off + s:off + s + n] = base[off + s:off + s + n]
            return bytes(out), {"format": fmt, "notes": list(seg.notes), "from_backup": size - len(piece) + info["filled_bytes"]}

        try:
            image, info = await asyncio.to_thread(build)
        except fm.FormatError as e:
            raise BadRequest(str(e)) from None
        if len(image) > MAX_IMAGE:
            raise BadRequest(_t("Het bestand is te groot."))
        img = await asyncio.to_thread(m.import_image, image, name[:120], attach_ident=True)
        if img.get("ecu_key") != job.ident.key:
            raise Blocked(_t("Dit beeld hoort bij een andere ECU."))
        stock = await asyncio.to_thread(job.backups.load, backup_id)
        touched = [b["name"] for b in blocks_of(job.plugin) if any(image[s:e] != stock[s:e] for s, e in b["regions"])]
        return {"image": img, **info, "same_as_backup": sha256(image) == sha256(stock), "blocks_changed": touched,
                "checksum": ck.status(image, job.ident.family)}
