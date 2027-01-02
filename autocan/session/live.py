"""Live data polling: reads a set of mode-01 PIDs in batches every interval and pushes decoded values.

Robust in a real car: per-PID failures never stop the loop; PIDs that keep giving no answer are polled less
often (back-off); while the link is down the loop waits instead of spinning; every round has a hard timeout.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import time
from typing import Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, Capability, NoData, NotConnected, Unsupported
from ..kb import pids as kb_pids
from ..protocols.obd import Obd
from .errors import BadRequest
from .signals import SignalBus

log = logging.getLogger("autocan.session.live")

MAX_PIDS = 48
SILENT_AFTER = 15.0
ROUND_TIMEOUT = 20.0
MISS_BACKOFF_AFTER = 3        # consecutive misses before a PID is polled less often
MISS_EVERY = 10               # a backed-off PID is retried every N rounds
IDLE_WAIT = 0.5
SLOW_PER_ROUND = 6            # with a fast group: one CAN request of other PIDs per round, in turn


class LivePoller:
    def __init__(self, get_adapter: Callable[[], Adapter | None], emit: Callable[[dict], None],
                 on_state: Callable[[], None], bus: SignalBus | None = None):
        self._get_adapter = get_adapter
        self._emit = emit
        self._on_state = on_state
        self._bus = bus
        self.fast: set[int] = set()      # PIDs read every round; the others take turns (more samples for speed/rpm)
        self._slow_pos = 0
        self.running = False
        self.pids: list[int] = []
        self.interval_ms = 250
        self._task: asyncio.Task | None = None
        self._miss: dict[int, int] = {}
        self._round = 0
        self.last_error: str | None = None
        self._err_logged = 0.0
        self._heard: float | None = None         # when this car last answered; None: it never did, and some cars do not know these values at all
        self._misses = 0
        self.silent = False                      # asked for SILENT_AFTER seconds without one answer
        self._lock = asyncio.Lock()      # serialises start/stop: two concurrent starts must not leave an orphan loop

    def status(self) -> dict:
        return {"running": self.running, "pids": list(self.pids), "interval_ms": self.interval_ms, "silent": self.silent}

    @staticmethod
    def validate(pids, interval_ms) -> tuple[list[int], int | None]:
        if not isinstance(pids, list) or not pids:
            raise BadRequest(_t("Kies minstens één waarde (PID)."))
        out = []
        for p in pids:
            if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 0xFF:
                raise BadRequest(_t("PID's moeten getallen tussen 0 en 255 zijn."))
            if p not in out:
                out.append(p)
        if len(out) > MAX_PIDS:
            raise BadRequest(_t("Maximaal {MAX_PIDS} waarden tegelijk.", MAX_PIDS=MAX_PIDS))
        ms = None
        if interval_ms is not None:
            if isinstance(interval_ms, bool) or not isinstance(interval_ms, (int, float)):
                raise BadRequest(_t("Het interval moet een getal (ms) zijn."))
            ms = int(max(50, min(10000, interval_ms)))
        return out, ms

    async def start(self, pids: list[int], interval_ms: int, fast: list[int] | None = None) -> dict:
        ad = self._get_adapter()
        if ad is None or not ad.connected:
            raise NotConnected(_t("Geen adapter verbonden."))
        if not ad.has(Capability.DIAG):
            raise Unsupported(_t("Deze verbinding kan geen live-waarden lezen (geen diagnose mogelijk)."))
        async with self._lock:
            await self._stop_locked()
            self.pids = pids
            self.interval_ms = interval_ms
            self.fast = set(fast or ()) & set(pids)
            self._slow_pos = 0
            self._miss = {}
            self._round = 0
            self.last_error = None
            self.silent, self._misses = False, 0
            self.running = True
            self._task = asyncio.create_task(self._loop(), name="live-poll")
        log.info("Live-waarden gestart: %d PID('s), elke %d ms", len(pids), interval_ms)
        self._on_state()
        return self.status()

    async def stop(self, notify: bool = True) -> None:
        async with self._lock:
            await self._stop_locked()
        if notify:
            self._on_state()

    async def _stop_locked(self) -> None:
        was = self.running
        self.silent = False
        self.running = False
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, 5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if was:
            log.info("Live-waarden gestopt")

    def _due(self) -> list[int]:
        out = []
        for p in self.pids:
            if self._miss.get(p, 0) >= MISS_BACKOFF_AFTER and (self._round % MISS_EVERY) != 0:
                continue
            out.append(p)
        if not self.fast:
            return out
        fast = [p for p in out if p in self.fast]
        slow = [p for p in out if p not in self.fast]
        if len(slow) <= SLOW_PER_ROUND:
            return fast + slow
        start = self._slow_pos % len(slow)
        self._slow_pos = (start + SLOW_PER_ROUND) % len(slow)
        return fast + (slow[start:] + slow[:start])[:SLOW_PER_ROUND]

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while self.running:
                ad = self._get_adapter()
                if ad is None or not ad.connected:
                    self._listen(True)
                    self._heard = None
                    await asyncio.sleep(IDLE_WAIT)       # link down: reconnect logic runs elsewhere
                    continue
                t0 = loop.time()
                self._round += 1
                due = self._due() or list(self.pids)
                try:
                    async with asyncio.timeout(ROUND_TIMEOUT):
                        res = await Obd(ad).read_pids(due)
                    self.last_error = None
                except NotConnected:
                    await asyncio.sleep(IDLE_WAIT)
                    continue
                except (NoData, TimeoutError):
                    res = {}
                except AdapterError as e:
                    res = {}
                    self._log_err(str(e))
                self._publish(due, res)
                self._listen(bool(res))
                spent = loop.time() - t0
                wait = self.interval_ms / 1000 - spent
                if not res:
                    wait = max(wait, 1.0)      # car silent (contact off?): do not hammer the bus
                await asyncio.sleep(max(0.01, wait))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - must not die silently: log and mark stopped
            log.exception("live-lus crashte")
            self.running = False
            self._on_state()

    def _listen(self, answered: bool) -> None:
        now = time.monotonic()
        if answered:
            self._heard, self._misses = now, 0
        else:
            self._misses += 1
        silent = self._heard is not None and self._misses >= 5 and now - self._heard > SILENT_AFTER
        if silent != self.silent:
            self.silent = silent
            log.info("De auto antwoordt niet" if silent else "De auto antwoordt weer")
            self._on_state()

    def _log_err(self, msg: str) -> None:
        self.last_error = msg
        now = time.monotonic()
        if now - self._err_logged > 10:
            self._err_logged = now
            log.warning("Live-waarden: %s", msg)

    def _publish(self, due: list[int], res: dict) -> None:
        got: dict[int, bytes] = {}
        for rx in sorted(res, key=lambda x: (x is None, x or 0)):       # engine (lowest id) wins per PID
            for pid, data in res[rx].items():
                got.setdefault(pid, data)
        values: list[dict] = []
        now = time.time()
        for pid in due:
            if pid in got:
                self._miss[pid] = 0
                try:
                    decoded = kb_pids.decode(pid, got[pid])
                except Exception:  # noqa: BLE001
                    log.exception("kb.pids.decode(%#x) faalde", pid)
                    continue
                values.extend(v.to_json() for v in decoded)
                if self._bus is not None:
                    for v in decoded:                  # an answer that does not decode stays unknown on the bus
                        if v.ok and v.value is not None:
                            self._bus.publish(v.key, v.value, v.unit, "obd", v.label_nl, now)
            else:
                self._miss[pid] = self._miss.get(pid, 0) + 1
                if self._miss[pid] == MISS_BACKOFF_AFTER:
                    log.info("PID %02X antwoordt niet; wordt minder vaak gevraagd", pid)
                d = kb_pids.get(pid)
                values.append({"pid": pid, "key": d.key if d else f"pid_{pid:02x}",
                               "label_nl": d.name_nl if d else f"PID {pid:02X}", "value": None,
                               "unit": d.unit if d else "", "text": "geen antwoord", "ok": False})
        self._emit({"t": round(time.time(), 3), "values": values})
