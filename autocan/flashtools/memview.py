"""Memory viewer: one address range of the identified engine or gearbox computer, read with ReadMemoryByAddress (23). Reading only.

With a method plug-in the read uses that method's session and key, under the same conditions as a back-up. Without one AutoCAN asks in
the ordinary session, with nothing unlocked: many computers refuse that, and then it says so.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Any

from ..core.model import AdapterError, NotConnected, Unsupported
from ..i18n import t as _t
from ..protocols.uds import Uds, UdsNegative, _nrc_text
from ..session.errors import BadRequest
from ..tune.manager import TuneBlocked
from ..tune.pro.ownread import kind_problem
from .buslog import JobLog, JobUds

log = logging.getLogger("autocan.flashtools.memview")

MAX_BYTES = 64 * 1024
CHUNK = 128
MAX_CHUNK = 1024
FORMATS = (0x44, 0x24, 0x14)            # size + address length: tried in this order on the first piece when no method says which
TIMEOUT = 2.0


def number(raw: Any, what: str) -> int:
    if isinstance(raw, str) and raw.strip():
        try:
            raw = int(raw.strip().replace(" ", ""), 0)
        except ValueError:
            raw = None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise BadRequest(_t("{what} moet een getal zijn, bijvoorbeeld 0x80000000 of 256.", what=what))
    return raw


def refusal(e: UdsNegative) -> str:
    if e.nrc in (0x11, 0x7F, 0x12, 0x7E):
        return _t("Deze computer laat geheugen lezen niet toe in deze sessie (antwoord {nrc}).", nrc=format(e.nrc, "02X"))
    if e.nrc in (0x33, 0x34):
        return _t("Deze computer vraagt een sleutel voor hij geheugen laat lezen. AutoCAN heeft die niet en omzeilt dat niet.")
    if e.nrc == 0x31:
        return _t("Dit adres bestaat niet in deze computer, of hij geeft het niet vrij.")
    if e.nrc == 0x22:
        return _t("De computer zegt dat de omstandigheden niet kloppen. Zet het contact aan met de motor uit.")
    return _t("De computer weigert: {why} (antwoord {nrc}).", why=_nrc_text(e.nrc), nrc=format(e.nrc, "02X"))


async def read_range(uds: Any, start: int, length: int, *, formats: tuple[int, ...] = FORMATS, chunk: int = CHUNK) -> tuple[bytes, str | None]:
    """(bytes read, None when complete, else why it stopped). A refusal of the very first piece also ends here."""
    out = bytearray()
    formats = tuple(f for f in formats if start + length <= 1 << (8 * (f & 0x0F)))
    if not formats:
        return b"", _t("Dit adres past niet in 32 bit.")
    pick = 0
    while len(out) < length:
        n = min(chunk, length - len(out))
        f = formats[pick]
        n = min(n, (1 << (8 * (f >> 4))) - 1)
        req = bytes([0x23, f]) + (start + len(out)).to_bytes(f & 0x0F, "big") + n.to_bytes(f >> 4, "big")
        try:
            r = await uds.request(req, timeout=TIMEOUT)
        except UdsNegative as e:
            if e.nrc == 0x14 and chunk > 8:                       # answer too long for this computer
                chunk //= 2
                continue
            if not out and e.nrc in (0x13, 0x31) and pick + 1 < len(formats):
                pick += 1
                continue
            return bytes(out), refusal(e)
        except NotConnected:
            raise
        except AdapterError as e:
            return bytes(out), str(e)
        if len(r) - 1 != n:
            return bytes(out), _t("De computer stuurde een blok met een onverwachte lengte.")
        out += r[1:]
    return bytes(out), None


async def read_memory(mgr: Any, body: dict) -> dict:
    """The route's work: checks, session, reading, and always back to the ordinary session."""
    start, length = number(body.get("start"), _t("Het beginadres")), number(body.get("length"), _t("Het aantal bytes"))
    if not 1 <= length <= MAX_BYTES:
        raise BadRequest(_t("Lees 1 tot {max} bytes per keer.", max=MAX_BYTES))
    if start + length > 1 << 32:
        raise BadRequest(_t("Dit adres past niet in 32 bit."))
    mgr._refuse_while_writing()
    job = mgr._flash_job()                                        # Dutch refusal when no computer was identified yet
    ident, plugin = job.ident, job.plugin
    why = kind_problem(ident)
    if why:
        raise TuneBlocked(why, problems=[why])
    battery = await mgr._refresh()
    through_method = plugin is not None and callable(getattr(plugin, "enter", None))
    if through_method:
        problems = job.backup_problems(battery_v=battery, charger_confirmed=body.get("charger_connected") is True, human=True)
    else:
        problems = mgr.ownread._send_problems()
    if problems:
        raise TuneBlocked(problems[0], problems=problems)
    mgr._refuse_while_writing()
    joblog = JobLog(mgr.home, "lezen", {"soort": "geheugen lezen", "computer": f"{ident.serial or 'onbekend'} op {ident.address:X}",
                                        "adres": f"0x{start:X}", "bytes": length})
    async with mgr._write_lock():
        uds = JobUds(Uds(mgr._adapter(), ident.address, extended=ident.extended), joblog)
        try:
            if through_method:
                await plugin.enter(uds, lambda *_a: None)
                data, stopped = await read_range(uds, start, length, formats=(int(getattr(plugin, "alfid", 0x44)),),
                                                 chunk=min(MAX_CHUNK, max(8, int(getattr(plugin, "max_read_chunk", CHUNK)))))
            else:
                data, stopped = await read_range(uds, start, length)
        except UdsNegative as e:
            data, stopped = b"", refusal(e)
        finally:
            if through_method:
                try:
                    await uds.request(b"\x10\x01", timeout=1.0)
                except (AdapterError, OSError):
                    log.info("terug naar de gewone sessie antwoordde niet")
            joblog.close()
    if not data:
        raise Unsupported(stopped or _t("De computer gaf geen gegevens."))
    return {"start": start, "requested": length, "length": len(data), "hex": data.hex(), "stopped": stopped,
            "sha256": hashlib.sha256(data).hexdigest(), "log": joblog.id}
