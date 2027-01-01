"""Syntax tree. Plain data; nothing here runs anything."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Union


@dataclass(frozen=True, slots=True)
class Node:
    line: int
    col: int
    depth: int = field(default=1, kw_only=True)


# ---- expressions -----------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Num(Node):
    value: float
    is_duration: bool = False


@dataclass(frozen=True, slots=True)
class Str(Node):
    value: str


@dataclass(frozen=True, slots=True)
class Bool(Node):
    value: bool


@dataclass(frozen=True, slots=True)
class Name(Node):
    name: str


@dataclass(frozen=True, slots=True)
class Unary(Node):
    op: str          # "-" | "niet"
    operand: Node


@dataclass(frozen=True, slots=True)
class Binary(Node):
    op: str          # + - * / %
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Logic(Node):
    op: str          # "en" | "of"
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Compare(Node):
    op: str          # < <= > >= == !=
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Call(Node):
    fn: str
    args: tuple[Node, ...]
    window: float | None = None


@dataclass(frozen=True, slots=True)
class ListLit(Node):
    items: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Index(Node):
    base: Node
    index: Node


@dataclass(frozen=True, slots=True)
class UserCall(Node):
    fn: str
    args: tuple[Node, ...]


Expr = Union[Num, Str, Bool, Name, Unary, Binary, Logic, Compare, Call, ListLit, Index, UserCall]


@dataclass(frozen=True, slots=True)
class Template:
    parts: tuple[object, ...]    # str | Expr

    def exprs(self) -> Iterator[Node]:
        for p in self.parts:
            if not isinstance(p, str):
                yield p


# ---- statements ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Do(Node):
    action: str


@dataclass(frozen=True, slots=True)
class Notify(Node):
    level: str
    text: Template
    to: str = ""                    # a receiver the human set up (v9/program/notify.py); "" = only on this screen


@dataclass(frozen=True, slots=True)
class LogLine(Node):
    text: Template


@dataclass(frozen=True, slots=True)
class Mark(Node):
    text: Template


@dataclass(frozen=True, slots=True)
class ReadPid(Node):
    pid: int | None
    name: str | None


@dataclass(frozen=True, slots=True)
class RecStart(Node):
    note: Template | None


@dataclass(frozen=True, slots=True)
class RecStop(Node):
    pass


@dataclass(frozen=True, slots=True)
class WaitFor(Node):
    seconds: float


@dataclass(frozen=True, slots=True)
class WaitUntil(Node):
    cond: Node
    timeout: float


@dataclass(frozen=True, slots=True)
class SetVar(Node):
    name: str
    value: Node


@dataclass(frozen=True, slots=True)
class If(Node):
    cond: Node
    then: tuple[Node, ...]
    orelse: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Repeat(Node):
    count: Node
    var: str | None
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class CallStmt(Node):
    fn: str
    args: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Return(Node):
    value: Node


@dataclass(frozen=True, slots=True)
class ReadCar(Node):
    """`lees uds|obd|foutcodes ... als var`: a value from the car into a variable."""
    what: str                       # "uds" | "obd" | "foutcodes"
    var: str
    tx: int = 0
    rx: int | None = None
    data: Node | None = None        # uds: hex text or list of bytes
    name: str = ""                  # obd: signal name


@dataclass(frozen=True, slots=True)
class SendFrame(Node):
    ident: Node
    data: Node
    bus: int
    extended: bool
    answer: bool                    # `antwoord`: simulator only


@dataclass(frozen=True, slots=True)
class StartTimer(Node):
    name: str
    seconds: float


@dataclass(frozen=True, slots=True)
class StopTimer(Node):
    name: str


@dataclass(frozen=True, slots=True)
class WriteCsv(Node):
    file: str
    values: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Publish(Node):
    name: str
    value: Node
    unit: str


@dataclass(frozen=True, slots=True)
class Say(Node):
    text: Template


@dataclass(frozen=True, slots=True)
class Expect(Node):
    cond: Node | None
    frame: int | None
    timeout: float
    label: str


# ---- triggers --------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class When(Node):
    cond: Node
    hold: float
    cooldown: float | None
    body: tuple[Node, ...]
    orelse: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class While(Node):
    cond: Node
    every: float
    hold: float
    cooldown: float | None
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Every(Node):
    every: float
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnDtc(Node):
    codes: tuple[str, ...]
    new: bool
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnTrip(Node):
    which: str          # "start" | "einde"
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnFrame(Node):
    ident: int
    bus: int | None
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnChange(Node):
    signal: str
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnLink(Node):
    which: str          # "verbonden" | "verbroken"
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnEngine(Node):
    which: str          # "start" | "stop"
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnTime(Node):
    hour: int
    minute: int
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnKey(Node):
    key: str
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnOutside(Node):
    """`bij signaal van buiten "naam"`: a message from the user's own system. Such a script never reaches the car (Script.car_step)."""
    name: str
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnTimer(Node):
    name: str
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class OnControl(Node):
    kind: str           # "knop" | "schakelaar" | "schuif"
    name: str
    low: float
    high: float
    step: float
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class TestBlock(Node):
    name: str
    body: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class FuncDef(Node):
    name: str
    params: tuple[str, ...]
    body: tuple[Node, ...]
    locals: frozenset[str] = frozenset()
    source: str = ""                # the script it was taken from with `gebruik`


