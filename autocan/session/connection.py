"""Connection manager: one adapter at a time, state machine (ConnState), 'auto' probing, auto-reconnect.

Link loss (adapter calls on_lost, possibly from another thread) -> RECONNECTING with back-off 1, 2, 4, 8, 15,
15 ... s while settings.auto_reconnect is on. After a successful reconnect `on_connected(adapter, True)` lets the
session resume the monitor; the live loop resumes by itself.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import time
from typing import Awaitable, Callable

from .. import adapters as _adapters  # noqa: F401 - fills core.adapter.ADAPTERS
from ..core.adapter import ADAPTERS, Adapter
from ..core.model import AdapterError, AdapterTimeout, ConnState, NotConnected
from . import replay as _replay  # noqa: F401 - registers the 'replay' kind
from .errors import BadRequest
from .settings import Settings

log = logging.getLogger("autocan.session.connection")

KINDS = ("auto", "elm327", "gvret", "pythoncan", "simulator", "replay", "j2534", "doip", "kline")
TRANSPORTS = ("serial", "bluetooth", "ble", "tcp", "python-can", "virtual", "j2534")
CONNECT_TIMEOUT = 100.0     # ELM327 protocol search on K-line can take ~45 s
AUTO_ELM_TIMEOUT = 25.0     # 'auto': time we give the ELM attempt before trying GVRET
CLOSE_TIMEOUT = 8.0
BACKOFF = (1, 2, 4, 8, 15)
FLIPPER_VIDPID = (0x0483, 0x5740)


def _vidpid_of(port: str) -> tuple[int, int] | None:
    from serial.tools import list_ports   # pyserial; runs in a worker thread

    for p in list_ports.comports():
        if p.device == port and p.vid is not None:
            return int(p.vid), int(p.pid or 0)
    return None


class ConnectionManager:
    def __init__(self, settings: Settings, on_change: Callable[[], None],
                 on_connected: Callable[[Adapter, bool], Awaitable[None]],
                 on_lost: Callable[[Adapter, str], None],
                 toast: Callable[[str, str], None]):
        self.settings = settings
        self._on_change = on_change
        self._on_connected = on_connected
        self._on_lost_hook = on_lost
        self._toast = toast
        self.state = ConnState.DISCONNECTED
        self.detail: str | None = None
        self.adapter: Adapter | None = None
        self.since = time.time()
        self.params: dict | None = None
        self.attempts = 0
        self._lock = asyncio.Lock()
        self._reconnect: asyncio.Task | None = None
        self._bg: set[asyncio.Task] = set()       # fire-and-forget tasks (see on_lost)
        self._opening: asyncio.Future | None = None
        self._abort_open = False
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- state ------------------------------------------------------------------------------
    def _set(self, state: ConnState, detail: str | None) -> None:
        if state != self.state:
            self.since = time.time()
        self.state, self.detail = state, detail
        self._on_change()

    def status(self) -> dict:
        info = self.adapter.info if self.adapter is not None and self.state != ConnState.DISCONNECTED else None
        return {"state": self.state.value, "detail": self.detail, "adapter": info.to_json() if info else None,
                "since": self.since}

    def connected_adapter(self) -> Adapter | None:
        a = self.adapter
        return a if a is not None and self.state == ConnState.CONNECTED and a.connected else None

    def require(self) -> Adapter:
        a = self.connected_adapter()
        if a is None:
            if self.state == ConnState.RECONNECTING:
                raise NotConnected(_t("De verbinding is weggevallen; AutoCAN verbindt opnieuw. Even geduld."))
            raise NotConnected(_t("Geen adapter verbonden."))
        return a

    # ---- connect / disconnect ---------------------------------------------------------------
    @staticmethod
    def validate(body: dict) -> dict:
        if not isinstance(body, dict):
            raise BadRequest(_t("Verwacht een JSON-object met kind, transport en address."))
        kind = body.get("kind") or "auto"
        transport = body.get("transport") or ""
        address = body.get("address")
        options = body.get("options") or {}
        if kind not in KINDS:
            raise BadRequest(_t("Onbekend adaptertype '{kind}'.", kind=kind))
        if transport and transport not in TRANSPORTS:
            raise BadRequest(_t("Onbekende verbindingswijze '{transport}'.", transport=transport))
        if address is None:
            address = ""
        if not isinstance(address, str) or len(address) > 512:
            raise BadRequest(_t("Ongeldig adres."))
        if not isinstance(options, dict):
            raise BadRequest(_t("Opties moeten een JSON-object zijn."))
        if kind in ("elm327", "gvret", "auto", "kline") and not address.strip():
            raise BadRequest(_t("Kies een poort of vul een adres in."))
        if kind == "replay" and not address.strip():
            raise BadRequest(_t("Kies een opname om af te spelen."))
        if not transport:
            transport = {"simulator": "virtual", "replay": "virtual", "pythoncan": "python-can", "j2534": "j2534", "kline": "serial", "doip": "tcp"}.get(kind, "")
        return {"kind": kind, "transport": transport, "address": address.strip(), "options": dict(options)}

    async def connect(self, body: dict, before: Callable[[], Awaitable[None]]) -> Adapter:
        params = self.validate(body)
        self._loop = asyncio.get_running_loop()
        async with self._lock:
            await before()
            await self._teardown()
            self.params = params
            self._set(ConnState.CONNECTING, f"Verbinden met {params['address'] or params['kind']}…")
            self._abort_open = False
            opening = self._opening = asyncio.ensure_future(self._open(params))   # own task: disconnect() can abort it
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    adapter = await opening
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if self._abort_open and me is not None and me.cancelling() == 0:
                    self._set(ConnState.DISCONNECTED, None)
                    raise NotConnected(_t("Verbinden is afgebroken.")) from None
                opening.cancel()
                self._set(ConnState.DISCONNECTED, None)
                raise
            except TimeoutError:
                self._set(ConnState.ERROR, "Verbinden duurde te lang. Controleer adapter en contact.")
                raise AdapterTimeout(_t("Verbinden duurde te lang. Controleer adapter en contact.")) from None
            except AdapterError as e:
                self._set(ConnState.ERROR, str(e))
                log.warning("Verbinden mislukt: %s", e)
                raise
            except Exception as e:  # noqa: BLE001 - adapter bug: log traceback, show Dutch error
                log.exception("verbinden crashte")
                msg = f"Verbinden mislukt door een interne fout ({type(e).__name__})."
                self._set(ConnState.ERROR, msg)
                raise AdapterError(msg) from e
            finally:
                self._opening = None
            self.adapter = adapter
            adapter.on_lost = self._lost_from_any_thread
            info = adapter.info
            self._set(ConnState.CONNECTED, f"Verbonden met {info.name}." if info else "Verbonden.")
            log.info("Verbonden: %s (%s, %s)", info.name if info else "?", params["kind"], params["address"])
        try:
            await self._on_connected(adapter, False)
        except Exception:  # noqa: BLE001 - extras after connect must not undo the connection
            log.exception("na-verbind-acties faalden")
        return adapter

    async def disconnect(self, before: Callable[[], Awaitable[None]]) -> None:
        opening = self._opening
        if opening is not None and not opening.done():
            self._abort_open = True           # a connect is still opening the adapter: abort it, do not wait
            opening.cancel()
        async with self._lock:
            await before()
            await self._teardown()
            self._set(ConnState.DISCONNECTED, None)

    async def _teardown(self) -> None:
        task, self._reconnect = self._reconnect, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, CLOSE_TIMEOUT + 2)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        ad, self.adapter = self.adapter, None
        if ad is not None:
            ad.on_lost = None
            await self._close(ad)

    async def _close(self, ad: Adapter) -> None:
        try:
            await asyncio.wait_for(ad.close(), CLOSE_TIMEOUT)
        except asyncio.TimeoutError:
            log.warning("Adapter sluiten duurde te lang; verder zonder.")
        except Exception as e:  # noqa: BLE001 - closing must never raise
            log.warning("Fout bij sluiten van de adapter: %s", e)

    async def _make(self, kind: str, transport: str, address: str, options: dict) -> Adapter:
        cls = ADAPTERS.get(kind)
        if cls is None:
            raise AdapterError(_t("Adaptertype '{kind}' is niet beschikbaar in deze installatie.", kind=kind))
        opts = dict(options)
        if kind in ("elm327", "gvret") and transport:
            opts["transport"] = "serial" if transport == "bluetooth" else transport
        if kind == "gvret":
            topts = dict(opts.get("transport_options") or {})
            for k in ("ble_service", "ble_write_char", "ble_notify_char", "ble_write_response", "timeout"):
                if k in opts:
                    topts.setdefault(k, opts[k])
            opts["transport_options"] = topts
            if opts.get("transport") == "serial" and "profile" not in opts and "bus_names" not in opts:
                try:
                    vp = await asyncio.wait_for(asyncio.to_thread(_vidpid_of, address), 3.0)
                except (asyncio.TimeoutError, OSError, ImportError) as e:
                    log.debug("VID/PID opzoeken faalde: %s", e)
                    vp = None
                if vp == FLIPPER_VIDPID:
                    opts["profile"] = "flipper_can3"
        if kind == "pythoncan":
            opts.setdefault("bitrate", self.settings.get("default_bus_bitrate"))
            opts.setdefault("channel", address)
        return cls(address, opts)

    async def _open(self, p: dict) -> Adapter:
        kind, transport, address, options = p["kind"], p["transport"], p["address"], p["options"]
        if kind != "auto":
            ad = await self._make(kind, transport, address, options)
            await ad.connect()
            return ad
        order = {"ble": ["elm327"], "python-can": ["pythoncan"], "virtual": ["simulator"]}.get(
            transport, ["elm327", "gvret"])
        errors: list[tuple[str, AdapterError]] = []
        for k in order:
            opts = dict(options)
            if k == "elm327" and len(order) > 1:
                opts.setdefault("init_timeout", AUTO_ELM_TIMEOUT)
            self.detail = f"Proberen als {'ELM327' if k == 'elm327' else k.upper()}…"
            self._on_change()
            ad = await self._make(k, transport, address, opts)
            try:
                await ad.connect()
                log.info("Automatisch herkend als %s", k)
                return ad
            except AdapterError as e:
                log.info("Geen %s op %s: %s", k, address, e)
                errors.append((k, e))
                await self._close(ad)
        if len(errors) == 1:
            raise errors[0][1]
        first = errors[0][1]
        parts = "; ".join(f"{'ELM327' if k == 'elm327' else k.upper()}: {e}" for k, e in errors)
        log.warning("Niets herkend op %s: %s", address, parts)
        if any(isinstance(e.__cause__, OSError) or "toegang" in str(e).lower() or "permission" in str(e).lower() for _k, e in errors):
            raise first                          # the port itself does not open: that sentence says what to do about it
        err = type(first)(_t("Er antwoordt geen adapter op {adres}. Steekt hij goed in de OBD-poort en staat het contact aan? Kijk ook bij Adapter testen.", adres=address))
        raise err

    # ---- link loss / reconnect --------------------------------------------------------------
    def _lost_from_any_thread(self, reason: str) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        ad = self.adapter
        try:
            if asyncio.get_running_loop() is loop:
                self._handle_lost(ad, reason)
                return
        except RuntimeError:
            pass
        try:
            loop.call_soon_threadsafe(self._handle_lost, ad, reason)
        except RuntimeError:
            log.debug("verbindingsverlies na afsluiten genegeerd")

    def _handle_lost(self, ad: Adapter | None, reason: str) -> None:
        if ad is None or ad is not self.adapter or self.state != ConnState.CONNECTED:
            return
        reason = reason or "verbinding verbroken"
        log.warning("Verbinding verloren: %s", reason)
        try:
            self._on_lost_hook(ad, reason)
        except Exception:  # noqa: BLE001
            log.exception("on_lost-hook faalde")
        if self.settings.get("auto_reconnect"):
            self._set(ConnState.RECONNECTING, f"Verbinding weg ({reason}). Opnieuw verbinden…")
            self._toast("warn", "Verbinding met de adapter weggevallen. AutoCAN verbindt opnieuw.")
            self._reconnect = asyncio.create_task(self._reconnect_loop(ad, reason), name="reconnect")
        else:
            self._set(ConnState.ERROR, f"Verbinding weg: {reason}")
            self._toast("error", "Verbinding met de adapter weggevallen.")
            t = asyncio.create_task(self._close(ad), name="close-lost")
            self._bg.add(t)                  # the loop only holds tasks weakly: keep it until it is done
            t.add_done_callback(self._bg.discard)

    async def _reconnect_loop(self, ad: Adapter, reason: str) -> None:
        self.attempts = 0
        try:
            while True:
                if not self.settings.get("auto_reconnect"):
                    self._set(ConnState.ERROR, f"Verbinding weg: {reason}. Automatisch opnieuw verbinden staat uit.")
                    await self._close(ad)
                    return
                delay = BACKOFF[min(self.attempts, len(BACKOFF) - 1)]
                self.attempts += 1
                self._set(ConnState.RECONNECTING,
                          f"Verbinding weg ({reason}). Poging {self.attempts} over {delay} s…")
                await asyncio.sleep(delay)
                await self._close(ad)
                try:
                    async with asyncio.timeout(CONNECT_TIMEOUT):
                        await ad.connect()
                except (AdapterError, TimeoutError) as e:
                    log.info("Opnieuw verbinden mislukt (poging %d): %s", self.attempts, e or "time-out")
                    reason = str(e) or reason
                    continue
                except Exception:  # noqa: BLE001 - keep trying; log the bug once per attempt
                    log.exception("opnieuw verbinden crashte")
                    continue
                if ad is not self.adapter:
                    await self._close(ad)
                    return
                info = ad.info
                try:
                    await self._on_connected(ad, True)       # resume the monitor before we report CONNECTED
                except Exception:  # noqa: BLE001
                    log.exception("hervatten na herverbinden faalde")
                if ad is not self.adapter:
                    await self._close(ad)
                    return
                if not ad.connected or ad._lost_reported:
                    # The link dropped again while resuming (state was RECONNECTING, so _handle_lost ignored it):
                    # count it as a failed attempt instead of reporting a dead adapter as connected.
                    log.info("Verbinding viel weg tijdens het hervatten (poging %d)", self.attempts)
                    reason = "verbinding viel weg tijdens het hervatten"
                    continue
                self._set(ConnState.CONNECTED,
                          f"Verbinding hersteld met {info.name}." if info else "Verbinding hersteld.")
                log.info("Verbinding hersteld na %d poging(en)", self.attempts)
                self._toast("ok", "Verbinding hersteld.")
                return
        except asyncio.CancelledError:
            raise
        finally:
            if self._reconnect is asyncio.current_task():
                self._reconnect = None
