"""The LIN and FlexRay frames of one ASC log: one row per message, its values with the loaded LDF or FIBEX, and a line per value.

Kept in memory until the next file, so that a description loaded afterwards counts at once.
"""
from __future__ import annotations

import re
from statistics import median
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest
from . import asclines, ldf

MAX_FRAMES, MAX_ROWS, POINTS = 300_000, 2_000, 2_000
_BASE = re.compile(r"^\s*base\s+(hex|dec)\s+timestamps\s+(absolute|relative)", re.M | re.I)


def read(data: bytes) -> list[dict]:
    """Every LIN and FlexRay frame, with absolute times."""
    text = data.decode("utf-8", errors="replace")
    head = _BASE.search(text[:20_000])
    base = 10 if head and head[1].lower() == "dec" else 16
    relative = bool(head and head[2].lower() == "relative")
    now, out = 0.0, []
    for line in text.splitlines():
        if relative:
            try:
                now += float(line.split(None, 1)[0])
            except (ValueError, IndexError):
                continue
        f = asclines.parse(line, base)
        if f is None:
            continue
        if relative:
            f["t"] = now
        out.append(f)
        if len(out) > MAX_FRAMES:
            raise BadRequest(_t("In dit bestand staan te veel berichten."))
    if not out:
        raise BadRequest(_t("In dit bestand staan geen LIN- of FlexRay-berichten."))
    return out


def _damaged(f: dict) -> bool:
    """A LIN checksum that fits neither way of counting."""
    return f.get("checksum") is not None and f["checksum"] not in (ldf.checksum(f["id"], f["data"]), ldf.checksum(f["id"], f["data"], False))


def groups(frames: list[dict], dbc: Any) -> dict[tuple, list[dict]]:
    """Frames that are the same message. In a FlexRay slot the cycle decides which message it is, when a loaded file says so."""
    names: dict[tuple, str | None] = {}
    out: dict[tuple, list[dict]] = {}
    for f in frames:
        if f.get("null"):                 # an empty slot carries no values
            continue
        which = (f["kind"], f["id"], f.get("cycle"))
        if which not in names:
            got = dbc.decode(f["id"], False, f["data"], kind=f["kind"], cycle=f.get("cycle"))
            names[which] = got[0] if got else None
        out.setdefault((f["kind"], f["bus"], f["id"], f.get("channel"), names[which] or f.get("name")), []).append(f)
    return dict(sorted(out.items(), key=lambda kv: kv[0][:3] + (kv[0][3] or "", kv[0][4] or "")))


def rows(frames: list[dict], dbc: Any) -> list[dict]:
    out = []
    for n, ((kind, bus, ident, channel, name), fs) in enumerate(list(groups(frames, dbc).items())[:MAX_ROWS]):
        last = fs[-1]
        got = dbc.decode(ident, False, last["data"], kind=kind, cycle=last.get("cycle"))
        gaps = [b["t"] - a["t"] for a, b in zip(fs, fs[1:])]
        out.append({"row": n, "kind": kind, "bus": bus, "id": ident, "channel": channel, "name": name, "count": len(fs),
                    "ms": round(median(gaps) * 1000, 1) if gaps else None, "data": last["data"].hex(), "bad": sum(map(_damaged, fs)),
                    "signals": [{"name": s["name"], "text": s["text"], "graph": isinstance(s["value"], (int, float))} for s in (got[1] if got else [])]})
    return out


def line(frames: list[dict], dbc: Any, row: int, signal: str) -> dict:
    """One value over time, thinned evenly; a damaged frame gives no point."""
    found = list(groups(frames, dbc).items())
    if not 0 <= row < len(found):
        raise BadRequest(_t("Open eerst een bestand."))
    fs = [f for f in found[row][1] if not _damaged(f)]
    step, start = max(1, -(-len(fs) // POINTS)), frames[0]["t"]
    t, v, unit = [], [], ""
    for f in fs[::step]:
        got = dbc.decode(f["id"], False, f["data"], kind=f["kind"], cycle=f.get("cycle"))
        s = next((x for x in got[1] if x["name"] == signal), None) if got else None
        if s is not None and isinstance(s["value"], (int, float)):
            t.append(round(f["t"] - start, 6))
            v.append(s["value"])
            unit = s["unit"]
    return {"label": signal, "unit": unit, "t": t, "v": v, "sampled": step > 1}
