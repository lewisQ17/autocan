"""Signal discovery for Tunen (docs/V4.md, pro area "discover"): find out what an unknown manufacturer DID MIGHT mean, from evidence.

What this module is
* A bounded, read-only probe of explicit DIDs (service 0x22 only, default session, physical address) built on session/didscan.py.
  `Guard.is_critical_module` keeps the full-range DID sweep (thousands of requests) away from the engine computer, so on the ECM
  only a small window (MAX_WINDOW DIDs) or an explicit list is read, slowly. Loose reads are what the logger already does.
* A recorder that reads up to MAX_CANDIDATES candidate DIDs round-robin (at most MAX_REQ_PER_S requests per second, at most
  MAX_PER_DID_HZ per DID) while sampling known signals from the SignalBus at the same moments.
* A pure analysis: per candidate DID and per way of reading its bytes (u8, s8, u16/s16 big or little endian) it correlates with
  every known signal (Pearson, Spearman, first differences, split halves, best lag), fits `known = a * raw + b`, checks the
  full-throttle (WOT) events, and grades the confidence. Nothing is claimed without that evidence; unknown stays "onbekend".
* Per-cylinder knock is only ever a "kandidaat": a DID that jumps when the indirect knock indicator fires, after removing the
  effect of rpm and load. Which cylinder it is stays unknown.
* A human (or an agent via a request the human approves) turns a proposal into a custom PID and a logger entry.

What it is not: no sweep that bypasses the Guard, no write, no security access, no guessing of formulas without data. A correlation
is evidence, not proof; nothing here has been tested on a real car. Sources: docs/research/tune-pro-bronnen.md (section discover).
"""
from __future__ import annotations

from ...safejson import loads as safe_loads
from ...i18n import t as _t
import asyncio
import hashlib
import json
import logging
import math
import re
import time
import uuid
from bisect import bisect_left
from pathlib import Path
from typing import Any, Awaitable, Callable

from ...core.model import AdapterError, AdapterTimeout, Blocked, Busy, NoData, NotConnected, Unsupported
from ...protocols.uds import Uds, UdsNegative
from ...session import paths
from ...session.didscan import DidScanner
from ...session.durable import quarantine, write_text_durable
from ...session.errors import BadRequest, NotFound
from ...vehicles.commands import CONFIDENCES
from ...vehicles.expr import ExprError, compile_expr
from ..datalog import COLUMN_KEYS, COLUMN_LABELS, COLUMN_UNITS, Log, detect_wot

log = logging.getLogger("autocan.tune.pro.discover")

# ---- limits (every one of them is a safety choice, not a measurement) ------------------------------------------------------
MAX_WINDOW = 64                 # DIDs per probe on a critical module (the ECM)
PROBE_PACE_S = 0.12             # s between two probe requests (the generic scanner uses 0.02)
MAX_CANDIDATES = 8              # DIDs recorded at once (same cap as the logger's DID list)
MAX_REQ_PER_S = 8.0             # global read rate of the recorder
MAX_PER_DID_HZ = 2.0            # per DID; v4.1 poller default is 1/s
DEFAULT_PER_DID_HZ = 1.0
MAX_RECORD_S = 20 * 60          # a recording stops by itself
MAX_MISSES = 10                 # consecutive failed reads before the recorder stops
READ_TIMEOUT = 0.3
MAX_ROWS = 60000
LAGS_S = (-1.0, -0.5, 0.0, 0.5, 1.0)
MAX_BYTES = 16                  # interpretations only look at the first 16 data bytes (expression letters A..P)
MAX_PROPOSALS = 300
MAX_REQUESTS = 100
REQUEST_TTL = 24 * 3600.0
DEFAULT_REFS = ("boost", "map", "rpm", "load", "torque", "advance", "throttle", "pedal", "maf", "lambda", "iat", "coolant",
                "speed", "retard", "klop")
