"""DID scanner: reads a range of UDS DIDs (0x22 only) from one ECU, politely, and reports what answered.

Read-only by construction: the only request it builds is ReadDataByIdentifier in the default session. Two sweeps: the
second re-reads what answered in the first, which shows values that change by themselves (so not configuration).
Partial results survive a cancel or a stop.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
from typing import Any, Awaitable, Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, AdapterTimeout, NoData, NotConnected, Unsupported
from ..kb import coding_giulia
from ..protocols.uds import Uds, UdsNegative
from .errors import BadRequest

log = logging.getLogger("autocan.session.didscan")

PACE_S = 0.02                   # pause between requests
BUSY_PAUSE_S = 0.25             # extra pause after "busy" (NRC 0x21)
READ_TIMEOUT = 0.3
MAX_CONSECUTIVE_MISSES = 10
SWEEP_GAP_S = 1.0
_NRC_BUSY = 0x21
_NRC_SECURITY = 0x33
SAFETY_EVERY = 200             # requests between two safety checks (speed, battery, noodstop) during a scan


def _ascii(b: bytes) -> str | None:
    """Printable text when the value looks like text, else None."""
    s = b.rstrip(b"\x00 \xff")
    if len(s) >= 3 and all(0x20 <= c < 0x7F for c in s):
        return s.decode("ascii")
    return None


def locate_proxi_candidates(dids: list[dict]) -> list[dict]:
    """DIDs whose length and content could fit the proxi, best first. Always a suggestion, never a fact."""
    out = []
    for d in dids:
        block = bytes.fromhex(d["value"])
        if len(block) < coding_giulia.HIGHEST_BYTE:
            continue
        info = coding_giulia.score_block(block)
        if not info["length_ok"]:
            continue                                  # byte 202 would not fit under the numbering the content points to
        out.append({"did": d["did"], "length": d["length"], **info})
    return sorted(out, key=lambda c: -c["score"])


class DidScanner:
    def __init__(self, adapter: Callable[[], Adapter], pace: float = PACE_S, sweep_gap: float = SWEEP_GAP_S,
                 read_timeout: float = READ_TIMEOUT):
        self._adapter = adapter
        self._pace = pace
        self._sweep_gap = sweep_gap
        self._read_timeout = read_timeout
        self._results: dict[str, dict] = {}

    def results(self, key: str) -> dict:
        res = self._results.get(key)
        if res is None:
            return {"ecu": key, "dids": [], "protected": 0, "complete": False, "stopped": None, "proxi_candidates": []}
        dids = sorted(res["found"].values(), key=lambda d: d["did"])
        return {"ecu": key, "dids": dids, "protected": res["protected"], "complete": res["complete"],
                "stopped": res["stopped"], "proxi_candidates": locate_proxi_candidates(dids)}

    @staticmethod
    def _validate(from_: Any, to: Any) -> tuple[int, int]:
        for v in (from_, to):
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 0xFFFF:
                raise BadRequest(_t("Een DID-bereik loopt van 0000 tot FFFF."))
        if from_ > to:
            raise BadRequest(_t("Het begin van het DID-bereik ligt na het einde."))
        return from_, to

    async def run(self, job: Any, ecu: dict, from_: int, to: int,
                  safety: Callable[[], Awaitable[str | None]] | None = None) -> None:
        """`safety()` returns a Dutch reason to stop (moving, low battery, noodstop) or None; checked before the first request
        and every SAFETY_EVERY requests after that."""
        start, end = self._validate(from_, to)
        tx = ecu.get("tx_id")
        if not isinstance(tx, int):
            raise Unsupported(_t("Deze module heeft geen eigen diagnose-adres; DID's scannen kan niet."))
        uds = Uds(self._adapter(), tx, ecu.get("rx_id"), bool(ecu.get("extended")), int(ecu.get("bus") or 0))
        key = str(ecu.get("key") or f"{tx:x}")
        res = self._results[key] = {"found": {}, "protected": 0, "complete": False, "stopped": None}
        total = end - start + 1
        sent = 0

        async def safe() -> bool:
            nonlocal sent
            sent += 1
            if safety is None or (sent - 1) % SAFETY_EVERY:
                return True
            reason = await safety()
            if reason:
                res["stopped"] = reason
                self._note_stop(job, res)
                return False
            return True

        job.update(0.0, f"DID's lezen: {start:04X} tot {end:04X}")
        for n, did in enumerate(range(start, end + 1)):
            if not await safe():
                return
            if not await self._sweep_one(uds, did, res, first=True):
                self._note_stop(job, res)
                return
            job.update(0.9 * (n + 1) / total, f"DID {did:04X} ({n + 1}/{total}), {len(res['found'])} gevonden")
        await asyncio.sleep(self._sweep_gap)
        answered = sorted(res["found"])
        for n, did in enumerate(answered):
            if not await safe():
                return
            if not await self._sweep_one(uds, did, res, first=False):
                self._note_stop(job, res)
                return
            job.update(0.9 + 0.1 * (n + 1) / max(1, len(answered)), f"Tweede ronde: DID {did:04X}")
        res["complete"] = True
        job.note(f"Klaar: {len(res['found'])} DID's gevonden, {res['protected']} afgeschermd.")

    @staticmethod
    def _note_stop(job: Any, res: dict) -> None:
        job.note(res["stopped"])

    async def _sweep_one(self, uds: Uds, did: int, res: dict, first: bool) -> bool:
        """Read one DID. False = stop the scan (the reason is in res["stopped"])."""
        await asyncio.sleep(self._pace)
        try:
            data = await uds.read_did(did, timeout=self._read_timeout)
        except NotConnected:
            raise
        except UdsNegative as e:
            res["misses"] = 0
            if e.nrc == _NRC_SECURITY and first:
                res["protected"] += 1
            elif e.nrc == _NRC_BUSY:
                await asyncio.sleep(BUSY_PAUSE_S)
            return True
        except (NoData, AdapterTimeout):
            res["misses"] = res.get("misses", 0) + 1
            if res["misses"] >= MAX_CONSECUTIVE_MISSES:
                res["stopped"] = (f"Gestopt: de module antwoordde {MAX_CONSECUTIVE_MISSES} keer na elkaar niet meer. "
                                  "De resultaten tot hier zijn bewaard.")
                return False
            return True
        except AdapterError as e:
            log.info("DID %04X: %s", did, e)
            return True
        res["misses"] = 0
        if first:
            res["found"][did] = {"did": did, "length": len(data), "value": data.hex(), "ascii": _ascii(data),
                                 "changed": None}
        elif did in res["found"]:
            entry = res["found"][did]
            entry["changed"] = data.hex() != entry["value"]
        return True
