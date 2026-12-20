"""Manufacturer value poller: reads the chosen readings (service 0x01/0x21/0x22 only) and publishes them as `mfr.<id>` on the
SignalBus, so they can be picked in Live, dashboards and scripts like any other signal.

Stability rules (same spirit as session/live.py):
- one request at a time, with a pause between requests (longer when a Security Gateway is known or likely);
- each command is re-read at its own interval (the source's `freq`, never faster than 0.5 s; static values every 10 minutes);
- a command that does not answer is retried less and less often (back-off up to 2 minutes), one that is "not supported" or
  refused with NRC 0x33 is dropped for this run and never retried;
- a custom value with a condition ("alleen als het toerental boven 500 is", condition.py) is only requested while that condition is
  True; False or unknown holds the request back (nothing is sent) and the reason is in `status()["held"]`;
- every request has a hard timeout; a link that is down makes the loop wait, not spin; cancel stops within one request;
- an answer that does not decode (too short, out of range, unmapped) publishes nothing: the old value then ages out and the
  reading shows as unknown (SignalBus.fresh).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, NotConnected, Unsupported
from ..session.errors import BadRequest
from ..session.signals import SignalBus
from .commands import Command, Signal
from .condition import allowed_signals
from .probe import _SECURITY, ask_command

log = logging.getLogger("autocan.vehicles.poller")

MAX_COMMANDS = 150
PACE_S = 0.06
PACE_SGW_S = 0.25
IDLE_WAIT = 0.5
MAX_BACKOFF_S = 120.0
SECURITY_DROP_AFTER = 2
SILENT_NOTICE_AFTER = 8
RECHECK_S = 0.5                    # how soon a held back request looks at its condition again (local only, nothing is sent)


class MfrPoller:
    def __init__(self, get_adapter: Callable[[], Adapter | None], bus: SignalBus, on_state: Callable[[], None] | None = None,
                 sgw_status: Callable[[], dict] | None = None, clock: Callable[[], float] = time.monotonic,
                 pace: float | None = None, request_timeout: float = 0.5):
        self._get_adapter = get_adapter
        self._bus = bus
        self._on_state = on_state or (lambda: None)
        self._sgw = sgw_status
        self._clock = clock
        self._pace = pace
        self._timeout = request_timeout
        self.running = False
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._cmds: list[Command] = []
        self._due: dict[str, float] = {}
        self._miss: dict[str, int] = {}
        self._denied: dict[str, int] = {}
        self.dropped: dict[str, str] = {}
        self.held: dict[str, str] = {}            # command key -> why its request is held back by a condition
        self.reads = 0
        self.last_error: str | None = None
        self.started_at: float | None = None

    # ---- control ---------------------------------------------------------------------------
    def status(self) -> dict:
        return {"running": self.running, "commands": len(self._cmds), "reads": self.reads,
                "keys": sorted(s.key for c in self._cmds for s in c.signals),
                "dropped": dict(self.dropped), "held": dict(self.held), "error": self.last_error, "since": self.started_at}

    async def start(self, commands: list[Command]) -> dict:
        cmds = [c for c in commands if c.unsupported is None and c.address is not None]
        if not cmds:
            raise BadRequest("Er is niets om te lezen: kies waarden die deze auto kan lezen.")
        if len(cmds) > MAX_COMMANDS:
            raise BadRequest(f"Kies hoogstens {MAX_COMMANDS} commando's tegelijk (je koos er {len(cmds)}); zo blijft de verbinding snel genoeg.")
        ad = self._get_adapter()
        if ad is None or not ad.connected:
            raise NotConnected("Geen adapter verbonden.")
        async with self._lock:
            await self._stop_locked()
            self._cmds = cmds
            now = self._clock()
            self._due = {c.key: now + 0.02 * i for i, c in enumerate(cmds)}
            self._miss, self._denied, self.dropped, self.held = {}, {}, {}, {}
            self.reads, self.last_error = 0, None
            self.running = True
            self.started_at = time.time()
            self._task = asyncio.create_task(self._loop(), name="mfr-poll")
        log.info("Fabrikantwaarden gestart: %d commando's", len(cmds))
        self._on_state()
        return self.status()

    async def stop(self, notify: bool = True) -> None:
        async with self._lock:
            await self._stop_locked()
        if notify:
            self._on_state()

    async def _stop_locked(self) -> None:
        was = self.running
        self.running = False
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, 5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if was:
            log.info("Fabrikantwaarden gestopt")

    # ---- loop ------------------------------------------------------------------------------
    def _pace_s(self) -> float:
        if self._pace is not None:
            return self._pace
        sgw = self._sgw() if self._sgw else None
        return PACE_SGW_S if sgw and sgw.get("effective") in ("aanwezig", "waarschijnlijk") else PACE_S

    async def _loop(self) -> None:
        try:
            while self.running:
                ad = self._get_adapter()
                if ad is None or not ad.connected:
                    await asyncio.sleep(IDLE_WAIT)
                    continue
                live = [c for c in self._cmds if c.key not in self.dropped]
                if not live:
                    self.last_error = "Geen enkel gekozen commando antwoordt nog; de aflezing is gestopt."
                    self.running = False
                    self._on_state()
                    return
                now = self._clock()
                cmd = min(live, key=lambda c: self._due.get(c.key, 0.0))
                wait = self._due.get(cmd.key, 0.0) - now
                if wait > 0:
                    await asyncio.sleep(min(wait, IDLE_WAIT))
                    continue
                allowed, reason = allowed_signals(cmd.signals, self._bus)
                if reason is not None:                       # a condition is not met (or its input is unknown): do not send
                    self.held[cmd.key] = reason
                    self._due[cmd.key] = self._clock() + RECHECK_S
                    continue
                self.held.pop(cmd.key, None)
                await self._read_one(ad, cmd, allowed)
                await asyncio.sleep(self._pace_s())
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - must not die silently
            log.exception("fabrikantwaarden-lus crashte")
            self.last_error = "De aflezing is onverwacht gestopt. Bekijk het logboek."
            self.running = False
            self._on_state()

    async def _read_one(self, ad: Adapter, cmd: Command, allowed: list[Signal] | None = None) -> None:
        try:
            state, payload, nrc = await ask_command(ad, cmd, self._timeout)
        except NotConnected:
            await asyncio.sleep(IDLE_WAIT)
            return
        except Unsupported as e:
            self.last_error = str(e)
            self.running = False
            self._on_state()
            return
        except AdapterError as e:
            state, payload, nrc = "fout", None, None
            self.last_error = str(e)
        key = cmd.key
        now = self._clock()
        if state == "antwoordt" and payload is not None:
            self._miss[key] = 0
            self._denied[key] = 0
            self.last_error = None
            self.reads += 1
            self._due[key] = now + cmd.interval()
            self._publish(cmd, payload, cmd.signals if allowed is None else allowed)
        elif state == "niet_ondersteund":
            self.dropped[key] = "De auto zegt dat dit niet ondersteund wordt."
        elif state == "geweigerd" or (nrc in _SECURITY):
            self._denied[key] = self._denied.get(key, 0) + 1
            if self._denied[key] >= SECURITY_DROP_AFTER:
                self.dropped[key] = "De auto weigert dit te geven (beveiligingstoegang nodig)."
            self._due[key] = now + 30.0
        else:
            m = self._miss[key] = self._miss.get(key, 0) + 1
            self._due[key] = now + min(MAX_BACKOFF_S, cmd.interval() * (2 ** min(m, 7)))

    def _publish(self, cmd: Command, payload: bytes, signals: list[Signal] | None = None) -> None:
        data = cmd.response_data(payload) or b""
        t = time.time()
        for s in (cmd.signals if signals is None else signals):
            try:
                d = s.decode(data, payload)
            except Exception:  # noqa: BLE001 - one bad (imported) formula must never stop the whole poller
                log.warning("waarde %s kon niet gedecodeerd worden (formule?)", s.key, exc_info=True)
                continue
            if not d.ok:
                continue
            set_ttl = getattr(self._bus, "set_ttl", None)
            if callable(set_ttl):
                set_ttl(s.key, cmd.interval() * 2 + 5.0 if cmd.interval() > 5.0 else 0.0)   # read every N s: current until the next read is overdue
            self._bus.publish(s.key, d.value, d.unit or s.unit, "mfr", s.label_nl or s.name, t)
