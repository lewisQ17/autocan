"""Messages out of the loaded DBC files for the send list: what they contain, and signal values -> bytes through cantools."""
from __future__ import annotations

import math
from typing import Any

from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound

MAX_HITS = 200


def _messages(session: Any):
    for item in session.dbc.loaded():
        if item.get("kind"):                     # LIN, FlexRay, CANopen and boats are for reading only
            continue
        _src, db = session.dbc.database(item["name"])
        for m in getattr(db, "messages", []):
            yield item["name"], m


def search(session: Any, q: str = "") -> dict:
    """Messages whose name, hex id or signal name contains q; at most MAX_HITS."""
    q = (q or "").strip().lower()
    hexq = q[2:] if q.startswith("0x") else q
    out, more = [], False
    for db, m in _messages(session):
        if q and q not in m.name.lower() and hexq not in format(m.frame_id, "x") and not any(q in s.name.lower() for s in m.signals):
            continue
        if len(out) >= MAX_HITS:
            more = True
            break
        out.append({"db": db, "name": m.name, "id": m.frame_id, "x": bool(m.is_extended_frame), "length": m.length,
                    "signals": len(m.signals), "cycle_ms": m.cycle_time or None})
    return {"messages": out, "more": more}


def _find(session: Any, db: str, name: str):
    _src, base = session.dbc.database(db)
    m = next((x for x in getattr(base, "messages", []) if x.name == name), None)
    if m is None:
        raise NotFound(_t("Bericht '{name}' staat niet in dit DBC-bestand.", name=name))
    return m


def _limits(s: Any) -> tuple[float, float]:
    """What fits in the bits of this signal, in its own unit (a DBC minimum or maximum is only a remark and is often wrong)."""
    if s.is_float:
        return -math.inf, math.inf
    lo, hi = (-(1 << (s.length - 1)), (1 << (s.length - 1)) - 1) if s.is_signed else (0, (1 << s.length) - 1)
    a, b = lo * s.scale + s.offset, hi * s.scale + s.offset
    return (a, b) if a <= b else (b, a)


def _clean(v: float) -> float | int:
    v = round(float(v), 9)
    return int(v) if v.is_integer() and abs(v) < 1e15 else v


def describe(session: Any, db: str, name: str) -> dict:
    m = _find(session, db, name)
    sigs = []
    for s in m.signals:
        lo, hi = _limits(s)
        raw = getattr(s, "raw_initial", None)
        start = s.offset + (raw * s.scale if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0)
        sigs.append({"name": s.name, "unit": s.unit or "", "min": None if math.isinf(lo) else _clean(lo), "max": None if math.isinf(hi) else _clean(hi),
                     "step": _clean(abs(s.scale)) if not s.is_float else None, "start_bit": s.start, "length": s.length,
                     "byte_order": s.byte_order, "initial": _clean(start), "mux": bool(s.is_multiplexer), "mux_ids": s.multiplexer_ids,
                     "mux_signal": s.multiplexer_signal,
                     "choices": [{"value": int(k), "text": str(v)} for k, v in sorted(s.choices.items())][:300] if s.choices else None})
    return {"db": db, "name": m.name, "id": m.frame_id, "x": bool(m.is_extended_frame), "length": m.length,
            "cycle_ms": m.cycle_time or None, "comment": (m.comment or "")[:300], "signals": sigs}


def encode(session: Any, dbc: dict) -> tuple[int, bool, bytes]:
    """(id, 29-bit, data). A signal that is not given gets raw value 0; a value that does not fit is refused, never cut off."""
    m = _find(session, dbc["db"], dbc["message"])
    given = dbc.get("signals") or {}
    known = {s.name: s for s in m.signals}
    vals: dict[str, float] = {}
    for name, v in given.items():
        s = known.get(name)
        if s is None:
            raise BadRequest(_t("Signaal '{name}' hoort niet bij dit bericht.", name=str(name)[:60]))
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise BadRequest(_t("De waarde van {name} moet een getal zijn.", name=name))
        lo, hi = _limits(s)
        slack = abs(s.scale) / 2 if not s.is_float else 0
        if not lo - slack <= v <= hi + slack:
            raise BadRequest(_t("{name} past niet: kies een waarde van {lo} tot {hi}.", name=name, lo=_clean(lo), hi=_clean(hi)))
        vals[name] = v
    full = {n: vals.get(n, s.offset) for n, s in known.items()}
    try:
        data = m.encode(full, scaling=True, padding=False, strict=False)
    except Exception as e:  # noqa: BLE001 - cantools raises many types; all of them mean "these values do not fit this message"
        raise BadRequest(_t("Dit bericht kan niet gemaakt worden met deze waarden: {e}", e=str(e)[:200])) from e
    return m.frame_id, bool(m.is_extended_frame), bytes(data)
