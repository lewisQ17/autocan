"""Relative compression: compare the cylinders while the starter motor turns the engine.

Every compression stroke costs the starter extra current, pulls the battery voltage a little lower and slows the crankshaft. A cylinder that leaks is
easier to turn, so its bump is smaller. The bumps are cut out of a trace (starter current, battery voltage, a sound card recording or fast engine speed
from CAN), put back in the order in which they came, and compared. The method is the public one behind every scope's relative compression test.

What it cannot do: say anything in bar, or notice that all cylinders are equally weak. Which cylinder is the low one is only known with a second
signal that marks cylinder 1 (the ignition or injection pulse) and the firing order.
"""
from __future__ import annotations

import csv
import io
import math
import re
import statistics
import struct
import wave
from typing import Any

from ...extras.common import nl
from ...i18n import t as _t
from ...session.errors import BadRequest

KINDS = ("stroom", "spanning", "toerental", "geluid")
CRANK_RPM = (90.0, 420.0)
MIN_SAMPLES = 8                 # per compression stroke; fewer and the top of a bump is a guess
MIN_CYCLES = 3
GRID_HZ = 500.0
MAX_ROWS = 2_000_000
MAX_BYTES = 30_000_000
GOOD, WEAK = 88.0, 75.0         # percent of the best cylinder: rule of thumb
ORDERS = {3: "1-2-3", 4: "1-3-4-2", 5: "1-2-4-5-3", 6: "1-5-3-6-2-4", 8: "1-8-4-3-6-5-7-2"}
UNIT = re.compile(r"\b(ns|us|µs|μs|ms|s)\b", re.I)
SCALE = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "μs": 1e-6, "ms": 1e-3, "s": 1.0}


# ---- files --------------------------------------------------------------------------------------------------------------------------------
def read_wav(data: bytes) -> tuple[list[float], list[float], list[float] | None]:
    try:
        with wave.open(io.BytesIO(data)) as w:
            ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
    except (wave.Error, EOFError, struct.error, ValueError) as e:
        raise BadRequest(_t("Dit geluidsbestand kan niet gelezen worden. Bewaar het als gewoon wav-bestand (PCM, 16 bits).")) from e
    if rate <= 0 or width not in (1, 2, 3, 4) or ch < 1:
        raise BadRequest(_t("Dit geluidsbestand kan niet gelezen worden. Bewaar het als gewoon wav-bestand (PCM, 16 bits)."))
    size = width * ch
    step = max(1, int(rate / (4 * GRID_HZ)))               # a sound card gives far more than needed: average a few samples into one
    n = len(raw) // size

    def channel(c: int) -> list[float]:
        pick = bytearray()
        for b in range(width):
            pick += raw[c * width + b:n * size:size]
        planes = [pick[i * n:(i + 1) * n] for i in range(width)]
        if width == 1:
            vals = [x - 128 for x in planes[0]]
        else:
            top = 1 << (8 * width - 1)
            vals = [sum(p[i] << (8 * b) for b, p in enumerate(planes)) for i in range(n)]
            vals = [x - 2 * top if x >= top else x for x in vals]
        return [sum(vals[i:i + step]) / step for i in range(0, n - step + 1, step)]
    a = channel(0)
    return [i * step / rate for i in range(len(a))], a, channel(1) if ch > 1 else None


def read_table(data: bytes) -> tuple[list[float], list[float], list[float] | None]:
    """Column 1 is time, column 2 the signal, an optional column 3 marks cylinder 1. Decimal comma and units in the heading are understood."""
    text = data.decode("utf-8-sig", "replace")
    first = next((ln for ln in text.splitlines()[:80] if re.search(r"\d[;,\t ]+-?\d", ln)), "")
    sep = ";" if ";" in first else "\t" if "\t" in first else ","
    comma = sep != "," and "," in first
    t: list[float] = []
    v: list[float] = []
    m: list[float] = []
    scale = 1.0
    for row in csv.reader(io.StringIO(text), delimiter=sep):
        cells = [c.strip().replace(",", ".") if comma else c.strip() for c in row[:3]]
        if len(cells) < 2:
            continue
        try:
            nums = [float(c) for c in cells if c != ""]
        except ValueError:
            if not t and (u := UNIT.search(cells[0])):
                scale = SCALE[u[1].lower()]
            continue
        if len(nums) < 2 or not all(map(math.isfinite, nums)):
            continue
        t.append(nums[0] * scale)
        v.append(nums[1])
        m.append(nums[2] if len(nums) > 2 else math.nan)
        if len(t) >= MAX_ROWS:
            break
    return t, v, m if m and not any(math.isnan(x) for x in m) else None


