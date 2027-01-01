"""What is normal on this bus, and what is different now: a new sender, a message that comes too often, a counter that jumps.

Own statistics over a recording or a live minute; listening only. A profile holds per id: how often, how long, which bits never changed and
which half bytes count up by one. A difference is a hint to look, never a proof: another drive also uses other functions of the car.
"""
from __future__ import annotations

import statistics
import time
from typing import Any, Iterable

from ..i18n import t as _t
from ..session.errors import BadRequest

MIN_FRAMES = 12                 # fewer messages say nothing about a pace
BLOCK, MAX_PER_ID = 2000, 20_000
MAX_IDS = 4000
Frames = list[tuple[float, bytes]]


def _bits(data: bytes) -> int:
    return int.from_bytes(data, "big")


def _counters(frames: Frames) -> dict[int, float]:
    """Half byte number -> share of the steps that were exactly one up (modulo 16)."""
    size = min(8, min((len(d) for _ts, d in frames), default=0))
    up = [0] * size * 2
    steps = len(frames) - 1
    for (_a, before), (_b, now) in zip(frames, frames[1:]):
        for i in range(size):
            x, y = before[i], now[i]
            if x != y:
                up[2 * i] += (y >> 4) - (x >> 4) in (1, -15)
                up[2 * i + 1] += (y & 15) - (x & 15) in (1, -15)
    return {n: c / steps for n, c in enumerate(up)} if steps > 0 else {}


def profile(frames: Frames) -> dict:
    """The habits of one id. `frames` may have holes (blocks out of a long recording): a gap of more than ten times the usual is no gap."""
    gaps = [b[0] - a[0] for a, b in zip(frames, frames[1:]) if b[0] >= a[0]]
    period = statistics.median(gaps) if len(gaps) >= MIN_FRAMES else None
    lens = sorted({len(d) for _ts, d in frames})
    longest = lens[-1] if lens else 0
    ones = zeros = (1 << longest * 8) - 1
    for _ts, d in frames:
        if len(d) == longest:
            v = _bits(d)
            ones &= v
            zeros &= ~v
    fixed = ones | zeros
    near = [g for g in gaps if period and g < period * 10]
    return {"n": len(frames), "period": period, "tight": bool(period and sum(abs(g - period) < period * 0.35 for g in near) >= 0.85 * len(near)),
            "quick": sum(g < period * 0.4 for g in near) / len(near) if near and period else 0.0, "lens": lens,
            "fixed": f"{fixed:0{longest * 2}x}" if longest else "", "ones": f"{ones:0{longest * 2}x}" if longest else "",
            "count": _counters(frames) if len(frames) >= MIN_FRAMES else {}}


def learn(traffic: Iterable[tuple[tuple[int, int, bool], Frames]]) -> list[dict]:
    """[(bus, id, 29-bit), frames] -> the rows that are kept."""
    out = []
    for (bus, ident, ext), frames in traffic:
        if not frames or len(out) >= MAX_IDS:
            continue
        p = profile(frames)
        out.append({"bus": bus, "id": ident, "x": ext, "n": p["n"], "lo": p["period"], "hi": p["period"], "tight": p["tight"], "lens": p["lens"],
                    "fixed": p["fixed"], "ones": p["ones"], "counters": [n for n, share in p["count"].items() if share >= 0.95]})
    return out


def merge(old: list[dict], new: list[dict]) -> list[dict]:
    """"This is normal too": what differed between the two is no longer a habit."""
    rows = {(r["bus"], r["id"], r["x"]): r for r in old}
    for r in new:
        key = (r["bus"], r["id"], r["x"])
        was = rows.get(key)
        if was is None:
            rows[key] = r
            continue
        both = [p for p in (was["lo"], was["hi"], r["lo"], r["hi"]) if p]
        same = len(was["fixed"]) == len(r["fixed"])
        fixed = int(was["fixed"] or "0", 16) & int(r["fixed"] or "0", 16) & ~(int(was["ones"] or "0", 16) ^ int(r["ones"] or "0", 16)) if same else 0
        size = len(was["fixed"])
        rows[key] = {**was, "n": was["n"] + r["n"], "lo": min(both, default=None), "hi": max(both, default=None), "tight": was["tight"] and r["tight"],
                     "lens": sorted(set(was["lens"]) | set(r["lens"])), "fixed": f"{fixed:0{size}x}", "ones": f"{int(was['ones'] or '0', 16) & fixed:0{size}x}",
                     "counters": [c for c in was["counters"] if c in r["counters"] or r["n"] < MIN_FRAMES]}
    return list(rows.values())


