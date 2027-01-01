"""Questions about an indexed recording (analyse/index.py): the id table, the values at a moment, graphs, compare and the
search over all bit ranges. Every time in and out is in seconds since the start of the recording. Pure reading.
"""
from __future__ import annotations

import re
import struct
from itertools import islice
from typing import Any

from ..decode.bits import byte_bit, make_run, swapped, to_signed
from ..i18n import t as _t
from ..session import recorder
from ..session.dbcman import j1939_gap
from ..session.errors import BadRequest
from ..v9.files.align import onto
from .index import TX, Index, Track

SCAN_MAX = 2_000_000            # frames one graph reads; more than that is sampled evenly
SAMPLE = 600                    # payloads per id in a search
SAMPLE_EQUALS = 5000
MAX_HITS = 100
MAX_SERIES = 8
FORMULA_MAX = 200_000           # measurements per signal a formula or a plot of two signals reads
XY_POINTS = 4000
XY_ROWS = 12
SPARK = 40
VALUE_LIST = 8


def _name(dbc: Any, e: dict) -> str | None:
    return dbc.message_name(e["id"], e["x"]) if dbc is not None else None


def _rate(idx: Index, e: dict) -> float | None:
    if idx.meta["no_times"] or e["count"] < 2 or e["last"] <= e["first"]:
        return None
    return round((e["count"] - 1) / (e["last"] - e["first"]), 2)


def _head(idx: Index, e: dict, dbc: Any) -> dict:
    return {"bus": e["bus"], "id": e["id"], "x": e["x"], "msg": _name(dbc, e), "fd": e["fd"]}


def _matching(idx: Index, dbc: Any, q: str) -> list[int]:
    """Numbers of the ids whose hex id or message name holds q."""
    q = q.strip().lower()
    return [n for n, e in enumerate(idx.ids)
            if not q or q in (f"{e['id']:08x}" if e["x"] else f"{e['id']:03x}") or q in (_name(dbc, e) or "").lower()]


def table(idx: Index, dbc: Any, *, offset: int = 0, limit: int = 100, q: str = "") -> dict:
    rows = [idx.ids[n] for n in _matching(idx, dbc, q)]
    page = [{**_head(idx, e, dbc), "count": e["count"], "hz": _rate(idx, e), "first": round(e["first"] - idx.start, 3),
             "last": round(e["last"] - idx.start, 3), "dlc": e["max_len"], "changed": e["changed"], "tx": e["tx"]}
            for e in rows[offset:offset + limit]]
    return {"rows": page, "total": len(rows), "offset": offset, "frames": idx.meta["frames"], "errors": idx.meta["errors"],
            "duration": round(idx.duration, 3), "started": None if idx.meta["relative"] else idx.start,
            "no_times": idx.meta["no_times"], "warnings": idx.meta["warnings"],
            "marks": [[round(t - idx.start, 3), note] for t, note in idx.meta["marks"]]}


def at(idx: Index, dbc: Any, t: float, *, offset: int = 0, limit: int = 100, q: str = "") -> dict:
    """The last frame at or before moment t of the ids on the same page of the table."""
    moment = idx.start + t
    rows = []
    page = _matching(idx, dbc, q)
    for n in page[offset:offset + limit]:
        e = idx.ids[n]
        tr = idx.track(n)
        i = tr.after(moment + recorder.SAME_MOMENT) - 1
        if i < 0:
            continue
        ts, flags, data = tr.frame(i)
        prev = tr.frame(i - 1)[2] if i else data
        row = {**_head(idx, e, dbc), "d": data.hex(), "age": round(moment - ts, 3), "tx": bool(flags & TX),
               "changed": bytes(a ^ b for a, b in zip(data, prev.ljust(len(data), b"\0"))).hex()}
        decoded = dbc.decode(e["id"], e["x"], data) if dbc is not None else None
        row["signals"] = decoded[1] if decoded else None
        rows.append(row)
    return {"t": t, "rows": rows, "total": len(page), "offset": offset}


# ---- graphs -------------------------------------------------------------------------------------------------------------
def signals_of(dbc: Any, arb_id: int, extended: bool) -> list[dict]:
    m = dbc.message(arb_id, extended) if dbc is not None else None
    if m is None:
        return []
    return [{"name": s.name, "unit": s.unit or "", "start": s.start, "length": s.length,
             "order": "little" if s.byte_order == "little_endian" else "big"} for s in m.signals]


