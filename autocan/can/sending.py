"""The one door through which the CAN screen puts frames on a bus: send list, playback, random messages and "narrow down".

Every frame goes through Session.send (settings, noodstop, diagnostic rules, write lock) and so through Guard.check_raw_send at the
moment it leaves. This module only adds rules, it never takes one away:
- the connection a run started on must still be the same one;
- a changing diagnostic service is never repeated, played or generated here (that has its own screens, with a backup and read-back);
- diagnostic reads count against the same rate limit as other loose frames;
- on a real car an unknown speed is read once more before the guard decides on it.
On the built-in simulator the frames are marked (guard.simulator_traffic), docs/V8.md rule 4.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextvars import ContextVar
from typing import Any, Awaitable, Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, Blocked, Capability, NotConnected, Unsupported
from ..i18n import t as _t
from ..session.guard import MAX_SENDS_PER_SECOND, simulator_traffic

log = logging.getLogger("autocan.can.sending")

CAR_GAP_S = 1.06 / MAX_SENDS_PER_SECOND     # on a real car the guard lets this many loose frames through per second; the clock of Windows ticks per 16 ms
_QUIET: ContextVar[bool] = ContextVar("autocan_can_quiet", default=False)


class QuietSends(logging.Filter):
    """Session.send logs every frame. A run of thousands of frames logs its start and its end instead."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not (_QUIET.get() and str(record.msg).startswith("CAN-bericht zenden"))


class Sender:
    def __init__(self, session: Any):
        self.session = session

    # ---- where are we -------------------------------------------------------------------------
    def simulation(self) -> bool:
        """The built-in simulator itself; an emulator behind a cable or network port counts as a real car."""
        ad = self.session.conn.connected_adapter()
        return bool(ad is not None and ad.kind == "simulator" and self.session._is_simulation())

    def adapter(self) -> Adapter:
        ad = self.session.conn.require()
        if not ad.has(Capability.SEND):
            raise Unsupported(_t("Deze adapter kan geen vrije CAN-berichten zenden."))
        return ad

    def ready(self) -> Adapter:
        """Before a run starts: the same first questions Session.send asks, so the user hears it right away."""
        why = self.stop_reason(None)
        if why:
            raise Blocked(why)
        return self.adapter()

    def stop_reason(self, ad: Adapter | None) -> str | None:
        """Why everything that sends must stop now, or None. Also asked between two frames, so a slow repeat stops at once too."""
        if self.session.guard.estop:
            return _t("De noodstop staat aan. Zenden kan pas nadat je hem zelf hebt vrijgegeven.")
        if self.session.settings.get("allow_send") is not True:
            return _t("Zenden staat uit. Zet 'CAN-berichten zenden' aan bij Instellingen als je weet wat je doet.")
        if ad is not None and self.session.conn.connected_adapter() is not ad:
            return _t("De verbinding is verbroken.")
        return None

    # ---- one frame ----------------------------------------------------------------------------
    @staticmethod
    def diag_problem(arb: int, ext: bool, data: bytes) -> str | None:
        """For a diagnostic id: the reason why this content is not sent from here, or None for a read."""
        from ..session.core import is_functional_id, isotp_service_strict, needs_write
        svc = isotp_service_strict(data)
        if svc is None:
            return _t("Dit bericht is geen herkenbaar diagnosebericht (ISO-TP enkel- of eerste frame), dus AutoCAN kan niet zien welke dienst het bevat. Op diagnose-adressen verstuurt AutoCAN dat niet.")
        # A session change (10) is not a write, but repeated it keeps modules out of normal operation, also while driving.
        if svc and (svc[0] == 0x10 or needs_write(svc, is_functional_id(arb, ext))):
            return _t("Dit bericht bevat dienst {v}, die iets kan wijzigen in een module. Dat verstuurt AutoCAN niet vanuit dit scherm.", v=format(svc[0], "02X"))
        return None

    @staticmethod
    def is_diag(arb: int, ext: bool) -> bool:
        from ..session.core import is_diag_id
        return is_diag_id(arb, ext)

    def problem(self, arb: int, ext: bool, bus: int, data: bytes) -> str | None:
        """What will always refuse this frame on the adapter that is connected now (nothing is counted). None = the guard decides at
        the moment it leaves, on speed and rate."""
        if self.is_diag(arb, ext):
            return self.diag_problem(arb, ext, data)
        if self.simulation():
            with simulator_traffic():
                return self.session.guard.raw_send_problem(arb, bus)
        return self.session.guard.raw_send_problem(arb, bus)

    async def send(self, ad: Adapter, arb: int, ext: bool, bus: int, data: bytes) -> None:
        """Raises an AdapterError (a Dutch sentence) when the frame may not or could not leave."""
        s = self.session
        diag = self.is_diag(arb, ext)
        if diag:
            why = self.diag_problem(arb, ext, data)
            if why:
                raise Blocked(why)
        body = {"bus": bus, "id": arb, "extended": ext, "data": data.hex()}
        quiet = _QUIET.set(True)
        try:
            if self.simulation() and s.conn.connected_adapter() is ad:
                with simulator_traffic():
                    await s.send(body, human=True)
                return
            if s.guard.known_speed() is None and not diag:
                await s._refresh_safety_signals()       # read-only; still unknown = the guard refuses
            why = self.stop_reason(ad)
            if why:
                raise NotConnected(why) if s.conn.connected_adapter() is not ad else Blocked(why)
            if diag:
                s.guard.count_raw_send()
            await s.send(body, human=True)
        finally:
            _QUIET.reset(quiet)


