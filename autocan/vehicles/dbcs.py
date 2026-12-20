"""Bundled opendbc DBC files (MIT, https://github.com/commaai/opendbc): catalogue, text access, id fingerprint.

`fingerprint(seen_ids)` only compares the set of CAN ids seen on the bus with the ids each DBC defines. It says "these
ids exist in that file", not that the signal scalings are right: opendbc itself marks some scalings "estimated" (e.g. FCA
Giorgio, docs/research/datasources.md section 2). The automatic decoder (DECODE) may use it to pick a DBC.
"""
from __future__ import annotations

import gzip
import json
import logging
from pathlib import Path
from typing import Iterable

log = logging.getLogger("autocan.vehicles.dbcs")

DATA = Path(__file__).resolve().parent / "data" / "opendbc"
MIN_IDS = 5                     # fewer overlapping ids than this is a coincidence, not a match
MIN_SHARE = 0.25                # share of the seen (non-diagnostic) ids that the DBC knows
_index: dict | None = None


def _load_index() -> dict:
    global _index
    if _index is None:
        try:
            _index = json.loads((DATA / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log.error("opendbc-index niet leesbaar: %s", e)
            return {"files": {}}
    return _index


def catalog() -> list[dict]:
    idx = _load_index()
    return [{"name": n, "messages": f["messages"], "source": "opendbc (MIT)"} for n, f in sorted(idx["files"].items())]


def read_text(name: str) -> str | None:
    """DBC text of a bundled file (name with or without .gz), or None."""
    base = Path(name).name.removesuffix(".gz")
    if base not in _load_index()["files"]:
        return None
    try:
        with gzip.open(DATA / (base + ".gz"), "rt", encoding="latin-1") as fh:
            return fh.read()
    except OSError as e:
        log.error("DBC %s niet leesbaar: %s", base, e)
        return None


def _is_diag(i: int) -> bool:
    return 0x700 <= i <= 0x7FF or 0x18DA0000 <= i <= 0x18DBFFFF


def fingerprint(seen_ids: Iterable[int], top: int = 3) -> list[dict]:
    """Best DBC candidates for a set of seen ids: `[{name, match, ids_matched, ids_seen}]`, best first, only real matches."""
    seen = {int(i) & 0x1FFFFFFF for i in seen_ids if not _is_diag(int(i) & 0x1FFFFFFF)}
    if not seen:
        return []
    out = []
    for name, f in _load_index()["files"].items():
        hit = len(seen & set(f["ids"]))
        if hit >= MIN_IDS and hit / len(seen) >= MIN_SHARE:
            out.append({"name": name, "match": round(hit / len(seen), 3), "ids_matched": hit, "ids_seen": len(seen)})
    out.sort(key=lambda r: (-r["match"], -r["ids_matched"], r["name"]))
    return out[:top]