def _extractor(spec: dict, dbc: Any):
    """data -> value or None, for a DBC signal (spec['signal']) or a raw bit range (start, length, order, ...)."""
    name = spec.get("signal")
    mux = None
    gaps = False
    is_float = False
    if name:
        m = dbc.message(spec["id"], spec["x"]) if dbc is not None else None
        sig = next((s for s in m.signals if s.name == name), None) if m is not None else None
        gaps = sig is not None and not sig.is_signed and getattr(dbc, "has_gaps", lambda *_a: False)(spec["id"], spec["x"])
        if sig is None:
            raise BadRequest(_t("Signaal {name} staat niet in de geladen DBC's.", name=name))
        start, length = sig.start, sig.length
        order = "little" if sig.byte_order == "little_endian" else "big"
        signed, factor, off, is_float = bool(sig.is_signed), sig.scale, sig.offset, bool(sig.is_float)
        unit, label = sig.unit or "", name
        if sig.multiplexer_signal and sig.multiplexer_ids:
            sel = next(s for s in m.signals if s.name == sig.multiplexer_signal)
            mux = (sel.start, sel.length, "little" if sel.byte_order == "little_endian" else "big", set(sig.multiplexer_ids))
    else:
        try:
            start, length = int(spec["start"]), int(spec["length"])
            order = spec.get("order") or "big"
            signed = bool(spec.get("signed"))
            factor, off = float(spec.get("factor", 1)), float(spec.get("offset", 0))
        except (KeyError, TypeError, ValueError):
            raise BadRequest(_t("Geef een startbit en een lengte.")) from None
        if not 1 <= length <= 64 or not 0 <= start < 512 or order not in ("big", "little"):
            raise BadRequest(_t("Dit bitbereik bestaat niet."))
        unit, label = "", f"{start}|{length}"
    runs: dict[int, tuple] = {}

    def value(data: bytes):
        dlc = len(data)
        if dlc not in runs:
            runs[dlc] = (make_run(start, length, order, dlc), make_run(mux[0], mux[1], mux[2], dlc) if mux else None)
        run, sel = runs[dlc]
        if run is None:
            return None
        big = int.from_bytes(data, "big")
        little = swapped(big, dlc)
        if mux and (sel is None or sel.raw(big, little) not in mux[3]):
            return None
        raw = run.raw(big, little)
        if gaps and j1939_gap(raw, length):
            return None
        if is_float and length in (32, 64):
            v = struct.unpack("<f" if length == 32 else "<d", raw.to_bytes(length // 8, "little"))[0]
            if v != v or v in (float("inf"), float("-inf")):
                return None
        else:
            v = to_signed(raw, length) if signed else raw
        return v if factor == 1 and off == 0 else v * factor + off

    return value, label, unit


def points_of(idx: Index, dbc: Any, spec: dict, lo: float, hi: float, cap: int = SCAN_MAX) -> dict:
    """The line of one spec: {"label", "unit", "id", "x", "bus", "sampled", "points": iterator of (seconds since the start, value)}."""
    if not isinstance(spec, dict):
        raise BadRequest(_t("Kies 1 tot {n} signalen.", n=MAX_SERIES))
    n = idx.find(int(spec.get("bus", 0)), int(spec.get("id", -1)), bool(spec.get("x")))
    if n is None:
        raise BadRequest(_t("Dit ID komt niet voor in de opname."))
    e = idx.ids[n]
    value, label, unit = _extractor({**spec, "id": e["id"], "x": e["x"]}, dbc)
    tr = idx.track(n)
    a, b = tr.span(idx.start + lo, idx.start + hi)
    step = max(1, -(-(b - a) // cap))

    def points():
        for i in range(a, b, step):
            when, _flags, data = tr.frame(i)
            v = value(data)
            if v is not None:
                yield when - idx.start, v

    return {"label": label, "unit": unit, "id": e["id"], "x": e["x"], "bus": e["bus"], "sampled": step > 1, "points": points()}


def _thin(points, lo: float, width: float) -> tuple[list[float], list[float]]:
    """Per time bucket the lowest and highest value, in the order they happened."""
    ts: list[float] = []
    vs: list[float] = []
    bucket = None
    low = high = None

    def emit() -> None:
        if low is None:
            return
        first, second = (low, high) if low[0] <= high[0] else (high, low)
        ts.append(first[0])
        vs.append(first[1])
        if second[0] != first[0]:
            ts.append(second[0])
            vs.append(second[1])

    for rel, v in points:
        k = int((rel - lo) / width)
        if k != bucket:
            emit()
            bucket, low, high = k, (rel, v), (rel, v)
        elif v < low[1]:
            low = (rel, v)
        elif v > high[1]:
            high = (rel, v)
    emit()
    return ts, vs


LETTER = re.compile(r"[A-Ha-h]")


def _formula(idx: Index, dbc: Any, spec: dict, inputs: dict[str, dict], lo: float, hi: float) -> dict:
    """A calculated line: the other lines by their letter, on the moments of the busiest one that is used."""
    from ..tune.scaling import ScaleError, compile_formula
    try:
        fn = compile_formula(spec.get("formula"), inputs)
    except ScaleError as e:
        raise BadRequest(str(e)) from None
    if not fn.names:
        raise BadRequest(_t("Gebruik in de formule minstens één letter van een grafiek, bv. A * B."))
    got = {}
    sampled = False
    for name in fn.names:
        line = points_of(idx, dbc, inputs[name], lo, hi, cap=FORMULA_MAX)
        pts = list(line["points"])
        got[name] = ([p[0] for p in pts], [p[1] for p in pts])
        sampled = sampled or line["sampled"]
    axis = max((t for t, _v in got.values()), key=len)
    cols = {n: onto(axis, t, v) for n, (t, v) in got.items()}
    calc = ((x, fn({n: c[i] for n, c in cols.items()})) for i, x in enumerate(axis))
    return {"label": str(spec.get("label") or spec["formula"])[:60], "unit": str(spec.get("unit") or "")[:12], "id": None, "x": False,
            "bus": None, "sampled": sampled, "points": (p for p in calc if p[1] is not None)}


def _lines(idx: Index, dbc: Any, specs: Any, lo: float, hi: float) -> list[dict]:
    if not isinstance(specs, list) or not 1 <= len(specs) <= MAX_SERIES or not all(isinstance(s, dict) for s in specs):
        raise BadRequest(_t("Kies 1 tot {n} signalen.", n=MAX_SERIES))
    inputs = {str(s["key"]).lower(): s for s in specs if "formula" not in s and LETTER.fullmatch(str(s.get("key") or ""))}
    return [_formula(idx, dbc, s, inputs, lo, hi) if "formula" in s else points_of(idx, dbc, s, lo, hi) for s in specs]


def _range(idx: Index, t0: float | None, t1: float | None) -> tuple[float, float]:
    lo = 0.0 if t0 is None else max(0.0, float(t0))
    hi = idx.duration if t1 is None else min(idx.duration, float(t1))
    return lo, max(hi, lo + 1e-6)


def series(idx: Index, dbc: Any, specs: list[dict], t0: float | None = None, t1: float | None = None, points: int = 600) -> dict:
    """One decimated line per spec: per time bucket the lowest and highest value, in the order they happened."""
    points = max(50, min(2000, int(points)))
    lo, hi = _range(idx, t0, t1)
    out = []
    for line in _lines(idx, dbc, specs, lo, hi):
        ts, vs = _thin(line.pop("points"), lo, (hi - lo) / (points // 2))
        out.append({**line, "t": [round(x, 4) for x in ts], "v": [round(x, 6) if isinstance(x, float) else x for x in vs]})
    return {"series": out, "t0": lo, "t1": hi}


def against(idx: Index, dbc: Any, specs: list[dict], x: int, y: int, t0: float | None = None, t1: float | None = None) -> dict:
    """Two lines against each other: points for a scatter plot and a small table (y per stretch of x)."""
    lo, hi = _range(idx, t0, t1)
    if not isinstance(specs, list) or not (0 <= x < len(specs) and 0 <= y < len(specs)):
        raise BadRequest(_t("Kies twee grafieken."))
    lines = _lines(idx, dbc, specs, lo, hi)
    cols = []
    for k in (x, y):
        pts = list(islice(lines[k]["points"], FORMULA_MAX)) if k != y or x != y else cols[0][2]
        cols.append((lines[k]["label"], lines[k]["unit"], pts))
    axis = [p[0] for p in max((c[2] for c in cols), key=len)]
    xs, ys = (onto(axis, [p[0] for p in c[2]], [p[1] for p in c[2]]) for c in cols)
    pairs = [(a, b) for a, b in zip(xs, ys) if a is not None and b is not None]
    rows = []
    if pairs:
        low, high = min(p[0] for p in pairs), max(p[0] for p in pairs)
        values = sorted({p[0] for p in pairs})
        edges = values if len(values) <= XY_ROWS else None        # a gear or a switch: one row per value instead of stretches
        width = (high - low) / XY_ROWS or 1.0
        bins: dict[int, list[float]] = {}
        where = {v: i for i, v in enumerate(values)} if edges else {}
        for a, b in pairs:
            bins.setdefault(where[a] if edges else min(XY_ROWS - 1, int((a - low) / width)), []).append(b)
        for k in sorted(bins):
            v = bins[k]
            a, b = (edges[k], edges[k]) if edges else (low + k * width, low + (k + 1) * width)
            rows.append({"from": round(a, 6), "to": round(b, 6), "n": len(v), "min": round(min(v), 6), "mean": round(sum(v) / len(v), 6),
                         "max": round(max(v), 6)})
    step = max(1, -(-len(pairs) // XY_POINTS))
    return {"x": {"label": cols[0][0], "unit": cols[0][1]}, "y": {"label": cols[1][0], "unit": cols[1][1]}, "total": len(pairs),
            "points": [[round(a, 6), round(b, 6)] for a, b in pairs[::step]], "rows": rows}


# ---- compare ------------------------------------------------------------------------------------------------------------
def _profile(tr: Track, a: int, b: int, length: int) -> list[tuple[set[int], int, int]]:
    out = []
    for byte in range(length):
        values = set(tr.column(byte, a, b))
        ones = zeros = 0
        for v in values:
            ones |= v
            zeros |= ~v & 0xFF
        out.append((values, ones, zeros))
    return out


def _state(ones: int, zeros: int, bit: int) -> str:
    one, zero = ones >> bit & 1, zeros >> bit & 1
    return "~" if one and zero else "1" if one else "0"


def compare(a: Index, ra: tuple, b: Index, rb: tuple, dbc: Any, *, limit: int = 200) -> dict:
    """What differs between two recordings (or two time ranges of one), sorted by what stands out most."""
    def present(idx: Index, rng: tuple) -> dict:
        t0 = None if rng[0] is None else idx.start + rng[0]
        t1 = None if rng[1] is None else idx.start + rng[1]
        out = {}
        for n, e in enumerate(idx.ids):
            tr = idx.track(n)
            i, j = tr.span(t0, t1)
            if j > i:
                out[(e["bus"], e["id"], e["x"])] = (n, i, j)
        return out

    left, right = present(a, ra), present(b, rb)
    if not left or not right:
        raise BadRequest(_t("In een van de twee stukken staan geen berichten."))
    rows, same = [], 0
    for key in sorted(set(left) | set(right)):
        bus, arb_id, x = key
        row = {"bus": bus, "id": arb_id, "x": x, "msg": dbc.message_name(arb_id, x) if dbc is not None else None,
               "count_a": left[key][2] - left[key][1] if key in left else 0,
               "count_b": right[key][2] - right[key][1] if key in right else 0, "only": None, "bits": [], "values": []}
        if key not in right or key not in left:
            row["only"] = "a" if key in left else "b"
            row["score"] = 1000 + min(99, row["count_a"] + row["count_b"])
            rows.append(row)
            continue
        (na, a0, a1), (nb, b0, b1) = left[key], right[key]
        length = max(a.ids[na]["max_len"], b.ids[nb]["max_len"])
        pa = _profile(a.track(na), a0, a1, length)
        pb = _profile(b.track(nb), b0, b1, length)
        score = 0
        for byte, ((va, one_a, zero_a), (vb, one_b, zero_b)) in enumerate(zip(pa, pb)):
            for bit in range(7, -1, -1):
                sa, sb = _state(one_a, zero_a, bit), _state(one_b, zero_b, bit)
                if sa != sb and (va and vb):
                    row["bits"].append({"byte": byte, "bit": bit, "a": sa, "b": sb})
                    score += 100 if "~" not in (sa, sb) else 10
            only_a, only_b = sorted(va - vb), sorted(vb - va)
            if only_a or only_b:
                row["values"].append({"byte": byte, "only_a": only_a[:VALUE_LIST], "only_b": only_b[:VALUE_LIST],
                                      "n_a": len(only_a), "n_b": len(only_b)})
                # a byte with a handful of states that got another one stands out; a running counter does not
                score += 20 if len(va) <= 16 and len(vb) <= 16 else 1
        if not score:
            same += 1
            continue
        row["score"] = score
        rows.append(row)
    rows.sort(key=lambda r: (-r["score"], r["bus"], r["id"]))
    return {"rows": rows[:limit], "total": len(rows), "same": same}


# ---- search over all bit ranges ----------------------------------------------------------------------------------------
def _ordered(values: list[int]) -> bool:
    prev = values[0]
    for v in values:
        if v < prev:
            return False
        prev = v
    return values[0] != values[-1]


def search(idx: Index, dbc: Any, *, widths: list[int], orders: list[str], criterion: str, value: int | None = None,
           mark: float | None = None, window: float = 5.0, t0: float | None = None, t1: float | None = None,
           only: tuple[int, int, bool] | None = None) -> dict:
    """Every bit range of every id that fits the criterion: "equals" (the value occurs), "rises" (never goes down, at least
    four different values) or "marker" (steady before the moment `mark`, something else after it)."""
    widths = sorted({w for w in widths if isinstance(w, int) and 1 <= w <= 32})
    orders = [o for o in ("big", "little") if o in orders]
    if not widths or not orders:
        raise BadRequest(_t("Kies minstens één breedte en byte-volgorde."))
    if criterion == "equals" and not isinstance(value, int):
        raise BadRequest(_t("Geef de waarde die je zoekt."))
    if criterion == "marker" and mark is None:
        raise BadRequest(_t("Kies het moment (markering) waarop je iets deed."))
    if criterion not in ("equals", "rises", "marker"):
        raise BadRequest(_t("Onbekende zoekvraag."))
    hits: list[dict] = []
    sampled = False
    for n, e in enumerate(idx.ids):
        if only is not None and (e["bus"], e["id"], e["x"]) != only:
            continue
        dlc = e["min_len"]
        if not dlc:
            continue
        tr = idx.track(n)
        if criterion == "marker":
            a, b = tr.span(idx.start + mark - window, idx.start + mark + window)
            split = tr.after(idx.start + mark - recorder.SAME_MOMENT)      # a frame at the mark belongs to "after"
        else:
            a, b = tr.span(None if t0 is None else idx.start + t0, None if t1 is None else idx.start + t1)
            split = a
        if b - a < (1 if criterion == "equals" else 2) or (criterion == "marker" and not a < split < b):
            continue
        cap = SAMPLE_EQUALS if criterion == "equals" else SAMPLE
        step = max(1, -(-(b - a) // cap))
        sampled = sampled or step > 1
        picks = list(range(a, b, step))
        if criterion == "marker":
            picks = sorted(set(picks) | {split - 1, split})
        times, bigs = [], []
        for i in picks:
            when, _flags, data = tr.frame(i)
            times.append(when - idx.start)
            bigs.append(int.from_bytes(data[:dlc], "big"))
        littles = [swapped(v, dlc) for v in bigs]
        cut = sum(1 for x in times if x < mark - recorder.SAME_MOMENT) if criterion == "marker" else 0
        n_bits = dlc * 8
        for w in widths:
            if w > n_bits:
                continue
            mask = (1 << w) - 1
            for order in orders:
                source = bigs if order == "big" else littles
                for shift in range(n_bits - w + 1):
                    if order == "big":
                        byte, bit = byte_bit(shift + w - 1, dlc)
                        if "little" in orders and byte_bit(shift, dlc)[0] == byte:
                            continue                  # inside one byte both orders are the same field
                        start = byte * 8 + bit
                    else:
                        start = shift
                    if criterion == "marker":
                        v = source[0] >> shift & mask
                        if any((x >> shift & mask) != v for x in source[1:cut]):
                            continue
                        values = [x >> shift & mask for x in source]
                        after = values[cut:]
                        if all(x == v for x in after):
                            continue
                        rank = (0 if len(set(after)) == 1 else 1)
                    else:
                        values = [x >> shift & mask for x in source]
                        if criterion == "equals":
                            if value not in values:
                                continue
                            rank = 0
                        else:
                            if not _ordered(values) or len(set(values)) < 4:
                                continue
                            rank = -len(set(values))
                    run = make_run(start, w, order, dlc)
                    aligned = w % 8 == 0 and (start % 8 == (0 if order == "little" else 7))
                    every = max(1, len(values) // SPARK)
                    hit = {"bus": e["bus"], "id": e["id"], "x": e["x"], "start": start, "length": w, "order": order,
                           "first": values[0], "last": values[-1], "min": min(values), "max": max(values),
                           "spark": values[::every][:SPARK], "_mask": run.mask, "_n": n,
                           "_rank": (rank, not aligned, w if criterion == "rises" else -w)}
                    if criterion == "equals":
                        hit["at"] = round(times[values.index(value)], 3)
                    hits.append(hit)
    hits.sort(key=lambda h: (h["_rank"], h["bus"], h["id"], h["start"]))
    taken: dict[int, int] = {}
    out = []
    for h in hits:                                    # one hit per bit: the wider or narrower copies of it say nothing new
        n = h.pop("_n")
        mask = h.pop("_mask")
        del h["_rank"]
        if taken.get(n, 0) & mask:
            continue
        taken[n] = taken.get(n, 0) | mask
        h["msg"] = _name(dbc, idx.ids[n])
        out.append(h)
    return {"hits": out[:MAX_HITS], "total": len(out), "sampled": sampled}
