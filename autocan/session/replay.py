"""ReplayAdapter: plays a recording (jsonl/asc/csv from <home>/recordings) back as if it were a car.

kind "replay", transport "virtual", address = recording name. options: speed (0.1-20, default 1.0),
loop (bool, default False). Frames get the current time as timestamp, keeping the original spacing / speed.
While playing: control() pauses, steps one or more frames, seeks, limits the range and changes the speed. Positions are
seconds since the first frame of the recording.
Read-only: no diagnostics, no sending. The file is read in a worker thread in chunks, so a large recording
never blocks the event loop.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import itertools
import logging
import time
from dataclasses import replace
from pathlib import Path

from ..adapters.raw_base import RawCanAdapter
from ..core.adapter import register
from ..core.model import (AdapterError, AdapterInfo, BusInfo, CanFrame, Capability, DiagRequest, DiagResponse,
                          Unsupported)
from . import recorder

log = logging.getLogger("autocan.session.replay")

CHUNK = 2000
MAX_GAP = 2.0          # s: longer pauses in the recording are shortened to this
NO_WAIT = 0.003        # s: frames due within this time are dispatched without sleeping


def _read_chunk(it) -> list[CanFrame]:
    return list(itertools.islice(it, CHUNK))


@register
class ReplayAdapter(RawCanAdapter):
    kind = "replay"

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        try:
            self.speed = max(0.1, min(20.0, float(self.options.get("speed", 1.0) or 1.0)))
        except (TypeError, ValueError):
            self.speed = 1.0
        self.loop_play = bool(self.options.get("loop", False))
        self._task: asyncio.Task | None = None
        self._path: Path | None = None
        self.played = 0
        self.finished = False
        self.rounds = 0
        self.paused = False
        self.position = 0.0
        self.t_from = 0.0
        self.t_to: float | None = None
        self._jump: float | None = None
        self._steps = 0
        self._wake = asyncio.Event()

    def playback(self) -> dict:
        return {"recording": self.address, "paused": self.paused, "finished": self.finished, "speed": self.speed,
                "loop": self.loop_play, "position": round(self.position, 3), "from": self.t_from, "to": self.t_to,
                "played": self.played}

    def control(self, action: str, value: object = None, to: object = None) -> dict:
        """pause, play, step (value = number of frames), seek (value = seconds), range (value, to; None = the end),
        speed (value), loop (value). Raises ValueError for anything else or a number that is not one."""
        def number(v: object, low: float, high: float) -> float:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
                raise ValueError("getal")
            return max(low, min(high, float(v)))

        if action == "pause":
            self.paused = True
        elif action == "play":
            if self.finished:
                self._jump = self.t_from
            self.paused, self.finished = False, False
        elif action == "step":
            n = int(number(1 if value is None else value, 1, 10_000))
            if self.finished:
                self._jump, self.finished = self.t_from, False
            self.paused = True
            self._steps += n
        elif action == "seek":
            self._jump = number(value, 0.0, 1e9)
            self.position, self.finished = self._jump, False
        elif action == "range":
            lo = number(0 if value is None else value, 0.0, 1e9)
            hi = None if to is None else number(to, 0.0, 1e9)
            if hi is not None and hi <= lo:
                raise ValueError("bereik")
            self.t_from, self.t_to = lo, hi
            self._jump, self.finished, self.position = lo, False, lo
        elif action == "speed":
            self.speed = number(value, 0.1, 20.0)
        elif action == "loop":
            self.loop_play = bool(value)
        else:
            raise ValueError("actie")
        self._wake.set()
        return self.playback()

    async def _open(self) -> AdapterInfo:
        p = recorder.resolve(self.address)      # only files inside <home>/recordings
        self._path = p
        header = await asyncio.to_thread(recorder.read_header, p) or {}
        buses = []
        for b in header.get("buses") or []:
            try:
                buses.append(BusInfo(index=int(b["index"]), name=str(b.get("name") or f"Bus {b['index']}"),
                                     bitrate=b.get("bitrate"), listen_only=True))
            except (KeyError, TypeError, ValueError):
                continue
        if not buses:
            buses = [BusInfo(index=i, name=f"Bus {i}", bitrate=None, listen_only=True) for i in range(3)]
        self.played = 0
        self.finished = False
        self.rounds = 0
        self.paused, self.position, self._jump, self._steps = False, 0.0, None, 0
        self._task = asyncio.create_task(self._play(), name="replay")
        extra = {"speed": self.speed, "loop": self.loop_play, "recording": p.name}
        if header.get("note"):
            extra["note"] = header["note"]
        return AdapterInfo(kind=self.kind, name=f"Opname: {p.name}", transport="virtual", address=self.address,
                           protocol=None, capabilities=set(), buses=buses, extra=extra)

    async def connect(self) -> AdapterInfo:
        info = await super().connect()
        # RawCanAdapter adds DIAG/SEND; a recording can only be watched.
        info.capabilities.discard(Capability.DIAG)
        info.capabilities.discard(Capability.SEND)
        return info

    async def _close(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, 3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

    async def _send(self, frame: CanFrame) -> None:
        raise Unsupported(_t("Een opname kan geen CAN-berichten zenden."))

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        raise Unsupported(_t("Een opname kan geen diagnosevragen beantwoorden. Verbind met een echte adapter."))

    async def _play(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while True:
                jumped = self._jump is not None
                start = self._jump if jumped else self.t_from
                self._jump = None
                n, total = await self._play_once(loop, start)
                if self._jump is not None:
                    continue
                if total == 0:
                    log.warning("Opname %s bevat geen CAN-frames.", self.address)
                    self.finished = True
                    return
                self.rounds += 1
                if self.loop_play and (n or jumped):
                    await asyncio.sleep(0.2)
                    continue
                self.finished, self._steps = True, 0
                log.info("Opname afgespeeld: %s (%d frames)", self.address, self.played)
                while self._jump is None:          # seek, play or step starts again
                    self._wake.clear()
                    await self._wake.wait()
        except asyncio.CancelledError:
            raise
        except (OSError, AdapterError) as e:
            log.error("Afspelen gestopt: %s", e)
            self._lost(f"Opname kan niet verder gelezen worden: {e}")
        except Exception:  # noqa: BLE001 - log the bug, report the link as lost so the UI shows it
            log.exception("Afspelen crashte")
            self._lost("Afspelen crashte; zie het logboek.")

    async def _play_once(self, loop: asyncio.AbstractEventLoop, start: float) -> tuple[int, int]:
        """Play from `start` to the end of the range; returns (frames sent, frames read)."""
        assert self._path is not None
        fh_iter = recorder.iter_frames(self._path)
        base: float | None = None
        rec_prev: float | None = None
        wall = loop.time()
        count = total = 0
        try:
            while True:
                chunk = await asyncio.wait_for(asyncio.to_thread(_read_chunk, fh_iter), 30.0)
                if not chunk:
                    return count, total
                for f in chunk:
                    total += 1
                    if base is None:
                        base = f.ts
                    off = f.ts - base
                    if self._jump is not None:
                        return count, total
                    if off < start - recorder.SAME_MOMENT:
                        continue
                    if self.t_to is not None and off > self.t_to + recorder.SAME_MOMENT:
                        return count, total
                    if rec_prev is not None:
                        wall += min(MAX_GAP, max(0.0, f.ts - rec_prev)) / self.speed
                    rec_prev = f.ts
                    while True:                  # wait for its moment; a command wakes us early
                        if self._jump is not None:
                            return count, total
                        if self.paused:
                            if self._steps > 0:
                                self._steps -= 1
                                wall = loop.time()
                                break
                            self._wake.clear()
                            await self._wake.wait()
                            wall = loop.time()
                            continue
                        delay = wall - loop.time()
                        if delay <= NO_WAIT:
                            if delay < -1.0:
                                wall = loop.time()   # we fell behind (slow disk); do not burst-catch-up
                            break
                        self._wake.clear()
                        try:
                            await asyncio.wait_for(self._wake.wait(), delay)
                        except asyncio.TimeoutError:
                            pass
                    self.position = off
                    self._dispatch(replace(f, ts=time.time()))
                    count += 1
                    self.played += 1
                    if count % 500 == 0:
                        await asyncio.sleep(0)
        finally:
            close = getattr(fh_iter, "close", None)
            if close is not None:
                try:
                    await asyncio.to_thread(close)
                except Exception:  # noqa: BLE001 - closing a reader must never raise
                    log.debug("opname-lezer sluiten faalde", exc_info=True)
