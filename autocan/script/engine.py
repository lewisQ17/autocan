"""ScriptEngine: the live driver. One asyncio task ticks enabled scripts; `wacht` never blocks anything because a run is
a state machine advanced by that tick (see interp.py).

Safety: the only route to the car is `doe`, which needs a learned action found through the injected ActionPort and a
pass from guard.check_action_send (fail closed: no guard or a guard that errors = refused). Noodstop: guard.estop true
= no script is evaluated and no action leaves; runs and their pending sends are cancelled. On release edge state starts
fresh so nothing fires because of what happened during the stop.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable

from ..core.model import Blocked
from ..session.errors import BadRequest
from . import limits as L
from .dryrun import dry_run as _dry_run
from .errors import Diagnostic, ScriptError, ScriptNotFound
from .fmt import format_script
from .interp import Act, Pending, RateWindow, ScriptRuntime, SignalHistory, value_text
from .lint import lint
from .names import canonical, known_names, resolve_pid
from .nodes import OnControl, OnEngine, OnFrame, OnKey, ReadCar, ReadPid, Script, TestBlock, iter_exprs, iter_statements, walk_expr
from .parser import parse, parse_syntax
from .state import Approvals, Outputs, ValueStore, script_hash
from .store import ScriptStore, list_examples

log = logging.getLogger("autocan.script.engine")

_WORDS = {"aan": True, "ja": True, "true": True, "on": True, "uit": False, "nee": False, "false": False, "off": False}


def outside_value(v: Any) -> Any:
    """What came in as text becomes a number, yes/no or a short text."""
    if isinstance(v, (bool, int, float)) and v == v:
        return v if isinstance(v, bool) else float(v)
    s = "".join(c for c in str(v) if c.isprintable()).strip()[:200]
    if s.lower() in _WORDS:
        return _WORDS[s.lower()]
    try:
        f = float(s)
        return f if abs(f) < 1e15 else s
    except ValueError:
        return s


Notify = Callable[[str, str, str], Any]    # level ("info"|"ok"|"warn"|"error"), text, script name
Record = Callable[[str, str], Any]          # op ("start"|"stop"|"mark"), note; may be async


_ON_THE_WIRES = frozenset({"doe", "stuur", "lees", "lees_uds", "lees_obd", "lees_foutcodes"})


@dataclass(slots=True)
class ActionPort:
    """How `doe` and `lees` reach the rest of the app. INTEGRATOR wires these to LearnedStore and the OBD layer."""
    lookup: Callable[[str], dict | None]          # learned action by name; None = not learned
    send: Callable[[dict], Awaitable[Any]]        # transmit once, after the engine passed guard
    names: Callable[[], Iterable[str]] = lambda: ()
    read_pid: Callable[[int], Awaitable[Any]] | None = None
    uds: Callable[..., Awaitable[Any]] | None = None            # (tx, rx, request) -> answer bytes
    obd: Callable[[str], Awaitable[Any]] | None = None          # signal name -> value
    dtcs: Callable[[], Awaitable[Any]] | None = None            # -> fault codes
    send_frame: Callable[..., Awaitable[Any]] | None = None     # (sid, hash, id, data, bus, extended, answer)
    say: Callable[[str, str], Any] | None = None                # (text, script)
    push: Callable[[str, str, str, str], Awaitable[Any]] | None = None      # (receiver, level, text, script)
    receivers: Callable[[], Iterable[str]] | None = None        # names a human set up for `melding ... naar "naam"`


class _BusView:
    def __init__(self, bus, history: SignalHistory) -> None:
        self.bus = bus
        self.history = history

    def signal(self, name: str):
        return self.bus.get(canonical(name))

    def samples(self, key: str, since: float) -> list[tuple[float, float]]:
        return self.history.samples(key, since)


class _LivePort:
    def __init__(self, engine: "ScriptEngine") -> None:
        self.e = engine

    def perform(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        k = act.kind
        if k in _ON_THE_WIRES and self.e.from_outside(rt):
            return self._refuse(rt, str(act.arg) if k == "doe" else k, "dit script rekent met een waarde van buiten AutoCAN. Zo'n waarde stuurt nooit iets naar de auto.", act.line, now)
        if k == "doe":
            return self._doe(rt, act, now)
        if k == "melding":
            return self._melding(rt, act, now)
        if k == "log":
            self.e._log(now, rt, "log", str(act.arg), act.line)
            p = Pending()
            p.finish(True)
            return p
        if k == "lees":
            return self._lees(rt, act, now)
        if k in ("lees_uds", "lees_obd", "lees_foutcodes"):
            return self._read_car(rt, act, now)
        if k == "stuur":
            return self._send_frame(rt, act, now)
        if k in ("zeg", "csv", "publiceer"):
            return self._output(rt, act, now)
        op = {"markeer": "mark", "start_opname": "start", "stop_opname": "stop"}[k]
        return self._record(rt, act, op, now)

    def _melding(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        level, text, to = act.arg
        p = Pending()
        try:
            self.e.notify(level, text, rt.label)
            self.e._log(now, rt, "melding", text, act.line)
            port = self.e.actions
            if to and port is not None and port.push is not None:
                return self.e._spawn(rt, p, f"melding naar {to}", port.push(to, level, text, rt.label), act.line, abort=False, timeout=L.PUSH_TIMEOUT)
            p.finish(True)
        except Exception as e:  # noqa: BLE001 - the UI side failing must not stop the script engine
            log.exception("Melding van script %r mislukt", rt.label)
            self.e._log(now, rt, "fout", f"Melding kon niet getoond worden ({type(e).__name__}).", act.line)
            p.finish(False, "melding mislukt")
        return p

    def _record(self, rt: ScriptRuntime, act: Act, op: str, now: float) -> Pending:
        p = Pending()
        label = {"mark": "markeer", "start": "start opname", "stop": "stop opname"}[op]
        try:
            res = self.e.record(op, str(act.arg))
        except BadRequest as e:
            if op == "mark":
                # A mark belongs in a recording; with none running it used to fail with a traceback and the script lost the
                # moment altogether. It now lands in the script log, said plainly, and the script goes on.
                self.e._log(now, rt, "markeer", f"{act.arg} (niet in een opname: er liep geen opname)", act.line)
                p.finish(True)
                return p
            self.e._log(now, rt, "fout", f"{label} mislukt: {e}", act.line)
            p.finish(False, str(e))
            return p
        except Exception as e:  # noqa: BLE001
            log.exception("Opname-actie van script %r mislukt", rt.label)
            self.e._log(now, rt, "fout", f"{label} mislukt: {e}", act.line)
            p.finish(False, str(e))
            return p
        if inspect.isawaitable(res):
            return self.e._spawn(rt, p, label, res, act.line, abort=False)
        self.e._log(now, rt, label, str(act.arg), act.line)
        p.finish(True)
        return p

    def _lees(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        p = Pending()
        pid = act.arg if isinstance(act.arg, int) else resolve_pid(str(act.arg))
        port = self.e.actions
        if pid is None or port is None or port.read_pid is None:
            rt.warn(f"lees:{act.line}", "Dit signaal kan niet los opgevraagd worden.", act.line)
            p.finish(False, "lees niet mogelijk")
            return p
        try:
            res = port.read_pid(pid)
        except Exception as e:  # noqa: BLE001
            log.exception("Lees-actie mislukt")
            rt.warn(f"lees:{act.line}", f"Opvragen mislukt: {e}", act.line)
            p.finish(False, str(e))
            return p
        return self.e._spawn(rt, p, f"lees PID 0x{pid:02x}", res, act.line, abort=False)

    def _read_car(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        p = Pending()
        port = self.e.actions
        fn = None if port is None else {"lees_uds": port.uds, "lees_obd": port.obd, "lees_foutcodes": port.dtcs}[act.kind]
        if fn is None or self.e.estop_active:
            rt.warn(f"lees:{act.line}", "Lezen uit de auto is nu niet beschikbaar.", act.line)
            p.finish(False, "lees niet mogelijk")
            return p
        if act.kind == "lees_uds":
            tx, rx, req = act.arg
            label, coro, limit = f"lees uds {tx:X}", fn(tx, rx, req), L.UDS_TIMEOUT
        elif act.kind == "lees_obd":
            label, coro, limit = f"lees obd {act.arg}", fn(str(act.arg)), None
        else:
            label, coro, limit = "lees foutcodes", fn(), L.DTC_TIMEOUT
        return self.e._spawn(rt, p, label, coro, act.line, abort=False, timeout=limit)

    def _send_frame(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        ident, data, bus, ext, answer = act.arg
        e = self.e
        name = f"bericht {ident}" if not isinstance(ident, float) else f"bericht {int(ident):X}"
        if e.estop_active:
            return self._refuse(rt, name, "de noodstop is actief.", act.line, now)
        if e.actions is None or e.actions.send_frame is None:
            return self._refuse(rt, name, "zenden is niet beschikbaar.", act.line, now)
        digest = script_hash(rt.script)
        if e.approvals.get(rt.script_id) != digest:
            return self._refuse(rt, name, "jij hebt het versturen door deze scripttekst nog niet goedgekeurd.", act.line, now)
        try:
            if not isinstance(ident, float) or ident != int(ident) or not 0 <= ident <= (0x1FFFFFFF if ext else 0x7FF):
                raise ValueError
            if isinstance(data, str):
                payload = bytes.fromhex(data.replace(" ", ""))
            else:
                if any(x != int(x) or not 0 <= x <= 255 for x in data):
                    raise ValueError
                payload = bytes(int(x) for x in data)
            if len(payload) > 8:
                raise ValueError
        except (ValueError, TypeError):
            return self._refuse(rt, name, "het nummer of de inhoud is geen geldig CAN-bericht (hoogstens 8 bytes).", act.line, now)
        coro = e.actions.send_frame(rt.script_id, digest, int(ident), payload, bus, ext, answer)
        return e._spawn(rt, Pending(), f"{'antwoord' if answer else 'stuur'} {int(ident):X} {payload.hex(' ')}".strip(), coro,
                        act.line, abort=True)

    def _output(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        p = Pending()
        e = self.e
        try:
            if act.kind == "zeg":
                if e.actions is not None and e.actions.say is not None:
                    e.actions.say(str(act.arg), rt.label)
                e._log(now, rt, "zeg", str(act.arg), act.line)
            elif act.kind == "csv":
                name, values = act.arg
                e.outputs.append(rt.script_id, name, tuple("" if not isinstance(v, (bool, int, float, str, tuple)) else v
                                                           for v in values), now)
            else:
                if e.from_outside(rt):
                    e._outside.add(act.arg[0])
                e.publish(*act.arg, now=now)
            p.finish(True)
        except BadRequest as err:
            rt.warn(f"{act.kind}:{act.line}", str(err), act.line)
            p.finish(False, str(err))
        except Exception as err:  # noqa: BLE001 - an output failing must not stop the script engine
            log.exception("Uitvoer van script %r mislukt", rt.label)
            e._log(now, rt, "fout", f"{act.kind} mislukt ({type(err).__name__}).", act.line)
            p.finish(False, str(err))
        return p

    def _refuse(self, rt: ScriptRuntime, name: str, why: str, line: int, now: float) -> Pending:
        p = Pending()
        rt.warn(f"doe:{name}", f'Actie "{name}" geweigerd: {why}', line)
        self.e._log(now, rt, "geweigerd", f"{name}: {why}", line)
        p.finish(False, why, abort=True)
        return p

    def _doe(self, rt: ScriptRuntime, act: Act, now: float) -> Pending:
        name = str(act.arg)
        e = self.e
        if e.estop_active:
            return self._refuse(rt, name, "de noodstop is actief.", act.line, now)
        if e.guard is None or e.actions is None:
            return self._refuse(rt, name, "acties zijn niet beschikbaar.", act.line, now)
        try:
            action = e.actions.lookup(name)
        except Exception as err:  # noqa: BLE001
            log.exception("Opzoeken van actie %r mislukt", name)
            return self._refuse(rt, name, f"opzoeken mislukt ({type(err).__name__}).", act.line, now)
        if action is None:
            return self._refuse(rt, name, "deze actie is nog niet geleerd.", act.line, now)
        try:
            e.guard.check_action_send(action)
        except Blocked as b:
            return self._refuse(rt, name, str(b), act.line, now)
        except Exception as err:  # noqa: BLE001 - fail closed: a guard that breaks refuses
            log.exception("Beveiliging faalde voor actie %r", name)
            return self._refuse(rt, name, f"de beveiliging kon dit niet controleren ({type(err).__name__}).", act.line, now)
        p = Pending()
        try:
            res = e.actions.send(action)
        except Exception as err:  # noqa: BLE001
            log.exception("Versturen van actie %r mislukt", name)
            return self._refuse(rt, name, f"versturen mislukt ({type(err).__name__}).", act.line, now)
        # A learned action can take up to 20 x 500 ms to leave the car, and it first waits its turn at the send lock:
        # the time limit must not cut a half-sent sequence short, so it grows with the action's own delays.
        extra = 0.0
        for fr in action.get("frames") or ():
            try:
                extra += min(max(int(fr.get("delay_ms") or 0), 0), 500) / 1000
            except (TypeError, ValueError, AttributeError):
                pass
        return e._spawn(rt, p, f"doe {name}", res, act.line, abort=True, timeout=L.ACTION_TIMEOUT + extra)

    def dropped(self, rt: ScriptRuntime, act: Act, why: str, now: float) -> None:
        self.e._log(now, rt, "overgeslagen", f"{act.kind}: {why}", act.line)

    def warning(self, rt: ScriptRuntime, msg: str, line: int, now: float) -> None:
        self.e._log(now, rt, "waarschuwing", msg, line)

    def fired(self, rt: ScriptRuntime, label: str, line: int, now: float) -> None:
        self.e._log(now, rt, "trigger", label, line)

    def run_ended(self, rt: ScriptRuntime, reason: str, line: int, now: float) -> None:
        if reason != "klaar":
            self.e._log(now, rt, "gestopt", reason, line)


class ScriptEngine:
    def __init__(self, bus, actions: ActionPort | None, notify: Notify, record: Record, guard,
                 clock: Callable[[], float] = time.time, store: ScriptStore | None = None,
                 on_log: Callable[[dict], None] | None = None, tick_s: float = L.TICK_SECONDS):
        self.bus = bus
        self.actions = actions
        self.notify = notify
        self.record = record
        self.guard = guard
        self.clock = clock
        self.store = store if store is not None else ScriptStore(None)
        self.values = ValueStore(self.store.dir)
        self.approvals = Approvals(self.store.dir)
        self.outputs = Outputs(self.store.dir)
        self._tests: dict[str, ScriptRuntime] = {}
        self.changed: Callable[[], None] | None = None          # a test ended (the session stops fetching for it)
        self._reports: dict[str, dict] = {}
        self._paused: set[str] = set()
        self._frame_ids: frozenset[int] = frozenset()
        self._frames: deque = deque(maxlen=L.MAX_FRAME_QUEUE)
        self._published: set[str] = set()
        self._outside: set[str] = set()                          # published values that (partly) come from outside AutoCAN
        self._outside_times: deque[float] = deque(maxlen=L.OUTSIDE_PER_MINUTE)
        self._saved_at = 0.0
        self.on_log = on_log
        self.tick_s = tick_s
        self._runtimes: dict[str, ScriptRuntime] = {}
        self._faults: dict[str, str] = {}
        self._log_buf: deque[dict] = deque(maxlen=L.LOG_ENTRIES)
        self._task: asyncio.Task | None = None
        self._ops: set[asyncio.Task] = set()
        self._history = SignalHistory()
        self._view = _BusView(bus, self._history)
        self._port = _LivePort(self)
        self._budget = RateWindow()
        self._off: Callable[[], None] | None = None
        self._estop_local = False
        self._halted = False
        self._dtc_known: set[str] | None = None
        self._recent: deque[tuple[float, str, Any]] = deque(maxlen=L.RECENT_SAMPLES)
        self._recent_lock = threading.Lock()          # the SignalBus thread appends while a dry run (HTTP thread) reads
        self._loaded = False

    # ---- lifecycle ----------------------------------------------------------------------------------------------
    def start(self) -> None:
        """Call on the running event loop. Enabled scripts from the store come back on; noodstop stays as it was."""
        if self._task is not None:
            return
        self._attach()
        self._load_enabled()
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="autocan-scripts")

    def _attach(self) -> None:
        if self._off is None:
            self._off = self.bus.subscribe(self._on_signal)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if self._off is not None:
            self._off()
            self._off = None
        if task is not None:
            task.cancel()
            await asyncio.wait({task}, timeout=2.0)
        self._save_values(force=True)
        self._tests.clear()
        for sid in list(self._runtimes):
            self._uninstall(sid)
        self._loaded = False
        await self._drain_ops()

    async def _drain_ops(self) -> None:
        ops = list(self._ops)
        if not ops:
            return
        for t in ops:
            t.cancel()
        done, pending = await asyncio.wait(ops, timeout=L.ACTION_TIMEOUT + 1.0)
        if pending:
            log.warning("%d scriptactie(s) stopten niet op tijd", len(pending))

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.tick_s)
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the tick loop must survive any single failure
                log.exception("Script-tick mislukte")

    def _load_enabled(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        for s in self.store.all():
            if s.enabled:
                try:
                    self._install(s.id, s.text)
                except ScriptError as e:
                    self._faults[s.id] = str(e)
                    log.warning("Script %s niet geladen: %s", s.id, e)

    # ---- signals ------------------------------------------------------------------------------------------------
    def _on_signal(self, sig) -> None:
        if isinstance(sig.value, (bool, int, float, str)):
            with self._recent_lock:
                self._recent.append((sig.t, sig.key, sig.value))
        self._history.add(sig.key, sig.t, sig.value)

    def _rebuild_watch(self) -> None:
        keys: set[str] = set()
        ids: set[int] = set()
        for rt in [*self._runtimes.values(), *self._tests.values()]:
            keys |= rt.window_keys
            ids |= rt.frame_ids
        self._history.watch(keys)
        self._frame_ids = frozenset(ids)

    def on_frame(self, f) -> None:
        """Monitor observer: O(1), only keeps the ids a script waits for."""
        if f.arb_id in self._frame_ids:
            self._frames.append((f.arb_id, f.bus, bytes(f.data)))

    def link(self, which: str) -> None:
        """"verbonden" or "verbroken" (the connection with the car)."""
        for rt in self._runtimes.values():
            rt.event_link(which)

    def key(self, key: str) -> int:
        if self.estop_active:
            return 0
        key = key.lower()
        for rt in self._runtimes.values():
            rt.event_key(key)
        return sum(1 for rt in self._runtimes.values() if any(type(t) is OnKey and t.key == key for t in rt.script.triggers))

    def outside(self, name: str, value: Any) -> int:
        """A message from the user's own system (integrations). It can start a `bij signaal van buiten` block and nothing else."""
        now = self.clock()
        if self.estop_active or (len(self._outside_times) == L.OUTSIDE_PER_MINUTE and now - self._outside_times[0] < 60):
            return 0
        self._outside_times.append(now)
        n = 0
        for sid, rt in self._runtimes.items():
            if sid not in self._paused and name in rt.script.outside_names():
                rt.event_outside(name, outside_value(value))
                n += 1
        return n

    def outside_names(self) -> list[str]:
        return sorted({n for rt in self._runtimes.values() for n in rt.script.outside_names()})

    def from_outside(self, rt: ScriptRuntime) -> bool:
        """This script works with something that came from outside, directly or through a value another script published."""
        return bool(rt.script.outside_names() or (self._outside and rt.script.script_values() & self._outside))

    def controls(self) -> list[dict]:
        out: list[dict] = []
        for sid, rt in self._runtimes.items():
            seen: set[tuple[str, str]] = set()
            for t in rt.script.triggers:
                if type(t) is not OnControl or (t.kind, t.name) in seen or len(out) >= L.MAX_CONTROLS:
                    continue
                seen.add((t.kind, t.name))
                default = None if t.kind == "knop" else False if t.kind == "schakelaar" else t.low
                out.append({"id": sid, "script": rt.label, "kind": t.kind, "name": t.name, "low": t.low, "high": t.high,
                            "step": t.step, "value": rt.tiles.get(f"{t.kind}:{t.name}", default)})
        return out

    def control(self, sid: str, kind: str, name: str, value: Any = None) -> dict:
        if self.estop_active:
            raise Blocked("De noodstop is actief.")
        rt = self._runtimes.get(sid)
        decl = next((c for c in self.controls() if c["id"] == sid and c["kind"] == kind and c["name"] == name), None)
        if rt is None or decl is None:
            raise ScriptNotFound("Deze bediening bestaat niet (meer). Staat het script aan?")
        if kind == "schakelaar":
            if not isinstance(value, bool):
                raise BadRequest("Een schakelaar staat aan of uit.")
        elif kind == "schuif":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                raise BadRequest("Een schuif heeft een getal nodig.")
            value = float(min(max(value, decl["low"]), decl["high"]))
        rt.event_control(kind, name, value)
        if kind != "knop":
            self.values.put(sid, "tiles", rt.tiles)
        return {**decl, "value": None if kind == "knop" else value}

    def publish(self, name: str, value: Any, unit: str, now: float) -> None:
        if name not in self._published and len(self._published) >= L.MAX_PUBLISHED:
            raise BadRequest(f"Te veel gepubliceerde waarden (maximum {L.MAX_PUBLISHED}).")
        self._published.add(name)
        if isinstance(value, tuple):
            value = value_text(value)
        self.bus.publish(f"script.{name}", value, unit, "script", name.replace("_", " "), now)

    # ---- kept values, approval, pause ---------------------------------------------------------------------------
    def _save_values(self, force: bool = False) -> None:
        dirty = [(sid, rt) for sid, rt in self._runtimes.items() if rt.dirty]     # a test run keeps nothing
        now = time.monotonic()
        if not dirty or (not force and now - self._saved_at < 1.0):
            return                                      # a car loses power without warning, so at most a second behind
        self._saved_at = now
        for sid, rt in dirty:
            rt.dirty = False
            try:
                self.values.put(sid, "v", {k: rt.vars[k] for k in rt.persisted if k in rt.vars})
            except BadRequest as e:
                rt.warn("bewaren", str(e), 0)

    def values_of(self, sid: str) -> dict:
        """Kept values and, for a running script, all variables as they are now."""
        script = self._parse(self.store.get(sid).text)
        rt = self._runtimes.get(sid)
        if rt is None:
            rt = ScriptRuntime(script, self._view, self._port, self._budget, sid, values=self.values.values(sid))
        kept = {k: value_text(rt.vars[k]) for k in rt.persisted if k in rt.vars}
        return {"kept": kept, "variables": rt.debug_state() if sid in self._runtimes else {}, "paused": sid in self._paused}

    def reset_values(self, sid: str) -> dict:
        stored = self.store.get(sid)
        self.values.drop(sid)
        self._tests.pop(sid, None)
        if sid in self._runtimes:
            self._runtimes[sid].dirty = False
            self._uninstall(sid)
            self._install(sid, stored.text)
        return self.values_of(sid)

    def approve(self, sid: str, digest: str) -> dict:
        """The human has read this exact text and allows its `stuur` and `antwoord` lines."""
        stored = self.store.get(sid)
        script = self._parse(stored.text)
        if not script.sends_frames():
            raise BadRequest("Dit script verstuurt geen berichten; er valt niets goed te keuren.")
        if digest != script_hash(script):
            raise BadRequest("De scripttekst is intussen veranderd. Lees ze opnieuw en keur dan goed.")
        self.approvals.set(sid, digest)
        return self.get(sid)

    def revoke(self, sid: str) -> dict:
        self.store.get(sid)
        self.approvals.drop(sid)
        return self.get(sid)

    def approved(self, sid: str, digest: str) -> bool:
        """The send path asks this again for every frame: approval, stored text and running text must all match."""
        try:
            return self.approvals.get(sid) == digest and script_hash(self._parse(self.store.get(sid).text)) == digest
        except (ScriptNotFound, BadRequest, ScriptError):
            return False

    def pause(self, sid: str, on: bool) -> dict:
        self.store.get(sid)
        (self._paused.add if on else self._paused.discard)(sid)
        return self.values_of(sid)

    # ---- test sequences -------------------------------------------------------------------------------------------
    def run_test(self, sid: str, name: str) -> dict:
        if self.estop_active:
            raise Blocked("De noodstop is actief.")
        stored = self.store.get(sid)
        script = self._parse(stored.text)
        if name not in script.tests():
            raise ScriptNotFound(f'Dit script heeft geen test "{name}".')
        old = self._tests.pop(sid, None)
        if old is not None:
            old.halt()
        rt = ScriptRuntime(script, self._view, self._port, self._budget, sid, test=name, values=self.values.values(sid),
                           tiles=self.values.tiles(sid))
        self._tests[sid] = rt
        self._reports[sid] = {"id": sid, "script": rt.label, "test": name, "started": self.clock(), "running": True,
                              "passed": None, "results": [], "problems": []}
        self._rebuild_watch()
        return self.test_report(sid)

    def test_report(self, sid: str) -> dict:
        report = self._reports.get(sid)
        if report is None:
            raise ScriptNotFound("Voor dit script is nog geen test uitgevoerd.")
        rt = self._tests.get(sid)
        if rt is not None:
            report["results"] = list(rt.test_results)
        return dict(report)

    def _finish_test(self, sid: str, why: str = "") -> None:
        rt = self._tests.pop(sid, None)
        report = self._reports.get(sid)
        if rt is None or report is None:
            return
        problems = [w["msg"] for w in rt.warnings.values()]
        if why:
            problems.insert(0, why)
        results = list(rt.test_results)
        wanted = sum(1 for t in rt.script.triggers if type(t) is TestBlock and t.name == report["test"]
                     for s in t.body if type(s).__name__ == "Expect")
        report.update(running=False, results=results, problems=problems, finished=self.clock(),
                      passed=not why and rt.fault is None and len(results) >= wanted and all(r["ok"] for r in results))
        rt.halt()
        self._rebuild_watch()
        if self.changed is not None:
            self.changed()

    def frame_ids_of(self, sid: str) -> frozenset[int]:
        script, errors = parse_syntax(self.store.get(sid).text, self.store.library)
        if script is None or errors:
            return frozenset()
        return frozenset(t.ident for t in script.triggers if type(t) is OnFrame)

    def needs(self, enabled_ids: Iterable[str]) -> dict:
        """What the live app has to fetch for these scripts plus running tests, read from the script tree."""
        pids: set[int] = set()
        monitor = False
        for rt in [*(self._runtimes[s] for s in enabled_ids if s in self._runtimes), *self._tests.values()]:
            if rt.frame_ids:
                monitor = True
            if any(type(t) is OnEngine for t in rt.script.triggers):
                pids.add(0x0C)
        return {"pids": pids, "monitor": monitor}

    def testing(self) -> list[str]:
        return sorted(self._tests)

    # ---- estop --------------------------------------------------------------------------------------------------
    @property
    def estop_active(self) -> bool:
        if self.guard is None:
            return self._estop_local
        try:
            return bool(self.guard.estop) or self._estop_local
        except Exception:  # noqa: BLE001 - fail closed: cannot read estop = treat as stopped
            log.exception("Noodstopstatus onleesbaar; ik stop alle scripts")
            return True

    def estop(self, reason: str = "Noodstop") -> None:
        if self.guard is None:
            self._estop_local = True
        else:
            try:
                self.guard.trip_estop(reason)
            except Exception:  # noqa: BLE001 - fail closed: stop locally even when persisting the estop failed
                log.exception("Noodstop kon niet bewaard worden; ik stop lokaal")
                self._estop_local = True
        self._halt_all()
        self.tick()

    def release_estop(self, confirm: bool = False) -> None:
        if confirm is not True:
            raise Blocked("De noodstop loslaten moet je bevestigen.")
        if self.guard is not None:
            self.guard.release_estop()
        self._estop_local = False

    def _halt_all(self) -> None:
        for rt in self._runtimes.values():
            rt.halt()

    # ---- tick ---------------------------------------------------------------------------------------------------
    def tick(self) -> None:
        now = self.clock()
        if self.estop_active:
            self._frames.clear()
            for sid in list(self._tests):
                self._finish_test(sid, "Gestopt door de noodstop.")
            if not self._halted:
                self._halted = True
                self._halt_all()
            return
        if self._halted:
            self._halted = False
            for rt in self._runtimes.values():
                rt.reset_edges()
        while self._frames:
            arb, bus, data = self._frames.popleft()
            for rt in [*self._runtimes.values(), *self._tests.values()]:
                rt.event_frame(arb, bus, data, now)
        for sid, rt in list(self._tests.items()):
            rt.tick(now)
            if rt.fault is not None or (rt.test_started and not rt.running_runs()):
                self._finish_test(sid, rt.fault or "")
        for sid, rt in list(self._runtimes.items()):
            if sid in self._paused:
                continue
            rt.tick(now)
            if rt.fault is not None:
                self._faults[sid] = rt.fault
                self._uninstall(sid)
                self._log(now, rt, "fout", f"Script gestopt: {rt.fault}", 0)
                try:
                    self.notify("error", f'Script "{rt.label}" is gestopt: {rt.fault}', rt.label)
                except Exception:  # noqa: BLE001
                    log.exception("Foutmelding voor script %r mislukt", rt.label)
        self._save_values()

    # ---- helpers for ports --------------------------------------------------------------------------------------
    def _log(self, now: float, rt: ScriptRuntime, kind: str, text: str, line: int) -> None:
        entry = {"t": round(now, 3), "id": rt.script_id, "script": rt.label, "kind": kind, "text": text, "line": line}
        self._log_buf.append(entry)
        if self.on_log is not None:
            try:
                self.on_log(entry)
            except Exception:  # noqa: BLE001 - the UI sink failing must not stop scripts
                log.exception("Script-log doorgeven mislukt")

    def _spawn(self, rt: ScriptRuntime, p: Pending, label: str, awaitable: Awaitable, line: int, abort: bool,
               timeout: float | None = None) -> Pending:
        if not inspect.isawaitable(awaitable):
            self._log(self.clock(), rt, label.split(" ")[0], label, line)
            p.finish(True)
            return p
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if inspect.iscoroutine(awaitable):
                awaitable.close()
            p.finish(False, "geen event loop", abort=abort)
            return p
        task = loop.create_task(self._op(rt, p, label, awaitable, line, abort, timeout))
        self._ops.add(task)
        task.add_done_callback(self._ops.discard)

        def cancel() -> None:
            task.cancel()
        p.cancel = cancel
        return p

    async def _op(self, rt: ScriptRuntime, p: Pending, label: str, awaitable: Awaitable, line: int, abort: bool,
                  timeout: float | None = None) -> None:
        limit = L.ACTION_TIMEOUT if timeout is None else max(L.ACTION_TIMEOUT, timeout)
        try:
            p.value = await asyncio.wait_for(awaitable, limit)
        except TimeoutError:
            self._log(self.clock(), rt, "fout", f"{label}: geen antwoord binnen {limit:g} s.", line)
            rt.warn(f"timeout:{label}", f"{label}: geen antwoord binnen {limit:g} s.", line)
            p.finish(False, "timeout", abort)
        except asyncio.CancelledError:
            p.finish(False, "geannuleerd", abort)
            raise
        except Blocked as e:
            self._log(self.clock(), rt, "geweigerd", f"{label}: {e}", line)
            rt.warn(f"geweigerd:{label}", f"{label} geweigerd: {e}", line)
            p.finish(False, str(e), abort)
        except Exception as e:  # noqa: BLE001 - adapter/session errors become a visible script warning
            log.warning("Scriptactie %s mislukt: %s", label, e)
            self._log(self.clock(), rt, "fout", f"{label} mislukt: {e}", line)
            rt.warn(f"fout:{label}", f"{label} mislukt: {e}", line)
            p.finish(False, str(e), abort)
        else:
            self._log(self.clock(), rt, label.split(" ")[0], label, line)
            p.finish(True)

    # ---- install ------------------------------------------------------------------------------------------------
    def _known(self) -> set[str]:
        return set(self.bus.snapshot())

    def _parse(self, text: str) -> Script:
        return parse(text, names=self._known(), libs=self.store.library)

    def _reload_users(self, sid: str) -> None:
        """A shared script changed: everything that runs with its functions takes the new text (an approval does not carry over)."""
        for other, rt in list(self._runtimes.items()):
            if other != sid and any(name == sid for name, _ in rt.script.libs):
                try:
                    self._install(other, self.store.get(other).text)
                except (ScriptError, BadRequest, ScriptNotFound) as e:
                    self._uninstall(other)
                    self._faults[other] = str(e)

    def _install(self, sid: str, text: str) -> None:
        script = self._parse(text)
        self._uninstall(sid)
        rt = ScriptRuntime(script, self._view, self._port, self._budget, sid, values=self.values.values(sid),
                           tiles=self.values.tiles(sid))
        self._runtimes[sid] = rt
        self._faults.pop(sid, None)
        self._rebuild_watch()

    def _uninstall(self, sid: str) -> None:
        self._save_values(force=True)
        self._paused.discard(sid)
        rt = self._runtimes.pop(sid, None)
        if rt is not None:
            rt.halt()
            self._rebuild_watch()

    # ---- crud ---------------------------------------------------------------------------------------------------
    def _action_names(self) -> list[str]:
        if self.actions is None:
            return []
        try:
            return sorted(str(n) for n in self.actions.names())
        except Exception:  # noqa: BLE001 - autocomplete is optional, the failure is logged
            log.exception("Actienamen ophalen mislukt")
            return []

    def validate(self, text: str) -> dict:
        """{ok, errors, warnings} for the editor. Never raises on bad text."""
        script, errors = parse_syntax(text if isinstance(text, str) else "", self.store.library)
        if script is None or errors:
            return {"ok": False, "errors": [d.to_json() for d in errors], "warnings": []}
        try:
            self._parse(text)
        except ScriptError as e:
            return {"ok": False, "errors": [d.to_json() for d in e.errors], "warnings": []}
        return {"ok": True, "errors": [], "warnings": [d.to_json() for d in self._lint(script)]}

    def _lint(self, script: Script) -> list[Diagnostic]:
        receivers = self.actions.receivers if self.actions is not None else None
        return lint(script, actions=self._action_names(), signals=self._known(), receivers=set(receivers()) if receivers is not None else None)

    def names(self) -> dict:
        return known_names(self.bus, self._action_names())

    def examples(self) -> list[dict]:
        return list_examples()

    def format_text(self, text: str) -> str:
        return format_script(text, self.store.library)

    def _describe(self, stored) -> dict:
        sid = stored.id
        info = {"id": sid, "text": stored.text, "enabled": stored.enabled, "running": sid in self._runtimes,
                "fault": self._faults.get(sid)}
        script, errors = parse_syntax(stored.text, self.store.library)
        if script is None or errors:
            info.update(name=sid, valid=False, errors=[d.to_json() for d in errors], warnings=[], actions=[])
            return info
        try:
            script = self._parse(stored.text)
        except ScriptError as e:
            info.update(name=script.name or sid, valid=False, errors=[d.to_json() for d in e.errors], warnings=[], actions=[])
            return info
        rt = self._runtimes.get(sid)
        digest = script_hash(script)
        info.update(uses=[{"id": i, "text": text} for i, text in script.libs], outside=script.outside_names(),
                    tests=script.tests(), sends=script.sends_frames(), hash=digest,
                    approved=self.approvals.get(sid) == digest)
        info.update(name=script.name or sid, valid=True, errors=[], actions=script.actions_used(),
                    warnings=[d.to_json() for d in self._lint(script)],
                    active_warnings=rt.active_warnings(self.clock()) if rt else [])
        return info

    def list_scripts(self) -> list[dict]:
        return [self._describe(s) for s in self.store.all()]

    def get(self, sid: str) -> dict:
        return self._describe(self.store.get(sid))

    def create(self, text: str, name: str | None = None) -> dict:
        """New scripts are off until a human enables them."""
        if not isinstance(text, str):
            raise BadRequest("Stuur de scripttekst mee.")
        script = self._parse(text)
        if isinstance(name, str) and name.strip() and not script.has_header:
            quoted = name.strip().replace("\\", "\\\\").replace('"', '\\"')
            text = f'script "{quoted}"\n{text}'
            script = self._parse(text)
        sid = self.store.new_id(script.name or (name if isinstance(name, str) else "") or "script")
        self.store.save(sid, text)
        return self.get(sid)

    def update(self, sid: str, text: str) -> dict:
        if not isinstance(text, str):
            raise BadRequest("Stuur de scripttekst mee.")
        stored = self.store.get(sid)
        self._parse(text)
        if text != stored.text:
            self.approvals.drop(sid)           # a change withdraws the approval, also when the old text comes back later
            self._finish_test(sid, "Het script werd aangepast.")
        self.store.save(sid, text)
        if sid in self._runtimes or stored.enabled:
            self._install(sid, text)
        self._reload_users(sid)
        return self.get(sid)

    def delete(self, sid: str) -> None:
        # Stop the runtime first: when the disk then refuses the delete, the script is at least no longer firing.
        if not self.store.exists(sid):
            raise ScriptNotFound("Dit script bestaat niet.")
        self._finish_test(sid, "Het script werd verwijderd.")
        self._uninstall(sid)
        self._faults.pop(sid, None)
        self.outputs.clear(sid)
        self.values.drop(sid)
        self.approvals.drop(sid)
        self._reports.pop(sid, None)
        self.store.delete(sid)
        self._reload_users(sid)

    def enable(self, sid: str) -> dict:
        stored = self.store.get(sid)
        self._install(sid, stored.text)
        self.store.set_enabled(sid, True)
        return self.get(sid)

    def disable(self, sid: str) -> dict:
        self.store.get(sid)
        self._uninstall(sid)
        self._faults.pop(sid, None)
        self.store.set_enabled(sid, False)
        return self.get(sid)

    # ---- status -------------------------------------------------------------------------------------------------
    def status(self) -> dict:
        now = self.clock()
        warnings: list[dict] = []
        for sid, rt in self._runtimes.items():
            for w in rt.active_warnings(now):
                warnings.append({"id": sid, "script": rt.label, **w})
        for sid, msg in self._faults.items():
            warnings.append({"id": sid, "script": sid, "line": 0, "msg": msg, "count": 1, "t": now})
        keys = {t.key for rt in self._runtimes.values() for t in rt.script.triggers if type(t) is OnKey}
        return {"running": self._task is not None, "enabled": sorted(self._runtimes), "estop": self.estop_active,
                "keys": sorted(keys), "controls": len(self.controls()), "testing": self.testing(),
                "paused": sorted(self._paused),
                # the enabled scripts with a `doe` step: only these can act on the car (the web Noodstop shows for them, not for warn-only scripts)
                "enabled_actions": sorted(sid for sid, rt in self._runtimes.items() if rt.script.actions_used()),
                "warnings": warnings[:200], "active_runs": sum(rt.running_runs() for rt in self._runtimes.values())}

    def log_entries(self, n: int = 200) -> list[dict]:
        entries = list(self._log_buf)
        return entries[-max(0, n):] if n else []

    # ---- events -------------------------------------------------------------------------------------------------
    def trip_started(self) -> None:
        now = self.clock()
        for rt in self._runtimes.values():
            rt.event_trip("start", now)

    def trip_ended(self) -> None:
        now = self.clock()
        for rt in self._runtimes.values():
            rt.event_trip("einde", now)

    def dtcs_seen(self, codes: Iterable[str]) -> None:
        """Full current DTC list after every read. Specific-code triggers fire when the code is (newly) present,
        `nieuw` fires only for codes that were absent in an earlier read (the first read is the baseline)."""
        now = self.clock()
        current = {c.upper() for c in codes if isinstance(c, str)}
        known = self._dtc_known
        fresh = current if known is None else current - known
        for code in sorted(fresh):
            is_new = known is not None
            for rt in self._runtimes.values():
                rt.event_dtc(code, is_new, now)
        self._dtc_known = current

    # ---- dry run ------------------------------------------------------------------------------------------------
    def recent_timeline(self) -> list[dict]:
        with self._recent_lock:
            recent = list(self._recent)                   # a snapshot: iterating the live deque raises while it is appended to
        return [{"t": t, "key": k, "value": v} for t, k, v in recent]
    def dry_run(self, target: str, timeline: Iterable[dict] | None = None) -> dict:
        """target: a script id or literal script text. timeline None = recent live signals (bounded buffer)."""
        text = target
        sid = ""
        if isinstance(target, str) and self.store.exists(target):
            text = self.store.get(target).text
            sid = target
        script = self._parse(text)
        source = "opname"
        if timeline is None:
            timeline = self.recent_timeline()
            source = "recente live-signalen"
        lookup = self.actions.lookup if self.actions is not None else None
        report = _dry_run(script, timeline, lookup=lookup, script_id=sid)
        report["source"] = source
        return report
