"""Read-only search for the proxi block on the body computer. Only ever sends ReadDataByIdentifier (0x22): it cannot change anything.

Honest limits: whether a block is the proxi can only be suggested from its length and content, never proven. A candidate
is called "confident" only when it is unique at the top and did not change between two reads. Confident still does not
mean fact: nothing is written until a human confirmed the block.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Callable

from ..core.model import AdapterError, AdapterTimeout, NoData, NotConnected
from ..kb import coding_giulia as cat
from ..protocols.uds import Uds, UdsNegative
from ..session.errors import BadRequest
from . import proxi as px

log = logging.getLogger("autocan.functions.finder")

PACE_S = 0.02
READ_TIMEOUT = 0.3
BUSY_PAUSE_S = 0.25
MAX_MISSES = 10
_NRC_BUSY = 0x21
DEFAULT_FROM = 0x0100
DEFAULT_TO = 0xEFFF
# Looked at first, then the rest in order. 0x2023 holds a block with the same head (number, tool name, date) on the body computer of other cars of
# the same group (https://github.com/prototux/PSA-RE, diag/FIAT, Apache-2.0). Not proven on this car: what stands there is judged like any other place.
LIKELY_FIRST = (0x2023,)
BODY_RE = re.compile(r"\bBCM\b|\bBODY\b|BODYCOMPUTER|BODY COMPUTER|CARROSSERIE|\bNBC\b|\bCBC\b")


def _tokens(text: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", str(text or "").upper()).strip()


def is_body_ecu(ecu: dict) -> bool:
    """A body computer by the module's own name (F197) or its display name."""
    if not isinstance(ecu, dict):
        return False
    names = [item.get("value") for item in ecu.get("identification") or [] if isinstance(item, dict) and item.get("did") == 0xF197]
    return bool(BODY_RE.search(_tokens(" ".join(str(n) for n in names if n) + " " + str(ecu.get("name") or ""))))


def pick_body_ecu(ecus: list[dict], guard: Any) -> dict | None:
    """The first body computer the Guard also accepts for coding, or None. Never another module."""
    for ecu in ecus or []:
        if not is_body_ecu(ecu):
            continue
        try:
            guard.check_module_allowed(ecu)
        except AdapterError:
            continue
        return ecu
    return None


def assess(did: int, data: bytes) -> dict | None:
    """Why this block might be the proxi. None when it cannot be one (too short)."""
    if len(data) < cat.HIGHEST_BYTE:
        return None
    info = cat.score_block(data)
    if not info["length_ok"]:
        return None
    binfo = px.resolve_index_base(data)
    anchor = binfo["base"] is not None and "output_sit" in (binfo["method"] or "")
    conflict = bool(binfo["conflict"])
    reasons = [*info["evidence"]]
    for line in binfo["evidence"]:
        if line not in reasons:
            reasons.append(line)
    tier = 0
    if conflict:
        tier = 0
    elif anchor:
        tier = 2
    elif info["index_base"] is not None and info["score"] >= 3:
        tier = 1
    return {"did": did, "length": len(data), "hex": data.hex(), "anchor": anchor, "base": binfo["base"],
            "base_method": binfo["method"], "conflict": conflict, "score": info["score"], "tier": tier, "reasons_nl": reasons,
            "stable": None, "confident": False}


class BlockFinder:
    def __init__(self, adapter: Callable[[], Any], pace: float = PACE_S, read_timeout: float = READ_TIMEOUT):
        self._adapter = adapter
        self._pace = pace
        self._read_timeout = read_timeout

    @staticmethod
    def validate_range(lo: Any, hi: Any) -> tuple[int, int]:
        for v in (lo, hi):
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 0xFFFF:
                raise BadRequest("Een DID-bereik loopt van 0000 tot FFFF.")
        if lo > hi:
            raise BadRequest("Het begin van het DID-bereik ligt na het einde.")
        return lo, hi

    async def _read(self, uds: Uds, did: int, state: dict) -> bytes | None:
        """None = no usable answer. Sets state["stopped"] when the module stopped answering."""
        await asyncio.sleep(self._pace)
        try:
            data = await uds.read_did(did, timeout=self._read_timeout)
        except NotConnected:
            raise
        except UdsNegative as e:
            state["misses"] = 0
            if e.nrc == _NRC_BUSY:
                await asyncio.sleep(BUSY_PAUSE_S)
            return None
        except (NoData, AdapterTimeout):
            state["misses"] += 1
            if state["misses"] >= MAX_MISSES:
                state["stopped"] = (f"Gestopt: de module antwoordde {MAX_MISSES} keer na elkaar niet meer. "
                                    "De resultaten tot hier zijn bewaard.")
            return None
        except AdapterError as e:
            log.info("DID %04X: %s", did, e)
            return None
        state["misses"] = 0
        return data

    async def run(self, job: Any, ecu: dict, lo: int = DEFAULT_FROM, hi: int = DEFAULT_TO, stop_on_strong: bool = True) -> dict:
        """Sweep lo..hi on this one module. Stops early on a block with the OUTPUT-SIT anchor unless `stop_on_strong` is False."""
        start, end = self.validate_range(lo, hi)
        tx = ecu.get("tx_id")
        if not isinstance(tx, int):
            raise BadRequest("Deze module heeft geen eigen diagnose-adres.")
        uds = Uds(self._adapter(), tx, ecu.get("rx_id"), bool(ecu.get("extended")), int(ecu.get("bus") or 0))
        state: dict = {"misses": 0, "stopped": None}
        total = end - start + 1
        found: list[dict] = []
        checked = 0
        job.update(0.0, "De carrosseriecomputer doorzoeken (alleen lezen)")
        order = [d for d in LIKELY_FIRST if start <= d <= end]
        for n, did in enumerate([*order, *(d for d in range(start, end + 1) if d not in order)]):
            data = await self._read(uds, did, state)
            checked = n + 1
            if state["stopped"]:
                job.note(state["stopped"])
                break
            if data is not None:
                c = assess(did, data)
                if c is not None:
                    found.append(c)
                    if stop_on_strong and c["tier"] == 2:
                        job.note(f"Mogelijk blok gevonden op {did:04X}: de vaste tekst OUTPUT-SIT staat erin.")
                        break
            job.update(0.85 * checked / total, f"Plaats {did:04X} ({checked}/{total}), {len(found)} mogelijke blokken")
        # second look: a configuration block must not change by itself
        job.update(0.9, "Mogelijke blokken nog eens lezen om te zien of ze stil blijven staan")
        for c in found:
            data = await self._read(uds, c["did"], state)
            c["stable"] = data is not None and data.hex() == c["hex"]
            if not c["stable"]:
                c["reasons_nl"].append("Bij een tweede keer lezen was dit blok anders of gaf het geen antwoord: dat past niet bij een instellingsblok.")
            else:
                c["reasons_nl"].append("Bij een tweede keer lezen was het blok precies hetzelfde.")
        found.sort(key=lambda x: (-x["tier"], -x["score"], x["did"]))
        best = found[0] if found else None
        confident = bool(best and best["tier"] >= 1 and best["stable"] and
                         not any(o is not best and o["tier"] == best["tier"] for o in found))
        if confident:
            best["confident"] = True
        return {"ecu": str(ecu.get("key")), "ecu_name": ecu.get("name"), "tx_id": tx, "candidates": found, "best": best if confident else None,
                "confident": confident, "checked": checked, "total": total, "stopped": state["stopped"]}
