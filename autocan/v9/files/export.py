"""Decoded signals of an opened recording as a file for a spreadsheet, or as a log for Tunen.

Two layouts. "wide": one row per moment (a fixed step), one column per signal; a signal keeps its last value until the next message,
but not longer than a few of its own periods, then the cell is empty. "long": one row per measurement (time, bus, id, signal,
value, unit), nothing skipped. Rows are written as they are read, so a long recording does not have to fit in memory.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

from ...analyse import views
from ...i18n import t as _t
from ...session.errors import BadRequest
from ...tune.defs.export import _cell
from . import align

MAX_COLUMNS = 250
MAX_ROWS = 5_000_000
LOG_ROWS = 200_000


def all_specs(idx: Any, dbc: Any) -> list[dict]:
    """Every signal the loaded descriptions know in this recording."""
    out = []
    for e in idx.ids:
        for s in views.signals_of(dbc, e["id"], e["x"]):
            out.append({"bus": e["bus"], "id": e["id"], "x": e["x"], "signal": s["name"]})
    return out


def _sums(specs: Any, plan: list[dict]) -> list[dict]:
    """The calculated lines among the graphs, for the layout with one row per moment."""
    from ...tune.scaling import ScaleError, compile_formula
    place = {p["key"]: k for k, p in enumerate(plan) if p["key"]}
    out = []
    for s in specs if isinstance(specs, list) else []:
        if "formula" in s:
            try:
                fn = compile_formula(s["formula"], place)
            except ScaleError as e:
                raise BadRequest(str(e)) from None
            out.append({"label": str(s.get("label") or s["formula"])[:60], "unit": str(s.get("unit") or "")[:12], "fn": fn,
                        "from": {n: place[n] for n in fn.names}})
    return out


def _plan(idx: Any, dbc: Any, specs: Any) -> list[dict]:
    if specs == "all":
        specs = all_specs(idx, dbc)
        if not specs:
            raise BadRequest(_t("Geen enkel bericht in deze opname staat in een geladen DBC. Laad er eerst een, of maak een grafiek van een bitbereik."))
    if not isinstance(specs, list) or not specs or not all(isinstance(s, dict) for s in specs):
        raise BadRequest(_t("Kies eerst een signaal."))
    out, names = [], {}
    for s in specs:
        if "formula" in s:
            continue
        n = idx.find(int(s.get("bus", 0)), int(s.get("id", -1)), bool(s.get("x")))
        if n is None:
            raise BadRequest(_t("Dit ID komt niet voor in de opname."))
        e = idx.ids[n]
        value, label, unit = views._extractor({**s, "id": e["id"], "x": e["x"]}, dbc)
        gap = (e["last"] - e["first"]) / (e["count"] - 1) if e["count"] > 1 else 0.0
        key = str(s.get("key") or "").lower()
        out.append({"key": key if views.LETTER.fullmatch(key) else "", "n": n, "value": value, "label": label, "unit": unit, "id": e["id"], "x": e["x"], "bus": e["bus"],
                    "hold": max(align.HOLD_MIN, align.HOLD_PERIODS * gap)})
        names[label] = names.get(label, 0) + 1
    if not out:
        raise BadRequest(_t("Kies eerst een signaal."))
    for p in out:                                       # the same name in two messages: the id tells them apart
        if names[p["label"]] > 1 or "|" in p["label"]:
            p["label"] = f"{_hex(p)} {p['label']}" + (f" bus {p['bus']}" if p["bus"] else "")
    return out


def _hex(p: dict) -> str:
    return f"{p['id']:08X}" if p["x"] else f"{p['id']:03X}"


def _wide(idx: Any, plan: list[dict], sums: list[dict], lo: float, hi: float, step: float) -> Iterator[tuple[float, list]]:
    per: dict[int, list[int]] = {}
    for k, p in enumerate(plan):
        per.setdefault(p["n"], []).append(k)
    seen, when = [None] * len(plan), [-1e18] * len(plan)
    row, last = 0, int((hi - lo) / step + 1e-6)

    def snapshot(at: float) -> list:
        row = [v if at - w <= p["hold"] else None for v, w, p in zip(seen, when, plan)]
        return row + [s["fn"]({n: row[k] for n, k in s["from"].items()}) for s in sums]

    for t, n, _flags, data in idx.frames(list(per), idx.start + lo, idx.start + hi):
        rel = t - idx.start
        while row <= last and lo + row * step < rel - 1e-9:
            at = lo + row * step
            yield at, snapshot(at)
            row += 1
        for k in per[n]:
            v = plan[k]["value"](data)
            if v is not None:
                seen[k], when[k] = v, rel
    while row <= last:
        at = lo + row * step
        yield at, snapshot(at)
        row += 1


def _number(v: Any, comma: bool) -> str:
    if v is None:
        return ""
    s = repr(round(v, 9)) if isinstance(v, float) else str(v)
    s = s[:-2] if s.endswith(".0") else s
    return s.replace(".", ",") if comma else s


def write_csv(idx: Any, dbc: Any, path: Path, specs: Any, *, t0: float | None = None, t1: float | None = None, layout: str = "wide",
              step: float = 0.1, sheet: bool = False) -> dict:
    """Write the file; `sheet`: semicolons and a decimal comma, as spreadsheets in most of Europe expect. {"rows", "columns", "cut"}."""
    plan = _plan(idx, dbc, specs)
    lo, hi = views._range(idx, t0, t1)
    sep = ";" if sheet else ","
    rows, cut = 0, False

    def text(v: str) -> str:
        v = _cell(" ".join(v.split()))
        return '"' + v.replace('"', '""') + '"' if any(c in v for c in '",;') else v

    with open(path, "w", encoding="utf-8-sig" if sheet else "utf-8", newline="") as fh:
        if layout == "long":
            fh.write(sep.join(["time (s)", "bus", "id", "signal", "value", "unit"]) + "\n")
            per: dict[int, list[dict]] = {}
            for p in plan:
                per.setdefault(p["n"], []).append({**p, "tail": sep.join(["", str(p["bus"]), _hex(p), text(p["label"]), ""]), "u": text(p["unit"])})
            for t, n, _flags, data in idx.frames(list(per), idx.start + lo, idx.start + hi):
                stamp = _number(round(t - idx.start, 6), sheet)
                for p in per[n]:
                    v = p["value"](data)
                    if v is not None:
                        fh.write(f"{stamp}{p['tail']}{_number(v, sheet)}{sep}{p['u']}\n")
                        rows += 1
                if rows >= MAX_ROWS:
                    cut = True
                    break
        else:
            if len(plan) > MAX_COLUMNS:
                raise BadRequest(_t("Dit zijn {n} signalen; naast elkaar passen er {max}. Kies de vorm met één regel per meting.", n=len(plan),
                                    max=MAX_COLUMNS))
            if not 0.001 <= step <= 3600:
                raise BadRequest(_t("Kies een stap tussen 0,001 en 3600 seconden."))
            sums = _sums(specs, plan)
            fh.write(sep.join(["time (s)", *[text(f"{p['label']} ({p['unit']})" if p["unit"] else p["label"]) for p in plan + sums]]) + "\n")
            for at, vals in _wide(idx, plan, sums, lo, hi, step):
                fh.write(sep.join([_number(round(at, 6), sheet), *[_number(v, sheet) for v in vals]]) + "\n")
                rows += 1
                if rows >= MAX_ROWS:
                    cut = True
                    break
    return {"rows": rows, "columns": len(plan), "cut": cut}


def as_group(idx: Any, dbc: Any, specs: Any, *, t0: float | None, t1: float | None, step: float) -> dict:
    """The same as measurements for a log (v9/files/logs.py); the step grows when the recording is too long for one log."""
    plan = _plan(idx, dbc, specs)
    if len(plan) > MAX_COLUMNS:
        plan = plan[:MAX_COLUMNS]
    sums = _sums(specs, plan)
    lo, hi = views._range(idx, t0, t1)
    step = max(0.001, step, (hi - lo) / LOG_ROWS, (hi - lo) * len(plan) / 2_000_000)
    t, cols = [], [[] for _ in plan + sums]
    for at, vals in _wide(idx, plan, sums, lo, hi, step):
        t.append(at)
        for c, v in zip(cols, vals):
            c.append(v)
    return {"t": t, "cols": [(p["label"], p["unit"], c) for p, c in zip(plan + sums, cols)]}
