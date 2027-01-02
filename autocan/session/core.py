"""Session: everything the server exposes (docs/API.md + docs/V2.md), independent of HTTP.

Owns the connection, jobs, live polling, monitor, recorder, DBCs, settings, the log ring and the safety policy, and
wires the v2 and v3 modules together: SignalBus <- live poller, monitor, derived signals, manufacturer values; trips,
perf, insights, scripts, learning, coding, automatic decoding, extras and the agent door as observers of it. Every path
that transmits something non-read-only goes through Guard.
Pushes events to listeners as (type, data) - the server's WebSocket hub is one listener.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import contextlib
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from autocan_native import is_diag_id  # Rust (native/, the autocan-native package); re-exported, other modules import it from here
from ..core.adapter import Adapter
from ..core.model import (AdapterError, AdapterTimeout, Blocked, Busy, CanFrame, Capability, ConnState, DiagRequest, NoData, StillPending,
                          NotConnected, Unsupported)
from ..kb import dtc as kb_dtc
from ..kb import obd_info, pids as kb_pids, uds_info
from ..kb import vin as kb_vin
from ..protocols.obd import Obd
from ..kb import giulia
from ..vehicles.profile import giorgio_engine
from . import carinfo
from . import recorder as rec_mod
from .. import ownfiles
from . import scan
from .coding import CodingManager
from .connection import ConnectionManager
from .dbcman import DbcManager
from .derived import DerivedSignals
from .didscan import DidScanner
from .drive import AlertMonitor, PerfTimers, TripRecorder
from .durable import SET_ASIDE, UNREAD
from .errors import BadRequest, NotFound
from .guard import Guard, simulator_traffic
from .insights import Insights
from .jobs import JobRunner
from .learn import LearnSessions
from .learned import LearnedStore
from .live import MAX_PIDS, LivePoller
from .logbuf import LogRing
from .monitor import MonitorAggregator
from .paths import home
from .recorder import Recorder
from .settings import Settings
from .sgw import FCA_RE, SgwDetector
from .signals import Signal, SignalBus

log = logging.getLogger("autocan.session")

STATE_MIN_INTERVAL = 0.25          # at most 4 state pushes per second
MONITOR_BATCH = 0.15               # s between WS monitor batches
TICK = 1.0
SIGNALS_EVERY = 0.25               # s between WS `signals` batches (docs/V2.md)
SIGNAL_REFRESH = 1.0               # s: an unchanged value is resent this often, so the UI does not see it as stale
ACCU_EVERY = 5.0                   # s between adapter battery readings (ATRV) while polling
SAFETY_READ_TIMEOUT = 3.0          # s: one-shot read of speed + voltage right before a human-triggered write
MOTION_READ_TIMEOUT = 9.0          # s per question, more than the time a module may ask for (0x78), while finishing an interrupted write (ask_if_moving)
SAFETY_MAX_AGE = 5.0               # s: a voltage older than this is unknown
DRY_RUN_MAX_EVENTS = 50_000        # recording -> timeline entries kept for a dry run
WIRELESS_TRANSPORTS = frozenset({"bluetooth", "ble", "tcp"})     # tcp = WiFi adapters (WiCAN, ELM WiFi)
DIDSCAN_MIN_BATTERY_V = 11.8       # a DID scan stops below this (ignition on, engine off drains a battery in time)

# Polling is the union of named groups; the order decides who keeps a place under LivePoller.MAX_PIDS.
POLL_ORDER = ("perf", "dyno", "battery", "correlate", "user", "discover", "trip", "watch", "scripts", "decode", "auto")
AUTO_PARK_S = 600.0                # s without movement or running engine before trip detection slows down
AUTO_PARKED_MS = 30_000            # poll interval for trip detection while parked
AUTO_STOP_BATTERY_V = 12.0         # parked and below this: trip detection stops until the next connect
AUTO_PIDS = [0x0D, 0x0C]           # speed + rpm: enough to notice that a trip starts; the rest only during a trip
MAX_FAST_PIDS = 12                 # a "fast" hint beyond this is no longer fast (LivePoller reads them every round)

# Safety policy (docs/ARCHITECTURE.md). ALLOWLIST: without settings.allow_write only these read-only services
# may go to the car; every other service id (known write services such as 0x2E/0x31/0x14/0x27/0x11/0x28/0x2F/
# 0x34-0x38/0x3B/0x3D/0x85/0x87, OBD 0x04/0x08, periodic/dynamic/event services, KWP actuator tests and any
# OEM-specific or unknown id) needs allow_write. The UI mirrors this in web/js/format.js (needsWrite).
READ_ONLY_SIDS = frozenset({0x01, 0x02, 0x03, 0x05, 0x06, 0x07, 0x09, 0x0A,    # OBD modes (04 clear, 08 control: no)
                            0x18, 0x19, 0x1A, 0x21, 0x22, 0x23, 0x3E})          # KWP/UDS reads, TesterPresent
OBD_MODES = frozenset(range(0x01, 0x0B))
BACKUP_REQUIRED_SIDS = frozenset({0x2E, 0x34, 0x35, 0x36, 0x37, 0x38, 0x3D})     # only through Functies (backup + verify)
SAFE_SESSIONS = (0x01, 0x03)       # default + extended session; programming (02), safety (04) and OEM sessions: no
# The only changing services the raw console/raw frames may carry, even with allow_write on: clearing fault codes (UDS 14,
# OBD 04 to one module). Everything else that changes a module (sessions other than 01/03, SecurityAccess 27,
# CommunicationControl 28, ControlDTCSetting 85, IO control 2F, ECUReset 11, RoutineControl 31 (erase, self-tests that move
# actuators), transfers 34-38, writes 2E/3B/3D, LinkControl 87, timing/dynamic services ...) can leave a module silent,
# reset mid-drive or half-programmed. Those exist only inside Functies, with backup, preflight and read-back.
CONSOLE_WRITE_SIDS = frozenset({0x14, 0x04})
# For documentation and log messages: the services that definitely change something.
WRITE_SIDS = frozenset({0x2E, 0x31, 0x14, 0x27, 0x11, 0x28, 0x85, 0x3D, 0x34, 0x35, 0x36, 0x37,
                        0x2F, 0x38, 0x3B, 0x87, 0x04, 0x08})


def needs_write(payload: bytes, functional: bool = False) -> bool:
    """True when this request is not on the read-only allowlist (-> needs settings.allow_write).

    functional=True (broadcast address 0x7DF / 0x18DB....): only OBD modes pass, because one frame reaches every ECU.
    """
    if not payload:
        return True
    sid = payload[0]
    if functional:
        return sid not in OBD_MODES or sid in (0x04, 0x08)
    if sid in READ_ONLY_SIDS:
        return False
    return not (sid == 0x10 and len(payload) >= 2 and payload[1] & 0x7F in SAFE_SESSIONS)


# What a script may ask a module (`lees uds`): services that only read.
SCRIPT_READ_SIDS = frozenset({0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x1A, 0x21, 0x22})


def is_functional_id(arb_id: int, extended: bool) -> bool:
    return (arb_id >> 16) == 0x18DB if extended else arb_id == 0x7DF


def isotp_service(data: bytes) -> bytes:
    """The service bytes (id + first parameter) of a single/first ISO-TP frame; b'' for flow control/consecutive."""
    if not data:
        return b""
    kind = data[0] >> 4
    if kind == 0:
        n = data[0] & 0x0F
        return bytes(data[1:1 + min(n, 2)])        # also for frames the sender did not pad to 8 bytes
    if kind == 1:
        return bytes(data[2:4])
    return b""


def isotp_service_strict(data: bytes) -> bytes | None:
    """Like isotp_service, but None when the frame is not a well-formed ISO-TP single/first/flow-control frame.

    On a diagnostic id every byte pattern that cannot be read with certainty must count as a possible write (fail
    closed): CAN-FD single-frame escape (SF_DL=0), extended-addressing prefixes, bare consecutive frames, empty frames.
    """
    if not data:
        return None
    kind = data[0] >> 4
    if kind == 0:
        n = data[0] & 0x0F
        if n == 0 or n > 7 or n > len(data) - 1:
            return None
        return bytes(data[1:1 + min(n, 2)])
    if kind == 1:
        if len(data) < 4 or (((data[0] & 0x0F) << 8) | data[1]) < 8:
            return None
        return bytes(data[2:4])
    if kind == 3 and len(data) <= 8:
        return b""                                  # flow control: carries no service
    return None


_HEX_RE = re.compile(r"^[0-9a-fA-F]*$")


class ConfirmRequired(Blocked):
    """Mode 04 without confirm: true -> HTTP 400 code blocked (docs/API.md)."""


_HUMAN_ONLY = "Dit kan alleen een mens vanuit de AutoCAN-app zelf doen (geen agent, script of ander programma)."


def parse_hex(s: Any, what: str, max_len: int = 4095) -> bytes:
    if not isinstance(s, str):
        raise BadRequest(_t("{what} moet hex-tekst zijn, bv. 22f190.", what=what))
    h = re.sub(r"[\s:_-]", "", s)
    if h.lower().startswith("0x"):
        h = h[2:]
    if not h or len(h) % 2 or not _HEX_RE.match(h):
        raise BadRequest(_t("{what} moet een even aantal hex-tekens zijn, bv. 22f190.", what=what))
    b = bytes.fromhex(h)
    if len(b) > max_len:
        raise BadRequest(_t("{what} is te lang (max {max_len} bytes).", what=what, max_len=max_len))
    return b


def _int(v: Any, what: str, lo: int = 0, hi: int = 0x1FFFFFFF, default: int | None = None) -> int:
    if v is None and default is not None:
        return default
    if isinstance(v, str):
        try:
            v = int(v, 16) if v.lower().startswith("0x") else int(v)
        except ValueError:
            raise BadRequest(_t("{what} moet een getal zijn.", what=what)) from None
    if isinstance(v, bool) or not isinstance(v, int):
        raise BadRequest(_t("{what} moet een getal zijn.", what=what))
    if not lo <= v <= hi:
        raise BadRequest(_t("{what} moet tussen {lo} en {hi} liggen.", what=what, lo=lo, hi=hi))
    return v


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("autocan")
    except Exception:  # noqa: BLE001 - not installed as a package (running from source)
        pass
    try:
        import tomllib
        from pathlib import Path
        return str(tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text("utf-8"))["project"]["version"])
    except (OSError, ValueError, KeyError):
        return "0.0.0"                 # unknown: never a number that looks like a real release


@dataclass(slots=True)
class PollGroup:
    pids: list[int]
    fast: list[int] = field(default_factory=list)
    ms: int | None = None



def canonical(token: str) -> str:
    from ..script.names import canonical as _canonical        # lazy: autocan.script imports autocan.session
    return _canonical(token)


def resolve_pid(token: str):
    from ..script.names import resolve_pid as _resolve_pid
    return _resolve_pid(token)


def timeline_from_trip(trip: dict):
    from ..script.dryrun import timeline_from_trip as _timeline
    return _timeline(trip)


class Session:
    def __init__(self) -> None:
        self.home = home()
        self.version = _version()
        # Developer tools (the simulated cars). Off for a normal user; on with --sim / --sim-auto, AUTOCAN_DEV=1 or in the demo backend.
        # The connect screen and /api/discover respect it; the simulator is a test instrument, not something AutoCAN offers its users.
        self.dev_tools = os.environ.get("AUTOCAN_DEV", "").strip().lower() in ("1", "true", "yes", "ja")
        self.settings = Settings(self.home / "settings.json")
        self.logring = LogRing()
        self._listeners: list[Callable[[str, Any], None]] = []
        self.jobs = JobRunner(self._job_update)
        self.dbc = DbcManager()
        self.recorder = Recorder()
        self.recorder.on_limit = self._recording_limit
        self.bus = SignalBus()
        self._dirty_signals: dict[str, Signal] = {}
        self._sent_signals: dict[str, tuple[Any, float]] = {}
        self.bus.subscribe(self._mark_signal_dirty)
        self.agg = MonitorAggregator(self.dbc, self.recorder.add, on_signal=self._publish_dbc_signal)
        self.monitor_running = False
        self.monitor_bus: int | None = None
        self.monitor_filters: list[tuple[int, int]] | None = None
        self._monitor_by_recorder = False
        self._bg_tasks: set[asyncio.Task] = set()
        self._monitor_task: asyncio.Task | None = None
        self.live = LivePoller(lambda: self.conn.connected_adapter(), self._on_live_values, self.mark_state, bus=self.bus)
        self._polls: dict[str, PollGroup] = {}
        self._sync_task: asyncio.Task | None = None
        self._sync_again = False
        self._background: set[asyncio.Task] = set()
        self.conn = ConnectionManager(self.settings, self.mark_state, self._after_connect, self._on_lost,
                                      self.toast)
        self.vehicle: dict | None = None
        self.dtc_read_at: float | None = None
        self.freeze: list[dict] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._state_handle: asyncio.TimerHandle | None = None
        self._last_state = 0.0
        self._ticker: asyncio.Task | None = None
        self._signals_task: asyncio.Task | None = None
        self._accu_task: asyncio.Task | None = None
        self._started = False
        self._own_log_handler = False
        self._trip_running = False
        self._monitor_on_obd_bus = False
        self._polling_allowed = True      # False from "stop everything" until the next connect is finished
        # Battery care for trip detection with the adapter left in the car: parked = slow polling, low battery = no polling
        self._last_active = time.time()
        self._auto_mode = "normaal"       # normaal | geparkeerd | accu_laag
        self._mfr_by_scripts = False      # the manufacturer poller runs because an enabled script reads an mfr.* value
        self.vehicles: Any = None         # VehicleManager; server.app sets it (vehicles.routes builds it with the routes)
        self.lan_status: Callable[[], dict] | None = None   # server.app sets it in LAN mode; never carries the pairing code
        from ..v9.program.autoconnect import LastConnection      # lazy: it uses the recorder of this package
        self.last_connection = LastConnection(self.home)
        self.unattended: Any = None                         # v9/program/autoconnect.Unattended while it connects or records by itself
        self._build_v2()
        self._build_v3()

    def _build_v2(self) -> None:
        """All v2 collaborators. Attribute names are also what agent/api.py SessionApi looks up."""
        self.derived = DerivedSignals(self.bus)
        self.derived.gear_profile_ok = False       # until a scan shows an Alfa Romeo (the ratios are a Giulia's)
        self.guard = Guard(self.settings, self.bus, [], self.home / "noodstop.json", bus_bitrate=self._bus_bitrate)
        self.sgw = SgwDetector(self.settings)
        self.learned = LearnedStore(self.home / "geleerd.json", self.bus, self.guard, sender=self._send_learned_frame)
        self.learn = LearnSessions(self.learned, self.guard, self.bus)
        self.didscan = DidScanner(self._diag)
        from ..vehicles import commands as _veh_commands
        _veh_commands.set_critical_check(self.guard.is_dbc_critical_id)   # manufacturer values never on a drive-critical id
        self.flash_busy: Callable[[], bool] | None = None      # set by the tune routes: a flash or full read is running
        self.coding = CodingManager(self.guard, self._diag, self.home / "backups", self._ecu, vin=self._vin,
                                    battery=self._battery_v, sgw=self.sgw,
                                    make=lambda: ((self.vehicle or {}).get("vin_info") or {}).get("manufacturer"),
                                    model=self._model_name, require_known_car=True)
        from ..script import ActionPort, ScriptEngine, ScriptStore    # lazy: autocan.script imports autocan.session
        self.scripts = ScriptEngine(self.bus, ActionPort(self.learned.lookup, self.learned.send, self.learned.names, self._script_read_pid,
                                                         uds=self._script_uds, obd=self._script_obd, dtcs=self._script_dtcs,
                                                         send_frame=self.script_send, say=self._script_say, push=self._script_push,
                                                         receivers=lambda: self.receivers.names()),
                                    self._script_notify, self._script_record, self.guard,
                                    store=ScriptStore(self.home / "scripts"), on_log=lambda e: self.emit("script", e))
        self.trips = TripRecorder(self.bus, self.home / "trips", self._on_drive_event, lambda: bool(self.settings.get("auto_trip")),
                                  fuel_price=lambda: self.settings.get("brandstofprijs_eur_l"), vin=self._vin,
                                  car_kind=self._car_kind, reference_l100=self._reference_l100)
        self.perf = PerfTimers(self.bus, self.home / "perf.json", self._on_drive_event)
        self.alerts = AlertMonitor(self.bus, self._on_drive_event)
        self.insights = Insights(self.home, self.bus)
        self.agg.observers = [self.learn.on_frame, self.learned.on_frame, self._observe_sgw_frame, self.scripts.on_frame]
        self.scripts.changed = self._scripts_changed
        self.autostart_scripts: list[str] = []      # switched on after every new connection (autocan --script)

    def _build_v3(self) -> None:
        """Agent door, automatic decoding, extras. Lazy imports: these packages import this module."""
        from ..agent.service import AgentService
        from ..decode.correlate import REFERENCES
        from ..decode.manager import make_manager
        from ..extras.dyno import polling_hint as dyno_hint
        from ..extras.routes import build_manager as build_extras
        self.agent = AgentService(self)
        self.decode = make_manager(self)
        self.agg.observers.append(self.decode.on_frame)
        self.extras = build_extras(self)
        from ..v9.program.notify import Receivers
        self.receivers = Receivers(self.home, self.extras.integrations)
        self._dyno_hint = dyno_hint()
        # read-only mode 01 values the decoder compares CAN fields with (decode/correlate.py REFERENCES)
        self._decode_pids = sorted({d.pid for d in kb_pids.all() if d.key in REFERENCES})

    # ---- lifecycle --------------------------------------------------------------------------
    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._loop = asyncio.get_running_loop()
        self.logring.loop = self._loop
        self.logring.listener = lambda line: self.emit("log", line)
        app_log = logging.getLogger("autocan")
        if self.logring not in logging.getLogger().handlers and self.logring not in app_log.handlers:
            app_log.addHandler(self.logring)          # tests / embedding: no root handler set up by __main__
            if app_log.getEffectiveLevel() > logging.INFO:
                app_log.setLevel(logging.INFO)
            self._own_log_handler = True
        await self.dbc.restore()
        self._ticker = asyncio.create_task(self._tick_loop(), name="session-tick")
        self._signals_task = asyncio.create_task(self._signals_loop(), name="session-signals")
        self._accu_task = asyncio.create_task(self._accu_loop(), name="session-accu")
        self.derived.start()
        self.trips.start_ticker()
        self.alerts.start_ticker()
        self.scripts.start()
        try:
            await asyncio.wait_for(self.extras.start(), 10.0)
        except asyncio.TimeoutError:
            log.warning("Extra's starten duurde te lang")
        except Exception:  # noqa: BLE001 - the extras (integrations, alerts) must not keep the app from starting
            log.exception("Extra's starten faalde")
        log.info("AutoCAN %s klaar (gegevensmap %s)", self.version, self.home)
        if own := ownfiles.listing():
            log.info("eigen bestanden in gebruik: %s", ", ".join(own[:20]))

    async def shutdown(self) -> None:
        log.info("AutoCAN stopt…")
        if self.unattended is not None:
            await self.unattended.stop()
        if not await self.coding.settle():
            log.error("Een schrijfactie was niet klaar toen AutoCAN stopte: kijk de modules na.")
        try:
            await self.conn.disconnect(self._stop_activity)
        except Exception:  # noqa: BLE001 - shutdown must finish
            log.exception("afsluiten van de verbinding faalde")
        await self._shutdown_v2()
        for task in (self._ticker, self._signals_task, self._accu_task):
            if task is None:
                continue
            task.cancel()
            try:
                await asyncio.wait_for(task, 2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        self._ticker = self._signals_task = self._accu_task = None
        if self._state_handle is not None:
            self._state_handle.cancel()
        self.logring.listener = None
        if self._own_log_handler:
            logging.getLogger("autocan").removeHandler(self.logring)
            self._own_log_handler = False
        self._started = False

    async def _shutdown_v2(self) -> None:
        """Every step gets its own guard: one module failing must not keep the others running."""
        for name, close in (("scripts", self.scripts.stop), ("ritten", self.trips.close), ("meldingen", self.alerts.close),
                            ("ontcijferen", self.decode.close), ("extra's", self.extras.close), ("agents", self.agent.close)):
            try:
                await asyncio.wait_for(close(), 5.0)
            except asyncio.TimeoutError:
                log.warning("Afsluiten van %s duurde te lang", name)
            except Exception:  # noqa: BLE001 - shutdown must finish
                log.exception("Afsluiten van %s faalde", name)
        self.derived.stop()
        for task in [self._sync_task, *self._background]:
            if task is not None and not task.done():
                task.cancel()
                try:
                    await asyncio.wait_for(task, 2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass
        self._sync_task = None
        self._background.clear()

    # ---- events -----------------------------------------------------------------------------
    def add_listener(self, fn: Callable[[str, Any], None]) -> None:
        self._listeners.append(fn)

    def remove_listener(self, fn: Callable[[str, Any], None]) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def emit(self, typ: str, data: Any) -> None:
        for fn in list(self._listeners):
            try:
                fn(typ, data)
            except Exception:  # noqa: BLE001 - one broken listener must not break the others
                log.exception("event-listener faalde (%s)", typ)

    def toast(self, level: str, msg: str) -> None:
        self.emit("toast", {"level": level, "msg": msg})

    def mark_state(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        if self._state_handle is not None:
            return
        wait = max(0.0, self._last_state + STATE_MIN_INTERVAL - loop.time())
        self._state_handle = loop.call_later(wait, self._send_state)

    def _send_state(self) -> None:
        self._state_handle = None
        if self._loop is not None:
            self._last_state = self._loop.time()
        try:
            self.emit("state", self.state_json())
        except Exception:  # noqa: BLE001
            log.exception("state opbouwen faalde")

    def _job_update(self, job) -> None:
        self.emit("job", job.to_json())
        self.mark_state()
        self._request_poll_sync()               # the idle-trip polling steps aside while a job runs

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            self._update_auto_mode()
            if self.monitor_running or self.recorder.running or self.trips.status()["running"]:
                self.mark_state()

    # ---- state ------------------------------------------------------------------------------
    def _bus_bitrate(self, index: int) -> int | None:
        """Bitrate of an adapter bus, None when no adapter is connected or the adapter does not know it."""
        ad = self.conn.connected_adapter()
        info = ad.info if ad else None
        for b in (info.buses if info else []):
            if b.index == index:
                return b.bitrate
        return None

    def monitor_status(self) -> dict:
        ad = self.conn.adapter
        dropped = self.agg.dropped + int(getattr(ad, "monitor_dropped", 0) or 0)
        return {"running": self.monitor_running, "bus": self.monitor_bus, "fps": round(self.agg.fps, 1),
                "dropped": dropped}

    def live_status(self) -> dict:
        """What the user asked for on the Live tab; polling for other features runs behind it."""
        g = self._polls.get("user")
        ms = (g.ms if g else None) or self.live.interval_ms
        return {"running": g is not None and self.live.running, "pids": list(g.pids) if g else [], "interval_ms": ms}

    def _sgw_brief(self) -> dict:
        st = self.sgw.status()
        return {"state": st["detected"]["state"], "effective": st["effective"], "setting": st["setting"]}

    def settings_json(self) -> dict:
        """The settings plus the read-only mirrors of what has its own owner: the agent level (AgentStore) and the
        integrations (extras). Neither can be changed through PUT /api/settings."""
        return {**self.settings.as_dict(), "agent_level": self.agent.store.level, "integrations": self._integrations_brief()}

    def _integrations_brief(self) -> dict:
        try:
            cfg = self.extras.integrations.get()["config"]
            return {name: bool((cfg.get(name) or {}).get("enabled")) for name in ("mqtt", "http", "influx")}
        except Exception:  # noqa: BLE001 - a mirror for display only; unknown stays unknown
            log.debug("integraties niet leesbaar", exc_info=True)
            return {}

    def state_json(self) -> dict:
        return {"conn": self.conn.status(), "vehicle": self.vehicle, "jobs": [j.to_json() for j in self.jobs.all()],
                "dev_tools": self.dev_tools, "live": self.live_status(), "monitor": self.monitor_status(), "recording": self.recorder.status(),
                "settings": self.settings_json(), "version": self.version,
                "sgw": self._sgw_brief(), "trip": self.trips.status(), "scripts": self.scripts.status(),
                "agent": {"level": self.agent.store.level, "pending": self.agent.proposals.pending_count()},
                "lan": self.lan_status() if self.lan_status is not None else {"enabled": False},
                "set_aside": list(SET_ASIDE), "unread": sorted(set(UNREAD)), "polling": self.live.status(), "drive_watch": "watch" in self._polls, "demo": self._is_simulation(),
                "car": {**carinfo.traits(self.vehicle), "gear_estimate": bool(self.derived.gear_profile_ok)}}

    def _is_simulation(self) -> bool:
        """True while connected to the built-in simulator: its values are invented, on every screen width."""
        ad = self.conn.adapter
        info = ad.info if ad is not None and self.conn.state != ConnState.DISCONNECTED else None
        return bool(info is not None and info.kind == "simulator")

    def sim_press(self, body: dict) -> dict:
        """Press a switch of the simulated car (learning on the simulator). Only the simulator has such switches."""
        ad = self.conn.connected_adapter()
        car = getattr(ad, "car", None) if ad is not None and ad.info is not None and ad.info.kind == "simulator" else None
        if car is None:
            raise Unsupported(_t("Dit kan alleen op de simulator: een echte auto heeft echte knoppen."))
        item = body.get("item", "spiegel")
        hold = body.get("hold_s", 0.6)
        if isinstance(hold, bool) or not isinstance(hold, (int, float)) or not 0.05 <= hold <= 3.0:
            raise BadRequest(_t("hold_s moet tussen 0,05 en 3 seconden liggen."))
        try:
            if item == "spiegel":
                car.body.press_mirror(str(body.get("side", "links")), str(body.get("direction", "omlaag")), float(hold))
            elif item == "inklappen":
                car.body.press_fold(float(hold))
            else:
                raise BadRequest(_t("item is 'spiegel' of 'inklappen'."))
        except ValueError as e:
            raise BadRequest(str(e)) from e
        return {"ok": True, "item": item}

    # ---- connection -------------------------------------------------------------------------
    def _writing_to_car(self) -> bool:
        """True while a flash, a full read or a coding write is on the bus. A v6 service run also holds the write lock, but that one
        can be stopped cleanly, so it does not count here."""
        if self.flash_busy is not None and self.flash_busy():
            return True
        engine = self._v6_engine()
        return self.coding.write_lock.locked() and (engine is None or engine.active() is None)

    def _refuse_while_writing(self) -> None:
        """Any other request (a session change above all) or a closed adapter in the middle of a write can leave a module half
        written, so nothing else gets on the bus until the write is finished."""
        if self._writing_to_car():
            raise Busy(_t("AutoCAN schrijft of leest nu een module. Wacht tot dat klaar is: onderbreken kan de module onbruikbaar maken."))

    async def connect(self, body: dict) -> dict:
        self._refuse_while_writing()
        self._human_takes_over("link")
        await self.conn.connect(body, self._stop_activity)
        return self.state_json()

    def _human_takes_over(self, what: str) -> None:
        if self.unattended is not None:
            self.unattended.taken_over(what)

    async def disconnect(self) -> dict:
        self._refuse_while_writing()
        self._human_takes_over("link")
        await self.conn.disconnect(self._stop_activity)
        log.info("Verbinding verbroken")
        self._lock_send_write("verbinding verbroken")
        self.scripts.link("verbroken")
        return self.state_json()

    def _lock_send_write(self, why: str) -> None:
        """Sending and writing are permissions for one sitting with one car: they switch off on disconnect (and are never
        stored, see settings.EPHEMERAL), so a later connection to another car or an unattended start never inherits them."""
        on = [k for k in ("allow_send", "allow_write") if self.settings.get(k)]
        if on:
            self.settings.update({k: False for k in on})
            log.info("Zenden/schrijven weer uit (%s)", why)
            self.mark_state()

    async def _stop_activity(self) -> None:
        """Before a (re)connect or disconnect: stop everything that uses the adapter."""
        self._polling_allowed = False       # also stops a pending poll sync from starting anything during the teardown
        await self._v6_stop_all("De verbinding wordt verbroken of opnieuw gemaakt.")
        await self.jobs.cancel_all()
        for name in ("user", "watch", "perf", "battery", "correlate", "auto"):
            self._polls.pop(name, None)
        await self.live.stop(notify=False)
        if self.recorder.running:
            await self.recorder.stop()
        await self._monitor_stop(notify=False)
        self.mark_state()

    async def _after_connect(self, ad: Adapter, reconnect: bool) -> None:
        self.guard.new_link()
        self._polling_allowed = True
        if not reconnect:
            self._auto_mode, self._last_active = "normaal", time.time()
            self._lock_send_write("nieuwe verbinding")      # a new connection (maybe another car) never inherits them
        if reconnect:
            if self.monitor_running:
                try:
                    await ad.start_monitor(self.agg.on_frame, self.monitor_bus, self.monitor_filters)
                    log.info("Meelezen hervat na herverbinden")
                except AdapterError as e:
                    if not ad.connected:
                        # link dropped again while resuming: the reconnect loop retries, keep the monitor wish
                        log.info("Meelezen hervatten onderbroken door nieuw verbindingsverlies: %s", e)
                        return
                    log.warning("Meelezen hervatten mislukt: %s", e)
                    self.monitor_running = False
                    self.toast("warn", f"Meelezen kon niet hervat worden: {e}")
            self._request_poll_sync()
            self._v6_replay_soon()
            self.scripts.link("verbonden")
            self.mark_state()
            return
        iw = self._interrupted_text()
        if iw:
            log.error(iw)
            self.toast("error", iw)
        if self.unattended is None or not self.unattended.busy:      # what a person chose, not the listen-only copy of it
            self.last_connection.remember({**(self.conn.params or {}), "kind": ad.kind})
        self.vehicle = None
        self.freeze = []
        self.dtc_read_at = None
        self.emit("vehicle", None)
        self.sgw.reset()
        self.decode.reset()                 # a connect may be another car: what was found on the previous one is not this car's
        self._sync_gear_profile()
        if ad.kind == "simulator" and str((ad.info.extra or {}).get("car") or "giulia") == "giulia":
            # only the simulated Giulia sends what these two files describe; another simulated car gets its file from the
            # fingerprint (decode.fingerprint) like any real car
            for name in ("fca_giorgio", "autocan_giulia_body_sim"):
                if not self.dbc.is_loaded(name):
                    try:
                        await self.dbc.load_bundled(name)
                    except AdapterError as e:
                        log.warning("DBC %s niet geladen: %s", name, e)
        if ad.kind == "replay":
            await self.monitor_start({})
        self._autostart_scripts()
        self.scripts.link("verbonden")
        await self._script_feeds()
        self._request_poll_sync()
        self._v6_replay_soon()
        self.mark_state()

    def _on_lost(self, ad: Adapter, reason: str) -> None:
        self.scripts.link("verbroken")
        engine = self._v6_engine()
        if engine is not None:
            engine.stop_all_soon("De verbinding met de adapter is weg: AutoCAN stopt de functie.")
        self.mark_state()

    # ---- v6 werkplaatstablet hooks (docs/V6.md §3.7, §3.13) ---------------------------------------------------------
    def _v6_engine(self) -> Any:
        return getattr(getattr(self, "v6", None), "engine", None)

    async def _v6_stop_all(self, reason: str) -> None:
        engine = self._v6_engine()
        if engine is not None:
            try:
                await engine.stop_all(reason)
            except Exception:  # noqa: BLE001 - stopping never blocks a disconnect
                log.exception("v6-functie stoppen faalde")

    def _v6_replay_soon(self) -> None:
        """After a connect: finish the cleanup of a v6 run that was cut off, before anything else changes the car."""
        engine = self._v6_engine()
        if engine is None or self._loop is None:
            return

        async def run() -> None:
            try:
                await engine.replay_journal()
            except Exception:  # noqa: BLE001
                log.exception("v6-journaal afwerken faalde")
        task = self._loop.create_task(run())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def _v6_log(self, entry: dict) -> None:
        udslog = getattr(getattr(self, "v6", None), "udslog", None)
        if udslog is not None:
            try:
                udslog.add(entry)
            except Exception:  # noqa: BLE001 - the log never breaks a request
                log.debug("UDS-log faalde", exc_info=True)

    # ---- polling groups ---------------------------------------------------------------------
    def _set_poll(self, name: str, group: PollGroup | None) -> None:
        if group is None:
            self._polls.pop(name, None)
        else:
            self._polls[name] = group

    def _update_auto_mode(self) -> None:
        """Idle trip detection must not keep a parked car awake or flatten its battery: after AUTO_PARK_S without movement or
        a running engine it polls only every AUTO_PARKED_MS; below AUTO_STOP_BATTERY_V it stops until the next connect."""
        if not self.settings.get("auto_trip") or self._auto_mode == "accu_laag":
            return
        now = time.time()
        speed = self.guard.known_speed()
        rpm = self.bus.fresh("rpm", 5.0)
        moving = (speed is not None and speed > 0) or (isinstance(rpm, (int, float)) and not isinstance(rpm, bool) and rpm > 50)
        if moving:
            self._last_active = now
        mode = "geparkeerd" if now - self._last_active > AUTO_PARK_S else "normaal"
        volts = self._battery_v()
        if mode == "geparkeerd" and volts is not None and volts < AUTO_STOP_BATTERY_V:
            mode = "accu_laag"
            msg = (f"De accu staat op {volts:.1f} V en de auto staat stil: AutoCAN stopt met ritten herkennen om de accu te sparen. "
                   "Trek de adapter uit als je de auto laat staan; bij de volgende verbinding start het weer.").replace(".", ",", 1)
            log.warning(msg)
            self.toast("warn", msg)
        if mode != self._auto_mode:
            self._auto_mode = mode
            self._request_poll_sync()

    def _sync_auto_groups(self) -> None:
        """Groups that follow state: idle trip detection (auto), everything DerivedSignals wants during a trip."""
        ad = self.conn.connected_adapter()
        usable = ad is not None and ad.has(Capability.DIAG) and ad.kind != "replay"
        if not usable:
            for name in ("auto", "trip", "dyno", "decode"):
                self._set_poll(name, None)
            return
        trip = self.trips.status()["running"]
        self._set_poll("trip", self._watch_group() if trip else None)
        # an ELM327 monitors by pausing its requests: background polling would cut the capture to pieces
        exclusive = ad.has(Capability.EXCLUSIVE_MONITOR) and self.monitor_running
        want_auto = (bool(self.settings.get("auto_trip")) and not trip and not exclusive and not self.jobs.running()
                     and self._auto_mode != "accu_laag")
        slow = AUTO_PARKED_MS if self._auto_mode == "geparkeerd" else None
        self._set_poll("auto", PollGroup(list(AUTO_PIDS), list(AUTO_PIDS), slow) if want_auto else None)
        # high-rate hint of a running dyno pull (extras/dyno.py): only its three values, as often as the adapter can
        dyno = any(j.kind == "dyno" for j in self.jobs.running())
        hint = self._dyno_hint
        self._set_poll("dyno", PollGroup(list(hint["pids"]), list(hint["pids"]), int(hint["interval_ms"])) if dyno else None)
        # automatic decoding compares CAN fields with these; read-only, and only while the monitor is on
        want_refs = self.monitor_running and self.decode.status().get("running") and not exclusive and not self.jobs.running()
        self._set_poll("decode", PollGroup(list(self._decode_pids), [p for p in AUTO_PIDS if p in self._decode_pids]) if want_refs else None)

    def _poll_plan(self) -> tuple[list[int], list[int], int]:
        union: list[int] = []
        fast: list[int] = []
        rates: list[int] = []
        for name in POLL_ORDER:
            g = self._polls.get(name)
            if g is None:
                continue
            union.extend(p for p in g.pids if p not in union)
            fast.extend(p for p in g.fast if p not in fast)
            if g.ms and not (name == "auto" and len(self._polls) > 1):   # the parked slow-down never slows anyone else
                rates.append(g.ms)
        kept = [p for p in fast if p in union]
        for p in union:
            if len(kept) >= MAX_PIDS:
                break
            if p not in kept:
                kept.append(p)
        return kept, fast, min(rates) if rates else int(self.settings.get("live_interval_ms"))

    async def _poll_sync(self) -> None:
        self._sync_auto_groups()
        pids, fast, ms = self._poll_plan()
        if not self._polling_allowed:
            return
        if not pids:
            if self.live.running:
                await self.live.stop(notify=False)
                self.mark_state()
            return
        ad = self.conn.connected_adapter()
        if ad is None or not ad.has(Capability.DIAG):
            return
        if self.live.running and self.live.pids == pids and self.live.interval_ms == ms and self.live.fast == set(fast) & set(pids):
            return
        await self.live.start(pids, ms, fast=fast)

    def _request_poll_sync(self) -> None:
        """Safe from sync code (emit callbacks). One runner; a request during a run makes it run once more."""
        if self._loop is None or self._loop.is_closed():
            return
        if self._sync_task is not None and not self._sync_task.done():
            self._sync_again = True
            return
        self._sync_task = self._loop.create_task(self._poll_sync_runner(), name="poll-sync")

    async def _poll_sync_runner(self) -> None:
        try:
            while True:
                self._sync_again = False
                await self._poll_sync()
                if not self._sync_again:
                    return
        except asyncio.CancelledError:
            raise
        except AdapterError as e:
            log.info("Live-waarden bijwerken: %s", e)
        except Exception:  # noqa: BLE001 - must not die silently: polling simply stays as it was
            log.exception("Live-waarden bijwerken faalde")

    def _on_live_values(self, data: dict) -> None:
        """WS `live` only carries what the user selected; the other PIDs reach the UI as WS `signals`."""
        g = self._polls.get("user")
        if g is None:
            return
        wanted = set(g.pids)
        values = [v for v in data.get("values") or [] if v.get("pid") in wanted]
        if values:
            self.emit("live", {"t": data.get("t"), "values": values})

    # ---- SignalBus plumbing -------------------------------------------------------------------
    def _mark_signal_dirty(self, sig: Signal) -> None:
        self._dirty_signals[sig.key] = sig

    def _publish_dbc_signal(self, key: str, value: Any, unit: str, label: str, t: float) -> None:
        self.bus.publish(key, value, unit, "dbc", label, t)

    def signals_json(self) -> dict:
        return {"values": self.bus.snapshot()}

    def _signals_batch(self, now: float) -> dict | None:
        dirty, self._dirty_signals = self._dirty_signals, {}
        out: dict[str, dict] = {}
        for key, sig in dirty.items():
            prev = self._sent_signals.get(key)
            if prev is not None and prev[0] == sig.value and now - prev[1] < SIGNAL_REFRESH:
                continue
            self._sent_signals[key] = (sig.value, now)
            out[key] = sig.to_json()
        return {"t": round(now, 3), "values": out} if out else None

    async def _signals_loop(self) -> None:
        while True:
            await asyncio.sleep(SIGNALS_EVERY)
            try:
                batch = self._signals_batch(time.time())
                if batch is not None:
                    self.emit("signals", batch)
            except Exception:  # noqa: BLE001 - the UI stream must survive one bad value
                log.exception("signalen versturen faalde")

    async def _accu_loop(self) -> None:
        """The adapter's own voltage reading: only while polling, so a parked car is left alone."""
        while True:
            await asyncio.sleep(ACCU_EVERY)
            ad = self.conn.connected_adapter()
            if ad is None or not self.live.running or not ad.has(Capability.BATTERY):
                continue
            await self._read_accu(ad)

    async def _read_accu(self, ad: Adapter) -> None:
        try:
            v = await asyncio.wait_for(ad.battery_voltage(), 2.0)
        except (AdapterError, asyncio.TimeoutError) as e:
            log.debug("accuspanning niet gelezen: %s", e)
            return
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            self.bus.publish("systeem.accu", round(float(v), 2), "V", "systeem", "Accu (adapter)")

    def _vin(self) -> str | None:
        v = (self.vehicle or {}).get("vin")
        return v if isinstance(v, str) and v else None

    def _battery_v(self) -> float | None:
        """A fresh measurement or unknown. The value from the last scan is too old to decide a write on."""
        for key in ("ecu_voltage", "systeem.accu"):
            v = self.bus.fresh(key, SAFETY_MAX_AGE)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return float(v)
        return None

    async def _refresh_safety_signals(self) -> None:
        """One read-only look at speed, engine speed and voltage before a human-triggered test or write, so the guard decides on
        current facts. A failure leaves speed and voltage unknown and the guard refuses; an unknown engine speed is only said
        out loud (preflight), but a running engine is refused for every coding write, also a restore."""
        ad = self.conn.connected_adapter()
        if ad is None or not ad.has(Capability.DIAG):
            return
        answers: dict = {}
        try:
            async with asyncio.timeout(SAFETY_READ_TIMEOUT):
                answers = await Obd(ad).read_pids([0x0D, 0x0C, 0x42])
        except (AdapterError, TimeoutError) as e:
            log.info("Snelheid/spanning niet gelezen: %s", e)
        got = self._publish_safety(answers)
        if 0x42 not in got and ad.has(Capability.BATTERY):
            await self._read_accu(ad)

    async def ask_if_moving(self) -> bool:
        """Speed and engine speed asked one by one, in the classic way and as the standard UDS numbers F40D/F40C (another module may know them
        that way), each with its own time, so an answer to one is never lost with the other. True only when the car was asked properly
        and at least one of the two got no answer; any adapter error or time-out is False (unknown)."""
        ad = self.conn.connected_adapter()
        if ad is None or not ad.has(Capability.DIAG):
            return False
        obd, got, sure = Obd(ad), set(), True
        for pid in (0x0D, 0x0C):
            for ask in (lambda: obd.read_pid(pid), lambda: obd.read_uds_pid(pid)):
                try:
                    async with asyncio.timeout(MOTION_READ_TIMEOUT):
                        answers = await ask()
                except (NoData, StillPending):
                    continue
                except (AdapterError, TimeoutError) as e:
                    log.info("PID %02X niet te vragen: %s", pid, str(e) or type(e).__name__)
                    sure = False
                    continue
                if self._publish_safety({rx: {pid: d} for rx, d in answers.items()}):
                    got.add(pid)
                    break
        if ad.has(Capability.BATTERY):
            await self._read_accu(ad)
        else:
            try:
                async with asyncio.timeout(MOTION_READ_TIMEOUT):
                    self._publish_safety({rx: {0x42: d} for rx, d in (await obd.read_pid(0x42)).items()})
            except (AdapterError, TimeoutError):
                pass
        return sure and len(got) < 2

    def _publish_safety(self, answers: dict) -> dict[int, bytes]:
        now = time.time()
        got: dict[int, bytes] = {}
        for rx in sorted(answers, key=lambda x: (x is None, x or 0)):
            for pid, data in answers[rx].items():
                got.setdefault(pid, data)
        for pid, data in got.items():
            for v in kb_pids.decode(pid, data):
                if v.ok and v.value is not None:
                    self.bus.publish(v.key, v.value, v.unit, "obd", v.label_nl, now)
        return got

    def _observe_sgw_frame(self, f: CanFrame) -> None:
        if self._monitor_on_obd_bus:
            self.sgw.observe_frame(f)

    # ---- jobs / scans -----------------------------------------------------------------------
    def _diag(self) -> Adapter:
        ad = self.conn.require()
        if not ad.has(Capability.DIAG):
            raise Unsupported(_t("Deze verbinding kan geen diagnose doen (bv. een opname). Verbind met een adapter."))
        return ad

    def _loose_gate(self, human: bool):
        """For a scan: may it ask modules on ids that are not diagnostic ids (old GM cars), and on which? None = not now."""
        async def gate():
            if self._is_simulation():
                return lambda _id: True
            if not human and not self.settings.get("allow_send"):
                return None
            await self._refresh_safety_signals()
            if self.guard.estop or self.guard.known_speed() != 0:
                return None
            return lambda i: not self.guard.is_dbc_critical_id(i)
        return gate

    def start_scan(self, deep: bool, human: bool = False) -> dict:
        self._refuse_while_writing()
        ad = self._diag()

        async def run(job) -> None:
            v, frames = await scan.full_scan(ad, job, deep, self.vehicle, self._loose_gate(human))
            self.vehicle = v
            if deep:
                await self._read_traction_battery(ad, v)
            self.freeze = frames
            self.dtc_read_at = time.time()
            self.emit("vehicle", v)
            await self._after_scan(v, record=True)
            self.mark_state()

        return self.jobs.start("scan", run).to_json()

    async def _read_traction_battery(self, ad: Adapter, v: dict) -> None:
        """What the battery computer of an electric or hybrid car says about the health of the battery. Never fails the scan.
        Many electric cars do not say that they are electric, so only a car that surely has just an engine is not asked."""
        from ..vehicles import traction
        from ..vehicles.condition import hold_reason
        try:
            t = carinfo.traits(v)
            sure = t["powertrain"] in ("ev", "hybrid") or t["likely_ev"] or bool(t["has"].get("hv_battery"))
            if not sure and (t["fuel"] or t["powertrain"] or t["has"].get("rpm")):
                return
            res = await traction.read(ad, self.vehicles.profile(), v, hold=lambda c: hold_reason(c, self.bus))
            if sure or res["values"]:
                v["traction_battery"] = res
        except NotConnected:
            raise
        except Exception:  # noqa: BLE001 - a wrong signal description must not cost the whole scan
            log.exception("accugezondheid lezen faalde")

    def gateway_make(self) -> bool | None:
        """True: the make of the scanned car has a documented Security Gateway (FCA group); False: another make; None: not scanned yet."""
        make = ((self.vehicle or {}).get("vin_info") or {}).get("manufacturer")
        return None if not make else bool(FCA_RE.search(str(make)))

    def _model_name(self) -> str | None:
        """The model of the car (from the chassis number or the person's own choice), None when not known."""
        try:
            return (self.vehicles.facts().model if self.vehicles is not None else None) or None
        except Exception:  # noqa: BLE001 - no model known
            return None

    def _car_kind(self) -> str | None:
        """"benzine" | "diesel" | "hybride" | "elektrisch" | None: what the car itself says it is (OBD PID 51); None until a scan read it."""
        t = carinfo.traits(self.vehicle)
        return {"ev": "elektrisch", "hybrid": "hybride"}.get(t["powertrain"] or "") or t["fuel"]

    def _reference_l100(self) -> float | None:
        """Catalogue consumption of THIS car for the trip score; only known for the one car it was written for (a petrol Giulia)."""
        t = carinfo.traits(self.vehicle)
        try:
            model = self.vehicles.facts().model if self.vehicles is not None else None
        except Exception:  # noqa: BLE001 - no model known is just "no reference"
            model = None
        if (t["make"] or "").lower().startswith("alfa") and t["powertrain"] == "ice" and t["fuel"] == "benzine" and (model or "").lower() == "giulia":
            return giulia.REFERENCE_L100
        return None

    def _sync_gear_profile(self) -> None:
        """The gear estimate only runs for an Alfa Romeo whose model is not known to be something else (its ratios are a Giulia's,
        unverified). Every other car shows no estimated gear, only the gear the car itself reports (OBD PID A4)."""
        make = str(((self.vehicle or {}).get("vin_info") or {}).get("manufacturer") or "").upper()
        try:
            model = str((self.vehicles.facts().model if self.vehicles is not None else None) or "").lower()
        except Exception:  # noqa: BLE001 - model unknown
            model = ""
        engine = None
        if model and self.vehicles is not None:
            engine = giorgio_engine(self.vehicles.facts())
        profile = giulia.gear_profile(model, engine) if "ALFA" in make else None
        self.derived.gear_profile_ok = profile is not None
        if profile is not None and profile is not self.derived.profile:
            self.derived.set_profile(profile)

    async def _after_scan(self, v: dict | None, record: bool = False) -> None:
        """What a fresh vehicle snapshot means for the other modules. Their problems never fail the scan."""
        try:
            self.sgw.observe_vehicle(v)
            self._sync_gear_profile()
            self.scripts.dtcs_seen(d["code"] for d in scan.all_dtcs(v))
            self.extras.on_vehicle(v)
            if record:
                await asyncio.wait_for(asyncio.to_thread(self.insights.record_scan, v), 10.0)
        except asyncio.TimeoutError:
            log.warning("Scangeschiedenis bewaren duurde te lang")
        except Exception:  # noqa: BLE001
            log.exception("verwerken van de scan door de andere modules faalde")

    def start_ecu_scan(self, body: dict, human: bool = False) -> dict:
        ad = self._diag()
        include_29 = body.get("include_29bit", True)
        if not isinstance(include_29, bool):
            raise BadRequest(_t("include_29bit moet true of false zijn."))
        buses = body.get("buses") or [0]
        if not isinstance(buses, list) or not buses or len(buses) > 8:
            raise BadRequest(_t("buses moet een lijst met busnummers zijn."))
        buses = [_int(b, "Busnummer", 0, 15) for b in buses]
        known = {b.index for b in (ad.info.buses if ad.info else [])}
        for b in buses:
            if known and b not in known:
                raise BadRequest(_t("Bus {b} bestaat niet op deze adapter.", b=b))

        async def run(job) -> None:
            v = await scan.ecu_scan(ad, job, self.vehicle, buses, include_29, self.freeze, self._loose_gate(human))
            self.vehicle = v
            self.emit("vehicle", v)
            await self._after_scan(v)
            self.mark_state()

        return self.jobs.start("ecu_scan", run).to_json()

    def job(self, job_id: str) -> dict:
        return self.jobs.get(job_id).to_json()

    async def cancel_job(self, job_id: str) -> dict:
        return (await self.jobs.cancel(job_id)).to_json()

    # ---- DTCs -------------------------------------------------------------------------------
    def dtc_list(self) -> dict:
        return {"dtcs": scan.all_dtcs(self.vehicle), "read_at": self.dtc_read_at}

    def _ensure_vehicle(self, ad: Adapter) -> dict:
        if self.vehicle is None:
            self.vehicle = {"vin": None, "vin_info": None, "protocol": ad.info.protocol if ad.info else None,
                            "battery_v": None, "mil": None, "dtc_count": None, "readiness": [], "ecus": [],
                            "scanned_at": None, "summary": None, "values": []}
        return self.vehicle

    def _vehicle_changed(self) -> None:
        v = self.vehicle
        if v is not None:
            v["dtc_count"] = scan.count_dtcs(v)
            if v.get("scanned_at"):
                v["summary"] = scan.build_summary(v)
        self.emit("vehicle", v)
        self.mark_state()

    async def dtc_read(self) -> dict:
        self._refuse_while_writing()
        ad = self._diag()
        v = self._ensure_vehicle(ad)
        ecus = {e["key"]: e for e in v["ecus"]}
        make = (v.get("vin_info") or {}).get("manufacturer")
        await scan.read_obd_dtcs(Obd(ad), ecus, None, make)
        v["ecus"] = list(ecus.values())
        if v.get("protocol") is None and ad.info:
            v["protocol"] = ad.info.protocol
        self.dtc_read_at = time.time()
        self._vehicle_changed()
        await self._after_scan(v)
        log.info("Foutcodes gelezen: %d", len(scan.all_dtcs(v)))
        return self.dtc_list()

    async def dtc_clear(self, body: dict) -> dict:
        if not isinstance(body, dict) or body.get("confirm") is not True:
            raise ConfirmRequired(_t("Bevestig eerst dat je de foutcodes wilt wissen (confirm: true)."))
        ad = self._diag()
        if self.coding.write_lock.locked():
            raise Busy(_t("AutoCAN schrijft al iets naar de auto. Wacht tot dat klaar is."))
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Foutcodes wissen kan pas nadat je hem zelf hebt vrijgegeven."))
        # Mode 04 also resets readiness tests and freeze frames in the engine ECU; some ECUs reset adaptations too. Only while
        # standing still with a known speed, never while driving.
        await self._refresh_safety_signals()
        speed = self.guard.known_speed()
        if speed is None:
            raise Blocked(_t("Foutcodes wissen wordt geweigerd: de snelheid is niet gekend. Zet het contact aan en probeer opnieuw."))
        if speed != 0:
            raise Blocked(_t("Foutcodes wissen kan alleen bij stilstand; de auto rijdt nu {speed} km/u.", speed=format(speed, ".0f")))
        v = self._ensure_vehicle(ad)
        ecus = {e["key"]: e for e in v["ecus"]}
        make = (v.get("vin_info") or {}).get("manufacturer")
        # What gets erased is kept first: the codes as they are right now and the freeze frames, so nothing is lost for a diagnosis.
        try:
            await scan.read_obd_dtcs(Obd(ad), ecus, None, make)
        except AdapterError as e:
            log.warning("Foutcodes voor wissen niet gelezen: %s", e)
        before = scan.all_dtcs({**v, "ecus": list(ecus.values())})
        v["dtcs_before_clear"] = {"at": time.time(), "dtcs": before, "freeze": list(self.freeze or [])}
        log.warning("Foutcodes wissen (OBD mode 04) op vraag van de gebruiker; vooraf bewaard: %s",
                    ", ".join(str(d.get("code")) for d in before if isinstance(d, dict)) or "geen")
        async with self.coding.write_lock:         # reading the codes took a while: check again right before sending
            if self.guard.estop:
                raise Blocked(_t("De noodstop staat aan. Foutcodes wissen kan pas nadat je hem zelf hebt vrijgegeven."))
            await self._refresh_safety_signals()
            if self.guard.known_speed() != 0 or self.guard.estop:
                raise Blocked(_t("Foutcodes wissen kan alleen bij stilstand, en de snelheid is intussen veranderd of niet meer gekend."))
            res = await Obd(ad).clear_dtcs()
        per_ecu: dict[str, bool] = {}
        for rx, ok in res.items():
            e = scan._ecu_for_rx(ecus, rx)
            per_ecu[e["name"]] = ok
        await asyncio.sleep(0.5)
        try:
            await scan.read_obd_dtcs(Obd(ad), ecus, None, make)
        except AdapterError as e:
            log.warning("Foutcodes na wissen niet gelezen: %s", e)
        try:
            p01 = await Obd(ad).read_pid(0x01)
            first = p01[min(p01, key=lambda x: (x is None, x or 0))]
            v["readiness"] = obd_info.readiness(first)
            mc = obd_info.mil_and_count(first)
            if mc:
                v["mil"] = mc[0]
        except AdapterError as e:
            log.info("Readiness na wissen niet gelezen: %s", e)
        v["ecus"] = list(ecus.values())
        self.dtc_read_at = time.time()
        self.freeze = []
        self._vehicle_changed()
        ok = bool(res) and all(res.values())
        self.toast("ok" if ok else "warn", "Foutcodes gewist." if ok else "Niet elke module heeft gewist.")
        return {"ok": ok, "per_ecu": per_ecu, "dtcs_after": scan.all_dtcs(v), "dtcs_before": before}

    def freeze_frames(self) -> dict:
        return {"frames": self.freeze}

    # ---- PIDs / live ------------------------------------------------------------------------
    def supported_pid_set(self) -> set[int]:
        """The standard values the car reported in its last scan (empty = not scanned yet)."""
        sup: set[int] = set()
        for e in (self.vehicle or {}).get("ecus") or []:
            sup.update(e.get("supported_pids") or [])
        return sup

    def _watch_group(self) -> PollGroup:
        """What the cockpit and trips poll: the values DerivedSignals wants, but only those THIS car reported (a car without an engine
        speed is not asked for one every cycle), plus the level of a big battery when it reports one. Not scanned yet: the general set."""
        sup = self.supported_pid_set()
        pids, fast = list(DerivedSignals.REQUIRED_PIDS), list(DerivedSignals.FAST_PIDS)
        if sup:
            pids = [p for p in pids if p in sup]
            fast = [p for p in fast if p in sup]
            if 0x5B in sup and 0x5B not in pids:
                pids.append(0x5B)
        return PollGroup(pids, fast)

    def pid_list(self) -> dict:
        sup = self.supported_pid_set()
        return {"pids": [{**d.as_dict(), "supported": d.pid in sup} for d in kb_pids.all()]}

    async def live_start(self, body: dict) -> dict:
        pids, ms = LivePoller.validate(body.get("pids"), body.get("interval_ms"))
        fast = body.get("fast") or []
        if not isinstance(fast, list) or len(fast) > MAX_FAST_PIDS or any(isinstance(p, bool) or p not in pids for p in fast):
            raise BadRequest(_t("fast is een lijst van hoogstens {MAX_FAST_PIDS} van de gekozen waarden.", MAX_FAST_PIDS=MAX_FAST_PIDS))
        self._diag()
        self._polls["user"] = PollGroup(pids, list(fast), ms or int(self.settings.get("live_interval_ms")))
        await self._poll_sync()
        self.mark_state()
        return self.live_status()

    async def live_stop(self) -> dict:
        self._polls.pop("user", None)
        await self._poll_sync()
        self.mark_state()
        return {"running": False}

    # ---- drive --------------------------------------------------------------------------------
    async def drive_watch_start(self) -> dict:
        self._diag()
        group = self._watch_group()
        self._polls["watch"] = group
        await self._poll_sync()
        self.mark_state()
        return {"watching": True, "pids": list(group.pids)}

    async def drive_watch_stop(self) -> dict:
        self._polls.pop("watch", None)
        await self._poll_sync()
        self.mark_state()
        return {"watching": False}

    def _on_drive_event(self, typ: str, data: Any) -> None:
        if typ == "trip":
            self._on_trip_status(data)
            self.emit(typ, data)
        elif typ == "perf":
            self.emit(typ, data)
            if not (data or {}).get("armed") and self._polls.pop("perf", None) is not None:
                self._request_poll_sync()
        elif typ == "alert":
            self.emit(typ, data)
            if isinstance(data, dict) and data.get("state") == "actief":
                self.toast("error" if data.get("severity") == "ernstig" else "warn", data.get("title_nl") or "Let op")
        else:
            self.emit(typ, data)

    def _on_trip_status(self, status: dict) -> None:
        running = bool(status.get("running"))
        if running == self._trip_running:
            return
        self._trip_running = running
        try:
            if running:
                self.scripts.trip_started()
            else:
                self.scripts.trip_ended()
        except Exception:  # noqa: BLE001 - a script problem must not disturb the trip recorder
            log.exception("scripts informeren over de rit faalde")
        self._request_poll_sync()
        self.mark_state()

    async def trips_list(self) -> dict:
        return {"items": await asyncio.wait_for(asyncio.to_thread(self.trips.list), 30.0)}

    async def trip_get(self, trip_id: str) -> dict:
        return await asyncio.wait_for(asyncio.to_thread(self.trips.get, trip_id), 30.0)

    async def trip_delete(self, trip_id: str) -> dict:
        await asyncio.wait_for(asyncio.to_thread(self.trips.delete, trip_id), 10.0)
        return {"ok": True}

    def trip_start(self) -> dict:
        self._diag()
        status = self.trips.start()
        self._on_trip_status(status)
        return status

    def trip_stop(self) -> dict:
        meta = self.trips.stop()
        status = self.trips.status()
        self._on_trip_status(status)
        return {**status, "meta": meta}

    def perf_json(self) -> dict:
        return {**self.perf.status(), "results": self.perf.results()}

    async def perf_arm(self, body: dict) -> dict:
        kind = body.get("kind", "0-100")
        if not isinstance(kind, str):
            raise BadRequest(_t("kind moet tekst zijn."))
        self._diag()
        self.perf.arm(kind)
        hint = self.perf.polling_hint()
        self._polls["perf"] = PollGroup(list(hint["pids"]), list(hint["pids"]), int(hint["interval_ms"]))
        await self._poll_sync()
        return self.perf_json()

    async def perf_disarm(self) -> dict:
        self.perf.disarm()
        self._polls.pop("perf", None)
        await self._poll_sync()
        return self.perf_json()

    def battery_test_start(self) -> dict:
        self._diag()

        async def run(job) -> None:
            self._polls["battery"] = PollGroup(list(Insights.BATTERY_PIDS), list(Insights.BATTERY_PIDS), 50)
            try:
                await self._poll_sync()
                job.result = await self.insights.battery_test(60.0, lambda frac, text: job.update(frac, text))
            finally:
                self._polls.pop("battery", None)
                self._request_poll_sync()

        return self.jobs.start("battery", run).to_json()

    async def keuring(self) -> dict:
        return await asyncio.wait_for(asyncio.to_thread(self.insights.keuring, self.vehicle), 10.0)

    async def history(self) -> dict:
        return await asyncio.wait_for(asyncio.to_thread(self.insights.history), 30.0)

    async def report_html(self) -> str:
        def build() -> str:
            return self.insights.report_html(self.vehicle, self.trips.list(), self.perf.results())
        return await asyncio.wait_for(asyncio.to_thread(build), 30.0)

    # ---- UDS / ECUs ---------------------------------------------------------------------------
    async def uds(self, body: dict, *, human: bool = False) -> dict:
        """`human` never comes from the request body: only the server sets it, for a request carrying the UI token. Reads work
        for everyone (agents, MCP, scripts); anything that can change a module needs the human in the app."""
        if not isinstance(body, dict):
            raise BadRequest(_t("Verwacht een JSON-object."))
        tx = _int(body.get("tx_id"), "Zend-ID (tx_id)")
        rx = body.get("rx_id")
        rx = _int(rx, "Antwoord-ID (rx_id)") if rx is not None else None
        ext = body.get("extended")
        if ext is not None and not isinstance(ext, bool):
            raise BadRequest(_t("extended moet true of false zijn."))
        if ext is None:
            ext = tx > 0x7FF
        bus = _int(body.get("bus"), "Busnummer", 0, 15, default=0)
        payload = parse_hex(body.get("data"), "Verzoek")
        to = body.get("timeout", 2.0)
        if isinstance(to, bool) or not isinstance(to, (int, float)):
            raise BadRequest(_t("timeout moet een getal (seconden) zijn."))
        to = max(0.05, min(10.0, float(to)))
        sid = payload[0]
        allow_send = self.settings.get("allow_send")
        # Rule 1: a UDS request is a frame on tx_id. Whatever the settings say, a drive-critical DBC id (brakes,
        # steering, engine, camera ...) never gets one: its payload would be read by that function as a normal message.
        on_cable = scan.is_doip(self.conn.connected_adapter())          # module addresses of DoIP, not CAN ids
        from ..adapters.doip import is_module_address
        if on_cable and not is_module_address(tx):
            raise Blocked(_t("Kies het eigen adres van één module, niet het adres voor alle modules tegelijk."))
        if not on_cable and not is_diag_id(tx, ext) and self.guard.is_dbc_critical_id(tx):
            raise Blocked(_t("Zend-ID {tx} hoort bij een rijkritisch systeem. Dat verstuurt AutoCAN nooit, ook niet als UDS-verzoek.", tx=format(tx, "X")))
        if not on_cable and not allow_send and not is_diag_id(tx, ext):
            raise Blocked(_t("Zend-ID {tx} is geen standaard diagnose-adres (0x700-0x7FF of 0x18DA/0x18DB…). Zet 'CAN-berichten zenden' aan bij Instellingen als je weet wat je doet.", tx=format(tx, "X")))
        functional = is_functional_id(tx, ext)
        from ..vehicles.commands import is_oem_diag_tx          # here, not above: that package needs this one to be loaded first
        if not on_cable and not is_diag_id(tx, ext) and (needs_write(payload, functional) or not is_oem_diag_tx(tx, ext)):
            # Outside the manufacturer diagnostic bands (or a changing service there): the request is a raw frame on an
            # ordinary id and gets the raw-frame limits. A read to an OEM band (0x6xx, 29-bit) stays an owner's choice.
            if not human:
                raise Blocked(_HUMAN_ONLY)
            self.guard.check_raw_send(tx, bus)
        if needs_write(payload, functional) and not human:
            raise Blocked(_t("Dienst {sid} ({v}) kan iets wijzigen in de module. {HUMAN_ONLY}", sid=format(sid, "02X"), v=uds_info.service_name(sid), HUMAN_ONLY=_HUMAN_ONLY))
        if needs_write(payload, functional) and not self.settings.get("allow_write"):
            if functional and sid not in OBD_MODES:
                raise Blocked(_t("Dienst {sid} naar het functionele adres {tx} bereikt alle modules tegelijk en staat uit. Gebruik een fysiek adres, of zet 'Wijzigen in de auto toestaan' aan.", sid=format(sid, "02X"), tx=format(tx, "X")))
            raise Blocked(_t("Dienst {sid} ({v}) kan iets wijzigen in de module en staat uit. Zet 'Wijzigen in de auto toestaan' aan bij Instellingen als je weet wat je doet.", sid=format(sid, "02X"), v=uds_info.service_name(sid)))
        ad = self._diag()
        writing = needs_write(payload, functional)
        self._refuse_while_writing()
        if sid == 0x10 and self.coding.write_lock.locked():      # would drop the session of a running service function
            raise Busy(_t("Er loopt een functie op de auto. Wacht tot die klaar is voor je een sessie wisselt."))
        req = DiagRequest(payload=payload, tx_id=tx, rx_id=rx, extended=ext, bus=bus, timeout=to, expect_multiple=False)
        known = self._ecu_by_tx(tx, ext)
        v6base = {"tx_id": tx, "ext": ext, "bus": bus, "source": "console", "ecu_key": known.get("key") if known else None}
        self._v6_log({**v6base, "dir": "tx", "rx_id": rx, "hex": payload.hex()})
        try:
            if writing:
                async with self.coding.write_lock:     # one changing request to the car at a time, coding included
                    await self._guard_manual_write(payload, tx, ext, functional)
                    log.warning("UDS %s naar %X (schrijfdienst toegestaan in instellingen)", payload.hex(), tx)
                    resps = await ad.request(req)
            else:
                resps = await ad.request(req)
        except (NoData, AdapterTimeout):
            self.sgw.observe_uds(req, None)
            self._v6_log({**v6base, "dir": "info", "rx_id": rx, "hex": "", "note_nl": "Geen antwoord"})
            raise
        if not resps:
            self.sgw.observe_uds(req, None)
            self._v6_log({**v6base, "dir": "info", "rx_id": rx, "hex": "", "note_nl": "Geen antwoord"})
            raise NoData(_t("Geen antwoord van module {tx}.", tx=format(tx, "X")))
        r = resps[0]
        self.sgw.observe_uds(req, r)
        self._v6_log({**v6base, "dir": "nrc" if r.negative else "rx", "rx_id": r.rx_id, "hex": r.payload.hex()})
        p = r.payload
        out = {"ok": not r.negative, "rx_id": r.rx_id, "data": p.hex(), "nrc": r.nrc,
               "nrc_text": uds_info.nrc_text(r.nrc) if r.negative and r.nrc is not None else None,
               "service": uds_info.service_name(sid), "decoded": None}
        if not r.negative:
            out["decoded"] = self._decode_uds(payload, p)
        return out

    @staticmethod
    def _decode_uds(req: bytes, p: bytes) -> str | None:
        try:
            if p[0] == 0x62 and len(p) >= 3:
                did = (p[1] << 8) | p[2]
                return f"{uds_info.did_name(did)}: {uds_info.decode_did(did, p[3:])}"
            if p[0] == 0x50 and len(p) >= 2:
                return f"{uds_info.session_name(p[1])} actief"
            if p[0] == 0x7E:
                return "Module antwoordt (TesterPresent)"
            if p[0] == 0x59 and len(p) >= 3 and p[1] == 0x02:
                body = p[3:]
                codes = []
                for i in range(0, len(body) - 3, 4):
                    code, _ftb = kb_dtc.from_uds_bytes(body[i:i + 3])
                    codes.append(f"{code} (status {body[i + 3]:02X})")
                return f"{len(codes)} foutcode(s)" + (": " + ", ".join(codes[:20]) if codes else "")
            if p[0] == 0x49 and len(p) >= 3 and p[1] == 0x02:
                return "VIN: " + "".join(chr(c) for c in p[2:] if 0x30 <= c <= 0x5A)
        except Exception:  # noqa: BLE001 - decoding is a nicety; the raw bytes are always returned
            log.debug("UDS-antwoord niet te verklaren", exc_info=True)
        return None

    def _ecu(self, key: str) -> dict:
        ecus = (self.vehicle or {}).get("ecus") or []
        for e in ecus:
            if e["key"] == key:
                return e
        want = key.strip().lower() if isinstance(key, str) else ""
        for e in ecus:                          # "7E0" and "7e0" name the same module
            if str(e["key"]).lower() == want:
                return e
        if not ecus:
            raise NotFound(_t("Deze module is niet gevonden. Doe eerst een scan."))
        keys = ", ".join(str(e["key"]) for e in ecus[:12])
        raise NotFound(_t("Deze module is niet gevonden. Bekende modules uit de laatste scan: {keys}.", keys=keys))

    def _ecu_by_tx(self, tx: int, ext: bool) -> dict | None:
        for e in (self.vehicle or {}).get("ecus") or []:
            if e.get("tx_id") == tx and bool(e.get("extended")) == ext:
                return e
        return None

    async def _guard_manual_write(self, payload: bytes, tx: int, ext: bool, functional: bool) -> None:
        """The raw console obeys the same hard rules as coding (docs/V2.md rules 2, 7, 9). Coding-like services are not
        possible here at all: they would skip the mandatory backup and read-back."""
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Schrijven kan pas nadat je hem zelf hebt vrijgegeven."))
        if functional:
            raise Blocked(_t("Schrijven naar het functionele adres (alle modules tegelijk) wordt altijd geweigerd."))
        if payload and payload[0] in BACKUP_REQUIRED_SIDS:
            raise Blocked(_t("Configuratie schrijven kan alleen via Functies: daar maakt AutoCAN eerst een back-up en leest het daarna terug."))
        if not payload or payload[0] not in CONSOLE_WRITE_SIDS:
            sid = payload[0] if payload else 0
            raise Blocked(_t("Dienst {sid} ({v}) kan een module laten herstarten, stilleggen of in een programmeerstand zetten. Dat stuurt AutoCAN nooit los vanuit de console: alleen foutcodes wissen (14) kan hier. Configuratie wijzigen gaat via Functies, met back-up en controle.", sid=format(sid, "02X"), v=uds_info.service_name(sid)))
        ecu = self._ecu_by_tx(tx, ext)
        if ecu is None:
            raise Blocked(_t("AutoCAN weet niet welke module op adres {tx} zit, dus schrijven wordt geweigerd. Doe eerst een modulescan.", tx=format(tx, "X")))
        self._require_wired()
        await self._refresh_safety_signals()
        self.guard.check_coding(ecu, self._battery_v(), False)

    async def ecu_dtcs(self, key: str) -> dict:
        e = self._ecu(key)
        ad = self._diag()
        make = ((self.vehicle or {}).get("vin_info") or {}).get("manufacturer")
        dtcs = await scan.read_uds_dtcs(ad, e, make)
        e["dtcs"]["uds"] = dtcs
        self._vehicle_changed()
        return {"dtcs": dtcs}

    # ---- monitor ----------------------------------------------------------------------------
    async def monitor_start(self, body: dict) -> dict:
        ad = self.conn.require()
        if not ad.has(Capability.SNIFF):
            raise Unsupported(_t("Deze adapter kan geen CAN-verkeer meelezen."))
        bus = body.get("bus")
        bus = _int(bus, "Busnummer", 0, 15) if bus is not None else None
        flt = body.get("filters")
        filters = None
        if flt:
            if not isinstance(flt, list) or len(flt) > 32:
                raise BadRequest(_t("filters moet een lijst van [id, masker] zijn."))
            filters = []
            for item in flt:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    raise BadRequest(_t("Elke filter is [id, masker]."))
                filters.append((_int(item[0], "Filter-ID"), _int(item[1], "Filtermasker")))
        if self.monitor_running:
            try:
                await ad.stop_monitor()
            except AdapterError as e:
                log.warning("Vorige monitor stoppen: %s", e)
        await ad.start_monitor(self.agg.on_frame, bus, filters)
        await self.decode.start()           # docs/V3.md: runs continuously while the monitor is on
        self.monitor_running = True
        self.monitor_bus = bus
        self.monitor_filters = filters
        # rule 10: the detector only ever watches; a replayed recording says nothing about this port
        self._monitor_on_obd_bus = ad.kind != "replay" and bus in (None, 0) and not filters
        self._request_poll_sync()
        if self._monitor_task is None or self._monitor_task.done():
            self._monitor_task = asyncio.create_task(self._monitor_loop(), name="monitor-batch")
        log.info("Meelezen gestart%s%s", f" op bus {bus}" if bus is not None else " op alle bussen",
                 f" met {len(filters)} filter(s)" if filters else "")
        self.mark_state()
        return {"running": True}

    async def monitor_stop(self) -> dict:
        await self._monitor_stop()
        return {"running": False}

    async def _monitor_stop(self, notify: bool = True) -> None:
        was = self.monitor_running
        self.monitor_running = False
        self._monitor_by_recorder = False
        self._monitor_on_obd_bus = False
        await self._decode_stop()
        self._request_poll_sync()
        ad = self.conn.adapter
        if was and ad is not None and ad.connected:
            try:
                await asyncio.wait_for(ad.stop_monitor(), 5.0)
            except (AdapterError, asyncio.TimeoutError) as e:
                log.warning("Meelezen stoppen: %s", e or "time-out")
        task, self._monitor_task = self._monitor_task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, 2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if was:
            self.emit("monitor", self.agg.flush())
            log.info("Meelezen gestopt")
        if notify:
            self.mark_state()

    async def _decode_stop(self) -> None:
        try:
            await asyncio.wait_for(self.decode.stop(), 5.0)
        except (asyncio.TimeoutError, AdapterError) as e:
            log.warning("Ontcijferen stoppen: %s", e or "time-out")
        except Exception:  # noqa: BLE001 - stopping the monitor must finish
            log.exception("Ontcijferen stoppen faalde")

    async def _monitor_loop(self) -> None:
        last_sent = 0.0
        try:
            while self.monitor_running:
                await asyncio.sleep(MONITOR_BATCH)
                payload = self.agg.flush()
                ad = self.conn.adapter
                payload["dropped"] += int(getattr(ad, "monitor_dropped", 0) or 0)
                now = time.monotonic()
                if payload["rows"] or payload["raw"] or now - last_sent >= 1.0:
                    last_sent = now
                    self.emit("monitor", payload)
                err = getattr(ad, "monitor_error", None)
                if ad is not None and self.conn.state == ConnState.CONNECTED and ad.connected \
                        and not ad.monitoring and self.monitor_running:
                    self.monitor_running = False
                    msg = err or "Meelezen is gestopt door de adapter."
                    log.warning(msg)
                    self.toast("warn", msg)
                    await self._decode_stop()
                    self._request_poll_sync()
                    self.mark_state()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("monitor-lus crashte")
            self.monitor_running = False
            await self._decode_stop()
            self._request_poll_sync()
            self.mark_state()

    def monitor_table(self) -> dict:
        return {"rows": self.agg.table()}

    def monitor_clear(self) -> dict:
        self.agg.clear()
        return {"ok": True}

    async def send(self, body: dict, *, human: bool = False) -> dict:
        """A hand-typed raw frame. `human` is set by the server for a request with the UI token, never from the body."""
        if not human:
            raise Blocked(_t("Losse CAN-berichten zenden: {v}{v2}", v=_HUMAN_ONLY[0].lower(), v2=_HUMAN_ONLY[1:]))
        if not self.settings.get("allow_send"):
            raise Blocked(_t("Zenden staat uit. Zet 'CAN-berichten zenden' aan bij Instellingen als je weet wat je doet."))
        if not isinstance(body, dict):
            raise BadRequest(_t("Verwacht een JSON-object."))
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Zenden kan pas nadat je hem zelf hebt vrijgegeven."))
        ad = self.conn.require()
        if not ad.has(Capability.SEND):
            raise Unsupported(_t("Deze adapter kan geen vrije CAN-berichten zenden."))
        ext = body.get("extended", False)
        if not isinstance(ext, bool):
            raise BadRequest(_t("extended moet true of false zijn."))
        arb = _int(body.get("id"), "CAN-id", 0, 0x1FFFFFFF if ext else 0x7FF)
        bus = _int(body.get("bus"), "Busnummer", 0, 15, default=0)
        raw = body.get("data") or ""
        data = parse_hex(raw, "Data", 64) if raw else b""
        if is_diag_id(arb, ext):
            svc = isotp_service_strict(data)
            if svc is None:
                raise Blocked(_t("Dit bericht is geen herkenbaar diagnosebericht (ISO-TP enkel- of eerste frame), dus AutoCAN kan niet zien welke dienst het bevat. Op diagnose-adressen verstuurt AutoCAN dat niet."))
            if svc and needs_write(svc, is_functional_id(arb, ext)):
                if not self.settings.get("allow_write"):
                    raise Blocked(_t("Dit bericht bevat dienst {v}, die iets kan wijzigen in een module. Zet ook 'Wijzigen in de auto toestaan' aan bij Instellingen als je weet wat je doet.", v=format(svc[0], "02X")))
                async with self.coding.write_lock:
                    await self._guard_manual_write(svc, arb, ext, is_functional_id(arb, ext))
                    log.warning("CAN-bericht zenden op bus %d: %X%s %s", bus, arb, "x" if ext else "", data.hex())
                    await ad.send_frame(CanFrame(arb_id=arb, data=data, bus=bus, extended=ext, fd=len(data) > 8, rx=True))
                return {"ok": True}
            self._refuse_while_writing()
            if svc and svc[0] == 0x10 and self.coding.write_lock.locked():
                raise Busy(_t("Er loopt een functie op de auto. Wacht tot die klaar is voor je een sessie wisselt."))
        else:
            self._refuse_while_writing()
            # An ordinary id: the same limits as a learned action (comfort bus, known speed under the cap, rate limit).
            self.guard.check_raw_send(arb, bus)
        log.warning("CAN-bericht zenden op bus %d: %X%s %s", bus, arb, "x" if ext else "", data.hex())
        await ad.send_frame(CanFrame(arb_id=arb, data=data, bus=bus, extended=ext, fd=len(data) > 8, rx=True))
        return {"ok": True}

    # ---- DBC --------------------------------------------------------------------------------
    def dbc_list(self) -> dict:
        return {"loaded": self.dbc.loaded(), "available": self.dbc.available()}

    async def dbc_load(self, name: str | None = None, filename: str | None = None, data: bytes | None = None) -> dict:
        if data is not None:
            loaded = await self.dbc.load_upload(filename or "", data)
            left_out = list(self.dbc.left_out)
            self.agg.redecode()
            return {"loaded": loaded, "left_out": left_out}
        else:
            if not isinstance(name, str) or not name:
                raise BadRequest(_t("Geef de naam van een DBC of laad een bestand op."))
            loaded = await self.dbc.load_bundled(name)
        self.agg.redecode()
        return {"loaded": loaded}

    def dbc_unload(self, name: str) -> dict:
        loaded = self.dbc.unload(name)
        self.agg.redecode()
        return {"loaded": loaded}

    # ---- recordings -------------------------------------------------------------------------
    async def record_start(self, body: dict) -> dict:
        ad = self.conn.require()
        if not ad.has(Capability.SNIFF):
            raise Unsupported(_t("Deze adapter kan geen CAN-verkeer meelezen, dus ook niet opnemen."))
        fmt = body.get("format") or "jsonl"
        name = await self.recorder.start(fmt, body.get("note"), ad.info.to_json() if ad.info else None,
                                         max_seconds=body.get("max_seconds"))
        if not self.monitor_running:
            try:
                await self.monitor_start({})
            except AdapterError:
                await self.recorder.stop()
                raise
            self._monitor_by_recorder = True
        self.mark_state()
        return {"running": True, "name": name}

    def _recording_limit(self, reason: str) -> None:
        """The recorder hit its size/age/free-disk limit: tell the user and stop it like a normal stop."""
        self.toast("warn", reason)
        t = asyncio.get_running_loop().create_task(self._record_stop(), name="record-limit-stop")
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)

    async def record_stop(self) -> dict:
        self._human_takes_over("record")
        return await self._record_stop()

    async def _record_stop(self) -> dict:
        res = await self.recorder.stop()
        if self._monitor_by_recorder and self.monitor_running:
            await self._monitor_stop(notify=False)
        self._monitor_by_recorder = False
        self.mark_state()
        return res

    def record_mark(self, body: dict) -> dict:
        self.recorder.mark(body.get("note"))
        return {"ok": True}

    async def recordings(self) -> dict:
        items = await asyncio.wait_for(asyncio.to_thread(rec_mod.list_recordings), 60.0)
        return {"items": items}

    def recording_file(self, name: str):
        return rec_mod.resolve(name)

    async def recording_delete(self, name: str) -> dict:
        if self.recorder.running and self.recorder.name == name:
            raise BadRequest(_t("Deze opname loopt nog. Stop ze eerst."))
        ad = self.conn.adapter
        if ad is not None and ad.kind == "replay" and ad.address == name and self.conn.state != ConnState.DISCONNECTED:
            raise BadRequest(_t("Deze opname wordt afgespeeld. Verbreek eerst de verbinding."))
        await asyncio.to_thread(rec_mod.delete, name)
        return {"ok": True}

    # ---- knowledge base ---------------------------------------------------------------------
    def kb_dtc(self, code: str) -> dict:
        c = kb_dtc.normalize(code) if hasattr(kb_dtc, "normalize") else code.upper()
        if not re.match(r"^[PCBU][0-3][0-9A-F]{3}$", c or ""):
            raise BadRequest(_t("Een foutcode is een letter (P, C, B of U) en 4 tekens, bv. P0420."))
        from ..kb.dtc_packs import describe_with_packs
        make = ((self.vehicle or {}).get("vin_info") or {}).get("manufacturer")
        d = describe_with_packs(c, None, make)       # kb.dtc's text, plus causes/symptoms from the open data packs
        d["status"] = None
        return d

    @staticmethod
    def kb_dtc_search(q: str) -> dict:
        q = (q or "").strip()
        if not q:
            return {"items": []}
        items = []
        for d in kb_dtc.search(q[:100], limit=50):
            j = d.to_json()
            j["status"] = None
            items.append(j)
        return {"items": items}

    @staticmethod
    def kb_pid(pid: int) -> dict:
        d = kb_pids.get(pid)
        if d is None:
            raise NotFound(_t("PID {pid} is niet bekend.", pid=format(pid, "02X")))
        return {**d.as_dict(), "supported": None}

    @staticmethod
    def kb_vin(v: str) -> dict:
        return kb_vin.decode(v)

    # ---- settings / log ---------------------------------------------------------------------
    def settings_update(self, patch: dict) -> dict:
        if isinstance(patch, dict):
            patch = dict(patch)
            if "agent_level" in patch and patch.pop("agent_level") != self.agent.store.level:
                raise Blocked(_t("Het agent-niveau kies je in het scherm Agents, nergens anders."))
            if "integrations" in patch and patch.pop("integrations") != self._integrations_brief():
                raise Blocked(_t("Koppelingen met andere systemen stel je in bij Exporteren en delen, niet hier."))
        self.settings.update(patch)
        log.info("Instellingen gewijzigd: %s", ", ".join(k for k in patch))   # names only: a value may be private
        self.mark_state()
        self._request_poll_sync()
        return self.settings_json()

    def log_lines(self, n: int) -> dict:
        return {"lines": self.logring.lines(n)}

    async def discover(self, ble: bool) -> dict:
        from ..core.discovery import discover, without_dev_presets
        res = await asyncio.wait_for(discover(ble=ble, ble_timeout=5.0), 30.0)
        return res if self.dev_tools else without_dev_presets(res)

    # ---- learning -----------------------------------------------------------------------------
    async def _need_monitor(self, bus: int | None = None) -> None:
        ad = self.conn.require()
        if not ad.has(Capability.SNIFF):
            raise Unsupported(_t("Deze adapter kan geen CAN-verkeer meelezen, dus leren kan niet."))
        if not self.monitor_running:
            await self.monitor_start({"bus": bus} if bus is not None else {})
        elif self.monitor_bus is not None and bus != self.monitor_bus:
            await self.monitor_start({})                # widen to all buses rather than lose the wanted one

    async def learn_start(self, body: dict) -> dict:
        await self._need_monitor(body.get("bus"))
        return self.learn.start(body.get("name"), body.get("kind"), body.get("bus"))

    def learn_correlate_start(self, body: dict) -> dict:
        self.conn.require()
        signal, seconds = body.get("signal"), body.get("seconds", 30)

        async def run(job) -> None:
            await self._need_monitor()
            pid = resolve_pid(signal) if isinstance(signal, str) else None
            if pid is not None and pid not in self.live.pids:
                self._polls["correlate"] = PollGroup([pid], [pid])
                await self._poll_sync()
            try:
                job.result = await self.learn.correlate(signal, seconds, job)
            finally:
                if self._polls.pop("correlate", None) is not None:
                    self._request_poll_sync()

        return self.jobs.start("correlate", run, exclusive=False).to_json()

    def learned_items(self) -> dict:
        return {"items": self.learned.list()}

    def learned_delete(self, ident: str) -> dict:
        self.learned.delete(ident)
        return {"ok": True}

    async def _send_learned_frame(self, frame: CanFrame) -> None:
        ad = self.conn.require()
        if not ad.has(Capability.SEND):
            raise Unsupported(_t("Deze adapter kan geen CAN-berichten zenden."))
        log.warning("Geleerde actie: bericht %X op bus %d: %s", frame.arb_id, frame.bus, frame.data.hex())
        await ad.send_frame(frame)

    async def learned_test(self, ident: str, body: dict) -> dict:
        """The one test fire by a human. Also what agent/api.py runs after a human approved a proposal."""
        await self._refresh_safety_signals()
        return await self.learned.test_action(ident, body.get("confirm") if isinstance(body, dict) else None,
                                              self._send_learned_frame)

    async def learned_send(self, ident: str) -> dict:
        """One send of an already tested learned action (agent level 3). The Guard decides on fresh speed and voltage."""
        await self._refresh_safety_signals()
        return await self.learned.send({"id": ident})

    # ---- DID scan / coding ----------------------------------------------------------------------
    async def _didscan_safety(self) -> str | None:
        """Checked before a DID scan and every few hundred requests: a reason to stop, or None. Read-only, but a long scan
        with the ignition on drains the battery and floods one module, so only parked, with a healthy battery, no noodstop."""
        if self.guard.estop:
            return "Gestopt: de noodstop ging aan. De resultaten tot hier zijn bewaard."
        await self._refresh_safety_signals()
        speed = self.guard.known_speed()
        if speed is None or speed > 0:
            return ("Gestopt: de auto rijdt of de snelheid is niet gekend. Een DID-scan loopt alleen bij stilstand. "
                    "De resultaten tot hier zijn bewaard.")
        volts = self._battery_v()
        if volts is not None and volts < DIDSCAN_MIN_BATTERY_V:
            return (f"Gestopt: de accu zakte naar {volts:.1f} V. Sluit een lader aan of start de motor even, en scan dan verder. "
                    "De resultaten tot hier zijn bewaard.").replace(".", ",", 1)
        return None

    def didscan_start(self, key: str, body: dict) -> dict:
        ecu = self._ecu(key)
        self._diag()
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Een DID-scan kan pas nadat je hem zelf hebt vrijgegeven."))
        if self.guard.is_critical_module(ecu):
            raise Blocked(_t("Module {v} is een rij- of veiligheidssysteem (motor, rem, stuur, airbag, radar, camera, gateway). Een DID-scan stuurt duizenden verzoeken; die gaan alleen naar carrosserie- en comfortmodules. Losse DID's lezen kan wel.", v=ecu.get('name') or key))
        lo, hi = body.get("from", 0x0100), body.get("to", 0xEFFF)
        self.didscan._validate(lo, hi)

        async def run(job) -> None:
            await self.didscan.run(job, ecu, lo, hi, safety=self._didscan_safety)

        return self.jobs.start("did_scan", run).to_json()

    def _interrupted_text(self) -> str | None:
        """Dutch warning when a coding write was in flight the last time AutoCAN stopped (journal in coding.py)."""
        iw = self.coding.interrupted_write()
        if not iw:
            return None
        if iw.get("unreadable"):
            return ("Een vorige schrijfactie werd onderbroken (AutoCAN of de stroom viel weg), maar het journaal is onleesbaar. "
                    "Lees de configuratie van je modules opnieuw voor je rijdt.")
        did = iw.get("did")
        did_txt = f"{did:04X}" if isinstance(did, int) else "?"
        return (f"Een vorige schrijfactie werd onderbroken: module {iw.get('ecu_name') or iw.get('ecu') or '?'}, blok {did_txt}. "
                "Lees dat blok opnieuw; staat er iets anders dan verwacht, zet dan de automatische back-up van vóór het schrijven "
                f"terug (oude waarde: {iw.get('previous') or '?'}).")

    def _sgw_warning(self) -> str | None:
        state = self.sgw.status()["effective"]
        if state in ("aanwezig", "waarschijnlijk"):
            return ("Security Gateway: AutoCAN denkt dat deze auto er een heeft. De module zal schrijven dan vermoedelijk "
                    "weigeren. Dat kan alleen na aanmelding bij de fabrikant, zoals een garage dat doet. "
                    "AutoCAN kan zich niet aanmelden.")
        return None

    async def coding_plan(self, body: dict) -> dict:
        plan = await self.coding.plan(body.get("ecu"), body.get("did"), body.get("changes"), body.get("index_base"))
        warning = self._sgw_warning()
        if warning:
            plan["warnings"] = [warning, *plan["warnings"]]
        iw = self._interrupted_text()
        if iw:
            plan["warnings"] = [iw, *plan["warnings"]]
        return plan

    def _require_wired(self) -> None:
        """Writing to a module only over a cable: a Bluetooth/BLE/WiFi link that drops halfway leaves the outcome unknown, and
        those adapters (mostly ELM327 clones) are the least reliable ones."""
        ad = self.conn.connected_adapter()
        transport = getattr(getattr(ad, "info", None), "transport", None)
        if transport in WIRELESS_TRANSPORTS:
            raise Blocked(_t("Schrijven naar een module gebeurt alleen via een kabel (USB). Deze adapter is draadloos verbonden ({transport}); als die verbinding halverwege wegvalt, weet niemand nog wat er in de module staat.", transport=transport))

    async def coding_apply(self, body: dict) -> dict:
        self._require_wired()
        await self._refresh_safety_signals()
        return await self.coding.apply(body.get("plan_id"), body.get("confirm"), body.get("charger_connected", False))

    # ---- v7: drive-critical coding. Only the human-only routes call these (fence + handler check); `wired` comes from the
    # connected adapter, never from the request.
    def _wired(self) -> bool | None:
        from ..service.preconditions import adapter_wired
        return adapter_wired(self)

    async def coding_critical_plan(self, ecu: Any, did: Any, changes: Any) -> dict:
        return await self.coding.plan_critical(ecu, did, changes, human=True)

    async def coding_critical_apply(self, body: dict) -> dict:
        self._require_wired()
        await self._refresh_safety_signals()
        res = await self.coding.apply(body.get("plan_id"), body.get("confirm"), body.get("charger_connected", False),
                                      human=True, critical_confirm=body.get("critical_confirm"), wired=self._wired())
        return {**res, "backup_id": res.get("backup")}

    async def coding_critical_restore(self, body: dict) -> dict:
        self._require_wired()
        await self._refresh_safety_signals()
        return await self.coding.restore(body.get("backup_id"), body.get("confirm"), body.get("charger_connected", False),
                                         agent=False, human=True, critical_confirm=body.get("critical_confirm"),
                                         wired=self._wired())

    async def coding_probe(self, body: dict) -> dict:
        """Schrijfrecht-proef (human-only route): writes the block's current bytes back, reports whether writing needs SecurityAccess."""
        self._require_wired()
        await self._refresh_safety_signals()
        return await self.coding.probe_write(body.get("ecu"), body.get("did"), body.get("confirm"), body.get("charger_connected", False))

    async def coding_restore(self, backup_id: str, body: dict, *, agent: bool = True) -> dict:
        """`agent` never comes from the request: the restrictive policy is the default and only the human-only route relaxes it."""
        self._require_wired()
        await self._refresh_safety_signals()
        return await self.coding.restore(backup_id, body.get("confirm"), body.get("charger_connected", False),
                                         agent=agent)

    # ---- scripts ----------------------------------------------------------------------------------
    def _script_notify(self, level: str, text: str, script: str) -> None:
        self.toast(level, f"{script}: {text}")
        if level == "error":            # `melding alarm` also sounds on every open screen (web/js/screens/alerttap.js)
            self.emit("script_alarm", {"level": level, "text": text, "script": script})

    async def _script_push(self, to: str, level: str, text: str, script: str) -> None:
        await self.receivers.send(to, level, text, script)

    def _script_say(self, text: str, script: str) -> None:
        self.emit("script_say", {"text": text, "script": script})

    def _autostart_scripts(self) -> None:
        for sid in self.autostart_scripts:
            if self.guard.estop:
                log.warning("Script %s niet gestart: de noodstop staat aan.", sid)
                return
            try:
                self.scripts.enable(sid)
                log.info("Script %s gestart na het verbinden", sid)
            except (NotFound, BadRequest) as e:
                self.toast("warn", f"Script {sid} kon niet gestart worden: {e}")

    def _scripts_changed(self) -> None:
        """A test sequence ended: the values it needed no longer have to be fetched."""
        if self._loop is None or self._loop.is_closed():
            return
        task = self._loop.create_task(self._script_feeds())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _script_uds(self, tx: int, rx: int | None, request: Any) -> bytes:
        """`lees uds` of a script: the same road as an agent (human=False) and on top of that only reading services."""
        data = request if isinstance(request, str) else bytes(int(x) for x in request).hex()
        payload = parse_hex(data, "Verzoek")
        if payload[0] not in SCRIPT_READ_SIDS:
            raise Blocked(_t("Dienst {sid} is geen leesdienst. Een script leest alleen.", sid=format(payload[0], "02X")))
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan."))
        out = await self.uds({"tx_id": tx, "rx_id": rx, "data": payload.hex()}, human=False)
        if not out["ok"]:
            raise BadRequest(_t("De module weigert: {reden}", reden=out.get("nrc_text") or "onbekend"))
        return bytes.fromhex(out["data"])

    async def _script_obd(self, name: str) -> Any:
        pid = resolve_pid(name)
        if pid is None:
            raise BadRequest(_t("Dit signaal kan niet los opgevraagd worden."))
        self._refuse_while_writing()
        ad = self._diag()
        answers = await Obd(ad).read_pid(pid)
        key, now = canonical(name), time.time()
        for rx in sorted(answers, key=lambda x: (x is None, x or 0)):
            values = [v for v in kb_pids.decode(pid, answers[rx]) if v.ok and v.value is not None]
            for v in values:
                self.bus.publish(v.key, v.value, v.unit, "obd", v.label_nl, now)
            found = next((v for v in values if v.key == key), values[0] if values else None)
            return None if found is None else found.value
        return None

    async def _script_dtcs(self) -> list[str]:
        out = await self.dtc_read()
        return [str(d["code"]) for d in out["dtcs"]]

    async def script_send(self, sid: str, digest: str, arb: int, data: bytes, bus: int, extended: bool,
                          answer: bool = False) -> None:
        """The only way a script puts its own frame on the bus. Not a way around `send`: it asks for more (a human's
        approval of this exact text, never a diagnostic id) and then applies the same limits to every frame."""
        if not self.scripts.approved(sid, digest):
            raise Blocked(_t("Het versturen door dit script is niet goedgekeurd."))
        if self.settings.get("allow_send") is not True:
            raise Blocked(_t("Zenden staat uit. Zet 'CAN-berichten zenden' aan bij Instellingen als je weet wat je doet."))
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Zenden kan pas nadat je hem zelf hebt vrijgegeven."))
        if not isinstance(arb, int) or not 0 <= arb <= (0x1FFFFFFF if extended else 0x7FF) or not 0 <= bus <= 15 \
                or len(data) > 8:
            raise BadRequest(_t("Dit is geen geldig CAN-bericht."))
        diagnostic = is_diag_id(arb, extended) or (not extended and 0x600 <= arb <= 0x7FF) \
            or (extended and arb >> 16 in (0x18DA, 0x18DB, 0x17FC, 0x1DD0))
        if diagnostic or self.guard.is_critical_id(arb, bus):
            raise Blocked(_t("Bericht {arb} hoort bij een rijkritisch systeem of is een diagnose-adres. Dat verstuurt AutoCAN nooit.", arb=format(arb, "X")))
        self._refuse_while_writing()
        ad = self.conn.require()
        if not ad.has(Capability.SEND):
            raise Unsupported(_t("Deze adapter kan geen vrije CAN-berichten zenden."))
        simulated = self._is_simulation()
        if answer and not simulated:
            raise Blocked(_t("Antwoorden als een module kan alleen op de simulator."))
        # docs/V8.md rule 4: on the simulator only the comfort-bus, speed and rate rules fall away, and the guard itself checks
        # that the simulator really is what is connected.
        with simulator_traffic() if simulated else contextlib.nullcontext():
            self.guard.check_raw_send(arb, bus)
        log.warning("Script %s zendt op bus %d: %X%s %s", sid, bus, arb, "x" if extended else "", data.hex())
        await ad.send_frame(CanFrame(arb_id=arb, data=data, bus=bus, extended=extended, rx=True))

    def _script_record(self, op: str, note: str) -> Any:
        if op == "start":
            return self.record_start({"note": note, "max_seconds": rec_mod.SCRIPT_MAX_SECONDS})
        if op == "stop":
            return self.record_stop()
        return self.record_mark({"note": note})

    async def _script_read_pid(self, pid: int) -> None:
        ad = self._diag()
        answers = await Obd(ad).read_pid(pid)
        now = time.time()
        for rx in sorted(answers, key=lambda x: (x is None, x or 0)):
            for v in kb_pids.decode(pid, answers[rx]):
                if v.ok and v.value is not None:
                    self.bus.publish(v.key, v.value, v.unit, "obd", v.label_nl, now)
            return

    def _script_tokens(self) -> tuple[set[int], bool, set[str]]:
        """(PIDs the enabled scripts read, whether they need the monitor, manufacturer values they read).
        Speed is always polled: the guard needs it."""
        pids: set[int] = {0x0D}
        mfr: set[str] = set()
        learned_keys = {i["key"] for i in self.learned.list() if i.get("kind") == "signaal"}
        testing = set(self.scripts.testing())
        running = [i for i in self.scripts.list_scripts() if i.get("enabled") or i["id"] in testing]
        needs = self.scripts.needs(i["id"] for i in running)
        pids |= needs["pids"]
        needs_monitor = needs["monitor"]
        for info in running:
            for token in re.findall(r"[a-z_][a-z0-9_.]*", (info.get("text") or "").lower()):
                key = canonical(token)
                pid = resolve_pid(token)
                if pid is not None:
                    pids.add(pid)
                if key.startswith("mfr."):
                    mfr.add(key)
                if key.startswith("dbc.") or key == "afgeleid.achteruit" or key in learned_keys:
                    needs_monitor = True
        return pids, needs_monitor, mfr

    async def _mfr_feed(self, keys: set[str]) -> None:
        """Keep the manufacturer values that enabled scripts read coming. Stops only what it started itself, so a poll
        the user started on the Live screen is left alone unless a script takes it over."""
        mgr = self.vehicles
        if mgr is None:
            return
        try:
            if keys:
                known = {s.key for c in mgr.profile().commands for s in c.signals}
                wanted = sorted(keys & known)
                if wanted:
                    await mgr.poll_start({"keys": wanted})
                    self._mfr_by_scripts = True
            elif self._mfr_by_scripts:
                self._mfr_by_scripts = False
                await mgr.poll_stop()
        except AdapterError as e:
            log.info("Fabrikantwaarden voor scripts: %s", e)

    async def _script_feeds(self) -> None:
        """Enabled scripts need data: without this they would only warn "onbekend" while nobody looks."""
        pids, needs_monitor, mfr = self._script_tokens()
        ad = self.conn.connected_adapter()
        enabled = bool(self.scripts.status()["enabled"] or self.scripts.testing())
        if not enabled or ad is None or ad.kind == "replay":
            self._set_poll("scripts", None)
            await self._poll_sync()
            await self._mfr_feed(set())
            return
        if ad.has(Capability.DIAG):
            self._set_poll("scripts", PollGroup(sorted(pids), [0x0D]))
            await self._poll_sync()
            await self._mfr_feed(mfr)
        if needs_monitor and (not self.monitor_running or self.monitor_bus is not None) and ad.has(Capability.SNIFF) \
                and not ad.has(Capability.EXCLUSIVE_MONITOR):
            try:
                await self.monitor_start({})
            except AdapterError as e:
                log.warning("Meelezen voor scripts starten mislukt: %s", e)

    def scripts_list(self) -> dict:
        st = self.scripts.status()
        return {"items": [{**info, "running": st["running"] and info["id"] in st["enabled"]} for info in self.scripts.list_scripts()]}

    def script_get(self, sid: str) -> dict:
        return self.scripts.get(sid)

    def script_create(self, body: dict) -> dict:
        return self.scripts.create(body.get("text"), body.get("name"))

    async def script_update(self, sid: str, body: dict) -> dict:
        out = self.scripts.update(sid, body.get("text"))
        await self._script_feeds()
        return out

    async def script_delete(self, sid: str) -> dict:
        self.scripts.delete(sid)
        await self._script_feeds()
        self.mark_state()
        return {"ok": True}

    async def script_enable(self, sid: str) -> dict:
        if self.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Laat die eerst zelf los."))
        out = self.scripts.enable(sid)
        await self._script_feeds()
        self.mark_state()
        return out

    async def script_disable(self, sid: str) -> dict:
        out = self.scripts.disable(sid)
        await self._script_feeds()
        self.mark_state()
        return out

    def _recording_timeline(self, name: str, watched: frozenset[int] = frozenset()) -> list[dict]:
        out: list[dict] = []
        for f in rec_mod.iter_frames(rec_mod.resolve(name)):
            if f.arb_id in watched and len(out) < DRY_RUN_MAX_EVENTS:
                out.append({"t": f.ts, "event": "bericht", "id": f.arb_id, "bus": f.bus, "data": bytes(f.data)})
            res = self.dbc.decode(f.arb_id, f.extended, f.data)
            if not res or not res[1]:
                continue
            msg, sigs = res
            for sig in sigs:
                if sig["value"] is not None:
                    out.append({"t": f.ts, "key": f"dbc.{msg}.{sig['name']}", "value": sig["value"]})
            if len(out) >= DRY_RUN_MAX_EVENTS:
                break
        return out

    async def script_dry_run(self, sid: str, body: dict) -> dict:
        self.scripts.get(sid)                     # unknown id: 404, not a parse error of the id as script text
        timeline = await self.script_timeline(sid, body.get("recording"))
        return await asyncio.to_thread(self.scripts.dry_run, sid, timeline)

    async def script_timeline(self, sid: str, source: Any) -> list[dict] | None:
        """The events of a trip or recording for a dry run; None = use the recent live values."""
        timeline: list[dict] | None = None
        if source is not None:
            if not isinstance(source, str) or not source:
                raise BadRequest(_t("recording moet de naam van een rit of opname zijn."))
            try:
                trip = await asyncio.wait_for(asyncio.to_thread(self.trips.get, source), 30.0)
            except (NotFound, BadRequest):
                timeline = await asyncio.wait_for(asyncio.to_thread(self._recording_timeline, source,
                                                                    self.scripts.frame_ids_of(sid)), 120.0)
            else:
                timeline = timeline_from_trip(trip)
        return timeline

    def script_estop(self) -> dict:
        self.scripts.estop("Noodstop door de gebruiker")
        engine = self._v6_engine()
        if engine is not None:
            engine.stop_all_soon("Noodstop: AutoCAN stopt meteen en zet de module terug.")
        log.warning("Noodstop ingedrukt")
        self.mark_state()
        if self.flash_busy is not None and self.flash_busy():
            # stopping half-way is what breaks the engine computer, so the emergency stop never cuts a flash: say so
            self.toast("error", "Noodstop actief: scripts en acties zijn gestopt. Het schrijven of lezen van de motorcomputer loopt door: "
                                "zet het contact niet uit en laat de kabel zitten.")
        else:
            self.toast("error", "Noodstop actief: scripts en acties zijn gestopt.")
        return {"estop": True}

    async def script_estop_release(self, body: dict) -> dict:
        if not isinstance(body, dict) or body.get("confirm") is not True:
            raise ConfirmRequired(_t("Bevestig eerst dat je de noodstop wil loslaten (confirm: true)."))
        self.scripts.release_estop(True)
        log.warning("Noodstop losgelaten door de gebruiker")
        await self._script_feeds()
        self.mark_state()
        self.toast("ok", "Noodstop losgelaten.")
        return {"estop": False}