Trigger = Union[When, While, Every, OnDtc, OnTrip, OnFrame, OnChange, OnLink, OnEngine, OnTime, OnKey, OnOutside,
                OnTimer, OnControl, TestBlock]
_BODY_ONLY = (While, Every, OnDtc, OnTrip, OnFrame, OnChange, OnLink, OnEngine, OnTime, OnKey, OnOutside, OnTimer, OnControl,
              TestBlock, FuncDef)
EVENT_LOCALS = {OnDtc: ("foutcode",), OnFrame: ("data", "lengte", "bericht", "busnummer"),
                OnChange: ("waarde", "vorige"), OnControl: ("waarde",), OnOutside: ("waarde",)}


@dataclass(slots=True)
class Script:
    name: str | None
    triggers: list[Node]
    cooldown: float
    max_per_minute: int
    stale_after: float
    variables: frozenset[str]
    text: str = ""
    has_header: bool = False
    persisted: tuple[tuple[str, Node], ...] = ()                  # `onthoud naam = waarde`
    functions: dict[str, FuncDef] = field(default_factory=dict)
    libs: tuple[tuple[str, str], ...] = ()                        # (name, text) of every `gebruik "naam"`

    def blocks(self) -> list[Node]:
        """Triggers and functions: everything that owns statements."""
        return [*self.triggers, *self.functions.values()]

    def tests(self) -> list[str]:
        return [t.name for t in self.triggers if isinstance(t, TestBlock)]

    def sends_frames(self) -> bool:
        return any(isinstance(s, SendFrame) for s in iter_statements(self))

    def car_step(self) -> Node | None:
        """The first step that puts anything on the car's wires, a question included."""
        return next((s for s in iter_statements(self) if isinstance(s, (Do, SendFrame, ReadCar, ReadPid))), None)

    def outside_names(self) -> list[str]:
        return sorted({t.name for t in self.triggers if isinstance(t, OnOutside)})

    def script_values(self) -> set[str]:
        """Values of other scripts (`script.naam`) this one looks at, without the prefix."""
        names = {n.name for _, root in iter_exprs(self) for n in walk_expr(root) if isinstance(n, Name)}
        names |= {t.signal for t in self.triggers if isinstance(t, OnChange)}
        return {n.lower()[7:] for n in names if n.lower().startswith("script.")}

    def actions_used(self) -> list[str]:
        seen: list[str] = []
        for s in iter_statements(self):
            if isinstance(s, Do) and s.action not in seen:
                seen.append(s.action)
        return seen


# ---- walking (explicit, no reflection) -------------------------------------------------------------------------------
def walk_expr(root: Node) -> Iterator[Node]:
    stack = [root]
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, Unary):
            stack.append(n.operand)
        elif isinstance(n, (Binary, Logic, Compare)):
            stack.append(n.right)
            stack.append(n.left)
        elif isinstance(n, (Call, UserCall)):
            stack.extend(reversed(n.args))
        elif isinstance(n, ListLit):
            stack.extend(reversed(n.items))
        elif isinstance(n, Index):
            stack.append(n.index)
            stack.append(n.base)


def stmt_exprs(s: Node) -> Iterator[Node]:
    """Expressions directly owned by one statement (not those of nested statements)."""
    if isinstance(s, (Notify, LogLine, Mark, Say)):
        yield from s.text.exprs()
    elif isinstance(s, RecStart):
        if s.note is not None:
            yield from s.note.exprs()
    elif isinstance(s, WaitUntil):
        yield s.cond
    elif isinstance(s, SetVar):
        yield s.value
    elif isinstance(s, If):
        yield s.cond
    elif isinstance(s, Repeat):
        yield s.count
    elif isinstance(s, CallStmt):
        yield from s.args
    elif isinstance(s, (Return, Publish)):
        yield s.value
    elif isinstance(s, ReadCar):
        if s.data is not None:
            yield s.data
    elif isinstance(s, SendFrame):
        yield s.ident
        yield s.data
    elif isinstance(s, WriteCsv):
        yield from s.values
    elif isinstance(s, Expect):
        if s.cond is not None:
            yield s.cond


def trigger_bodies(t: Node) -> list[tuple[Node, ...]]:
    if isinstance(t, When):
        return [t.body, t.orelse]
    if isinstance(t, _BODY_ONLY):
        return [t.body]
    return []


def walk_block(block: tuple[Node, ...]) -> Iterator[Node]:
    stack = list(reversed(block))
    while stack:
        s = stack.pop()
        yield s
        if isinstance(s, If):
            stack.extend(reversed(s.orelse))
            stack.extend(reversed(s.then))
        elif isinstance(s, Repeat):
            stack.extend(reversed(s.body))


def iter_statements(script: Script) -> Iterator[Node]:
    for t in script.blocks():
        for body in trigger_bodies(t):
            yield from walk_block(body)


def trigger_cond(t: Node) -> Node | None:
    return t.cond if isinstance(t, (When, While)) else None


def iter_exprs(script: Script) -> Iterator[tuple[Node, Node]]:
    """(trigger or function, expression root) for every expression in the script."""
    for t in script.blocks():
        c = trigger_cond(t)
        if c is not None:
            yield t, c
        for body in trigger_bodies(t):
            for s in walk_block(body):
                for e in stmt_exprs(s):
                    yield t, e