class Run:
    """The state of something that sends: one row of the send list, a playback, random messages."""

    def __init__(self, ident: str, kind: str, total: int | None = None):
        self.id = ident
        self.kind = kind
        self.state = "running"          # running | done | stopped | refused
        self.sent = 0
        self.total = total
        self.why: str | None = None
        self.last: bytes | None = None
        self.last_t: float | None = None
        self.started = time.time()
        self.task: asyncio.Task | None = None
        self.adapter: Adapter | None = None

    @property
    def active(self) -> bool:
        return self.state == "running"

    def note(self, data: bytes) -> None:
        self.sent += 1
        self.last, self.last_t = data, time.time()

    def finish(self, state: str, why: str | None = None) -> None:
        if self.active:
            self.state, self.why = state, why
            log.info("%s %s: %s na %d berichten%s", self.kind, self.id, state, self.sent, f" ({why})" if why else "")

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "state": self.state, "sent": self.sent, "total": self.total, "reason": self.why,
                "last": self.last.hex() if self.last is not None else None,
                "last_t": round(self.last_t, 3) if self.last_t else None, "started": round(self.started, 3)}

    def launch(self, ad: Adapter, work: Callable[["Run"], Awaitable[None]]) -> None:
        """Run `work` in its own task; whatever ends it ends up in state + reason."""
        self.adapter = ad

        async def body() -> None:
            try:
                await work(self)
                self.finish("done")
            except asyncio.CancelledError:
                self.finish("stopped")
                raise
            except Blocked as e:
                self.finish("refused", str(e))
            except AdapterError as e:
                self.finish("stopped", str(e))
            except Exception:  # noqa: BLE001 - a bug here stops this run, never the app
                log.exception("%s %s faalde", self.kind, self.id)
                self.finish("stopped", _t("Er ging iets mis in AutoCAN. Bekijk het logboek."))

        log.warning("%s %s gestart", self.kind, self.id)
        self.task = asyncio.create_task(body(), name=f"can-{self.kind}-{self.id}")

    async def stop(self, why: str | None = None) -> None:
        self.finish("stopped", why)
        task = self.task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(asyncio.gather(task, return_exceptions=True)), 5.0)
            except asyncio.TimeoutError:
                log.error("%s %s stopt niet binnen 5 s", self.kind, self.id)


class Pace:
    """Keeps a rhythm without catching up in a burst after a delay."""

    def __init__(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._next = self._loop.time()

    async def wait(self, gap: float, strict: bool = False) -> None:
        """strict (a real car): never less than `gap` after the message that just left, whatever the rhythm says."""
        if strict:
            self._next = self._loop.time() + gap
            await asyncio.sleep(gap)
            return
        self._next += gap
        now = self._loop.time()
        if self._next < now - gap:
            self._next = now
        await asyncio.sleep(max(0.0, self._next - now))
