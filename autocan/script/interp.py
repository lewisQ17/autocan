"""Interpreter core shared by the live engine and the dry run.

A script is executed by a pure state machine (`ScriptRuntime`): `tick(now)` evaluates triggers and advances runs. A run
is a Python generator that only yields effect descriptions (sleep, wait-until, act). Side effects exist only behind the
injected `port`, which is the engine's real port or the dry-run's recording port. Nothing here touches Python objects by
name: values are read through dict lookups and the tree is walked with `type(n) is X`.

Three-valued logic: UNKNOWN propagates through arithmetic and comparisons; `en`/`of` use Kleene logic (false en unknown
= false; true of unknown = true). A trigger whose condition is UNKNOWN does not fire and warns. An `anders` never runs
on UNKNOWN: only a known false counts as the other branch, otherwise a dead sensor would "confirm" the opposite state.
"""
from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Generator, Iterable, Protocol

from . import builtins as B
from . import limits as L
from .errors import ScriptLimit
from .names import EVENT_NAMES, DTC_LOCAL, canonical
from .nodes import (Binary, Bool, Call, CallStmt, Compare, Do, Every, Expect, If, Index, ListLit, LogLine, Logic,
                    Mark, Name, Node, Notify, Num, OnChange, OnControl, OnDtc, OnEngine, OnFrame, OnKey, OnLink, OnOutside, OnTime,
                    OnTimer, OnTrip, Publish, ReadCar, ReadPid, RecStart, RecStop, Repeat, Return, Say, Script,
                    SendFrame, SetVar, StartTimer, StopTimer, Str, Template, TestBlock, Unary, UserCall, WaitFor,
                    WaitUntil, When, While, WriteCsv, iter_exprs, walk_expr)

log = logging.getLogger("autocan.script.interp")

RATED = frozenset({"doe", "melding", "zeg", "markeer", "start_opname", "stop_opname", "lees", "lees_uds", "lees_obd",
                   "lees_foutcodes", "stuur"})
BUDGETED = frozenset({"doe", "stuur"})          # things that reach the car: also one budget for all scripts together
ENGINE_RUNNING_RPM, ENGINE_STOPPED_RPM = 400.0, 50.0


class _Unknown:
    __slots__ = ()

    def __repr__(self) -> str:
        return "onbekend"

    def __bool__(self) -> bool:
        return False


UNKNOWN = _Unknown()


@dataclass(slots=True)
class Pending:
    """Outcome of one effect, possibly finishing later (the engine awaits doe/lees in a task)."""
    done: bool = False
    ok: bool = True
    note: str | None = None
    value: Any = None            # what a read from the car gave
    abort: bool = False                 # a failed doe stops the run: later steps assumed this one worked
    cancel: Callable[[], None] | None = None

    def finish(self, ok: bool, note: str | None = None, abort: bool = False) -> None:
        self.done, self.ok, self.note, self.abort = True, ok, note, abort


@dataclass(frozen=True, slots=True)
class Act:
    kind: str       # doe melding log markeer start_opname stop_opname lees
    arg: Any
    line: int
    var: str = ""                # the variable a read puts its answer in


@dataclass(frozen=True, slots=True)
class Await:
    node: Expect


@dataclass(frozen=True, slots=True)
class Step:
    line: int


class _Return(Exception):
    def __init__(self, value: Any) -> None:
        super().__init__()
        self.value = value


@dataclass(frozen=True, slots=True)
class Sleep:
    seconds: float


@dataclass(frozen=True, slots=True)
class Until:
    cond: Node
    timeout: float
    line: int


class Port(Protocol):
    def perform(self, rt: "ScriptRuntime", act: Act, now: float) -> Pending: ...
    def dropped(self, rt: "ScriptRuntime", act: Act, why: str, now: float) -> None: ...
    def warning(self, rt: "ScriptRuntime", msg: str, line: int, now: float) -> None: ...
    def fired(self, rt: "ScriptRuntime", label: str, line: int, now: float) -> None: ...
    def run_ended(self, rt: "ScriptRuntime", reason: str, line: int, now: float) -> None: ...


class RateWindow:
    """Sliding 60-second counter."""

    def __init__(self) -> None:
        self.times: deque[float] = deque()

    def allow(self, now: float, limit: int) -> bool:
        while self.times and now - self.times[0] >= 60.0:
            self.times.popleft()
        if len(self.times) >= limit:
            return False
        self.times.append(now)
        return True


MIN_SAMPLE_GAP = L.MAX_WINDOW / L.HISTORY_SAMPLES        # seconds


