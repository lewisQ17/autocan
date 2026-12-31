"""Playing part of a recording onto the bus, with a dry run first, and "narrow down": keep sending half until the one message that
does it is left. Both send through Sender, so the guard decides for every single frame."""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from ..core.model import Blocked, CanFrame
from ..i18n import t as _t
from ..session import recorder
from ..session.errors import BadRequest
from .filters import IdFilter
from .sending import CAR_GAP_S, Pace, Run, Sender

MAX_SCAN = 5_000_000         # frames read from one recording
MAX_FRAMES = 100_000         # frames in one playback
MAX_BISECT = 20_000
MAX_GAP_S = 2.0              # a longer pause in the recording is shortened to this
MAX_PLAY_S = 3600.0
MAX_IDS_SHOWN = 400


@dataclass(slots=True)
class Item:
    t: float                 # seconds since the first frame of the recording
    bus: int
    arb: int
    ext: bool
    data: bytes

    def to_json(self) -> dict:
        return {"t": round(self.t, 4), "b": self.bus, "id": self.arb, "x": self.ext, "d": self.data.hex()}


def parse_selection(body: dict) -> dict:
    name = body.get("name")
    if not isinstance(name, str):
        raise BadRequest(_t("Kies eerst een opname."))
    out: dict[str, Any] = {"name": name, "ids": IdFilter(body.get("ids") or "")}
    for key in ("from_s", "to_s"):
        v = body.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1e7):
            raise BadRequest(_t("De tijd moet een aantal seconden zijn."))
        out[key] = v
    if out["from_s"] is not None and out["to_s"] is not None and out["to_s"] <= out["from_s"]:
        raise BadRequest(_t("De eindtijd moet na de begintijd liggen."))
    bus = body.get("bus")
    if bus is not None and (isinstance(bus, bool) or not isinstance(bus, int) or not 0 <= bus <= 15):
        raise BadRequest(_t("Deze bus bestaat niet."))
    out["bus"] = bus
    speed = body.get("speed", 1)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0.1 <= speed <= 10:
        raise BadRequest(_t("De snelheid moet tussen 0,1 en 10 liggen."))
    out["speed"] = float(speed)
    return out


def load(sel: dict, limit: int = MAX_FRAMES) -> tuple[list[Item], dict]:
    """Runs in a thread: the chosen frames and what the recording holds. Error frames are not messages and are left out."""
    path = recorder.resolve(sel["name"])
    return choose(recorder.iter_frames(path), sel, limit)


def choose(frames: Iterable[CanFrame], sel: dict, limit: int = MAX_FRAMES) -> tuple[list[Item], dict]:
    ids: IdFilter = sel["ids"]
    lo, hi, to_bus = sel["from_s"], sel["to_s"], sel["bus"]
    out: list[Item] = []
    total, t0, last, chosen = 0, None, 0.0, 0
    per_id: Counter = Counter()
    for f in frames:
        total += 1
        if total > MAX_SCAN:
            raise BadRequest(_t("Deze opname is te groot om af te spelen. Knip er eerst een stuk uit."))
        if t0 is None:
            t0 = f.ts
        rel = max(0.0, f.ts - t0)
        last = max(last, rel)
        if f.error or (lo is not None and rel < lo) or (hi is not None and rel > hi):
            continue
        per_id[(f.bus, f.arb_id, f.extended)] += 1
        if not ids.passes(f.bus, f.arb_id, f.extended):
            continue
        chosen += 1
        if len(out) < limit:
            out.append(Item(rel, f.bus if to_bus is None else to_bus, f.arb_id, f.extended, bytes(f.data)))
    return out, {"total": total, "duration_s": round(last, 3), "chosen": chosen, "per_id": per_id}


