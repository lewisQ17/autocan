"""Everything of the CAN screen that lives longer than one request: the frame buffer, the bus figures, what is sending, the live door.

One loop watches while something sends: noodstop, "zenden" switched off, a lost or changed connection or a stopping app ends every
run within a tenth of a second, also one that is waiting for its next message.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any

from ..core.model import Blocked, CanFrame
from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from ..session.paths import recordings_dir
from .buffer import FrameBuffer
from .busstats import BUCKET_S, BusStats
from .door import Door
from .filters import FilterSets
from .fuzz import Fuzz
from .play import MAX_BISECT, MAX_FRAMES, Bisect, Item, Plan, load, parse_selection
from .sending import QuietSends, Run, Sender
from .sendlist import RowRuns, SendLists

log = logging.getLogger("autocan.can")

WATCH_S = 0.1


def write_recording(frames: list[CanFrame], note: str, info: dict | None) -> str:
    """Runs in a thread: a normal AutoCAN recording, so replay, analysis and export all work on it."""
    base = "rit-" + datetime.fromtimestamp(time.time()).strftime("%Y-%m-%d-%H%M%S") + "-stukje"
    d = recordings_dir()
    name, i = f"{base}.jsonl", 1
    while True:
        try:
            fh = open(d / name, "x", encoding="utf-8")
            break
        except FileExistsError:
            i += 1
            name = f"{base}-{i}.jsonl"
    with fh:
        fh.write(json.dumps({"type": "header", "format": "autocan-jsonl", "version": 1, "started": frames[0].ts, "note": note or None,
                             "adapter": info, "buses": (info or {}).get("buses")}) + "\n")
        for f in frames:
            o = f.to_json()
            if f.brs:
                o["brs"] = True
            fh.write(json.dumps(o, separators=(",", ":")) + "\n")
    return name


class CanArea:
    def __init__(self, session: Any):
        self.session = session
        home = session.home / "can"
        self.buffer = FrameBuffer()
        self.frozen: FrameBuffer | None = None
        self.stats = BusStats()
        self.filters = FilterSets(home / "filters.json")
        self.lists = SendLists(home / "sendlists.json")
        self.sender = Sender(session)
        self.rows = RowRuns(self.sender, session.agg.observers)
        self.play: Run | None = None
        self.play_info: dict = {}
        self.fuzz: Fuzz | None = None
        self.bisect: Bisect | None = None
        self.door = Door(session, home / "door.json")
        self._quiet = QuietSends()
        self._loop_task: asyncio.Task | None = None
        self._starting = asyncio.Lock()
        session.agg.observers += [self.buffer.add, self.stats.add]
        session.agg.on_clear += [self.buffer.clear, self.stats.clear]
        session.guard.simulation = session._is_simulation       # docs/V8.md rule 4, see guard.simulator_traffic

    # ---- lifecycle --------------------------------------------------------------------------
    async def start(self) -> None:
        logging.getLogger("autocan.session").addFilter(self._quiet)
        self._loop_task = asyncio.create_task(self._watch(), name="can-watch")
        if self.door.enabled:
            await self.door.start()

    async def close(self) -> None:
        await self.stop_all(_t("AutoCAN stopt."))
        task, self._loop_task = self._loop_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.door.stop()
        logging.getLogger("autocan.session").removeFilter(self._quiet)

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(WATCH_S if self.running() else BUCKET_S)
            try:
                if self.session.monitor_running:
                    self.stats.tick()
                for run in self.running():
                    why = self.sender.stop_reason(run.adapter)
                    if why:
                        log.warning("Zenden gestopt: %s", why)
                        await self.stop_all(why)
                        break
            except Exception:  # noqa: BLE001 - the watcher itself may never stop
                log.exception("bewaker van het CAN-scherm faalde")

    # ---- what is sending --------------------------------------------------------------------
    def running(self) -> list[Run]:
        out = self.rows.active()
        for run in (self.play, self.fuzz.run if self.fuzz else None, self.bisect.run if self.bisect else None):
            if run is not None and run.active:
                out.append(run)
        return out

    async def stop_all(self, why: str | None = None) -> None:
        jobs = [self.rows.stop_all(why)]
        if self.play is not None:
            jobs.append(self.play.stop(why))
        if self.fuzz is not None:
            jobs.append(self.fuzz.stop(why))
        if self.bisect is not None:
            jobs.append(self.bisect.stop(why))
        await asyncio.gather(*jobs)

    def _one_at_a_time(self) -> None:
        busy = [r for r in self.running() if r not in self.rows.active()]
        if busy or (self.bisect is not None and self.bisect.active):
            raise BadRequest(_t("Er loopt al iets: stop eerst het afspelen, de willekeurige berichten of het uitzoeken."))

    def state(self) -> dict:
        return {"simulation": self.sender.simulation(), "blocked": self.sender.stop_reason(None),
                "rows": {k: r.to_json() for k, r in self.rows.runs.items()},
                "play": {**self.play.to_json(), **self.play_info} if self.play else None,
                "fuzz": self.fuzz.to_json() if self.fuzz else None, "bisect": self.bisect.to_json() if self.bisect else None,
                "active": len(self.running())}

    # ---- playback ---------------------------------------------------------------------------
    async def plan(self, body: dict, limit: int = MAX_FRAMES) -> tuple[Plan, str]:
        if body.get("source") == "fuzz":
            if not self.sender.simulation():
                raise Blocked(_t("Willekeurige berichten gaan alleen naar de simulator, nooit naar een echte auto."))
            if self.fuzz is None or not self.fuzz.log:
                raise BadRequest(_t("Er zijn nog geen willekeurige berichten verstuurd."))
            items: list[Item] = [it for _i, _t0, it in list(self.fuzz.log)[-limit:]]
            info = {"total": len(items), "duration_s": round(items[-1].t, 3), "chosen": len(items), "per_id": None}
            return await asyncio.to_thread(Plan, self.sender, items, info), _t("willekeurige berichten")
        sel = parse_selection(body)
        items, info = await asyncio.to_thread(load, sel, limit)
        return await asyncio.to_thread(Plan, self.sender, items, info, sel["speed"]), sel["name"]

    async def play_start(self, body: dict) -> dict:
        async with self._starting:
            self._one_at_a_time()
            ad = self.sender.ready()
            plan, name = await self.plan(body)
            plan.check()
            if self.sender.ready() is not ad:
                raise Blocked(_t("De verbinding is intussen veranderd. Begin opnieuw."))
            self.play_info = {"name": name, "seconds": round(plan.seconds, 1)}
            self.play = Run("play", "afspelen", len(plan.items))
            self.play.launch(ad, lambda run: plan.send(self.sender, run))
        return self.state()

    async def bisect_start(self, body: dict) -> dict:
        async with self._starting:
            self._one_at_a_time()
            self.sender.ready()
            plan, name = await self.plan(body, MAX_BISECT)
            plan.check()
            self.bisect = Bisect(self.sender, plan, name)
            self.bisect.fire()
        return self.state()

    def need_bisect(self) -> Bisect:
        if self.bisect is None:
            raise NotFound(_t("Er loopt geen zoektocht."))
        return self.bisect

    async def fuzz_start(self, body: dict) -> dict:
        async with self._starting:
            self._one_at_a_time()
            fuzz = Fuzz(self.sender, body)
            fuzz.start()
            self.fuzz = fuzz
        return self.state()

    # ---- stream -----------------------------------------------------------------------------
    def buffer_for(self, frozen: bool) -> FrameBuffer:
        if not frozen:
            return self.buffer
        if self.frozen is None:
            raise NotFound(_t("Het bevroren beeld is er niet meer."))
        return self.frozen

    def freeze(self, on: bool) -> dict:
        self.frozen = self.buffer.snapshot() if on else None
        b = self.frozen or self.buffer
        return {"frozen": on, "first": b.first, "head": b.head, "count": len(b)}

    async def save(self, frames: list[CanFrame], note: Any) -> dict:
        if note is not None and (not isinstance(note, str) or len(note) > 500):
            raise BadRequest(_t("De notitie moet tekst zijn."))
        if not frames:
            raise BadRequest(_t("Er is niets om te bewaren."))
        ad = self.session.conn.connected_adapter()
        info = ad.info.to_json() if ad is not None and ad.info else None
        try:
            name = await asyncio.to_thread(write_recording, frames, (note or "").strip(), info)
        except OSError as e:
            raise BadRequest(_t("Bewaren mislukte: {e}", e=e.strerror or e)) from e
        log.info("Stukje verkeer bewaard als %s (%d berichten)", name, len(frames))
        return {"name": name, "frames": len(frames)}
