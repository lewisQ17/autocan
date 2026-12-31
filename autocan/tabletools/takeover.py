"""Take tables over from another file. For another software version: propose where each table sits by similarity; the
human confirms every proposal before it becomes part of a definition. Nothing here writes an image."""
from __future__ import annotations

import struct
from dataclasses import replace

from ..i18n import t as _t
from ..session.errors import BadRequest
from ..tune.model import TableDef, TableValues
from ..tune.tables import read_table, table_span

WINDOW = 0x10000          # bytes searched on both sides of the old address
MAX_TABLES = 40
MIN_SCORE = 0.6
KEEP = 80
ANCHOR = 0.1


def _fmt(t) -> str:
    return {"u8": "B", "s8": "b", "u16": "H", "s16": "h", "u32": "I", "s32": "i", "f32": "f"}[t.dtype.value]


def _nums(data: bytes, addr: int, n: int, t: TableDef) -> tuple:
    return struct.unpack_from(f"{'>' if t.big_endian else '<'}{n}{_fmt(t)}", data, addr)


def _score(want: tuple, have: tuple, spread: float) -> float:
    diff = 0.0
    for a, b in zip(want, have):
        if b != b or abs(b) == float("inf"):
            return 0.0
        diff += min(1.0, abs(a - b) / spread)
    return 1.0 - diff / len(want)


def locate(source: bytes, target: bytes, t: TableDef) -> dict:
    """Where this table of `source` most likely sits in `target`."""
    start, end = table_span(t)
    n = t.rows * t.cols
    if end > len(source):
        raise BadRequest(_t("De tabel '{name}' ligt buiten het bronbestand.", name=t.name))
    raw = source[start:end]
    want = _nums(source, start, n, t)
    spread = float(max(want) - min(want)) or float(max(abs(v) for v in want)) or 1.0
    cands: set[int] = set()
    size = t.dtype.size
    pos = target.find(raw)
    while pos >= 0 and len(cands) < KEEP:
        cands.add(pos)
        pos = target.find(raw, pos + 1)
    exact = set(cands)
    # axes usually survive a version change: where an axis moved to, the table probably moved with it
    anchored: set[int] = set()
    for ax in (t.x_axis, t.y_axis):
        if ax is None or ax.address is None or ax.count < 3:
            continue
        sig = source[ax.address:ax.address + ax.count * ax.dtype.size]
        pos = target.find(sig)
        while sig and pos >= 0 and len(anchored) < KEEP:
            a = pos + start - ax.address
            if 0 <= a <= len(target) - len(raw):
                anchored.add(a)
            pos = target.find(sig, pos + 1)
    cands |= anchored
    lo, hi = max(0, start - WINDOW), min(len(target) - len(raw), start + WINDOW)
    head = min(n, 6)
    rough = []
    for a in range(lo + (start - lo) % size, hi + 1, size):
        rough.append((_score(want[:head], _nums(target, a, head, t), spread), -abs(a - start), a))
    rough.sort(reverse=True)
    cands |= {a for _s, _d, a in rough[:KEEP]}
    if 0 <= start <= len(target) - len(raw):
        cands.add(start)
    # an axis found at the same distance is strong evidence: it outweighs a somewhat closer match elsewhere
    scored = sorted(((_score(want, _nums(target, a, n, t), spread), a) for a in cands),
                    key=lambda x: (x[0] + (ANCHOR if x[1] in anchored else 0.0), -abs(x[1] - start)), reverse=True)
    if not scored or scored[0][0] < MIN_SCORE:
        return {"table": t.name, "address": None, "score": scored[0][0] if scored else 0.0, "reason": "niet gevonden",
                "unique": False, "old_address": start}
    best, addr = scored[0]
    rank = best + (ANCHOR if addr in anchored else 0.0)
    rivals = [x for x, a in scored[1:] if x + (ANCHOR if a in anchored else 0.0) > rank - 0.02]
    return {"table": t.name, "address": addr, "old_address": start, "score": round(best, 4),
            "reason": "identiek" if addr in exact else ("assen en inhoud" if addr in anchored else "inhoud"),
            "unique": not rivals, "alternatives": [{"address": a, "score": round(x, 4)} for x, a in scored[1:4]]}


def moved(source: bytes, target: bytes, t: TableDef, address: int) -> TableDef:
    """The definition of `t` for the target file with the table at `address`. An axis stored in the image is moved along
    only when its bytes are found again (nearest to the same distance); else AutoCAN cannot know it and drops the axis."""
    start, _ = table_span(t)
    out = replace(t, address=address)
    for name in ("x_axis", "y_axis"):
        ax = getattr(t, name)
        if ax is None or ax.address is None:
            continue
        sig = source[ax.address:ax.address + ax.count * ax.dtype.size]
        guess = ax.address + address - start
        hits, pos = [], target.find(sig)
        while sig and pos >= 0 and len(hits) < 500:
            hits.append(pos)
            pos = target.find(sig, pos + 1)
        new = min(hits, key=lambda h: abs(h - guess)) if hits else None
        if new is None and 0 <= guess <= len(target) - len(sig):
            new = guess
        setattr(out, name, replace(ax, address=new) if new is not None else None)
    return out


def values_of(img, t: TableDef) -> TableValues:
    try:
        return read_table(img, t)
    except ValueError as e:
        raise BadRequest(str(e)) from None