def compare(normal: list[dict], traffic: Iterable[tuple[tuple[int, int, bool], Frames]], seconds: float) -> dict:
    """{findings: [{kind, level, bus, id, x, ...}], checked}; level 2 = look at this first, 1 = often just another use of the car."""
    rows = {(r["bus"], r["id"], r["x"]): r for r in normal}
    buses = {r["bus"] for r in normal}
    seen, out = set(), []

    def add(key: tuple, kind: str, level: int, **more: Any) -> None:
        out.append({"kind": kind, "level": level, "bus": key[0], "id": key[1], "x": key[2], **more})
    for key, frames in traffic:
        if not frames or key[0] not in buses:
            continue
        seen.add(key)
        was, now = rows.get(key), profile(frames)
        if was is None:
            add(key, "new", 2, n=now["n"], period=now["period"])
            continue
        if set(now["lens"]) - set(was["lens"]):
            add(key, "length", 2, now=now["lens"][-1], was=was["lens"][-1])
        pace = now["period"]
        enough = now["n"] >= MIN_FRAMES and was["lo"] and pace
        if enough and was["tight"] and (now["quick"] > 0.15 or pace < was["lo"] * 0.6):
            add(key, "double", 2, now=pace, was=was["lo"])
        elif enough and was["tight"] and pace > was["hi"] * 1.7:
            add(key, "slow", 1, now=pace, was=was["hi"])
        jumps = [n for n in was["counters"] if now["count"].get(n, 1.0) < 0.8]
        if jumps:
            add(key, "counter", 2, place=jumps[0] // 2)
        if was["n"] >= 50 and len(was["fixed"]) == len(now["fixed"]):
            mask = int(was["fixed"] or "0", 16)
            moved = mask & (~int(now["fixed"] or "0", 16) | int(was["ones"] or "0", 16) ^ int(now["ones"] or "0", 16))
            if moved:
                add(key, "bits", 1, bits=f"{moved:0{len(was['fixed'])}x}")
    for key, r in rows.items():
        if key not in seen and r["lo"] and r["n"] >= MIN_FRAMES and seconds > r["hi"] * 20:
            add(key, "gone", 1, was=r["hi"])
    out.sort(key=lambda f: (-f["level"], f["bus"], f["x"], f["id"]))
    return {"findings": out, "checked": len(seen)}


def explain(f: dict) -> str:
    ms = lambda s: f"{s * 1000:.0f}" if s else "?"                         # noqa: E731
    kind = f["kind"]
    if kind == "new":
        return _t("Dit bericht was er eerst niet. Er kan een toestel bij gekomen zijn.")
    if kind == "length":
        return _t("Dit bericht telt nu {now} bytes, normaal {was}.", now=f["now"], was=f["was"])
    if kind == "double":
        return _t("Dit bericht komt vaker dan normaal. Mogelijk stuurt iemand mee onder dezelfde naam. Normaal om de {was} ms.", was=ms(f["was"]))
    if kind == "slow":
        return _t("Dit bericht komt trager: om de {now} ms, normaal om de {was} ms.", now=ms(f["now"]), was=ms(f["was"]))
    if kind == "counter":
        return _t("De teller in byte {n} springt. Dat gebeurt als er berichten tussen gestopt worden of verloren gaan.", n=f["place"])
    if kind == "gone":
        return _t("Dit bericht is weg.")
    return _t("Bits die altijd gelijk bleven, zijn nu anders.")


# ---- where the traffic comes from ------------------------------------------------------------------------------------------------------
def from_index(idx: Any) -> Iterable[tuple[tuple[int, int, bool], Frames]]:
    """A recording that is open in the analyser. Of a very busy id ten blocks, spread over the whole recording."""
    for n, e in enumerate(idx.ids):
        if e.get("kind") not in (None, "can"):
            continue
        tr = idx.track(n)
        starts = range(0, tr.n, BLOCK) if tr.n <= MAX_PER_ID else [i * (tr.n - BLOCK) // (MAX_PER_ID // BLOCK - 1) for i in range(MAX_PER_ID // BLOCK)]
        frames = []
        for a in starts:
            for i in range(a, min(tr.n, a + BLOCK)):
                ts, flags, data = tr.frame(i)
                if not flags & 4:                                            # our own messages are not the car's habit
                    frames.append((ts, data))
        yield (e["bus"], e["id"], e["x"]), frames


class Collector:
    """A live minute, fed by the monitor. Bounded; O(1) per frame."""

    def __init__(self, seconds: float):
        self.seconds, self.start = seconds, time.time()
        self.traffic: dict[tuple[int, int, bool], Frames] = {}

    def on_frame(self, f: Any) -> None:
        if f.error or not f.rx:
            return
        key = (f.bus, f.arb_id, f.extended)
        row = self.traffic.get(key)
        if row is None:
            if len(self.traffic) >= MAX_IDS:
                return
            row = self.traffic[key] = []
        if len(row) < MAX_PER_ID:
            row.append((f.ts, f.data))

    def need(self) -> Iterable[tuple[tuple[int, int, bool], Frames]]:
        if not self.traffic:
            raise BadRequest(_t("Er kwam geen enkel bericht binnen. Staat het contact aan?"))
        return list(self.traffic.items())
