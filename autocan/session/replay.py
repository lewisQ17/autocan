"""ReplayAdapter: plays a recording (jsonl/asc/csv from <home>/recordings) back as if it were a car.

kind "replay", transport "virtual", address = recording name. options: speed (0.1-20, default 1.0),
loop (bool, default False). Frames get the current time as timestamp, keeping the original spacing / speed.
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
                n = await self._play_once(loop)
                self.rounds += 1
                if n == 0:
                    log.warning("Opname %s bevat geen CAN-frames.", self.address)
                    break
                if not self.loop_play:
                    break
                await asyncio.sleep(0.2)
            self.finished = True
            log.info("Opname afgespeeld: %s (%d frames)", self.address, self.played)
        except asyncio.CancelledError:
            raise
        except (OSError, AdapterError) as e:
            log.error("Afspelen gestopt: %s", e)
            self._lost(f"Opname kan niet verder gelezen worden: {e}")
        except Exception:  # noqa: BLE001 - log the bug, report the link as lost so the UI shows it
            log.exception("Afspelen crashte")
            self._lost("Afspelen crashte; zie het logboek.")

    async def _play_once(self, loop: asyncio.AbstractEventLoop) -> int:
        assert self._path is not None
        fh_iter = recorder.iter_frames(self._path)
        rec_prev: float | None = None
        wall = loop.time()
        count = 0
        try:
            while True:
                chunk = await asyncio.wait_for(asyncio.to_thread(_read_chunk, fh_iter), 30.0)
                if not chunk:
                    return count
                for f in chunk:
                    if rec_prev is not None:
                        gap = min(MAX_GAP, max(0.0, f.ts - rec_prev))
                        wall += gap / self.speed
                    rec_prev = f.ts
                    delay = wall - loop.time()
                    if delay > NO_WAIT:
                        await asyncio.sleep(delay)
                    elif delay < -1.0:
                        wall = loop.time()          # we fell behind (slow disk); do not burst-catch-up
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