def read_file(name: str, data: bytes) -> tuple[list[float], list[float], list[float] | None]:
    if len(data) > MAX_BYTES:
        raise BadRequest(_t("Het bestand is te groot. Knip er de startpoging uit, tien seconden is genoeg."))
    t, v, mark = read_wav(data) if data[:4] == b"RIFF" or name.lower().endswith(".wav") else read_table(data)
    if len(t) < 20:
        raise BadRequest(_t("Geen bruikbare meting gevonden. Nodig: een kolom tijd en een kolom met de gemeten waarde."))
    if any(b <= a for a, b in zip(t, t[1:])):
        raise BadRequest(_t("De eerste kolom is geen oplopende tijd."))
    return t, v, mark


# ---- the trace ----------------------------------------------------------------------------------------------------------------------------
def need_rate(cylinders: int) -> float:
    """Samples per second that are needed at a usual 250 turns per minute."""
    return MIN_SAMPLES * 250 / 60 * cylinders / 2


def _grid(t: list[float], v: list[float], hz: float) -> list[float]:
    """Evenly spaced: the average of what falls in a step, a straight line where nothing does."""
    n = int((t[-1] - t[0]) * hz) + 1
    total, count = [0.0] * n, [0] * n
    for a, x in zip(t, v):
        i = min(n - 1, int((a - t[0]) * hz + 0.5))
        total[i] += x
        count[i] += 1
    known = [i for i in range(n) if count[i]]
    out = [total[i] / count[i] if count[i] else 0.0 for i in range(n)]
    for a, b in zip(known, known[1:]):
        for i in range(a + 1, b):
            out[i] = out[a] + (out[b] - out[a]) * (i - a) / (b - a)
    return out


def _smooth(v: list[float], half: int) -> list[float]:
    if half < 1:
        return list(v)
    acc = [0.0]
    for x in v:
        acc.append(acc[-1] + x)
    n = len(v)
    return [(acc[min(n, i + half + 1)] - acc[max(0, i - half)]) / (min(n, i + half + 1) - max(0, i - half)) for i in range(n)]


