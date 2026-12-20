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


Expr = Union[Num, Str, Bool, Name, Unary, Binary, Logic, Compare, Call]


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


Trigger = Union[When, While, Every, OnDtc, OnTrip]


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
        elif isinstance(n, Call):
            stack.extend(reversed(n.args))


def stmt_exprs(s: Node) -> Iterator[Node]:
    """Expressions directly owned by one statement (not those of nested statements)."""
    if isinstance(s, (Notify, LogLine, Mark)):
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


def trigger_bodies(t: Node) -> list[tuple[Node, ...]]:
    if isinstance(t, When):
        return [t.body, t.orelse]
    if isinstance(t, (While, Every, OnDtc, OnTrip)):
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


def iter_statements(script: Script) -> Iterator[Node]:
    for t in script.triggers:
        for body in trigger_bodies(t):
            yield from walk_block(body)


def trigger_cond(t: Node) -> Node | None:
    return t.cond if isinstance(t, (When, While)) else None


def iter_exprs(script: Script) -> Iterator[tuple[Node, Node]]:
    """(trigger, expression root) for every expression in the script."""
    for t in script.triggers:
        c = trigger_cond(t)
        if c is not None:
            yield t, c
        for body in trigger_bodies(t):
            for s in walk_block(body):
                for e in stmt_exprs(s):
                    yield t, e