class SignalHistory:
    """Short per-signal history for gem/min/max/verschil. Bounded per key by HISTORY_SAMPLES and by time."""

    def __init__(self) -> None:
        self.watched: set[str] = set()
        self.data: dict[str, deque[tuple[float, float]]] = {}

    def watch(self, keys: Iterable[str]) -> None:
        self.watched = set(keys)
        for k in list(self.data):
            if k not in self.watched:
                del self.data[k]

    def add(self, key: str, t: float, value: Any) -> None:
        if key not in self.watched or isinstance(value, str) or value is None:
            return
        v = float(value)
        if not math.isfinite(v):
            return
        q = self.data.get(key)
        if q is None:
            q = self.data[key] = deque(maxlen=L.HISTORY_SAMPLES)
        # A car that reports faster than HISTORY_SAMPLES / MAX_WINDOW (5 per second) would fill the buffer with less than the
        # longest window, and "gem(x, 10m)" would then never have enough data. So samples closer together than that are skipped.
        if q and t - q[-1][0] < MIN_SAMPLE_GAP:
            return
        q.append((t, v))
        horizon = t - L.MAX_WINDOW - 5.0
        while q and q[0][0] < horizon:
            q.popleft()

    def samples(self, key: str, since: float) -> list[tuple[float, float]]:
        q = self.data.get(key)
        if not q:
            return []
        return [p for p in q if p[0] >= since]


class SignalView(Protocol):
    def signal(self, name: str) -> Any: ...             # object with .value, .t, or None
    def samples(self, key: str, since: float) -> list[tuple[float, float]]: ...


@dataclass(slots=True)
class _Trigger:
    node: Node
    applied: bool | None = None     # branch last applied for `als`; None until the first known value
    hold_since: float | None = None
    last_fire: float = -math.inf
    next_at: float | None = None
    run: "_Run | None" = None
    queue: deque = field(default_factory=lambda: deque(maxlen=L.EVENT_QUEUE))


@dataclass(slots=True)
class _Run:
    trigger: _Trigger
    gen: Generator
    started: float
    line: int
    locals: dict[str, Any]
    statements: int = 0
    resume_at: float | None = None
    until: tuple[Node, float, int] | None = None
    pending: Pending | None = None
    pending_var: str = ""
    awaiting: tuple[Expect, float] | None = None


def number_text(v: float) -> str:
    if abs(v) < 1e15 and v == int(v):
        return str(int(v))
    return f"{v:.2f}".rstrip("0").rstrip(".")


def value_text(v: Any) -> str:
    if v is UNKNOWN:
        return "onbekend"
    if isinstance(v, bool):
        return "ja" if v else "nee"
    if isinstance(v, (int, float)):
        return number_text(float(v))
    if isinstance(v, tuple):
        return B.format_value(v)
    return str(v)


