"""Registration and reports for the ported checksum plug-ins (docs/V4.md; pro round, area "checksums").

`register_all()` adds every plug-in of checksum_vwflash and checksum_motronic to tune/checksum.py's registry (idempotent;
it never replaces a plug-in with the same name, so "sim" and "none" and user plug-ins stay). No edit to checksum.py was
needed. MED17/EDC17 is report-only (checksum_medc17.analyse) and is never registered.
Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

import logging
import threading

from .. import checksum as ck
from . import checksum_medc17, checksum_motronic, checksum_vwflash
from .checksum_families import coverage

log = logging.getLogger(__name__)

PLUGINS: tuple = tuple(checksum_vwflash.PLUGINS) + tuple(checksum_motronic.PLUGINS)
REPORT_ONLY = {"medc17_rapport": checksum_medc17.analyse}
_LOCK = threading.Lock()


def register_all() -> list[str]:
    """Register the ported plug-ins; returns the names that are ours in the registry (sorted)."""
    with _LOCK:
        for p in PLUGINS:
            cur = ck.get(p.name)
            if cur is p:
                continue
            if cur is not None:
                log.warning("tune: checksum-plug-in '%s' bestaat al (andere bron); niet vervangen", p.name)
                continue
            try:
                ck.register(p)
            except ck.ChecksumError as e:      # raced or invalid: never crash start-up
                log.warning("tune: checksum-plug-in '%s' niet geregistreerd: %s", p.name, e)
        return sorted(p.name for p in PLUGINS if ck.get(p.name) is p)


class BuiltinReport:
    """A plug-in from tune/checksum.py's own registry (the simulator's "sim", or a user plug-in) seen through the same
    report/fix/output_spans interface as the ported plug-ins, so report, fix and the checksum_fix request agree."""

    def __init__(self, p):
        self._p = p
        self.name = p.name
        self.families = tuple(p.families)
        self.verifies = bool(getattr(p, "verifies", True))
        self.description_nl = getattr(p, "description_nl", "")

    def verify(self, data: bytes) -> bool:
        return bool(self._p.verify(bytes(data)))

    def fix(self, data: bytes) -> bytes:
        return self._p.fix(bytes(data))

    def output_spans(self, size: int) -> list[tuple[int, int]]:
        fn = getattr(self._p, "output_spans", None)
        if callable(fn):
            return [(int(a), int(b)) for a, b in fn(size)]
        return [(at, at + 4) for _s, _e, at in (r.resolve(size) for r in getattr(self._p, "regions", ()))]

    def report(self, data: bytes) -> dict:
        checks = []
        regions = getattr(self._p, "regions", ())
        if regions:
            try:
                for r, (stored, comp) in zip(regions, ck.crc32_regions(bytes(data), tuple(regions))):
                    start, end, at = r.resolve(len(data))
                    checks.append({"name": f"CRC32 0x{start:X}-0x{end:X}", "at": at, "stored": f"{stored:08X}",
                                   "computed": f"{comp:08X}", "ok": stored == comp})
            except ck.ChecksumError as e:
                return {"plugin": self.name, "ok": False, "checks": [], "text": str(e)}
        try:
            ok = self.verify(data)
        except Exception as e:  # noqa: BLE001 - a user plug-in must never crash the caller
            return {"plugin": self.name, "ok": False, "checks": checks, "text": f"De plug-in faalde: {e}"}
        return {"plugin": self.name, "ok": ok, "checks": checks, "can_fix": self.verifies,
                "text": "Checksum klopt." if ok else "Checksum klopt niet: corrigeer hem vóór het schrijven."}


def plugin_by_name(name: str):
    """A ported plug-in, else a plug-in of tune/checksum.py's registry ("sim", user plug-ins). Never "none" and never a
    plug-in that does not verify: those cannot report or fix anything."""
    for p in PLUGINS:
        if p.name == name:
            return p
    found = ck.get(name) if isinstance(name, str) and name != "none" else None
    if found is None or not getattr(found, "verifies", True):
        return None
    return found if hasattr(found, "report") else BuiltinReport(found)


def listing() -> dict:
    return {"plugins": [{"name": p.name, "families": list(p.families), "description": p.description_nl,
                         "source": p.source, "licence": p.licence, "registered": ck.get(p.name) is p,
                         "can_fix": True} for p in PLUGINS]
            + [{"name": "medc17_rapport", "families": ["bosch_med17", "bosch_edc17"],
                "description": checksum_medc17.TEXT_NL, "source": checksum_medc17.SOURCE,
                "licence": checksum_medc17.LICENCE, "registered": False, "can_fix": False}],
            "coverage": coverage()}


def report(data: bytes, family: str | None = None, plugin: str | None = None) -> dict:
    """Detailed read-only report. `plugin` (a name) wins over `family`. Unknown = an honest 'none' answer."""
    if plugin in REPORT_ONLY:
        return REPORT_ONLY[plugin](data)
    p = plugin_by_name(plugin) if plugin else None
    if p is None and plugin:
        return {"plugin": plugin, "ok": False, "checks": [], "text": "Onbekende checksum-plug-in."}
    if p is None and family in ("bosch_med17", "bosch_edc17"):
        return checksum_medc17.analyse(data)
    if p is None:
        found = ck.for_family(family)
        if found is not None and hasattr(found, "report"):
            p = found
        elif found is not None and getattr(found, "verifies", True):
            p = BuiltinReport(found)
        elif found is not None:
            st = ck.status(data, family)
            return {"plugin": st["plugin"], "ok": st["ok"], "checks": [], "text": st["text"]}
    if p is None:
        none = ck.get("none")
        return {"plugin": "none", "ok": False, "checks": [],
                "text": getattr(none, "description_nl", "Geen checksum-plug-in voor deze familie.")}
    return p.report(data)