def _beat(v: list[float], lo: int, hi: int) -> tuple[int, float]:
    """(lag, likeness 0..1) of the strongest repetition in this window."""
    mean = statistics.fmean(v)
    x = [a - mean for a in v]
    best = (0, 0.0)
    scores: dict[int, float] = {}
    stride = max(1, lo // 12)
    for lag in range(lo, min(hi, len(x) * 2 // 3) + 1, stride):
        a, b = x[:-lag], x[lag:]
        den = math.sqrt(sum(p * p for p in a) * sum(q * q for q in b))
        scores[lag] = sum(p * q for p, q in zip(a, b)) / den if den else 0.0
    if scores:
        top = max(scores.values())
        # twice the beat fits just as well: take the shortest lag that is nearly as good and a local top
        for lag, s in scores.items():
            if s >= 0.8 * top and s >= scores.get(lag - stride, -1) and s >= scores.get(lag + stride, -1):
                best = (lag, s)
                break
    return best


def _cranking(v: list[float], hz: float, cylinders: int) -> tuple[int, int, int] | None:
    """(first, last, samples per compression) of the stretch in which the starter turns at a steady pace."""
    lo = max(2, int(hz * 120 / (CRANK_RPM[1] * cylinders)))
    hi = int(hz * 120 / (CRANK_RPM[0] * cylinders)) + 1
    size = max(int(0.9 * hz), 3 * hi)
    flat = [a - b for a, b in zip(_smooth(v, max(0, lo // 6)), _smooth(v, hi))]
    hop = max(1, size // 5)
    runs: list[list[tuple[int, int, float]]] = [[]]
    for a in range(0, len(flat) - size + 1, hop):
        part = flat[a:a + size]
        lag, like = _beat(part, lo, hi)
        power = statistics.pstdev(part)
        last = runs[-1][-1] if runs[-1] else None
        if like >= 0.45 and lag and (last is None or (abs(lag - last[1]) <= 0.2 * last[1] and 0.4 <= power / (last[2] or 1) <= 2.5)):
            runs[-1].append((a, lag, power))
        elif runs[-1]:
            runs.append([(a, lag, power)] if like >= 0.45 and lag else [])
    runs = [r for r in runs if r]
    if not runs:
        return None
    # the longest stretch; of equals the one with the strongest bumps
    run = max(runs, key=lambda r: (len(r), statistics.median(x[2] for x in r)))
    return run[0][0], run[-1][0] + size, int(statistics.median(x[1] for x in run))


def _bumps(v: list[float], a: int, b: int, beat: int) -> list[tuple[float, float]]:
    """[(position, height)] of the bumps, one per beat, each measured from the two valleys beside it."""
    top = max(range(a, min(b, a + 2 * beat)), key=v.__getitem__)
    peaks, step = [top], float(beat)
    while True:
        mid = int(peaks[-1] + step)
        r = max(1, int(0.32 * step))
        if mid + r >= b:
            break
        peaks.append(max(range(mid - r, mid + r + 1), key=v.__getitem__))
        step += 0.3 * (min(1.25 * beat, max(0.75 * beat, peaks[-1] - peaks[-2])) - step)
    lows = [min(v[p:q + 1]) for p, q in zip(peaks, peaks[1:])]
    return [(peaks[i], v[peaks[i]] - (lows[i - 1] + lows[i]) / 2) for i in range(1, len(peaks) - 1)]


def analyse(t: list[float], v: list[float], kind: str, cylinders: int, mark: list[float] | None = None, order: str | None = None) -> dict:
    """{cylinders: [{slot, cylinder, percent, interval}], rpm, rate, cycles, verdict, why, trace}; `tell` adds the sentences"""
    if kind not in KINDS:
        raise BadRequest(_t("Kies wat er gemeten is: stroom, spanning, geluid of toerental."))
    if cylinders not in ORDERS:
        raise BadRequest(_t("Dit werkt voor 3, 4, 5, 6 of 8 cilinders."))
    gaps = sorted(b - a for a, b in zip(t, t[1:]))
    rate = 1 / gaps[len(gaps) // 2]
    need = need_rate(cylinders)
    if rate < need:
        raise BadRequest(_t("Deze meting heeft {a} waarden per seconde. Een startmotor perst bij deze motor ongeveer {p} keer per seconde een cilinder samen, dus er zijn er minstens {b} nodig. "
                            "Gewone OBD-waarden zijn daar te traag voor: gebruik een oscilloscoop, een geluidskaart of een opname van het CAN-verkeer.",
                            a=nl(rate, 0 if rate >= 10 else 1), p=nl(250 / 120 * cylinders, 0), b=nl(need, 0)))
    if t[-1] - t[0] > 300:
        raise BadRequest(_t("Deze meting duurt langer dan vijf minuten. Knip er de startpoging uit."))
    hz = min(rate, GRID_HZ)
    sign = -1.0 if kind in ("spanning", "toerental") else 1.0
    x = [sign * a for a in _grid(t, v, hz)]
    found = _cranking(x, hz, cylinders)
    if found is None:
        raise BadRequest(_t("Geen startpoging gevonden. Laat de startmotor vijf seconden draaien zonder dat de motor aanslaat en meet opnieuw."))
    a, b, beat = found
    if kind == "toerental":                                  # a value that is repeated in every message but refreshed now and then
        inside = [w for q, w in zip(t, v) if a <= (q - t[0]) * hz <= b]
        renewed = sum(p != q for p, q in zip(inside, inside[1:])) / ((b - a) / hz)
        if renewed < need / 2:
            raise BadRequest(_t("Het toerental verandert maar {a} keer per seconde in deze opname. Dat is te traag om cilinders uit elkaar te houden.", a=nl(renewed, 0)))
    y = _smooth(x, max(0, beat // 10))
    bumps = _bumps(y, a, b, beat)[1:]
    usual = statistics.median(h for _, h in bumps) if bumps else 0
    # where the engine fires up or the starter stops, the bumps are suddenly far smaller: the rest is not cranking any more
    end = next((i for i in range(cylinders, len(bumps) - 1) if max(h for _, h in bumps[i:i + cylinders]) < 0.35 * usual), len(bumps))
    bumps = bumps[:end]
    cycles = len(bumps) // cylinders
    if cycles < MIN_CYCLES:
        raise BadRequest(_t("Er zijn maar {a} volledige motorrondes gemeten, minstens {b} zijn nodig. Laat de startmotor langer draaien zonder dat de motor aanslaat.", a=cycles, b=MIN_CYCLES))
    bumps = bumps[:cycles * cylinders]
    slots = [[h for _, h in bumps[i::cylinders]] for i in range(cylinders)]
    mid = [statistics.median(s) for s in slots]
    best = max(mid)
    if best <= 0:
        raise BadRequest(_t("Geen startpoging gevonden. Laat de startmotor vijf seconden draaien zonder dat de motor aanslaat en meet opnieuw."))
    spread = [statistics.median(abs(h - m) for h in s) * 1.5 / best * 100 for s, m in zip(slots, mid)]
    unsure = 2 * max(spread) / math.sqrt(cycles)
    when = [p / hz for p, _ in bumps]
    per = (when[-1] - when[0]) / (len(when) - 1)
    if not CRANK_RPM[0] * 0.9 <= 120 / (per * cylinders) <= CRANK_RPM[1]:
        raise BadRequest(_t("Geen startpoging gevonden. Laat de startmotor vijf seconden draaien zonder dat de motor aanslaat en meet opnieuw."))
    inter = [statistics.median((when[j + 1] - when[j]) / per * 100 for j in range(i, len(when) - 1, cylinders)) for i in range(cylinders)]
    names, why = _names(t, mark, [(a_ + t[0]) for a_ in when], cylinders, order)
    rows = [{"slot": i + 1, "cylinder": names[i] if names else None, "percent": round(100 * m / best, 1), "interval": round(inter[i], 1), "unsure": round(spread[i], 1)} for i, m in enumerate(mid)]
    if names:
        rows.sort(key=lambda r: r["cylinder"])
    low = min(r["percent"] for r in rows) + unsure
    verdict = "onbekend" if max(spread) > 20 else "goed" if low >= GOOD else "slecht" if low < WEAK else "let op"
    lo_, hi_ = max(0, a - int(0.3 * hz)), min(len(x), b + int(0.3 * hz))
    stride = max(1, (hi_ - lo_) // 600)
    return {"kind": kind, "count": cylinders, "cylinders": rows, "rpm": round(120 / (per * cylinders)), "rate": round(rate), "cycles": cycles, "verdict": verdict, "why": why,
            "trace": {"step": stride / hz, "values": [round(sign * y[i], 4) for i in range(lo_, hi_, stride)],
                                          "tops": [[round((p - lo_ / hz) , 3), k % cylinders + 1] for k, p in enumerate(when)]}}


def tell(res: dict) -> dict:
    """The result with its sentences, in the language of who looks."""
    low = min(res["cylinders"], key=lambda r: r["percent"])
    who = _t("Cilinder {n}", n=low["cylinder"]) if low["cylinder"] else _t("De {n}e slag in de volgorde van ontsteking", n=low["slot"])
    text = {"onbekend": lambda: _t("De metingen verschillen te veel van ronde tot ronde. Gebruik een volle accu, meet opnieuw en laat de startmotor langer draaien."),
            "goed": lambda: _t("Alle cilinders kosten de startmotor ongeveer evenveel kracht.")}.get(
        res["verdict"], lambda: _t("{who} haalt {v} van de sterkste. Daar lekt waarschijnlijk druk weg: meet de echte compressie van die cilinder.", who=who, v=nl(low["percent"], 0, "%")))()
    missing = {"no_mark": lambda: _t("Welke cilinder het is, weet AutoCAN alleen met een tweede signaal dat cilinder 1 aanwijst, zoals de puls van bobine of verstuiver 1."),
               "no_order": lambda: _t("Vul de ontstekingsvolgorde van je motor in en open de meting opnieuw. Dan zegt AutoCAN welke cilinder het is."),
               "mark_unclear": lambda: _t("Het tweede signaal wijst niet één vaste cilinder aan. Bij veel motoren vonkt een bobine voor twee cilinders tegelijk.")}.get(res.get("why"))
    return {**res, "text": text, "missing": [missing()] if missing else [], "know": _t("Deze meting vergelijkt cilinders met elkaar. Zijn ze allemaal even zwak, dan zie je dat hier niet.")}


def _names(t: list[float], mark: list[float] | None, tops: list[float], n: int, order: str | None) -> tuple[list[int] | None, str | None]:
    """Cylinder number per slot from the marks of cylinder 1 and the firing order; None (with the reason) when that cannot be told."""
    if mark is None:
        return None, "no_mark"
    if not (order or "").strip():
        return None, "no_order"                                # engines with as many cylinders fire in different orders: never assume one
    want = [int(x) for x in re.findall(r"\d+", order)]
    if sorted(want) != list(range(1, n + 1)):
        raise BadRequest(_t("De ontstekingsvolgorde klopt niet. Schrijf ze zoals 1-3-4-2."))
    rest = statistics.median(mark)
    half = max(mark, key=lambda x: abs(x - rest))
    hits = [t[i] for i in range(1, len(mark)) if abs(mark[i] - rest) >= abs(half - rest) / 2 > abs(mark[i - 1] - rest)]
    per = (tops[-1] - tops[0]) / (len(tops) - 1)
    votes = [0] * n
    for h in hits:
        k = round((h - tops[0]) / per)
        if 0 <= k < len(tops):
            k = min(range(max(0, k - 2), min(len(tops), k + 3)), key=lambda j: abs(tops[j] - h))
            votes[k % n] += 1
    first = max(range(n), key=votes.__getitem__)
    if votes[first] < 2 or votes[first] < 0.7 * sum(votes):
        return None, "mark_unclear"
    out = [0] * n
    for i, c in enumerate(want):
        out[(first - want.index(1) + i) % n] = c
    return out, None