class ScriptRuntime:
    def __init__(self, script: Script, view: SignalView, port: Port, budget: RateWindow, script_id: str = "",
                 budget_limit: int = L.ENGINE_DOE_PER_MINUTE, test: str | None = None,
                 values: dict | None = None, tiles: dict | None = None):
        self.script = script
        self.script_id = script_id
        self.view = view
        self.port = port
        self.budget = budget
        self.budget_limit = budget_limit
        # a test run holds only that test; a normal run holds everything except the tests
        self.test = test
        self.triggers = [_Trigger(t) for t in script.triggers
                         if (type(t) is TestBlock and t.name == test if test is not None else type(t) is not TestBlock)]
        self.vars: dict[str, Any] = {}
        self.persisted = dict(script.persisted)
        self.dirty = False
        self.tiles: dict[str, Any] = dict(tiles or {})       # "kind:name" -> position
        self.timers: dict[str, float] = {}
        self.frame_seen: dict[int, float] = {}
        self.test_results: list[dict] = []
        self.test_started = False
        self.breakpoints: set[int] | None = None             # not None = debugging
        self.stepping = False
        self.paused: int | None = None
        self._seen: dict[int, Any] = {}                      # per trigger: last value (change, engine, clock)
        self.frame_ids = {t.ident for t in script.triggers if type(t) is OnFrame}
        self.frame_ids |= {s.frame for t in script.triggers if type(t) is TestBlock for s in t.body
                           if type(s) is Expect and s.frame is not None}
        self.rate = RateWindow()
        self.steps = L.STEP_BUDGET_TICK
        self.now = 0.0
        self.fault: str | None = None
        self.warnings: dict[str, dict] = {}
        self.event_times: dict[str, float] = {}
        self.locals: dict[str, Any] = {}
        self.fired_count = 0
        self.since: dict[int, float] = {}
        self.since_calls: list[Call] = []
        self.window_keys: set[str] = set()
        for name, expr in script.persisted:                  # after everything above: evaluating may warn
            v = (values or {}).get(name, UNKNOWN)
            if v is UNKNOWN:
                self.steps = L.STEP_BUDGET_TICK
                v = self.ev(expr)
            if v is not UNKNOWN:
                self.vars[name] = v
        for _, root in iter_exprs(script):
            for n in walk_expr(root):
                if type(n) is Call:
                    if n.fn == "tijd_sinds":
                        self.since_calls.append(n)
                    if n.window is not None and n.args and type(n.args[0]) is Name:
                        self.window_keys.add(canonical(n.args[0].name))

    @property
    def label(self) -> str:
        return self.script.name or self.script_id


    # ---- warnings -----------------------------------------------------------------------------------------------
    def warn(self, key: str, msg: str, line: int) -> None:
        cur = self.warnings.get(key)
        if cur is not None and self.now - cur["last"] <= L.WARNING_ACTIVE_SECONDS:
            cur["last"] = self.now
            cur["count"] += 1
            cur["msg"] = msg
            return
        if key not in self.warnings and len(self.warnings) >= L.WARNINGS_PER_SCRIPT:
            oldest = min(self.warnings, key=lambda k: self.warnings[k]["last"])
            del self.warnings[oldest]
        self.warnings[key] = {"msg": msg, "line": line, "first": self.now, "last": self.now,
                              "count": (cur["count"] + 1) if cur else 1}
        self.port.warning(self, msg, line, self.now)

    def active_warnings(self, now: float) -> list[dict]:
        out = []
        for w in self.warnings.values():
            if now - w["last"] <= L.WARNING_ACTIVE_SECONDS:
                out.append({"line": w["line"], "msg": w["msg"], "count": w["count"], "t": w["last"]})
        return out

    # ---- expressions --------------------------------------------------------------------------------------------
    def spend(self, n: int = 1) -> None:
        self.steps -= n
        if self.steps < 0:
            raise ScriptLimit("Dit script rekent te veel per keer en is gestopt.")

    def ev(self, n: Node) -> Any:
        self.spend()
        t = type(n)
        if t is Num or t is Str or t is Bool:
            return n.value
        if t is Name:
            return self._name(n)
        if t is Unary:
            return self._unary(n)
        if t is Binary:
            return self._binary(n)
        if t is Logic:
            return self._logic(n)
        if t is Compare:
            return self._compare(n)
        if t is Call:
            return self._call(n)
        if t is ListLit:
            items = [self.ev(x) for x in n.items]
            return UNKNOWN if any(x is UNKNOWN for x in items) else tuple(items)
        if t is Index:
            return self._index(n)
        if t is UserCall:
            return self._user_call(n)
        raise ScriptLimit("Onbekend onderdeel in dit script.")

    def _name(self, n: Name) -> Any:
        name = n.name
        if name in self.locals:
            return self.locals[name]
        if name in self.script.variables:
            if name in self.vars:
                return self.vars[name]
            self.warn(f"var:{name}", f'Variabele "{name}" heeft nog geen waarde.', n.line)
            return UNKNOWN
        return self._signal(name, n.line)

    def _index(self, n: Index) -> Any:
        base, i = self.ev(n.base), self.ev(n.index)
        if base is UNKNOWN or i is UNKNOWN:
            return UNKNOWN
        if not isinstance(base, (tuple, str)) or not self._is_num(i) or i != int(i) or not 0 <= i < len(base):
            self.warn(f"index:{n.line}", "Op die plaats staat niets in de lijst of tekst; dit telt als onbekend.", n.line)
            return UNKNOWN
        return base[int(i)]

    def _frame(self, fn: str, args: tuple, caller_line: int) -> dict[str, Any] | None:
        """Parameters of a function call; None when one of the values is unknown."""
        vals = [self.ev(a) for a in args]
        if any(v is UNKNOWN for v in vals):
            self.warn(f"fn:{fn}:{caller_line}", f'Functie "{fn}" kreeg een onbekende waarde en is niet uitgevoerd.', caller_line)
            return None
        return dict(zip(self.script.functions[fn].params, vals))

    def _user_call(self, n: UserCall) -> Any:
        frame = self._frame(n.fn, n.args, n.line)
        if frame is None:
            return UNKNOWN
        outer, self.locals = self.locals, frame
        try:
            self._pure(self.script.functions[n.fn].body)
        except _Return as r:
            return r.value
        finally:
            self.locals = outer
        return UNKNOWN

    def _pure(self, block: tuple[Node, ...]) -> None:
        """A function used in a calculation: the parser only lets zet (own names), als, herhaal and geef through."""
        for s in block:
            self.spend(2)
            t = type(s)
            if t is If:
                v = self._cond(s.cond, s.line)
                if v is not None:
                    self._pure(s.then if v else s.orelse)
            elif t is Repeat:
                for i in range(self._count(s)):
                    if s.var:
                        self.locals[s.var] = float(i)
                    self._pure(s.body)
            elif t is Return:
                raise _Return(self.ev(s.value))
            elif t is SetVar:
                val = self.ev(s.value)
                if val is UNKNOWN:
                    self.locals.pop(s.name, None)
                else:
                    self.locals[s.name] = val
            else:
                raise ScriptLimit("Deze functie doet meer dan rekenen.")

    def _count(self, s: Repeat) -> int:
        v = self.ev(s.count)
        if v is UNKNOWN or not self._is_num(v) or v != int(v) or not 0 <= v <= L.MAX_REPEAT:
            self.warn(f"herhaal:{s.line}", f"Herhalen kan alleen met een heel getal van 0 tot en met {L.MAX_REPEAT}.", s.line)
            return 0
        return int(v)

    def assign(self, name: str, val: Any) -> None:
        """Into the local of the running block or function when it has one by that name, else the script's variable."""
        store = self.locals if name in self.locals or name not in self.script.variables else self.vars
        if val is UNKNOWN:
            if name in self.persisted and store is self.vars:
                return                                      # a kept value survives a missing sensor
            store.pop(name, None)
            return
        if isinstance(val, str):
            val = val[:L.MAX_STRING_LEN]
        if name in self.persisted and store is self.vars and store.get(name) != val:
            self.dirty = True
        store[name] = val

    def _signal(self, name: str, line: int) -> Any:
        sig = self.view.signal(name)
        if sig is None:
            self.warn(f"geen:{name}", f'Er is nog geen waarde voor "{name}". Het script wacht erop; geeft jouw auto deze waarde niet door, dan doet dit stuk niets.', line)
            return UNKNOWN
        age = self.now - sig.t
        if age > self.script.stale_after:
            self.warn(f"oud:{name}", f'De waarde "{name}" is verouderd (de laatste is {age:.0f} s oud). Ik reken er niet mee.', line)
            return UNKNOWN
        return self._normalize(sig.value, name, line)

    def _normalize(self, v: Any, name: str, line: int) -> Any:
        if v is None:
            return UNKNOWN
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            f = float(v)
            if not math.isfinite(f):
                self.warn(f"nan:{name}", f'De waarde "{name}" gaf geen geldig getal.', line)
                return UNKNOWN
            return f
        if isinstance(v, str):
            return v[:L.MAX_STRING_LEN]
        if isinstance(v, tuple):
            return v[:L.MAX_LIST]
        self.warn(f"type:{name}", f'De waarde "{name}" is er wel, maar ik kan er niet mee rekenen.', line)
        return UNKNOWN

    def _unary(self, n: Unary) -> Any:
        v = self.ev(n.operand)
        if n.op == "niet":
            b = self._truth(v, n.line)
            return UNKNOWN if b is None else (not b)
        return self._arith_result(-v, n.line) if self._is_num(v) else self._not_num(v, n.line)

    @staticmethod
    def _is_num(v: Any) -> bool:
        return isinstance(v, (int, float))

    def _not_num(self, v: Any, line: int) -> Any:
        if v is not UNKNOWN:
            self.warn(f"tekst:{line}", "Rekenen met tekst kan niet; dit telt als onbekend.", line)
        return UNKNOWN

    def _arith_result(self, v: float, line: int) -> Any:
        if isinstance(v, bool):
            v = float(v)
        if not math.isfinite(v):
            self.warn(f"rekenen:{line}", "Deze berekening geeft geen geldig getal; dit telt als onbekend.", line)
            return UNKNOWN
        return float(v)

    def _binary(self, n: Binary) -> Any:
        a = self.ev(n.left)
        b = self.ev(n.right)
        if a is UNKNOWN or b is UNKNOWN:
            return UNKNOWN
        if n.op == "+" and type(a) is type(b) and isinstance(a, (str, tuple)):
            return self._sized(a + b, n.line)
        if not self._is_num(a):
            return self._not_num(a, n.line)
        if not self._is_num(b):
            return self._not_num(b, n.line)
        a, b = float(a), float(b)
        if n.op == "+":
            return self._arith_result(a + b, n.line)
        if n.op == "-":
            return self._arith_result(a - b, n.line)
        if n.op == "*":
            return self._arith_result(a * b, n.line)
        if b == 0.0:
            self.warn(f"nul:{n.line}", "Delen door nul; dit telt als onbekend.", n.line)
            return UNKNOWN
        return self._arith_result(a / b if n.op == "/" else a % b, n.line)

    def _sized(self, v: Any, line: int) -> Any:
        try:
            return B.sized(v)
        except B.Unknown as e:
            self.warn(f"groot:{line}", str(e), line)
            return UNKNOWN

    def _compare(self, n: Compare) -> Any:
        a = self.ev(n.left)
        b = self.ev(n.right)
        if a is UNKNOWN or b is UNKNOWN:
            return UNKNOWN
        an, bn = self._is_num(a), self._is_num(b)
        if an and bn:
            a, b = float(a), float(b)
        elif an != bn or n.op not in ("==", "!="):
            self.warn(f"vgl:{n.line}", "Deze vergelijking mengt tekst en getallen; dit telt als onbekend.", n.line)
            return UNKNOWN
        if n.op == "<":
            return a < b
        if n.op == "<=":
            return a <= b
        if n.op == ">":
            return a > b
        if n.op == ">=":
            return a >= b
        return a == b if n.op == "==" else a != b

    def _truth(self, v: Any, line: int) -> bool | None:
        if v is UNKNOWN:
            return None
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return v != 0
        self.warn(f"tekstvw:{line}", "Tekst kan geen voorwaarde zijn; vergelijk ze met ==.", line)
        return None

    def _logic(self, n: Logic) -> Any:
        a = self._truth(self.ev(n.left), n.line)
        b = self._truth(self.ev(n.right), n.line)
        if n.op == "en":
            if a is False or b is False:
                return False
            return True if (a is True and b is True) else UNKNOWN
        if a is True or b is True:
            return True
        return False if (a is False and b is False) else UNKNOWN

    def _call(self, n: Call) -> Any:
        fn = n.fn
        if fn in ("schakelaar", "schuif"):
            name = self.ev(n.args[0])
            v = self.tiles.get(f"{fn}:{name}")
            if v is None:
                decl = next((t for t in self.script.triggers if type(t) is OnControl and t.kind == fn and t.name == name), None)
                if decl is None:
                    self.warn(f"tegel:{name}", f'Er is geen {fn} "{name}" in dit script (bij {fn} "{name}").', n.line)
                    return UNKNOWN
                return False if fn == "schakelaar" else decl.low
            return v
        if fn in B.TABLE:
            vals = [self.ev(a) for a in n.args]
            if any(v is UNKNOWN for v in vals):
                return UNKNOWN
            self.spend(sum(len(v) for v in vals if isinstance(v, (str, tuple))) // 16)
            try:
                return B.sized(B.TABLE[fn][2](*vals))
            except B.Unknown as e:
                self.warn(f"fn:{fn}:{n.line}", f"{fn}: {e}", n.line)
                return UNKNOWN
        if fn == "tijd_sinds":
            return self._since(n)
        if fn == "bekend":
            sig = self.view.signal(n.args[0].name) if n.args[0].name not in self.script.variables else None
            if n.args[0].name in self.script.variables:
                return self.vars.get(n.args[0].name, UNKNOWN) is not UNKNOWN
            if sig is None or sig.value is None or self.now - sig.t > self.script.stale_after:
                return False
            return True
        if n.window is not None:
            return self._window(n)
        vals = [self.ev(a) for a in n.args]
        if any(v is UNKNOWN for v in vals):
            return UNKNOWN
        if not all(self._is_num(v) for v in vals):
            return self._not_num("", n.line)
        nums = [float(v) for v in vals]
        if fn == "min":
            return min(nums)
        if fn == "max":
            return max(nums)
        if fn == "abs":
            return abs(nums[0])
        if fn == "afgerond":
            digits = int(max(0, min(6, nums[1]))) if len(nums) > 1 else 0
            return round(nums[0], digits)
        raise ScriptLimit("Onbekende functie in dit script.")

    def _window(self, n: Call) -> Any:
        name = n.args[0].name
        if name in self.script.variables:
            self.warn(f"vensvar:{name}", f'{n.fn} werkt alleen op waarden van de auto, niet op de variabele "{name}".', n.line)
            return UNKNOWN
        window = float(n.window)
        pts = self.view.samples(canonical(name), self.now - window)
        self.spend(len(pts) // 32)
        if len(pts) < 2 or pts[-1][0] < self.now - self.script.stale_after or pts[-1][0] - pts[0][0] < window / 2:
            self.warn(f"data:{n.fn}:{name}", f'Even geduld: voor "{name}" over {(f"{window / 60:g} minuten" if window >= 120 else f"{window:g} seconden")} zijn nog te weinig metingen. Dit loopt vanzelf goed zodra er genoeg zijn (minstens de helft van die tijd).', n.line)
            return UNKNOWN
        vals = [p[1] for p in pts]
        if n.fn == "gem":
            return sum(vals) / len(vals)
        if n.fn == "min":
            return min(vals)
        if n.fn == "max":
            return max(vals)
        return vals[-1] - vals[0]     # verschil

    def _since(self, n: Call) -> Any:
        arg = n.args[0]
        if type(arg) is Name and arg.name in EVENT_NAMES:
            t0 = self.event_times.get(arg.name)
        else:
            t0 = self.since.get(id(n))
        if t0 is None:
            self.warn(f"sinds:{n.line}:{n.col}", "tijd_sinds is nog onbekend: dat is nog niet gebeurd sinds dit script loopt.", n.line)
            return UNKNOWN
        return max(0.0, self.now - t0)

    # ---- text ---------------------------------------------------------------------------------------------------
    def render(self, tpl: Template) -> str:
        out: list[str] = []
        for p in tpl.parts:
            out.append(p if isinstance(p, str) else value_text(self.ev(p)))
        text = "".join(out)
        if len(text) > L.TEXT_OUTPUT_MAX:
            text = text[:L.TEXT_OUTPUT_MAX] + "…"
        return text

    # ---- events -------------------------------------------------------------------------------------------------
    def event_trip(self, which: str, now: float) -> None:
        self.event_times["start_rit" if which == "start" else "einde_rit"] = now
        for ts in self.triggers:
            n = ts.node
            if type(n) is OnTrip and n.which == which:
                ts.queue.append(({}, f"bij {which} rit"))

    def event_dtc(self, code: str, new: bool, now: float) -> None:
        self.event_times["foutcode_gezien"] = now
        for ts in self.triggers:
            n = ts.node
            if type(n) is OnDtc and (code in n.codes or (n.new and new)):
                ts.queue.append(({DTC_LOCAL: code}, f"bij foutcode {code}"))

    def _queue(self, ts: _Trigger, local: dict, label: str) -> None:
        ts.queue.append((local, label))

    def event_frame(self, arb: int, bus: int, data: bytes, now: float) -> None:
        self.frame_seen[arb] = now
        for ts in self.triggers:
            n = ts.node
            if type(n) is OnFrame and n.ident == arb and (n.bus is None or n.bus == bus):
                self._queue(ts, {"data": tuple(float(b) for b in data), "lengte": float(len(data)), "bericht": float(arb),
                                 "busnummer": float(bus)}, f"bij bericht 0x{arb:X}")

    def event_link(self, which: str) -> None:
        for ts in self.triggers:
            if type(ts.node) is OnLink and ts.node.which == which:
                self._queue(ts, {}, f"bij {which}")

    def event_key(self, key: str) -> None:
        for ts in self.triggers:
            if type(ts.node) is OnKey and ts.node.key == key:
                self._queue(ts, {}, f'bij toets "{key}"')

    def event_outside(self, name: str, value: Any) -> None:
        for ts in self.triggers:
            if type(ts.node) is OnOutside and ts.node.name == name:
                self._queue(ts, {"waarde": value}, f'bij signaal van buiten "{name}"')

    def event_control(self, kind: str, name: str, value: Any) -> None:
        if kind != "knop":
            self.tiles[f"{kind}:{name}"] = value
        for ts in self.triggers:
            n = ts.node
            if type(n) is OnControl and n.kind == kind and n.name == name:
                self._queue(ts, {} if kind == "knop" else {"waarde": value}, f'bij {kind} "{name}"')

    def _watch_events(self, now: float) -> None:
        """Triggers that the runtime notices by itself: a changed value, the engine, the clock, a timer."""
        expired = {name for name, at in self.timers.items() if now >= at}
        for name in expired:
            del self.timers[name]
        for ts in self.triggers:
            n = ts.node
            t = type(n)
            if t is OnChange:
                v = self._signal(n.signal, n.line) if n.signal not in self.script.variables else self.vars.get(n.signal, UNKNOWN)
                if v is UNKNOWN:
                    continue
                if id(ts) in self._seen and self._seen[id(ts)] != v:
                    self._queue(ts, {"waarde": v, "vorige": self._seen[id(ts)]}, f"bij verandering {n.signal}")
                self._seen[id(ts)] = v
            elif t is OnEngine:
                sig = self.view.signal("toerental")
                if sig is None or not isinstance(sig.value, (int, float)) or now - sig.t > self.script.stale_after:
                    continue
                if sig.value >= ENGINE_RUNNING_RPM:
                    state = "start"
                elif sig.value <= ENGINE_STOPPED_RPM:
                    state = "stop"
                else:
                    continue
                if self._seen.get(id(ts), state) != state and state == n.which:
                    self._queue(ts, {}, f"bij motor {state}")
                self._seen[id(ts)] = state
            elif t is OnTime:
                lt = time.localtime(now)
                day = (lt.tm_year, lt.tm_yday)
                if (lt.tm_hour, lt.tm_min) == (n.hour, n.minute) and self._seen.get(id(ts)) != day:
                    self._seen[id(ts)] = day
                    self._queue(ts, {}, f"bij tijd {n.hour:02d}:{n.minute:02d}")
            elif t is OnTimer and n.name in expired:
                self._queue(ts, {}, f"bij timer {n.name}")

    # ---- tick ---------------------------------------------------------------------------------------------------
    def tick(self, now: float) -> None:
        if self.fault:
            return
        self.now = now
        self.steps = L.STEP_BUDGET_TICK
        try:
            self._tick(now)
        except ScriptLimit as e:
            self._set_fault(str(e))
        except Exception as e:  # noqa: BLE001 - isolation: one script's bug must not stop other scripts
            log.exception("Script %r faalde", self.label)
            self._set_fault(f"Interne fout in dit script ({type(e).__name__}).")

    def _tick(self, now: float) -> None:
        if self.paused is not None:
            return
        self._update_since(now)
        self._watch_events(now)
        for ts in self.triggers:
            n = ts.node
            t = type(n)
            if t is When:
                self._tick_when(ts, n, now)
            elif t is While:
                self._tick_while(ts, n, now)
            elif t is Every:
                self._tick_every(ts, n, now)
            elif t is TestBlock:
                if not self.test_started:
                    self.test_started = True
                    self._start(ts, n.body, now, f'test "{n.name}"', {})
            elif ts.queue and ts.run is None:
                local, label = ts.queue.popleft()
                self._start(ts, n.body, now, label, local)
        self._advance_all(now)

    def _advance_all(self, now: float) -> None:
        for ts in self.triggers:
            if ts.run is not None:
                self._advance(ts.run, now)
                if self.paused is not None:
                    return

    def resume(self) -> None:
        """Continue after a breakpoint, inside the same moment (debugger)."""
        self.paused = None
        self.steps = L.STEP_BUDGET_TICK
        try:
            self._advance_all(self.now)
        except ScriptLimit as e:
            self._set_fault(str(e))
        except Exception as e:  # noqa: BLE001 - isolation, as in tick
            log.exception("Script %r faalde", self.label)
            self._set_fault(f"Interne fout in dit script ({type(e).__name__}).")

    def debug_state(self) -> dict:
        """Variables as the script sees them right now, the running block's locals on top."""
        out = {k: value_text(v) for k, v in self.vars.items()}
        for ts in self.triggers:
            if ts.run is not None:
                out.update({k: value_text(v) for k, v in ts.run.locals.items()})
        return out

    def _update_since(self, now: float) -> None:
        for call in self.since_calls:
            arg = call.args[0]
            if type(arg) is Name and arg.name in EVENT_NAMES:
                continue
            if self._truth(self.ev(arg), call.line) is True:
                self.since[id(call)] = now

    def _cond(self, n: Node, line: int) -> bool | None:
        return self._truth(self.ev(n), line)

    def _tick_when(self, ts: _Trigger, n: When, now: float) -> None:
        v = self._cond(n.cond, n.line)
        if v is None:
            ts.hold_since = None
            return
        if ts.applied is None:
            ts.applied = v           # first known value: needs a real transition before anything fires
            ts.hold_since = None
            return
        if v == ts.applied:
            ts.hold_since = None
            return
        if v and n.hold:
            if ts.hold_since is None:
                ts.hold_since = now
            if now - ts.hold_since < n.hold:
                return
        if not v and not n.orelse:
            ts.applied = False
            ts.hold_since = None
            return
        if ts.run is not None:
            return                   # one run per trigger at a time; the transition stays pending
        cooldown = self.script.cooldown if n.cooldown is None else n.cooldown
        if now - ts.last_fire < cooldown:
            return
        ts.applied = v
        ts.hold_since = None
        self._start(ts, n.body if v else n.orelse, now, "als" if v else "anders", {})

    def _tick_while(self, ts: _Trigger, n: While, now: float) -> None:
        v = self._cond(n.cond, n.line)
        if v is not True:
            ts.hold_since = None
            return
        if n.hold:
            if ts.hold_since is None:
                ts.hold_since = now
            if now - ts.hold_since < n.hold:
                return
        if ts.run is not None:
            return
        if now - ts.last_fire < max(n.every, n.cooldown or 0.0):
            return
        self._start(ts, n.body, now, "zolang", {})

    def _tick_every(self, ts: _Trigger, n: Every, now: float) -> None:
        if ts.next_at is None:
            ts.next_at = now + n.every
            return
        if now < ts.next_at or ts.run is not None:
            return
        ts.next_at = now + n.every
        self._start(ts, n.body, now, "elke", {})

    def _start(self, ts: _Trigger, body: tuple[Node, ...], now: float, label: str, local: dict) -> None:
        ts.last_fire = now
        self.fired_count += 1
        run = _Run(ts, None, now, ts.node.line, local)  # type: ignore[arg-type]
        run.gen = self._exec(body, run)
        ts.run = run
        self.port.fired(self, label, ts.node.line, now)

    def _end(self, run: _Run, reason: str, now: float) -> None:
        run.gen.close()
        run.trigger.run = None
        self.port.run_ended(self, reason, run.line, now)

    def _advance(self, run: _Run, now: float) -> None:
        self.locals = run.locals
        try:
            self._advance_inner(run, now)
        finally:
            self.locals = {}

    def _advance_inner(self, run: _Run, now: float) -> None:
        while True:
            if run.pending is not None:
                if not run.pending.done:
                    return
                p, run.pending = run.pending, None
                if run.pending_var:
                    self.assign(run.pending_var, self._from_car(p.value) if p.ok and p.value is not None else UNKNOWN)
                    run.pending_var = ""
                if not p.ok and p.abort:
                    self._end(run, p.note or "actie mislukt", now)
                    return
            if run.resume_at is not None:
                if now < run.resume_at:
                    return
                run.resume_at = None
            if run.until is not None:
                cond, deadline, line = run.until
                if self._cond(cond, line) is True:
                    run.until = None
                elif now >= deadline:
                    run.until = None
                    self.warn(f"wacht:{line}", "De voorwaarde van 'wacht tot' werd niet op tijd waar; dit blok stopt hier.", line)
                    self._end(run, "wacht tot verlopen", now)
                    return
                else:
                    return
            if run.awaiting is not None:
                node, since = run.awaiting
                ok = (self.frame_seen.get(node.frame, -1.0) >= since if node.frame is not None
                      else self._cond(node.cond, node.line) is True)
                if not ok and now - since < node.timeout:
                    return
                run.awaiting = None
                self._expected(node, ok, now - since)
            if now - run.started > L.MAX_RUN_SECONDS:
                self.warn(f"lang:{run.line}", "Dit blok liep te lang en is gestopt.", run.line)
                self._end(run, "te lang", now)
                return
            try:
                eff = next(run.gen)
            except StopIteration:
                self._end(run, "klaar", now)
                return
            if type(eff) is Sleep:
                if eff.seconds > 0:
                    run.resume_at = now + eff.seconds
                    return
            elif type(eff) is Until:
                run.until = (eff.cond, now + eff.timeout, eff.line)
            elif type(eff) is Await:
                run.awaiting = (eff.node, now)
                if eff.node.frame is not None:                   # only frames from now on count
                    self.frame_seen.pop(eff.node.frame, None)
            elif type(eff) is Step:
                if self.stepping or eff.line in (self.breakpoints or ()):
                    self.paused = eff.line
                    return
            else:
                self._act(run, eff, now)

    def _act(self, run: _Run, act: Act, now: float) -> None:
        if act.kind in RATED and not self.rate.allow(now, self.script.max_per_minute):
            self.warn("limiet", f"Dit script doet meer dan {self.script.max_per_minute} dingen per minuut; de rest wordt overgeslagen.", act.line)
            self._drop(run, act, "limiet per minuut", now)
            return
        if act.kind in BUDGETED and not self.budget.allow(now, self.budget_limit):
            self.warn("limiet-doe", f"Alle scripts samen doen meer dan {self.budget_limit} acties per minuut; deze actie is overgeslagen.", act.line)
            self._drop(run, act, "limiet alle scripts", now)
            return
        run.pending_var = act.var
        run.pending = self.port.perform(self, act, now)

    def _drop(self, run: _Run, act: Act, why: str, now: float) -> None:
        self.port.dropped(self, act, why, now)
        if act.var:
            self.assign(act.var, UNKNOWN)
        if act.kind in BUDGETED:
            p = Pending()
            p.finish(False, why, abort=True)
            run.pending = p

    def _from_car(self, v: Any) -> Any:
        if isinstance(v, (list, tuple, bytes)):
            return tuple(float(x) if isinstance(x, (int, float)) else str(x) for x in v)[:L.MAX_LIST]
        return self._normalize(v, "antwoord", 0)

    def _expected(self, node: Expect, ok: bool, after: float) -> None:
        if len(self.test_results) < L.MAX_TEST_RESULTS:
            what = node.label or (f"bericht 0x{node.frame:X}" if node.frame is not None else f"regel {node.line}")
            self.test_results.append({"line": node.line, "what": what, "ok": ok, "after_s": round(after, 2),
                                      "within_s": node.timeout})

    def _exec(self, block: tuple[Node, ...], run: _Run):
        for s in block:
            run.statements += 1
            if run.statements > L.MAX_RUN_STATEMENTS:
                raise ScriptLimit("Dit blok voerde te veel opdrachten uit en is gestopt.")
            t = type(s)
            if self.breakpoints is not None:
                yield Step(s.line)
            if t is If:
                v = self._cond(s.cond, s.line)
                if v is not None:
                    yield from self._exec(s.then if v else s.orelse, run)
            elif t is SetVar:
                self.assign(s.name, self.ev(s.value))
            elif t is Repeat:
                for i in range(self._count(s)):
                    if s.var:
                        run.locals[s.var] = float(i)
                    yield from self._exec(s.body, run)
            elif t is CallStmt:
                frame = self._frame(s.fn, s.args, s.line)
                if frame is not None:
                    outer = run.locals
                    run.locals = self.locals = frame
                    try:
                        yield from self._exec(self.script.functions[s.fn].body, run)
                    except _Return:
                        pass
                    finally:
                        run.locals = self.locals = outer
            elif t is Return:
                raise _Return(self.ev(s.value))
            elif t is ReadCar:
                if s.what == "uds":
                    req = self.ev(s.data)
                    if req is UNKNOWN:
                        self.assign(s.var, UNKNOWN)
                    else:
                        yield Act("lees_uds", (s.tx, s.rx, req), s.line, s.var)
                elif s.what == "obd":
                    yield Act("lees_obd", s.name, s.line, s.var)
                else:
                    yield Act("lees_foutcodes", "", s.line, s.var)
            elif t is SendFrame:
                ident, data = self.ev(s.ident), self.ev(s.data)
                if ident is UNKNOWN or data is UNKNOWN:
                    self.warn(f"stuur:{s.line}", "Niet verstuurd: het nummer of de inhoud is onbekend.", s.line)
                else:
                    yield Act("stuur", (ident, data, s.bus, s.extended, s.answer), s.line)
            elif t is StartTimer:
                if s.name in self.timers or len(self.timers) < L.MAX_TIMERS:
                    self.timers[s.name] = self.now + s.seconds
            elif t is StopTimer:
                self.timers.pop(s.name, None)
            elif t is WriteCsv:
                yield Act("csv", (s.file, tuple(self.ev(x) for x in s.values)), s.line)
            elif t is Publish:
                val = self.ev(s.value)
                if val is not UNKNOWN:
                    yield Act("publiceer", (s.name, val, s.unit), s.line)
            elif t is Say:
                yield Act("zeg", self.render(s.text), s.line)
            elif t is Expect:
                yield Await(s)
            elif t is WaitFor:
                yield Sleep(s.seconds)
            elif t is WaitUntil:
                yield Until(s.cond, s.timeout, s.line)
            elif t is Do:
                yield Act("doe", s.action, s.line)
            elif t is Notify:
                yield Act("melding", (s.level, self.render(s.text), s.to), s.line)
            elif t is LogLine:
                yield Act("log", self.render(s.text), s.line)
            elif t is Mark:
                yield Act("markeer", self.render(s.text), s.line)
            elif t is RecStart:
                yield Act("start_opname", self.render(s.note) if s.note is not None else "", s.line)
            elif t is RecStop:
                yield Act("stop_opname", "", s.line)
            elif t is ReadPid:
                yield Act("lees", s.pid if s.pid is not None else s.name, s.line)

    # ---- lifecycle ----------------------------------------------------------------------------------------------
    def _set_fault(self, msg: str) -> None:
        self.fault = msg
        self.halt()
        self.port.warning(self, msg, 0, self.now)

    def halt(self) -> None:
        self.paused = None
        for ts in self.triggers:
            run = ts.run
            ts.run = None
            if run is not None:
                if run.pending is not None and run.pending.cancel is not None:
                    run.pending.cancel()
                run.gen.close()

    def reset_edges(self) -> None:
        self.timers.clear()
        self._seen.clear()
        for ts in self.triggers:
            ts.applied = None
            ts.hold_since = None
            ts.next_at = None
            ts.queue.clear()

    def running_runs(self) -> int:
        return sum(1 for ts in self.triggers if ts.run is not None)