class Plan:
    """What a playback will do: the frames that may go out, and per id why the others stay behind."""

    def __init__(self, sender: Sender, items: list[Item], info: dict, speed: float = 1.0):
        self.info = info
        self.speed = speed
        self.simulation = sender.simulation()
        self.items: list[Item] = []
        refused: Counter = Counter()
        reasons: dict[tuple, str] = {}
        memo: dict[tuple, str | None] = {}
        self.adapter = sender.adapter()             # what was judged for this connection is only sent on this connection
        buses = {b.index for b in self.adapter.info.buses}
        for it in items:
            key = (it.bus, it.arb, it.ext, it.data if sender.is_diag(it.arb, it.ext) else None)
            if key in memo:
                why = memo[key]
            else:
                why = _t("Deze adapter heeft geen bus {bus}.", bus=it.bus) if it.bus not in buses else sender.problem(it.arb, it.ext, it.bus, it.data)
                if len(memo) < 100_000:
                    memo[key] = why
            if why is None:
                self.items.append(it)
            else:
                k = (it.bus, it.arb, it.ext)
                refused[k] += 1
                reasons.setdefault(k, why)
        self.refused = [{"bus": b, "id": a, "x": x, "count": n, "reason": reasons[(b, a, x)]} for (b, a, x), n in refused.most_common(MAX_IDS_SHOWN)]
        self.refused_total = sum(refused.values())
        self.seconds = self._duration()

    def gap(self, i: int) -> float:
        """Seconds between frame i-1 and frame i."""
        d = min(MAX_GAP_S, max(0.0, self.items[i].t - self.items[i - 1].t)) / self.speed
        return d if self.simulation else max(d, CAR_GAP_S)

    def _duration(self) -> float:
        return sum(self.gap(i) for i in range(1, len(self.items)))

    def to_json(self) -> dict:
        per = self.info.get("per_id") or Counter()
        natural = sum(min(MAX_GAP_S, max(0.0, b.t - a.t)) / self.speed for a, b in zip(self.items, self.items[1:]))
        return {"total": self.info["total"], "duration_s": self.info["duration_s"], "chosen": self.info["chosen"], "will_send": len(self.items),
                "refused": self.refused, "refused_total": self.refused_total, "seconds": round(self.seconds, 1), "simulation": self.simulation,
                "stretched": self.seconds > natural * 1.05 + 0.5,
                "ids": [{"bus": b, "id": a, "x": x, "count": n} for (b, a, x), n in sorted(per.items())[:MAX_IDS_SHOWN]], "id_count": len(per)}

    def check(self) -> None:
        if self.info["chosen"] > len(self.items) + self.refused_total:
            raise BadRequest(_t("Dit zijn {n} berichten; er kunnen er hoogstens {top} tegelijk gekozen worden. Kies minder ID's of een kortere tijd.",
                                n=self.info["chosen"], top=len(self.items) + self.refused_total))
        if not self.items:
            raise BadRequest(_t("Er blijft niets over om te zenden."))
        if self.seconds > MAX_PLAY_S:
            raise BadRequest(_t("Dit zou langer dan een uur duren. Kies minder ID's of een kortere tijd."))

    async def send(self, sender: Sender, run: Run, lo: int = 0, hi: int | None = None) -> None:
        pace = Pace()
        hi = len(self.items) if hi is None else hi
        for i in range(lo, hi):
            if i > lo:
                await pace.wait(self.gap(i), strict=not self.simulation)
            it = self.items[i]
            await sender.send(run.adapter, it.arb, it.ext, it.bus, it.data)
            run.note(it.data)


class Bisect:
    """Which message does it? First everything once, then always half of what is left. After every round the user says whether it
    happened. The last message is always sent alone before it is called the answer."""

    def __init__(self, sender: Sender, plan: Plan, source: str):
        self.sender = sender
        self.plan = plan
        self.source = source
        self.cand = (0, len(plan.items))
        self.test = self.cand                  # what was (or is being) sent now
        self.phase = "send"                    # send | ask | found | lost | stopped
        self.round = 1
        self.history: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.run: Run | None = None
        self.started = time.time()

    @property
    def active(self) -> bool:
        return self.phase in ("send", "ask")

    def fire(self) -> None:
        ad = self.sender.ready()
        if ad is not self.plan.adapter:
            self.phase = "stopped"
            raise Blocked(_t("De verbinding is intussen veranderd. Begin opnieuw."))
        lo, hi = self.test
        run = self.run = Run(f"ronde-{self.round}", "uitzoeken", hi - lo)
        self.phase = "send"

        async def work(r: Run) -> None:
            await self.plan.send(self.sender, r, lo, hi)
            self.phase = "ask"

        run.launch(ad, work)

    def answer(self, happened: bool) -> None:
        if self.phase != "ask":
            raise BadRequest(_t("Wacht tot de berichten verstuurd zijn."))
        self.sender.ready()
        self.history.append((self.cand, self.test))
        a, b = self.cand
        lo, hi = self.test
        if happened:
            self.cand = (lo, hi)
            if hi - lo == 1:
                self.phase = "found"
                return
        elif (lo, hi) == (a, b):                # everything that was left did nothing
            self.phase = "lost"
            return
        else:
            self.cand = (hi, b) if lo == a else (a, lo)
        a, b = self.cand
        self.test = (a, b) if b - a == 1 else (a, a + (b - a + 1) // 2)
        self.round += 1
        self.fire()

    def again(self) -> None:
        if self.phase == "send" and self.run is not None and self.run.active:
            raise BadRequest(_t("Wacht tot de berichten verstuurd zijn."))
        self.fire()

    def undo(self) -> None:
        if not self.history or (self.run is not None and self.run.active):
            raise BadRequest(_t("Er is nog geen antwoord om terug te nemen."))
        self.cand, self.test = self.history.pop()
        self.round = max(1, self.round - 1) if self.phase not in ("found", "lost") else self.round
        self.phase = "ask"

    async def stop(self, why: str | None = None) -> None:
        if self.run is not None:
            await self.run.stop(why)
        if self.active:
            self.phase = "stopped"

    def to_json(self) -> dict:
        a, b = self.cand
        lo, hi = self.test
        run = self.run.to_json() if self.run else None
        ended = self.phase == "send" and self.run is not None and not self.run.active     # refused or stopped half-way
        items = self.plan.items
        left, n = 0, b - a
        while n > 1:
            left, n = left + 1, (n + 1) // 2
        return {"phase": "stopped" if ended else self.phase, "round": self.round, "rounds_left": left, "total": len(items), "left": b - a, "testing": hi - lo,
                "run": run, "source": self.source, "can_undo": bool(self.history), "simulation": self.plan.simulation,
                "found": items[a].to_json() if self.phase == "found" else None,
                "frames": [x.to_json() for x in items[lo:min(hi, lo + 12)]]}