KNOCK_REFS = ("klop", "retard")
ID_RE = re.compile(r"^(tr|pr|rq|pb)_[0-9a-f]{12}$")
DID_RE = re.compile(r"^(0[xX])?([0-9a-fA-F]{4})$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
PURPOSE = "tune-pro-discover"
LEVELS = ("geen", "laag", "middel", "hoog")

NOTES_NL = [
    "Dit zoekt naar aanwijzingen, geen zekerheid: een DID 'lijkt op' een bekend signaal als de getallen er sterk mee meebewegen.",
    "Niets hiervan is getest op een echte auto. Controleer een bevestigd signaal zelf (zet het naast een tweede bron).",
    "Alles is alleen-lezen (dienst 0x22). Een volledige DID-scan van de motorcomputer blokkeert AutoCAN bewust; hier lees je "
    f"hoogstens {MAX_WINDOW} DID's per keer, traag.",
    "Klop per cilinder kan alleen als 'kandidaat' voorgesteld worden; welke cilinder het is blijft onbekend.",
    "Wat niet bewezen is blijft 'onbekend'. AutoCAN verzint geen betekenis en geen formule.",
]


class DiscoverError(BadRequest):
    """Dutch message, safe to show."""


# ============================================================================================================================
# small statistics (stdlib only)
# ============================================================================================================================
def _mean(v: list[float]) -> float:
    return sum(v) / len(v)


def pearson(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3 or n != len(y):
        return None
    mx, my = _mean(x), _mean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 1e-12 or syy <= 1e-12:
        return None
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    r = sxy / math.sqrt(sxx * syy)
    return max(-1.0, min(1.0, r))


def _ranks(v: list[float]) -> list[float]:
    order = sorted(range(len(v)), key=lambda i: v[i])
    out = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        r = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            out[order[k]] = r
        i = j + 1
    return out


def spearman(x: list[float], y: list[float]) -> float | None:
    if len(x) < 3:
        return None
    return pearson(_ranks(x), _ranks(y))


def fit_linear(x: list[float], y: list[float]) -> dict | None:
    """Least squares y = a*x + b. None when x does not vary."""
    n = len(x)
    if n < 3:
        return None
    mx, my = _mean(x), _mean(y)
    sxx = sum((a - mx) ** 2 for a in x)
    if sxx <= 1e-12:
        return None
    a = sum((p - mx) * (q - my) for p, q in zip(x, y)) / sxx
    b = my - a * mx
    res = [q - (a * p + b) for p, q in zip(x, y)]
    sst = sum((q - my) ** 2 for q in y)
    sse = sum(e * e for e in res)
    return {"a": a, "b": b, "r2": (1.0 - sse / sst) if sst > 1e-12 else 0.0, "rmse": math.sqrt(sse / n), "n": n,
            "y_range": (max(y) - min(y))}


def _solve3(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Solve a 3x3 system by Gauss elimination with pivoting."""
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(3):
        p = max(range(c, 3), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-9:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(3):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, 4):
                    m[r][k] -= f * m[c][k]
    return [m[i][3] / m[i][i] for i in range(3)]


def residualise(y: list[float], z1: list[float], z2: list[float]) -> list[float] | None:
    """y minus its linear dependence on z1 and z2 (a plain 3-parameter OLS). None when the regressors are degenerate."""
    n = len(y)
    if n < 6:
        return None
    rows = [(1.0, z1[i], z2[i]) for i in range(n)]
    ata = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    aty = [sum(rows[k][i] * y[k] for k in range(n)) for i in range(3)]
    beta = _solve3(ata, aty)
    if beta is None:
        return None
    return [y[k] - sum(beta[i] * rows[k][i] for i in range(3)) for k in range(n)]


def _interp(ts: list[float], vs: list[float | None], t: float, max_gap: float = 1.5) -> float | None:
    """Linear interpolation of a series at time t; None when the neighbours are missing or too far apart."""
    i = bisect_left(ts, t)
    if i < len(ts) and ts[i] == t:
        return vs[i]
    lo, hi = i - 1, i
    if lo < 0 or hi >= len(ts):
        return None
    a, b = vs[lo], vs[hi]
    if a is None or b is None or ts[hi] - ts[lo] > max_gap:
        return None
    w = (t - ts[lo]) / (ts[hi] - ts[lo])
    return a + (b - a) * w


# ============================================================================================================================
# ways of reading the bytes of a DID
# ============================================================================================================================
_LETTERS = "ABCDEFGHIJKLMNOP"


def _s16(v: int) -> float:
    return float(v - 65536 if v > 32767 else v)


def interpretations(length: int) -> list[dict]:
    """Every plain way to read the first bytes of a DID as one number. Each has the AutoCAN expression that reproduces it."""
    n = min(length, MAX_BYTES)
    out: list[dict] = []
    for i in range(n):
        L = _LETTERS[i]
        out.append({"id": f"u8@{i}", "label": f"byte {i} (zonder teken)", "offset": i, "width": 1, "expr": L,
                    "fn": (lambda b, i=i: float(b[i]))})
        out.append({"id": f"s8@{i}", "label": f"byte {i} (met teken)", "offset": i, "width": 1, "expr": f"signed8({L})",
                    "fn": (lambda b, i=i: float(b[i] - 256 if b[i] > 127 else b[i]))})
    for i in range(n - 1):
        A, B = _LETTERS[i], _LETTERS[i + 1]
        out.append({"id": f"u16be@{i}", "label": f"bytes {i}-{i + 1} (groot-endian)", "offset": i, "width": 2,
                    "expr": f"{A}*256+{B}", "fn": (lambda b, i=i: float(b[i] * 256 + b[i + 1]))})
        out.append({"id": f"s16be@{i}", "label": f"bytes {i}-{i + 1} (groot-endian, met teken)", "offset": i, "width": 2,
                    "expr": f"signed16({A}*256+{B})",
                    "fn": (lambda b, i=i: _s16(b[i] * 256 + b[i + 1]))})
        out.append({"id": f"u16le@{i}", "label": f"bytes {i}-{i + 1} (klein-endian)", "offset": i, "width": 2,
                    "expr": f"{B}*256+{A}", "fn": (lambda b, i=i: float(b[i + 1] * 256 + b[i]))})
    return out


def _fmt_num(v: float) -> str:
    s = f"{v:.6g}"
    if "e" in s or "E" in s:
        s = f"{v:.12f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "0", "") else s


def scaled_expression(raw_expr: str, a: float, b: float) -> str:
    """`(raw)*a+b` as an AutoCAN expression (validated by compiling it). Raises DiscoverError when it does not compile."""
    expr = f"({raw_expr})*{_fmt_num(abs(a))}" if a >= 0 else f"-({raw_expr})*{_fmt_num(abs(a))}"
    if abs(b) > 1e-9:
        expr += f"+{_fmt_num(b)}" if b > 0 else f"-{_fmt_num(abs(b))}"
    try:
        compile_expr(expr)
    except ExprError as e:
        raise DiscoverError(_t("De afgeleide formule is ongeldig: {e}", e=e)) from e
    return expr


# ============================================================================================================================
# the trace: one timeline of reads + the known signals at those moments
# ============================================================================================================================
def trace_columns(trace: dict) -> tuple[list[float], list[str | None], list[bytes | None], dict[str, list[float | None]]]:
    t = [float(x) for x in trace["t"]]
    dids = list(trace["did"])
    raw = [bytes.fromhex(h) if isinstance(h, str) else None for h in trace["hex"]]
    refs = {k: list(v) for k, v in trace["refs"].items()}
    n = len(t)
    if not (len(dids) == len(raw) == n and all(len(v) == n for v in refs.values())):
        raise DiscoverError(_t("De opname is beschadigd (kolommen even lang verwacht)."))
    return t, dids, raw, refs


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)) and math.isfinite(v):
        return float(v)
    return None


def _wot_windows(t: list[float], refs: dict[str, list[float | None]]) -> list[tuple[float, float]]:
    """Full-throttle windows with the same detector the datalog analysis uses (needs pedal/throttle/load and rpm)."""
    cols = {c: refs[c] for c in ("rpm", "pedal", "throttle", "load") if c in refs}
    if "rpm" not in cols or len(cols) < 2 or len(t) < 3:
        return []
    # the trace timeline is uneven (one DID per tick) but each tick carries every known signal, so it is a valid log
    try:
        lg = Log.from_columns(t, cols, name="discover")
        return [(w.t_from, w.t_to) for w in detect_wot(lg)]
    except Exception:                                   # a detector problem must never break the analysis
        log.exception("WOT-detectie mislukt")
        return []


def _mask(times: list[float], windows: list[tuple[float, float]]) -> list[bool]:
    return [any(a <= x <= b for a, b in windows) for x in times]


def _cohen_d(vals: list[float], mask: list[bool]) -> tuple[float | None, int, int]:
    a = [v for v, m in zip(vals, mask) if m]
    b = [v for v, m in zip(vals, mask) if not m]
    if len(a) < 3 or len(b) < 3:
        return None, len(a), len(b)
    va = sum((x - _mean(a)) ** 2 for x in a) / (len(a) - 1)
    vb = sum((x - _mean(b)) ** 2 for x in b) / (len(b) - 1)
    sd = math.sqrt(((len(a) - 1) * va + (len(b) - 1) * vb) / (len(a) + len(b) - 2))
    if sd <= 1e-12:
        return None, len(a), len(b)
    return (_mean(a) - _mean(b)) / sd, len(a), len(b)


class _Series:
    """One reference signal on the trace timeline."""

    def __init__(self, ts: list[float], vals: list[float | None]):
        pairs = [(a, b) for a, b in zip(ts, vals) if b is not None]
        self.t = [a for a, _ in pairs]
        self.v: list[float | None] = [b for _, b in pairs]

    def at(self, t: float) -> float | None:
        return _interp(self.t, self.v, t) if self.t else None


def _aligned(cand_t: list[float], cand_v: list[float], ref: _Series, lag: float) -> tuple[list[float], list[float], list[float]]:
    xs, ys, ts = [], [], []
    for t, x in zip(cand_t, cand_v):
        y = ref.at(t + lag)
        if y is not None:
            xs.append(x)
            ys.append(y)
            ts.append(t)
    return xs, ys, ts


def _eval_pair(cand_t: list[float], cand_v: list[float], ref: _Series) -> dict | None:
    """Best-lag correlation metrics of one candidate reading against one reference."""
    results: dict[float, dict] = {}
    for lag in LAGS_S:
        xs, ys, ts = _aligned(cand_t, cand_v, ref, lag)
        r = pearson(xs, ys)
        if r is not None:
            results[lag] = {"r": r, "lag_s": lag, "xs": xs, "ys": ys, "ts": ts}
    if not results:
        return None
    best = max(results.values(), key=lambda d: abs(d["r"]))
    zero = results.get(0.0)
    if zero is not None and abs(best["r"]) - abs(zero["r"]) <= 0.01:
        best = zero                                    # a lag must earn its place
    xs, ys, ts = best["xs"], best["ys"], best["ts"]
    n = len(xs)
    h = n // 2
    r1, r2 = pearson(xs[:h], ys[:h]), pearson(xs[h:], ys[h:])
    dx = [xs[i + 1] - xs[i] for i in range(n - 1)]
    dy = [ys[i + 1] - ys[i] for i in range(n - 1)]
    return {"r": best["r"], "lag_s": best["lag_s"], "n": n, "spearman": spearman(xs, ys), "r_diff": pearson(dx, dy),
            "r_half": [r1, r2], "fit": fit_linear(xs, ys), "xs": xs, "ys": ys, "ts": ts}


def grade(m: dict, *, unique: int, wot_ok: bool | None, ambiguous: bool, knock: bool) -> tuple[str, list[str]]:
    """Confidence level + the reasons that hold it back. Pure; the thresholds are AutoCAN heuristics (docs/research/tune-pro-bronnen.md)."""
    why: list[str] = []
    r = abs(m["r"])
    n = m["n"]
    halves = [abs(x) if x is not None else 0.0 for x in m["r_half"]]
    same_sign = all(x is not None and x * m["r"] > 0 for x in m["r_half"])
    rd = abs(m["r_diff"]) if m["r_diff"] is not None else 0.0
    sp = abs(m["spearman"]) if m["spearman"] is not None else 0.0
    level = 0
    if r >= 0.75 and n >= 40:
        level = 1
    if r >= 0.90 and n >= 80 and min(halves) >= 0.80 and same_sign and sp >= 0.85:
        level = 2
    if (r >= 0.97 and n >= 150 and min(halves) >= 0.93 and same_sign and sp >= 0.95 and rd >= 0.6 and unique >= 15
            and wot_ok is True):
        level = 3
    if level >= 2 and unique < 6:
        level = 1
        why.append("de waarde heeft te weinig verschillende standen")
    if level == 2 and rd < 0.3:
        level = 1
        why.append("de veranderingen (verschillen tussen opeenvolgende metingen) volgen het signaal niet: kan een gedeelde trend zijn")
    if wot_ok is None and level >= 3:
        level = 2
    if r >= 0.97 and n >= 150 and wot_ok is not True:
        why.append("geen (bruikbaar) vol-gas-venster in de opname: 'hoog' is daarom niet mogelijk")
    if ambiguous:
        level = min(level, 1)
        why.append("een ander bekend signaal past bijna even goed: niet te onderscheiden")
    if knock:
        level = min(level, 2 if m.get("knock_clusters", 0) >= 3 else 1)
        why.append("klop is alleen indirect bekend: dit blijft een kandidaat")
    if n < 40:
        why.append(f"slechts {n} metingen")
    return LEVELS[level], why


# ============================================================================================================================
# analysis
# ============================================================================================================================
def _ref_label(col: str) -> str:
    return COLUMN_LABELS.get(col, col)


def analyse_trace(trace: dict, *, ecu: str = "", refs_wanted: list[str] | None = None, min_samples: int = 30) -> dict:
    """Propose what each recorded DID might be. Returns {"proposals": [...], "skipped": [...], "events": {...}, "notes": [...]}.

    A DID that never varies, has fewer than `min_samples` readings or matches nothing well enough gets no proposal; the reason is listed.
    """
    t, dids, raw, refs = trace_columns(trace)
    wanted = [c for c in (refs_wanted or DEFAULT_REFS) if c in refs and any(v is not None for v in refs[c])]
    series = {c: _Series(t, refs[c]) for c in wanted}
    windows = _wot_windows(t, refs)
    notes: list[str] = []
    if not windows:
        notes.append("Geen vol-gas-venster gevonden (nodig: toerental plus gaspedaal, gasklep of belasting). "
                     "Zonder dat is de hoogste zekerheid niet mogelijk.")
    skipped: list[dict] = []
    proposals: list[dict] = []
    trace_id = str(trace.get("id") or "")
    by_did: dict[str, list[int]] = {}
    for i, d in enumerate(dids):
        if d is not None and raw[i] is not None:
            by_did.setdefault(d, []).append(i)
    knock_rows = refs.get("klop")
    knock_events = [i for i, v in enumerate(knock_rows or []) if v is not None and v > 0]
    for did, idx in sorted(by_did.items()):
        if len(idx) < min_samples:
            skipped.append({"did": did, "reason": f"te weinig metingen ({len(idx)} van minstens {min_samples})"})
            continue
        lengths = {len(raw[i]) for i in idx}
        if len(lengths) != 1:
            skipped.append({"did": did, "reason": "de lengte van het antwoord wisselt: niet te duiden"})
            continue
        length = lengths.pop()
        cand_t = [t[i] for i in idx]
        if all(raw[i] == raw[idx[0]] for i in idx):
            skipped.append({"did": did, "reason": "de waarde verandert nooit in deze opname (waarschijnlijk configuratie)"})
            continue
        best: dict | None = None
        alts: list[dict] = []
        for it in interpretations(length):
            vals = [it["fn"](raw[i]) for i in idx]
            uniq = len(set(vals))
            if uniq < 3:
                continue
            scored: list[tuple[float, str, dict]] = []
            for col, ser in series.items():
                m = _eval_pair(cand_t, vals, ser)
                if m is not None and m["n"] >= min_samples:
                    scored.append((abs(m["r"]), col, m))
            if not scored:
                continue
            scored.sort(key=lambda s: -s[0])
            top = scored[0]
            second = scored[1] if len(scored) > 1 else None
            cand = {"interp": it, "values": vals, "unique": uniq, "ref": top[1], "m": top[2],
                    "second": (second[1], second[0]) if second else None}
            alts.append(cand)
        if not alts:
            skipped.append({"did": did, "reason": "past met geen enkele uitlezing op een bekend signaal"})
            continue
        alts.sort(key=lambda c: -abs(c["m"]["r"]))
        best = alts[0]
        m = best["m"]
        ref = best["ref"]
        sec = best["second"]
        ambiguous = bool(sec and abs(m["r"]) - sec[1] < 0.02 and sec[0] != ref)
        wot_ok: bool | None = None
        event: dict | None = None
        if windows:
            mask_c = _mask(cand_t, windows)
            dc, nin, nout = _cohen_d(best["values"], mask_c)
            rser = series[ref]
            rvals = [rser.at(x) for x in cand_t]
            pairs = [(v, mk) for v, mk in zip(rvals, mask_c) if v is not None]
            dr, _, _ = _cohen_d([p[0] for p in pairs], [p[1] for p in pairs]) if len(pairs) > 6 else (None, 0, 0)
            if dc is not None and dr is not None:
                wot_ok = (dc * dr > 0) and abs(dc) >= 0.8 and abs(dr) >= 0.8
                event = {"kind": "wot", "d_candidate": round(dc, 2), "d_reference": round(dr, 2), "rows_in": nin, "rows_out": nout,
                         "same_direction": dc * dr > 0}
            else:
                event = {"kind": "wot", "note": "te weinig metingen in of buiten het vol-gas-venster"}
        knock_flag = ref in KNOCK_REFS
        knock_info = None
        if knock_events and "rpm" in refs and "load" in refs:
            knock_info = _knock_test(cand_t, best["values"], series, t, knock_rows or [], windows)
            if knock_info and knock_info["candidate"]:
                m["knock_clusters"] = knock_info["clusters"]
        level, why = grade(m, unique=best["unique"], wot_ok=wot_ok, ambiguous=ambiguous, knock=knock_flag)
        kind = "gelijkend"
        if knock_flag:
            kind = "klop_kandidaat"
        fit = m["fit"]
        # a knock-only candidate: the event test alone (no continuous reference) can still make a weak proposal
        if level == "geen" and knock_info and knock_info["candidate"]:
            kind, level = "klop_kandidaat", "laag"
            why = ["alleen gebaseerd op een verschil rond klop-gebeurtenissen (na correctie voor toerental en belasting)"]
            ref = "klop"
            fit = None
        if level == "geen":
            skipped.append({"did": did, "reason": f"beste treffer is te zwak (|r|={abs(m['r']):.2f} met {_ref_label(ref)})"})
            continue
        it = best["interp"]
        expr = None
        if ref == "klop":
            expr = it["expr"]                          # an on/off indicator has no physical scale to fit: raw reading, unit unknown
        elif fit is not None and abs(fit["a"]) > 1e-12:
            try:
                expr = scaled_expression(it["expr"], fit["a"], fit["b"])
            except DiscoverError:
                expr = None
        pid = "pr_" + hashlib.sha1(f"{trace_id}|{did}|{it['id']}".encode()).hexdigest()[:12]
        unit = COLUMN_UNITS.get(ref, "") if ref != "klop" else ""
        r_txt = f"{m['r']:+.2f}"
        if kind == "klop_kandidaat":
            text = (f"DID {did} is een kandidaat voor een klop- of ontstekingsterugname-signaal (r={r_txt} met "
                    f"{_ref_label(ref)}, n={m['n']}). Welke cilinder het is blijft onbekend.")
        else:
            text = f"DID {did} lijkt op {_ref_label(ref)} (r={r_txt}, n={m['n']}), zekerheid {level}. Bewijs, geen garantie."
        alternatives = [{"interp": a["interp"]["id"], "ref": a["ref"], "r": round(a["m"]["r"], 3)} for a in alts[1:4]]
        proposals.append({
            "id": pid, "trace": trace_id, "ecu": ecu or str(trace.get("ecu") or ""), "did": did, "length": length,
            "interp": it["id"], "interp_label": it["label"], "raw_expression": it["expr"], "expression": expr,
            "kind": kind, "matches": ref, "matches_label": _ref_label(ref), "unit": unit, "confidence": level,
            "evidence": {"r": round(m["r"], 4), "spearman": _r4(m["spearman"]), "r_diff": _r4(m["r_diff"]),
                         "r_half": [_r4(x) for x in m["r_half"]], "n": m["n"], "lag_s": m["lag_s"], "unique_values": best["unique"],
                         "fit": ({"a": fit["a"], "b": fit["b"], "r2": round(fit["r2"], 4), "rmse": round(fit["rmse"], 4),
                                  "relative_rmse": round(fit["rmse"] / fit["y_range"], 4) if fit["y_range"] > 0 else None}
                                 if fit else None),
                         "event": event, "knock": knock_info, "ambiguous_with": (sec[0] if ambiguous and sec else None)},
            "held_back_by": why, "alternatives": alternatives, "text_nl": text, "status": "voorstel", "created": time.time()})
    proposals.sort(key=lambda p: (-LEVELS.index(p["confidence"]), -abs(p["evidence"]["r"])))
    _mark_cylinder_groups(proposals)
    return {"proposals": proposals, "skipped": skipped, "events": {"wot_windows": len(windows), "knock_rows": len(knock_events)},
            "notes": notes}


def _r4(v: float | None) -> float | None:
    return None if v is None else round(v, 4)


def _mark_cylinder_groups(props: list[dict]) -> None:
    """Consecutive knock candidates with equal length may be one value per cylinder. A hint only: which cylinder is unknown."""
    ks = sorted((p for p in props if p["kind"] == "klop_kandidaat"), key=lambda p: int(p["did"], 16))
    run: list[dict] = []
    for p in ks + [None]:                                       # type: ignore[list-item]
        if p is not None and run and int(p["did"], 16) == int(run[-1]["did"], 16) + 1 and p["length"] == run[-1]["length"]:
            run.append(p)
            continue
        if len(run) >= 2:
            for q in run:
                q["group_hint_nl"] = (f"{len(run)} opeenvolgende DID's met dezelfde lengte lijken allemaal op klop: mogelijk een "
                                      "waarde per cilinder. Welke cilinder bij welke DID hoort is onbekend.")
        run = [p] if p is not None else []


def _knock_test(cand_t: list[float], vals: list[float], series: dict[str, _Series], t_all: list[float],
                knock: list[float | None], windows: list[tuple[float, float]]) -> dict | None:
    """Does the candidate jump when the indirect knock indicator fires, once rpm and load are taken out?"""
    ks = _Series(t_all, knock)
    rs, ls = series.get("rpm"), series.get("load")
    if rs is None or ls is None or not ks.t:
        return None
    ev, y, z1, z2, tt = [], [], [], [], []
    for x, v in zip(cand_t, vals):
        k, r, ld = ks.at(x), rs.at(x), ls.at(x)
        if k is None or r is None or ld is None:
            continue
        ev.append(k > 0)
        y.append(v)
        z1.append(r)
        z2.append(ld)
        tt.append(x)
    n_ev = sum(ev)
    if n_ev < 3 or len(ev) - n_ev < 20:
        return {"candidate": False, "events": n_ev, "clusters": 0, "note": "te weinig klop-gebeurtenissen of te weinig rustige metingen"}
    res = residualise(y, z1, z2)
    if res is None:
        return {"candidate": False, "events": n_ev, "clusters": 0, "note": "toerental en belasting varieerden te weinig om te corrigeren"}
    d, _, _ = _cohen_d(res, ev)
    clusters = 0
    last = -1e9
    for x, e in zip(tt, ev):
        if e:
            if x - last > 2.0:
                clusters += 1
            last = x
    # both directions count: a retard value rises, a knock-correction counter rises, an advance value falls
    cand = d is not None and abs(d) >= 1.0 and clusters >= 2
    return {"candidate": cand, "effect_size_d": None if d is None else round(d, 2), "events": n_ev, "clusters": clusters,
            "corrected_for": ["toerental", "belasting"]}


# ============================================================================================================================
# probing (bounded reads)
# ============================================================================================================================
def parse_dids(spec: Any) -> list[int]:
    """Explicit DID list (hex strings) or {"from","to"} window. Never more than MAX_WINDOW."""
    out: list[int] = []
    if isinstance(spec, dict):
        lo, hi = spec.get("from"), spec.get("to")
        try:
            lo_i = int(lo, 16) if isinstance(lo, str) else lo
            hi_i = int(hi, 16) if isinstance(hi, str) else hi
        except ValueError as e:
            raise DiscoverError(_t("Een DID-bereik loopt van 0000 tot FFFF (hex).")) from e
        if isinstance(lo_i, bool) or isinstance(hi_i, bool) or not isinstance(lo_i, int) or not isinstance(hi_i, int):
            raise DiscoverError(_t("Geef 'from' en 'to' als hex-tekst of getal."))
        out = list(range(lo_i, hi_i + 1)) if hi_i >= lo_i and hi_i - lo_i < 100000 else []
        if not out:
            raise DiscoverError(_t("Het begin van het DID-bereik ligt na het einde."))
    elif isinstance(spec, list):
        for d in spec:
            m = DID_RE.match(d.strip()) if isinstance(d, str) else None
            if m is None:
                raise DiscoverError(_t("Een DID is 4 hex-tekens, bv. 1A2B."))
            out.append(int(m.group(2), 16))
        out = list(dict.fromkeys(out))
    else:
        raise DiscoverError(_t("Geef 'dids' (lijst) of een bereik {from, to}."))
    if not out:
        raise DiscoverError(_t("Geen DID's opgegeven."))
    if any(not 0 <= d <= 0xFFFF for d in out):
        raise DiscoverError(_t("Een DID loopt van 0000 tot FFFF."))
    if len(out) > MAX_WINDOW:
        raise DiscoverError(_t("Op de motorcomputer lees je hoogstens {MAX_WINDOW} DID's per keer (een groter bereik in één keer weigert AutoCAN bewust). Deel het bereik in stukken.", MAX_WINDOW=MAX_WINDOW))
    return out


class Prober:
    """Bounded, read-only DID probe built on the existing DidScanner (0x22 only, two rounds so unchanging values stand out)."""

    def __init__(self, adapter: Callable[[], Any], *, pace: float = PROBE_PACE_S, sweep_gap: float = 1.0,
                 read_timeout: float = READ_TIMEOUT):
        self.scanner = DidScanner(adapter, pace=pace, sweep_gap=sweep_gap, read_timeout=read_timeout)

    async def run(self, job: Any, ecu: dict, dids: list[int], safety: Callable[[], Awaitable[str | None]] | None = None) -> dict:
        """Read the DIDs (consecutive runs are swept by the scanner, other DIDs one by one) and return the merged result."""
        key = str(ecu.get("key") or f"{ecu.get('tx_id', 0):x}")
        merged: dict[int, dict] = {}
        protected = 0
        stopped = None
        for lo, hi in _runs(sorted(dids)):
            await self.scanner.run(job, ecu, lo, hi, safety=safety)
            res = self.scanner.results(key)
            for d in res["dids"]:
                merged[d["did"]] = {**d, "did": f"{d['did']:04X}"}
            protected += res["protected"]
            if res["stopped"]:
                stopped = res["stopped"]
                break
        return {"ecu": key, "dids": [merged[k] for k in sorted(merged)], "protected": protected, "stopped": stopped,
                "complete": stopped is None, "requested": len(dids)}


def _runs(dids: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for d in dids:
        if out and out[-1][1] + 1 == d:
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


# ============================================================================================================================
# recorder
# ============================================================================================================================
class CandidateRecorder:
    """Reads the candidate DIDs round-robin and stores each read next to the known signals at that moment."""

    def __init__(self, uds_factory: Callable[[], Any], bus: Any, home: Path | None = None, *, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._uds_factory = uds_factory
        self._bus = bus
        self._home = Path(home) if home is not None else None
        self._clock = clock
        self._sleep = sleep
        self._task: asyncio.Task | None = None
        self._rec: dict | None = None
        self.last_id: str | None = None
        self.stopped_reason: str | None = None
        self.started_by: str = "mens"
        self._stop_by: str | None = None

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> dict:
        r = self._rec
        return {"active": self.active, "id": (r or {}).get("id"), "rows": len((r or {}).get("t", [])),
                "dids": (r or {}).get("dids", []), "ecu": (r or {}).get("ecu"), "started_by": self.started_by,
                "stopped_reason": self.stopped_reason, "last_id": self.last_id}

    def start(self, ecu_key: str, dids: list[int], *, per_did_hz: float = DEFAULT_PER_DID_HZ, refs: list[str] | None = None,
              name: str = "", max_seconds: float = MAX_RECORD_S, safety: Callable[[], Awaitable[str | None]] | None = None,
              by: str = "mens") -> str:
        if self.active:
            raise Busy(_t("Er loopt al een opname van kandidaat-DID's; stop die eerst."))
        if not dids or len(dids) > MAX_CANDIDATES:
            raise DiscoverError(_t("Kies 1 tot {MAX_CANDIDATES} DID's om op te nemen.", MAX_CANDIDATES=MAX_CANDIDATES))
        if isinstance(per_did_hz, bool) or not isinstance(per_did_hz, (int, float)) or not 0.1 <= per_did_hz <= MAX_PER_DID_HZ:
            raise DiscoverError(_t("De frequentie per DID ligt tussen 0,1 en {MAX_PER_DID_HZ} Hz.", MAX_PER_DID_HZ=format(MAX_PER_DID_HZ, "g")))
        ref_cols = list(dict.fromkeys(refs or DEFAULT_REFS))
        bad = [c for c in ref_cols if c not in COLUMN_KEYS]
        if bad:
            raise DiscoverError(_t("Onbekend referentiesignaal '{v}'. Kies uit: {v2}.", v=str(bad[0])[:30], v2=', '.join(COLUMN_KEYS)))
        rate = min(MAX_REQ_PER_S, per_did_hz * len(dids))
        rid = "tr_" + uuid.uuid4().hex[:12]
        self.stopped_reason = None
        self.started_by = by
        self._stop_by = None
        self._rec = {"id": rid, "version": 1, "ecu": ecu_key, "by": by, "name": str(name)[:80], "started": self._clock(), "per_did_hz": per_did_hz,
                     "dids": [f"{d:04X}" for d in dids], "ref_columns": ref_cols,
                     "ref_keys": {c: COLUMN_KEYS[c] for c in ref_cols}, "t": [], "did": [], "hex": [],
                     "refs": {c: [] for c in ref_cols}, "units": {c: COLUMN_UNITS[c] for c in ref_cols}}
        self._task = asyncio.create_task(self._run(dids, rate, max_seconds, safety), name=f"discover-{rid}")
        return rid

    async def _run(self, dids: list[int], rate: float, max_seconds: float, safety) -> None:
        rec = self._rec
        assert rec is not None
        uds = self._uds_factory()
        t0 = self._clock()
        misses = 0
        i = 0
        period = 1.0 / rate
        reason = "Opname gestopt."
        try:
            while True:
                now = self._clock()
                if now - t0 >= max_seconds:
                    reason = f"De opname stopte na {int(max_seconds // 60)} minuten (de grens)."
                    break
                if len(rec["t"]) >= MAX_ROWS:
                    reason = "De opname is vol."
                    break
                if safety is not None and i % 50 == 0:
                    why = await safety()
                    if why:
                        reason = why
                        break
                did = dids[i % len(dids)]
                i += 1
                data: bytes | None = None
                try:
                    data = await uds.read_did(did, timeout=READ_TIMEOUT)
                    misses = 0
                except NotConnected:
                    reason = "De verbinding viel weg; de opname tot hier is bewaard."
                    break
                except UdsNegative as e:
                    misses = 0 if e.nrc in (0x31, 0x33, 0x22) else misses + 1
                except (NoData, AdapterTimeout, AdapterError):
                    misses += 1
                if misses >= MAX_MISSES:
                    reason = f"De module antwoordde {MAX_MISSES} keer na elkaar niet meer; de opname tot hier is bewaard."
                    break
                tnow = self._clock()
                rec["t"].append(round(tnow - t0, 3))
                rec["did"].append(f"{did:04X}")
                rec["hex"].append(data.hex() if data is not None else None)
                for c in rec["ref_columns"]:
                    rec["refs"][c].append(_num(self._bus.fresh(rec["ref_keys"][c], 1.5, now=tnow)))
                await self._sleep(max(0.0, period - (self._clock() - tnow)))
        except asyncio.CancelledError:
            who = self._stop_by or "mens"
            reason = "Opname gestopt door jou." if who == "mens" else f"Opname gestopt door {who}."
            raise
        except Exception as e:                                         # never leave a half-open recording without a reason
            log.exception("opname mislukt")
            reason = f"De opname stopte door een fout: {type(e).__name__}."
        finally:
            self.stopped_reason = reason
            self._save()

    def _save(self) -> None:
        rec = self._rec
        if rec is None or self._home is None:
            return
        out = dict(rec)
        out["finished"] = self._clock()
        out["stopped_reason"] = self.stopped_reason
        d = _dir(self._home) / "traces"
        d.mkdir(parents=True, exist_ok=True)
        write_text_durable(d / f"{rec['id']}.json", json.dumps(out, ensure_ascii=False))
        self.last_id = rec["id"]

    async def stop(self, by: str = "mens") -> str | None:
        task = self._task
        if task is None:
            return self.last_id
        self._stop_by = by
        if not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        return self.last_id


# ============================================================================================================================
# store: traces, proposals, requests, confirmed signals
# ============================================================================================================================
def _dir(home: Path | None) -> Path:
    p = (Path(home) if home is not None else paths.home()) / "tune" / "discover"
    p.mkdir(parents=True, exist_ok=True)
    return p


class DiscoverStore:
    """`state.json` = proposals + requests + confirmed signals, signed (HMAC) when a signer (the ImageStore) is given. A file that
    fails the check is moved aside and treated as empty: an edited file never confirms or requests anything."""

    def __init__(self, home: Path | None = None, signer: Any = None, clock: Callable[[], float] = time.time):
        self.home = Path(home) if home is not None else None
        self._signer = signer
        self._clock = clock
        self.proposals: dict[str, dict] = {}
        self.requests: dict[str, dict] = {}
        self.confirmed: dict[str, dict] = {}
        self.integrity = "ok"
        self._load()

    @property
    def path(self) -> Path:
        return _dir(self.home) / "state.json"

    def _body(self) -> dict:
        return {"proposals": list(self.proposals.values()), "requests": list(self.requests.values()),
                "confirmed": list(self.confirmed.values())}

    def _load(self) -> None:
        p = self.path
        if not p.exists():
            return
        try:
            raw = safe_loads(p.read_text(encoding="utf-8"))
            body = {k: raw[k] for k in ("proposals", "requests", "confirmed")}
            if not all(isinstance(v, list) for v in body.values()):
                raise ValueError("vorm")
            if self._signer is not None and not self._signer.check_sig(PURPOSE, body, raw.get("mac")):
                raise ValueError("handtekening")
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("discover-bestand genegeerd (%s)", e)
            quarantine(p)
            self.integrity = "beschadigd: genegeerd en apart gezet"
            return
        self.proposals = {x["id"]: x for x in body["proposals"] if isinstance(x, dict) and "id" in x}
        self.requests = {x["id"]: x for x in body["requests"] if isinstance(x, dict) and "id" in x}
        self.confirmed = {x["id"]: x for x in body["confirmed"] if isinstance(x, dict) and "id" in x}

    def save(self) -> None:
        body = self._body()
        out = dict(body)
        if self._signer is not None:
            out["mac"] = self._signer.sign(PURPOSE, body)
        write_text_durable(self.path, json.dumps(out, ensure_ascii=False))

    # traces
    def trace_path(self, trace_id: str) -> Path:
        if not isinstance(trace_id, str) or not ID_RE.match(trace_id) or not trace_id.startswith("tr_"):
            raise DiscoverError(_t("Ongeldige opname-id."))
        return _dir(self.home) / "traces" / f"{trace_id}.json"

    def load_trace(self, trace_id: str) -> dict:
        p = self.trace_path(trace_id)
        try:
            return safe_loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFound(_t("Deze opname bestaat niet (meer).")) from None
        except (OSError, ValueError):
            raise DiscoverError(_t("Deze opname is onleesbaar.")) from None

    def save_trace(self, trace: dict) -> str:
        tid = str(trace.get("id") or "")
        p = self.trace_path(tid)
        p.parent.mkdir(parents=True, exist_ok=True)
        write_text_durable(p, json.dumps(trace, ensure_ascii=False))
        return tid

    def list_traces(self) -> list[dict]:
        d = _dir(self.home) / "traces"
        out = []
        for f in sorted(d.glob("tr_*.json")) if d.exists() else []:
            try:
                t = safe_loads(f.read_text(encoding="utf-8"))
                out.append({"id": t["id"], "name": t.get("name", ""), "ecu": t.get("ecu", ""), "dids": t.get("dids", []),
                            "rows": len(t.get("t", [])), "started": t.get("started"), "stopped_reason": t.get("stopped_reason")})
            except (OSError, ValueError, KeyError):
                continue
        return out

    # proposals
    def add_proposals(self, items: list[dict]) -> list[dict]:
        for p in items:
            old = self.proposals.get(p["id"])
            if old is not None and old.get("status") != "voorstel":
                continue                                           # a decided proposal is never overwritten
            self.proposals[p["id"]] = p
        if len(self.proposals) > MAX_PROPOSALS:
            for k in [k for k, v in self.proposals.items() if v.get("status") != "bevestigd"][: len(self.proposals) - MAX_PROPOSALS]:
                del self.proposals[k]
        self.save()
        return items

    def get_proposal(self, pid: str) -> dict:
        p = self.proposals.get(pid) if isinstance(pid, str) else None
        if p is None:
            raise NotFound(_t("Dit voorstel bestaat niet (meer)."))
        return p


# ============================================================================================================================
# manager: ties probe, recorder, analysis and confirmation together
# ============================================================================================================================
def _require_human(human: Any, what: str) -> None:
    if human is not True:
        raise Blocked(_t("{what} doet alleen een mens in de app. Een agent kan het vragen via een verzoek.", what=what))


class DiscoverManager:
    def __init__(self, session: Any = None, mgr: Any = None, home: Path | None = None, store: DiscoverStore | None = None):
        self.session = session
        self.mgr = mgr
        self.home = Path(home) if home is not None else (getattr(mgr, "home", None))
        signer = getattr(mgr, "store", None) if mgr is not None else None
        self.store = store or DiscoverStore(self.home, signer if hasattr(signer, "sign") else None)
        self.recorder: CandidateRecorder | None = None
        self.probes: dict[str, dict] = {}

    # ---- helpers
    def _ecu(self, key: Any) -> dict:
        if not isinstance(key, str) or not key:
            raise DiscoverError(_t("Geef de module ('ecu'), bv. de sleutel uit de modulelijst."))
        if self.session is None:
            raise Unsupported(_t("Er is geen sessie."))
        return self.session._ecu(key)

    def _refuse_while_writing(self) -> None:
        f = getattr(self.mgr, "_refuse_while_writing", None)
        if callable(f):
            f()

    def _estop(self) -> None:
        g = getattr(self.session, "guard", None)
        if g is not None and getattr(g, "estop", False):
            raise Blocked(_t("De noodstop staat aan: pas na vrijgeven kan er weer gelezen worden."))

    def _physical(self, ecu: dict) -> int:
        tx = ecu.get("tx_id")
        if isinstance(tx, bool) or not isinstance(tx, int) or tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
            raise DiscoverError(_t("Deze module heeft geen eigen (fysiek) diagnose-adres; DID's lezen kan alleen fysiek."))
        return tx

    def _uds(self, ecu: dict) -> Any:
        ad = self.session._diag()
        return Uds(ad, ecu["tx_id"], ecu.get("rx_id"), bool(ecu.get("extended")), int(ecu.get("bus") or 0))

    def status(self) -> dict:
        r = self.recorder.status() if self.recorder else {"active": False}
        return {"notes": NOTES_NL, "limits": {"max_window": MAX_WINDOW, "max_candidates": MAX_CANDIDATES,
                                               "max_requests_per_second": MAX_REQ_PER_S, "max_per_did_hz": MAX_PER_DID_HZ,
                                               "max_record_seconds": MAX_RECORD_S, "lags_s": list(LAGS_S)},
                "reference_columns": [{"column": c, "label": COLUMN_LABELS[c], "unit": COLUMN_UNITS[c]} for c in COLUMN_KEYS],
                "recording": r, "traces": self.store.list_traces(), "proposals": len(self.store.proposals),
                "open_requests": sum(1 for q in self.store.requests.values() if q["status"] == "wacht"),
                "confirmed": len(self.store.confirmed), "integrity": self.store.integrity,
                "signed": self.store._signer is not None, "modules": self.modules()}

    def modules(self) -> list[dict]:
        """The modules of the last scan, for the module picker (key, name, critical). Empty before a scan."""
        out = []
        sess = self.session
        guard = getattr(sess, "guard", None)
        for e in ((getattr(sess, "vehicle", None) or {}).get("ecus") or [])[:64]:
            try:
                crit = bool(guard.is_critical_module(e)) if guard is not None else False
            except Exception:                    # a module without the fields the guard needs: treat as critical
                crit = True
            out.append({"key": str(e.get("key")), "name": str(e.get("name") or e.get("label") or e.get("key")),
                        "critical": crit})
        return out

    AGENT_DID_BUDGET_PER_HOUR = 256

    def _agent_gate(self, ecu: dict, critical: bool, author: str, n_dids: int) -> None:
        """Agents never probe/record critical modules (motor, brakes, airbag, steering ...) and get a per-module hourly DID budget;
        a human may (stilstand + accu rules still apply)."""
        if author != "agent":
            return
        if critical:
            raise Blocked(_t("Een agent mag geen DID's verkennen of opnemen op een kritieke module (motor, rem, airbag, stuur ...). Vraag de mens om de verkenning of opname zelf te starten in Tunen > Signalen; het spoor daarna analyseren (tune_signals_analyse) en een bevestiging vragen kan een agent wel."))
        now = time.monotonic()
        key = str(ecu.get("key"))
        hist = [(t, n) for t, n in getattr(self, "_agent_budget", {}).get(key, []) if now - t < 3600]
        if sum(n for _, n in hist) + n_dids > self.AGENT_DID_BUDGET_PER_HOUR:
            raise Blocked(_t("Een agent mag hoogstens {AGENT_DID_BUDGET_PER_HOUR} DID's per uur per module verkennen.", AGENT_DID_BUDGET_PER_HOUR=self.AGENT_DID_BUDGET_PER_HOUR))
        hist.append((now, n_dids))
        if not hasattr(self, "_agent_budget"):
            self._agent_budget = {}
        self._agent_budget[key] = hist

    # ---- 1. probe
    def probe_start(self, body: dict, *, author: str = "") -> dict:
        body = body if isinstance(body, dict) else {}
        ecu = self._ecu(body.get("ecu"))
        self._physical(ecu)
        self._estop()
        self._refuse_while_writing()
        dids = parse_dids(body.get("dids") if "dids" in body else {"from": body.get("from"), "to": body.get("to")})
        guard = self.session.guard
        if len(dids) > MAX_WINDOW:
            raise DiscoverError(_t("Hoogstens {MAX_WINDOW} DID's per keer.", MAX_WINDOW=MAX_WINDOW))
        critical = guard.is_critical_module(ecu)
        self._agent_gate(ecu, critical, author, len(dids))
        pid = "pb_" + uuid.uuid4().hex[:12]
        prober = Prober(self.session._diag)
        entry = {"id": pid, "ecu": ecu.get("key"), "critical": critical, "requested": len(dids), "by": author or "mens",
                 "state": "bezig", "result": None, "job": None}
        self.probes[pid] = entry
        if len(self.probes) > 20:
            self.probes.pop(next(iter(self.probes)))

        async def run(job) -> None:
            try:
                entry["result"] = await prober.run(job, ecu, dids, safety=self.session._didscan_safety)
                entry["state"] = "klaar"
                job.result = {"probe": pid}
            except BaseException:
                entry["state"] = "mislukt"
                raise

        job = self.session.jobs.start("did_scan", run)
        entry["job"] = job.id
        return {"probe": pid, "job": job.to_json(), "critical_module": critical,
                "note_nl": "Alleen-lezen (0x22), traag, en alleen bij stilstand met een gezonde accu." if critical else
                           "Alleen-lezen (0x22)."}

    def probe_result(self, pid: str) -> dict:
        e = self.probes.get(pid)
        if e is None:
            raise NotFound(_t("Deze verkenning bestaat niet (meer)."))
        res = e.get("result") or {}
        return {**{k: v for k, v in e.items() if k != "result"}, "result": res,
                "unchanged_hint_nl": "DID's die in de tweede ronde niet veranderden (changed=false) zijn waarschijnlijk configuratie; "
                                     "die met changed=true zijn kandidaten om op te nemen."}

    # ---- 2. record
    def _ref_pids(self, refs: list[str] | None) -> list[int]:
        """OBD mode-01 PIDs that feed the reference columns, so a recording has known signals next to each DID even when
        nothing else polls them (live view, datalog). Derived columns follow from their own inputs."""
        from ...kb import pids as kb_pids
        want = {COLUMN_KEYS[c] for c in (refs or DEFAULT_REFS) if c in COLUMN_KEYS}
        if "afgeleid.boost_kpa" in want:
            want |= {"map", "baro"}
        if "afgeleid.gaspedaal" in want:
            want |= {"throttle"}
        out = [d.pid for d in kb_pids.all() if d.key in want and not d.multi]
        return out[:8]

    async def _poll_refs(self, refs: list[str] | None) -> None:
        set_poll = getattr(self.session, "_set_poll", None)
        if not callable(set_poll):
            return
        from ...session.core import PollGroup
        pids = self._ref_pids(refs)
        if not pids:
            return
        set_poll("discover", PollGroup(pids, pids[:3], 100))       # fast: the DID read and its reference must line up
        try:
            await self.session._poll_sync()
        except Exception:                                   # polling is a help, never a reason to fail the recording
            log.warning("discover: referentiesignalen niet gestart", exc_info=True)

    async def _release_refs(self) -> None:
        set_poll = getattr(self.session, "_set_poll", None)
        if not callable(set_poll):
            return
        set_poll("discover", None)
        try:
            await self.session._poll_sync()
        except Exception:
            log.warning("discover: referentiesignalen niet gestopt", exc_info=True)

    async def record_start(self, body: dict, *, author: str = "", name: str = "") -> dict:
        body = body if isinstance(body, dict) else {}
        ecu = self._ecu(body.get("ecu"))
        self._physical(ecu)
        self._estop()
        self._refuse_while_writing()
        dids = parse_dids(body.get("dids"))
        if len(dids) > MAX_CANDIDATES:
            raise DiscoverError(_t("Neem hoogstens {MAX_CANDIDATES} DID's tegelijk op.", MAX_CANDIDATES=MAX_CANDIDATES))
        self._agent_gate(ecu, self.session.guard.is_critical_module(ecu), author, len(dids))
        if self.recorder is not None and self.recorder.active:
            raise Busy(_t("Er loopt al een opname van kandidaat-DID's; stop die eerst."))
        self.session._diag()
        by = "mens" if author != "agent" else (name or "agent:onbekend")
        self.recorder = CandidateRecorder(lambda: self._uds(ecu), self.session.bus, self.home)
        rid = self.recorder.start(str(ecu.get("key")), dids, per_did_hz=body.get("per_did_hz", DEFAULT_PER_DID_HZ),
                                  refs=body.get("refs"), name=str(body.get("name") or "")[:80],
                                  max_seconds=min(MAX_RECORD_S, float(body.get("max_seconds") or MAX_RECORD_S)),
                                  safety=self._record_safety, by=by)
        await self._poll_refs(body.get("refs"))
        task = self.recorder._task
        if task is not None:
            task.add_done_callback(lambda _t: asyncio.ensure_future(self._release_refs()))
        log.info("discover: opname %s door %s (%d DID's)", rid, by, len(dids))
        return {"id": rid, "status": self.recorder.status(),
                "note_nl": "Rijd (op een veilige, legale plek) een paar vol-gas-trekken en wat rustig rijden; de opname bevat dan het "
                           "verschil dat nodig is om iets te duiden."}

    async def _record_safety(self) -> str | None:
        g = getattr(self.session, "guard", None)
        if g is not None and getattr(g, "estop", False):
            return "Gestopt: de noodstop ging aan. De opname tot hier is bewaard."
        return None

    async def record_stop(self, *, author: str = "", name: str = "") -> dict:
        """Stop the recording. An agent never stops a recording a human started (it says so); the reason names who stopped."""
        if self.recorder is None:
            return {"id": None, "status": {"active": False}}
        if author == "agent" and self.recorder.active and self.recorder.started_by == "mens":
            raise Blocked(_t("Deze opname is door de mens gestart; alleen de mens stopt ze (Tunen > Signalen)."))
        tid = await self.recorder.stop(by="mens" if author != "agent" else (name or "agent:onbekend"))
        await self._release_refs()
        return {"id": tid, "status": self.recorder.status()}

    def record_status(self) -> dict:
        return self.recorder.status() if self.recorder else {"active": False}

    # ---- 3. analyse
    def analyse(self, body: dict, *, author: str = "") -> dict:
        body = body if isinstance(body, dict) else {}
        trace = self.store.load_trace(body.get("trace"))
        refs = body.get("refs")
        if refs is not None and (not isinstance(refs, list) or not all(isinstance(c, str) for c in refs)):
            raise DiscoverError(_t("'refs' moet een lijst kolomnamen zijn."))
        ms = body.get("min_samples", 30)
        if isinstance(ms, bool) or not isinstance(ms, int) or not 10 <= ms <= 5000:
            raise DiscoverError(_t("'min_samples' ligt tussen 10 en 5000."))
        res = analyse_trace(trace, refs_wanted=refs, min_samples=ms)
        for p in res["proposals"]:
            p["by"] = author or "mens"
        self.store.add_proposals(res["proposals"])
        return {**res, "trace": trace.get("id"), "note_nl": NOTES_NL[0]}

    def list_proposals(self, *, status: str | None = None, trace: str | None = None) -> dict:
        items = [p for p in self.store.proposals.values() if (status is None or p["status"] == status)
                 and (trace is None or p["trace"] == trace)]
        items.sort(key=lambda p: (-LEVELS.index(p["confidence"]), -abs(p["evidence"]["r"])))
        return {"items": items, "notes": NOTES_NL}

    # ---- 4. confirm (human) / request (agent)
    def _entry_for(self, p: dict, name: str, reason: str, by: str) -> dict:
        if p["kind"] == "klop_kandidaat" and not name.startswith("kandidaat_"):
            name = ("kandidaat_" + name)[:24]
        if not NAME_RE.match(name):
            raise DiscoverError(_t("De naam is kleine letters, cijfers en _ (hoogstens 24, begint met een letter)."))
        expr = p.get("expression")
        if not expr:
            raise DiscoverError(_t("Voor dit voorstel is geen formule af te leiden; het kan niet als eigen signaal bewaard worden."))
        ecu = self._ecu(p["ecu"])
        addr = self._physical(ecu)
        header = f"{addr:X}"
        ev = p["evidence"]
        return {"name": name, "header": header, "command": "22" + p["did"], "expression": expr, "unit": p.get("unit") or "",
                "source": f"autocan-discover: correlatie met {p['matches_label']} (r={ev['r']:+.2f}, n={ev['n']}), zekerheid {p['confidence']}"[:200],
                "confidence": "unverified" if p["confidence"] in ("geen", "laag") else "uncertain",
                "note": (f"{p['text_nl']} {reason}".strip())[:300],
                "rax": ""}

    def confirm(self, pid: str, body: dict, *, human: Any, request: str | None = None) -> dict:
        """Turn a proposal into a custom PID and a logger entry. Human only."""
        _require_human(human, "Een signaal bevestigen")
        body = body if isinstance(body, dict) else {}
        if body.get("confirm") is not True:
            raise DiscoverError(_t("Bevestig met confirm: true. Je geeft hiermee aan dat je de aanwijzingen hebt bekeken."))
        p = self.store.get_proposal(pid)
        if p["status"] == "bevestigd":
            raise DiscoverError(_t("Dit voorstel is al bevestigd."))
        if p["confidence"] in ("geen", "laag") and body.get("accept_low") is not True:
            raise DiscoverError(_t("Dit voorstel heeft maar een lage zekerheid. Bevestig toch met accept_low: true als je het zelf gecontroleerd hebt, of neem meer data op."))
        name = str(body.get("name") or "")
        if not name:
            raise DiscoverError(_t("Geef het signaal een naam (kleine letters, cijfers, _)."))
        entry = self._entry_for(p, name, str(body.get("reason") or "")[:100], "mens")
        name = entry["name"]                                               # knock candidates got their "kandidaat_" prefix
        veh = getattr(self.session, "vehicles", None) if self.session is not None else None
        customs = getattr(veh, "customs", None)
        saved = None
        if customs is not None:
            saved = customs.add(dict(entry))                                   # validates by compiling (BadRequest)
        else:
            from ...vehicles.custom_pids import entry_to_command
            entry_to_command({**entry, "id": f"tune_{name}"})                  # at least validate it
        log_entry = {"name": name, "address": entry["header"], "did": p["did"], "expression": entry["expression"], "unit": entry["unit"],
                     "source": entry["source"], "note": entry["note"]}
        p["status"] = "bevestigd"
        p["confirmed_as"] = name
        rec = {"id": p["id"], "name": name, "ecu": p["ecu"], "did": p["did"], "kind": p["kind"], "matches": p["matches"],
               "confidence": p["confidence"], "custom_pid": (saved or {}).get("id"), "log_entry": log_entry, "at": time.time(),
               "request": request}
        self.store.confirmed[p["id"]] = rec
        self.store.save()
        return {"confirmed": rec, "custom_pid_saved": saved is not None,
                "use_in_logger_nl": "Zet 'log_entry' in 'dids' van POST /api/tune/logs/config om dit signaal mee te loggen."}

    def confirmed(self) -> dict:
        return {"items": list(self.store.confirmed.values()), "log_dids": [c["log_entry"] for c in self.store.confirmed.values()]}

    def request_confirm(self, pid: str, body: dict, *, author: str) -> dict:
        """An agent (or a human who prefers it) asks for a confirmation; only approve_request by a human saves anything."""
        body = body if isinstance(body, dict) else {}
        p = self.store.get_proposal(pid)
        if p["status"] != "voorstel":
            raise DiscoverError(_t("Dit voorstel is al behandeld."))
        name = str(body.get("name") or "")
        reason = str(body.get("reason") or "").strip()
        if not reason:
            raise DiscoverError(_t("Geef kort aan waarom je dit signaal wilt bewaren (reden)."))
        self._entry_for(p, name, "", author)                               # refuse unusable requests now
        self._expire()
        if sum(1 for q in self.store.requests.values() if q["status"] == "wacht") >= MAX_REQUESTS:
            raise DiscoverError(_t("Er staan te veel verzoeken open; laat er eerst een paar beoordelen."))
        for q in self.store.requests.values():
            if q["status"] == "wacht" and q["proposal"] == pid:
                raise DiscoverError(_t("Voor dit voorstel staat al een verzoek open."))
        rid = "rq_" + uuid.uuid4().hex[:12]
        req = {"id": rid, "proposal": pid, "name": name, "reason": reason[:300], "by": str(author or "onbekend")[:80],
               "status": "wacht", "created": time.time(), "summary": p["text_nl"], "confidence": p["confidence"],
               "evidence": p["evidence"]}
        self.store.requests[rid] = req
        self.store.save()
        return req

    def _expire(self) -> None:
        now = time.time()
        for q in self.store.requests.values():
            if q["status"] == "wacht" and now - q["created"] > REQUEST_TTL:
                q["status"] = "verlopen"

    def list_requests(self) -> dict:
        self._expire()
        return {"items": sorted(self.store.requests.values(), key=lambda q: -q["created"])}

    def get_request(self, rid: str) -> dict:
        q = self.store.requests.get(rid) if isinstance(rid, str) else None
        if q is None:
            raise NotFound(_t("Dit verzoek bestaat niet (meer)."))
        return q

    def approve_request(self, rid: str, body: dict, *, human: Any) -> dict:
        _require_human(human, "Een verzoek goedkeuren")
        self._expire()
        q = self.get_request(rid)
        if q["status"] != "wacht":
            raise DiscoverError(_t("Dit verzoek staat op '{v}' en kan niet meer goedgekeurd worden.", v=q['status']))
        q["status"] = "bezig"                                              # one-shot, like tune/requests.py
        self.store.save()
        try:
            res = self.confirm(q["proposal"], {**(body or {}), "confirm": True, "name": q["name"], "reason": q["reason"]},
                               human=True, request=rid)
        except Exception as e:
            q["status"] = "wacht" if isinstance(e, DiscoverError) and "lage zekerheid" in str(e) else "mislukt"
            q["error"] = str(e)[:200]
            self.store.save()
            raise
        q["status"] = "goedgekeurd"
        q["decided"] = time.time()
        self.store.save()
        return {"request": q, **res}

    def reject_request(self, rid: str, body: dict, *, human: Any) -> dict:
        _require_human(human, "Een verzoek weigeren")
        q = self.get_request(rid)
        if q["status"] != "wacht":
            raise DiscoverError(_t("Dit verzoek staat op '{v}'.", v=q['status']))
        q["status"] = "geweigerd"
        q["decided"] = time.time()
        q["reject_reason"] = str((body or {}).get("reason") or "")[:200]
        self.store.save()
        return q

    def reject_proposal(self, pid: str, *, human: Any) -> dict:
        _require_human(human, "Een voorstel afwijzen")
        p = self.store.get_proposal(pid)
        if p["status"] == "bevestigd":
            raise DiscoverError(_t("Dit voorstel is al bevestigd."))
        p["status"] = "afgewezen"
        self.store.save()
        return p
