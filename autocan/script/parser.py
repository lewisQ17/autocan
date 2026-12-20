"""Recursive-descent parser for the Dutch script language. Grammar: see README text in __init__.py docstring.

Every failure is a Diagnostic with line + column; the parser recovers per line so one run reports several problems.
"""
from __future__ import annotations

import math
import re

from . import limits as L
from .errors import Diagnostic, ScriptError
from .lexer import Token, scan_line, tokenize
from .names import (DOTTED_PREFIXES, DTC_LOCAL, EVENT_NAMES, FUNCTIONS, did_you_mean, resolve_pid, signal_names,
                    statement_words, trigger_words)
from .nodes import (Binary, Bool, Call, Compare, Do, Every, If, LogLine, Logic, Mark, Name, Node, Notify, Num, OnDtc,
                    OnTrip, ReadPid, RecStart, RecStop, Script, SetVar, Str, Template, Unary, WaitFor, WaitUntil, When,
                    While, iter_exprs, iter_statements, walk_expr)

_DTC = re.compile(r"[PCBUpcbu][0-9A-Fa-f]{4}")
_ACTION = re.compile(r"[A-Za-z0-9_ \-]{1,64}")
_LEVELS = {"info": "info", "ok": "ok", "waarschuwing": "warn", "alarm": "error"}
_CMP = {"<": "<", "<=": "<=", ">": ">", ">=": ">=", "==": "==", "=": "==", "!=": "!=", "<>": "!="}
_STMT_KW = frozenset({"doe", "melding", "log", "lees", "vraag", "start", "stop", "markeer", "wacht", "zet", "als"})


class _Abort(Exception):
    """Current line failed; the Diagnostic is already recorded."""


def duration_text(seconds: float) -> str:
    if seconds >= 3600:
        return f"{seconds / 3600:g} u"
    if seconds >= 60:
        return f"{seconds / 60:g} m"
    return f"{seconds:g} s"


class Parser:
    def __init__(self, toks: list[Token], errors: list[Diagnostic], counter: list[int] | None = None):
        self.toks = toks
        self.i = 0
        self.errors = errors
        self.expr_depth = 0
        self.block_depth = 0
        self.nodes = counter if counter is not None else [0]
        self.stmt_count = 0
        self.variables: set[str] = set()

    # ---- tokens -------------------------------------------------------------------------------------------------
    def peek(self) -> Token:
        return self.toks[self.i]

    def next(self) -> Token:
        t = self.toks[self.i]
        if t.kind != "eof":
            self.i += 1
        return t

    def at_kw(self, *words: str) -> bool:
        t = self.peek()
        return t.kind == "kw" and t.value in words

    def at_op(self, *ops: str) -> bool:
        t = self.peek()
        return t.kind == "op" and t.value in ops

    def at_word(self, *words: str) -> bool:
        t = self.peek()
        return t.kind == "name" and str(t.value).lower() in words

    def error(self, t: Token, msg: str, suggestions: tuple[str, ...] = ()) -> None:
        if len(self.errors) < L.MAX_ERRORS:
            self.errors.append(Diagnostic(t.line, t.col, msg, suggestions))

    def fail(self, t: Token, msg: str, suggestions: tuple[str, ...] = ()) -> _Abort:
        self.error(t, msg, suggestions)
        return _Abort()

    # ---- recovery -----------------------------------------------------------------------------------------------
    def sync_line(self) -> None:
        """Skip to the next line; also skips a block that belonged to the broken line."""
        while self.peek().kind not in ("newline", "eof"):
            self.i += 1
        if self.peek().kind == "newline":
            self.i += 1
        if self.peek().kind == "indent":
            depth = 0
            while self.peek().kind != "eof":
                k = self.next().kind
                if k == "indent":
                    depth += 1
                elif k == "dedent":
                    depth -= 1
                    if depth == 0:
                        break

    def end_line(self) -> None:
        t = self.peek()
        if t.kind == "newline":
            self.i += 1
        elif t.kind == "eof":
            pass
        elif t.value == ",":
            raise self.fail(t, 'Onverwachte komma. Een kommagetal schrijf je met een punt, bijvoorbeeld 12.5.')
        elif t.kind == "op" and t.value == ")":
            raise self.fail(t, "Er staat een haakje te veel.")
        else:
            raise self.fail(t, f"Ik verwachtte hier het einde van de regel, maar vond {t.show()}.")

    def end_header(self) -> None:
        if self.at_op(":"):
            self.i += 1
        self.end_line()

    # ---- script -------------------------------------------------------------------------------------------------
    def script(self, text: str) -> Script:
        name = None
        has_header = False
        cooldown = L.DEFAULT_COOLDOWN
        per_min = L.DEFAULT_PER_MINUTE
        stale = 3.0
        triggers: list[Node] = []
        first = True
        while self.peek().kind != "eof":
            try:
                t = self.peek()
                if t.kind == "kw" and t.value == "script":
                    if not first:
                        raise self.fail(t, "De regel 'script \"naam\"' moet helemaal bovenaan staan.")
                    self.next()
                    s = self.peek()
                    if s.kind != "string":
                        raise self.fail(s, 'Na "script" hoort een naam tussen aanhalingstekens, bijvoorbeeld: script "Mijn script"')
                    self.next()
                    name = str(s.value).strip() or None
                    has_header = True
                    self.end_line()
                elif t.kind == "kw" and t.value == "cooldown":
                    self.next()
                    cooldown = self.duration_in("cooldown", L.MIN_COOLDOWN, L.MAX_COOLDOWN)
                    self.end_line()
                elif t.kind == "kw" and t.value == "verouderd":
                    self.next()
                    self.expect_word("na")
                    stale = self.duration_in("verouderd na", L.MIN_STALE, L.MAX_STALE)
                    self.end_line()
                elif t.kind == "name" and str(t.value).lower() == "max":
                    self.next()
                    self.expect_word("per")
                    self.expect_word("minuut")
                    n = self.peek()
                    if n.kind != "number" or n.value != int(n.value) or not 1 <= n.value <= L.MAX_PER_MINUTE:
                        raise self.fail(n, f"Na 'max per minuut' hoort een heel getal van 1 tot en met {L.MAX_PER_MINUTE}.")
                    self.next()
                    per_min = int(n.value)
                    self.end_line()
                elif t.kind == "indent":
                    raise self.fail(t, "Deze regel springt in, maar er staat geen als/zolang/elke/bij boven.")
                elif t.kind == "dedent" or t.kind == "newline":
                    self.next()
                    continue
                else:
                    if len(triggers) >= L.MAX_TRIGGERS:
                        raise self.fail(t, f"Te veel regels met als/zolang/elke/bij (maximum {L.MAX_TRIGGERS}).")
                    triggers.append(self.trigger())
                first = False
            except _Abort:
                first = False
                self.sync_line()
        if not triggers and not self.errors:
            self.errors.append(Diagnostic(1, 1, 'Dit script doet niets: er staat geen regel met "als", "zolang", "elke" of "bij" in.'))
        return Script(name, triggers, cooldown, per_min, stale, frozenset(self.variables), text, has_header)

    def expect_word(self, word: str) -> None:
        t = self.peek()
        if t.kind == "name" and str(t.value).lower() == word:
            self.next()
            return
        raise self.fail(t, f'Hier hoort het woord "{word}".')

    def duration_in(self, what: str, low: float, high: float) -> float:
        t = self.peek()
        if t.kind != "duration":
            raise self.fail(t, f"Na {what} hoort een tijd, bijvoorbeeld 5s, 2m of 1u.")
        self.next()
        if not low <= t.value <= high:
            raise self.fail(t, f"{what.capitalize()} moet tussen {duration_text(low)} en {duration_text(high)} liggen.")
        return float(t.value)

    def options(self, allow_hold: bool = True) -> tuple[float, float | None]:
        hold = 0.0
        cooldown = None
        while self.at_kw("gedurende", "cooldown"):
            t = self.next()
            if t.value == "gedurende":
                if not allow_hold:
                    raise self.fail(t, '"gedurende" kan hier niet.')
                hold = self.duration_in("gedurende", 0.1, L.MAX_HOLD)
            else:
                cooldown = self.duration_in("cooldown", L.MIN_COOLDOWN, L.MAX_COOLDOWN)
        return hold, cooldown

    # ---- triggers -----------------------------------------------------------------------------------------------
    def trigger(self) -> Node:
        t = self.peek()
        if t.kind == "kw" and t.value == "als":
            self.next()
            cond = self.expr()
            hold, cd = self.options()
            self.end_header()
            body = self.block("als")
            orelse: tuple[Node, ...] = ()
            if self.at_kw("anders"):
                self.next()
                self.end_header()
                orelse = self.block("anders")
            return When(t.line, t.col, cond, hold, cd, body, orelse)
        if t.kind == "kw" and t.value == "zolang":
            self.next()
            cond = self.expr()
            if not self.at_kw("elke"):
                raise self.fail(self.peek(), 'Na de voorwaarde van "zolang" hoort "elke" met een tijd, bijvoorbeeld: zolang x > 3 elke 2s')
            self.next()
            every = self.duration_in("elke", L.MIN_INTERVAL, L.MAX_INTERVAL)
            hold, cd = self.options()
            self.end_header()
            return While(t.line, t.col, cond, every, hold, cd, self.block("zolang"))
        if t.kind == "kw" and t.value == "elke":
            self.next()
            every = self.duration_in("elke", L.MIN_INTERVAL, L.MAX_INTERVAL)
            self.end_header()
            return Every(t.line, t.col, every, self.block("elke"))
        if t.kind == "kw" and t.value == "bij":
            return self.bij()
        if t.kind == "kw" and t.value == "anders":
            raise self.fail(t, '"anders" hoort direct na het blok van een "als" te staan, even ver ingesprongen als die "als".')
        if t.kind == "kw" and t.value in _STMT_KW:
            raise self.fail(t, f'"{t.value}" moet onder een regel met als, zolang, elke of bij staan, en moet inspringen.')
        if t.kind == "name":
            hint, found = did_you_mean(str(t.value).lower(), trigger_words())
            raise self.fail(t, f'Ik ken de regel "{t.raw}" niet.{hint}', found)
        raise self.fail(t, f'Een regel begint hier met als, zolang, elke of bij. Ik vond {t.show()}.')

    def bij(self) -> Node:
        t = self.next()
        w = self.peek()
        if w.kind == "name" and str(w.value).lower() == "foutcode":
            self.next()
            new = False
            codes: list[str] = []
            while True:
                c = self.peek()
                if c.kind == "name" and str(c.value).lower() == "nieuw":
                    self.next()
                    new = True
                elif c.kind == "name" and _DTC.fullmatch(str(c.value)):
                    self.next()
                    codes.append(str(c.value).upper())
                else:
                    raise self.fail(c, 'Na "bij foutcode" hoort "nieuw" of een code zoals P0420.')
                if self.at_op(",", "|"):
                    self.next()
                    continue
                break
            self.end_header()
            return OnDtc(t.line, t.col, tuple(codes), new, self.block("bij foutcode"))
        if (w.kind == "kw" and w.value == "start") or (w.kind == "name" and str(w.value).lower() == "einde"):
            self.next()
            which = "start" if w.kind == "kw" else "einde"
            self.expect_word("rit")
            self.end_header()
            return OnTrip(t.line, t.col, which, self.block(f"bij {which} rit"))
        raise self.fail(w, 'Na "bij" hoort "foutcode", "start rit" of "einde rit".')

    def block(self, what: str) -> tuple[Node, ...]:
        t = self.peek()
        if t.kind != "indent":
            raise self.fail(t, f'Onder "{what}" moet minstens één ingesprongen regel staan.')
        self.next()
        self.block_depth += 1
        if self.block_depth > L.MAX_BLOCK_DEPTH:
            self.block_depth -= 1
            raise self.fail(t, f"Te veel blokken in elkaar (maximum {L.MAX_BLOCK_DEPTH}).")
        out: list[Node] = []
        try:
            while True:
                n = self.peek()
                if n.kind == "dedent":
                    self.next()
                    break
                if n.kind == "eof":
                    break
                try:
                    out.append(self.statement())
                except _Abort:
                    self.sync_line()
        finally:
            self.block_depth -= 1
        if not out and not self.errors:
            raise self.fail(t, f'Onder "{what}" staat niets dat ik kan uitvoeren.')
        return tuple(out)

    # ---- statements ---------------------------------------------------------------------------------------------
    def statement(self) -> Node:
        t = self.peek()
        self.stmt_count += 1
        if self.stmt_count > L.MAX_STATEMENTS:
            raise self.fail(t, f"Te veel opdrachten (maximum {L.MAX_STATEMENTS}).")
        if t.kind == "kw":
            handler = _STATEMENTS.get(str(t.value))
            if handler is not None:
                self.next()
                return handler(self, t)
            if t.value == "anders":
                raise self.fail(t, '"anders" zonder bijhorende "als" op dezelfde hoogte.')
            raise self.fail(t, f'"{t.raw}" kan niet aan het begin van een opdracht staan.')
        if t.kind == "name":
            hint, found = did_you_mean(str(t.value).lower(), statement_words())
            raise self.fail(t, f'Opdracht "{t.raw}" ken ik niet.{hint}', found)
        if t.kind == "indent":
            raise self.fail(t, "Deze regel springt verder in dan de regel erboven.")
        raise self.fail(t, f"Hier hoort een opdracht, ik vond {t.show()}.")

    def s_if(self, t: Token) -> Node:
        cond = self.expr()
        self.end_header()
        then = self.block("als")
        orelse: tuple[Node, ...] = ()
        if self.at_kw("anders"):
            self.next()
            self.end_header()
            orelse = self.block("anders")
        return If(t.line, t.col, cond, then, orelse)

    def s_do(self, t: Token) -> Node:
        a = self.peek()
        if a.kind == "string":
            self.next()
            name = str(a.value)
            if not _ACTION.fullmatch(name):
                raise self.fail(a, "Een actienaam bevat alleen letters, cijfers, spaties, - en _.")
        elif a.kind == "name":
            self.next()
            name = str(a.value)
            if "." in name:
                raise self.fail(a, "Een actienaam mag geen punt bevatten. Gebruik de naam uit Ontdekken (knop 'Dit was ik').")
        else:
            raise self.fail(a, 'Na "doe" hoort de naam van een geleerde actie, bijvoorbeeld: doe spiegels_omlaag')
        self.end_line()
        return Do(t.line, t.col, name)

    def s_notify(self, t: Token) -> Node:
        level = "info"
        n = self.peek()
        if n.kind == "name" and str(n.value).lower() in _LEVELS:
            self.next()
            level = _LEVELS[str(n.value).lower()]
        s = self.peek()
        if s.kind != "string":
            raise self.fail(s, f'Na "melding" hoort tekst tussen aanhalingstekens, bijvoorbeeld: melding "Te heet"')
        self.next()
        tpl = self.template(s)
        self.end_line()
        return Notify(t.line, t.col, level, tpl)

    def s_log(self, t: Token) -> Node:
        tpl = self.expect_text("log")
        self.end_line()
        return LogLine(t.line, t.col, tpl)

    def s_mark(self, t: Token) -> Node:
        tpl = self.expect_text("markeer")
        self.end_line()
        return Mark(t.line, t.col, tpl)

    def expect_text(self, what: str) -> Template:
        s = self.peek()
        if s.kind != "string":
            raise self.fail(s, f'Na "{what}" hoort tekst tussen aanhalingstekens.')
        self.next()
        return self.template(s)

    def s_read(self, t: Token) -> Node:
        a = self.peek()
        if a.kind == "number":
            self.next()
            if a.value != int(a.value) or not 0 <= a.value <= 0xC8:
                raise self.fail(a, "PID-nummer moet tussen 0 en 0xC8 liggen.")
            self.end_line()
            return ReadPid(t.line, t.col, int(a.value), None)
        if a.kind == "name":
            self.next()
            self.end_line()
            return ReadPid(t.line, t.col, None, str(a.value))
        raise self.fail(a, f'Na "{t.value}" hoort een signaal of PID-nummer, bijvoorbeeld: {t.value} toerental')

    def s_start(self, t: Token) -> Node:
        self.expect_word("opname")
        note = None
        if self.peek().kind == "string":
            note = self.template(self.next())
        self.end_line()
        return RecStart(t.line, t.col, note)

    def s_stop(self, t: Token) -> Node:
        self.expect_word("opname")
        self.end_line()
        return RecStop(t.line, t.col)

    def s_wait(self, t: Token) -> Node:
        if self.at_word("tot"):
            self.next()
            cond = self.expr()
            timeout = L.DEFAULT_UNTIL_TIMEOUT
            if self.at_word("max"):
                self.next()
                timeout = self.duration_in("max", 0.1, L.MAX_WAIT)
            self.end_line()
            return WaitUntil(t.line, t.col, cond, timeout)
        secs = self.duration_in("wacht", 0.0, L.MAX_WAIT)
        self.end_line()
        return WaitFor(t.line, t.col, secs)

    def s_set(self, t: Token) -> Node:
        n = self.peek()
        if n.kind == "kw":
            raise self.fail(n, f'"{n.raw}" is een vast woord en kan geen naam zijn.')
        if n.kind != "name" or "." in str(n.value):
            raise self.fail(n, 'Na "zet" hoort de naam van een variabele, bijvoorbeeld: zet teller = 0')
        self.next()
        if self.at_op("=", "=="):
            self.next()
        elif self.at_word("op"):
            self.next()
        else:
            raise self.fail(self.peek(), 'Schrijf: zet naam = waarde')
        value = self.expr()
        self.end_line()
        name = str(n.value)
        if name not in self.variables and len(self.variables) >= L.MAX_VARIABLES:
            raise self.fail(n, f"Te veel variabelen (maximum {L.MAX_VARIABLES}).")
        self.variables.add(name)
        return SetVar(t.line, t.col, name, value)

    # ---- expressions --------------------------------------------------------------------------------------------
    def mk(self, cls, t: Token, *fields, children: tuple[Node, ...] = (), **kw):
        self.nodes[0] += 1
        if self.nodes[0] > L.MAX_NODES:
            raise self.fail(t, f"Dit script bevat te veel berekeningen (maximum {L.MAX_NODES}).")
        depth = 1 + max((c.depth for c in children), default=0)
        if depth > L.MAX_TREE_DEPTH:
            raise self.fail(t, f"Deze berekening is te lang (maximum {L.MAX_TREE_DEPTH} stappen in één keten).")
        return cls(t.line, t.col, *fields, depth=depth, **kw)

    def enter(self, t: Token) -> None:
        self.expr_depth += 1
        if self.expr_depth > L.MAX_EXPR_DEPTH:
            self.expr_depth -= 1
            raise self.fail(t, f"Te veel haakjes of 'niet' in elkaar (maximum {L.MAX_EXPR_DEPTH}).")

    def expr(self) -> Node:
        t = self.peek()
        self.enter(t)
        try:
            return self.e_or()
        finally:
            self.expr_depth -= 1

    def e_or(self) -> Node:
        left = self.e_and()
        while self.at_kw("of"):
            t = self.next()
            right = self.e_and()
            left = self.mk(Logic, t, "of", left, right, children=(left, right))
        return left

    def e_and(self) -> Node:
        left = self.e_not()
        while self.at_kw("en"):
            t = self.next()
            right = self.e_not()
            left = self.mk(Logic, t, "en", left, right, children=(left, right))
        return left

    def e_not(self) -> Node:
        if self.at_kw("niet"):
            t = self.next()
            self.enter(t)
            try:
                operand = self.e_not()
            finally:
                self.expr_depth -= 1
            return self.mk(Unary, t, "niet", operand, children=(operand,))
        return self.e_cmp()

    def cmp_op(self) -> str | None:
        t = self.peek()
        if t.kind == "op" and t.value in _CMP:
            return _CMP[str(t.value)]
        if t.kind == "kw" and t.value == "is":
            return "=="
        return None

    def e_cmp(self) -> Node:
        left = self.e_add()
        op = self.cmp_op()
        if op is None:
            return left
        t = self.next()
        if t.kind == "kw" and t.value == "is" and self.at_kw("niet"):
            self.next()
            op = "!="
        right = self.e_add()
        if self.cmp_op() is not None:
            raise self.fail(self.peek(), "Eén vergelijking per keer: schrijf a < b en b < c.")
        return self.mk(Compare, t, op, left, right, children=(left, right))

    def e_add(self) -> Node:
        left = self.e_mul()
        while self.at_op("+", "-"):
            t = self.next()
            right = self.e_mul()
            left = self.mk(Binary, t, str(t.value), left, right, children=(left, right))
        return left

    def e_mul(self) -> Node:
        left = self.e_unary()
        while self.at_op("*", "/", "%"):
            t = self.next()
            right = self.e_unary()
            left = self.mk(Binary, t, str(t.value), left, right, children=(left, right))
        return left

    def e_unary(self) -> Node:
        if self.at_op("-"):
            t = self.next()
            self.enter(t)
            try:
                operand = self.e_unary()
            finally:
                self.expr_depth -= 1
            return self.mk(Unary, t, "-", operand, children=(operand,))
        return self.e_atom()

    def e_atom(self) -> Node:
        t = self.peek()
        if t.kind == "number":
            self.next()
            if not math.isfinite(t.value):
                raise self.fail(t, "Dit getal is te groot.")
            return self.mk(Num, t, float(t.value))
        if t.kind == "duration":
            self.next()
            if not math.isfinite(t.value):
                raise self.fail(t, "Deze tijd is te groot.")
            return self.mk(Num, t, float(t.value), True)
        if t.kind == "string":
            self.next()
            return self.mk(Str, t, str(t.value))
        if t.kind == "kw" and t.value in ("waar", "ja", "aan"):
            self.next()
            return self.mk(Bool, t, True)
        if t.kind == "kw" and t.value in ("onwaar", "nee", "uit"):
            self.next()
            return self.mk(Bool, t, False)
        if t.kind == "op" and t.value == "(":
            self.next()
            self.enter(t)
            try:
                inner = self.e_or()
            finally:
                self.expr_depth -= 1
            if not self.at_op(")"):
                raise self.fail(self.peek(), "Hier ontbreekt een sluithaakje.")
            self.next()
            return inner
        if t.kind == "name":
            self.next()
            if self.at_op("("):
                return self.call(t)
            return self.mk(Name, t, str(t.value))
        if t.kind == "kw":
            raise self.fail(t, f'"{t.raw}" kan hier niet: er hoort een waarde of signaal te staan.')
        raise self.fail(t, f"Hier hoort een waarde of signaal, ik vond {t.show()}.")

    def call(self, name: Token) -> Node:
        fn = str(name.value).lower()
        self.next()     # (
        if fn not in FUNCTIONS:
            hint, found = did_you_mean(fn, FUNCTIONS)
            raise self.fail(name, f'Functie "{name.raw}" ken ik niet.{hint}', found)
        args: list[Node] = []
        self.enter(name)
        try:
            if not self.at_op(")"):
                args.append(self.e_or())
                while self.at_op(","):
                    self.next()
                    args.append(self.e_or())
        finally:
            self.expr_depth -= 1
        if not self.at_op(")"):
            raise self.fail(self.peek(), "Hier ontbreekt een sluithaakje.")
        self.next()
        window = None
        if fn in ("gem", "verschil") or (fn in ("min", "max") and len(args) == 2 and isinstance(args[1], Num) and args[1].is_duration):
            if len(args) != 2 or not isinstance(args[0], Name) or not (isinstance(args[1], Num) and args[1].is_duration):
                raise self.fail(name, f"{fn} heeft een signaal en een tijd nodig, bijvoorbeeld {FUNCTIONS[fn][0]}.")
            window = args[1].value
            if not 0 < window <= L.MAX_WINDOW:
                raise self.fail(name, f"De periode moet tussen 0 s en {duration_text(L.MAX_WINDOW)} liggen.")
            args = args[:1]
        elif fn in ("min", "max"):
            if len(args) < 2:
                raise self.fail(name, f"{fn} heeft minstens twee waarden nodig, of een signaal en een tijd.")
        elif fn in ("tijd_sinds", "abs"):
            if len(args) != 1:
                raise self.fail(name, f"{fn} heeft precies één waarde nodig.")
        elif fn == "afgerond":
            if not 1 <= len(args) <= 2:
                raise self.fail(name, "afgerond heeft een waarde en eventueel het aantal decimalen nodig.")
            if len(args) == 2 and not isinstance(args[1], Num):
                raise self.fail(name, "Het aantal decimalen moet een vast getal zijn.")
        elif fn == "bekend":
            if len(args) != 1 or not isinstance(args[0], Name):
                raise self.fail(name, "bekend heeft precies één signaalnaam nodig.")
        return self.mk(Call, name, fn, tuple(args), window, children=tuple(args))

    def template(self, tok: Token) -> Template:
        s = str(tok.value)
        parts: list[object] = []
        buf: list[str] = []
        i = 0
        while i < len(s):
            c = s[i]
            if c == "{" and s[i + 1:i + 2] == "{":
                buf.append("{")
                i += 2
            elif c == "}" and s[i + 1:i + 2] == "}":
                buf.append("}")
                i += 2
            elif c == "{":
                j = s.find("}", i + 1)
                if j < 0:
                    raise self.fail(tok, 'In deze tekst staat een { zonder }. Wil je een echte { dan schrijf je {{.')
                if buf:
                    parts.append("".join(buf))
                    buf.clear()
                parts.append(self.sub_expr(s[i + 1:j], tok, i))
                i = j + 1
            else:
                buf.append(c)
                i += 1
        if buf:
            parts.append("".join(buf))
        return Template(tuple(parts))

    def sub_expr(self, src: str, tok: Token, offset: int) -> Node:
        toks: list[Token] = []
        errs: list[Diagnostic] = []
        scan_line(src, tok.line, 0, toks, errs, False)
        col = tok.col + 1 + offset
        for d in errs:
            self.error(Token("op", "", tok.line, col), d.msg, d.suggestions)
        if errs:
            raise _Abort()
        if not toks:
            raise self.fail(Token("op", "", tok.line, col), "Tussen { en } moet een waarde of signaal staan.")
        fixed = [Token(k.kind, k.value, k.line, col + k.col - 1, k.raw) for k in toks]
        fixed.append(Token("eof", "", tok.line, col + len(src)))
        sub = Parser(fixed, self.errors, self.nodes)
        sub.expr_depth = self.expr_depth
        node = sub.expr()
        if sub.peek().kind != "eof":
            raise sub.fail(sub.peek(), f"Ik begrijp {sub.peek().show()} tussen de {{ en }} niet.")
        return node


_STATEMENTS = {
    "als": Parser.s_if, "doe": Parser.s_do, "melding": Parser.s_notify, "log": Parser.s_log, "markeer": Parser.s_mark,
    "lees": Parser.s_read, "vraag": Parser.s_read, "start": Parser.s_start, "stop": Parser.s_stop, "wacht": Parser.s_wait,
    "zet": Parser.s_set,
}


def parse_syntax(text: str) -> tuple[Script | None, list[Diagnostic]]:
    """Script + problems. Only ever returns; `script` is None when the tree could not be built at all."""
    toks, errors = tokenize(text)
    p = Parser(toks, errors)
    try:
        script = p.script(text)
    except RecursionError:
        errors.append(Diagnostic(1, 1, "Dit script is te ingewikkeld om te lezen."))
        return None, errors
    return script, sorted(errors, key=lambda d: (d.line, d.col))


def check_names(script: Script, extra: "set[str] | None" = None) -> list[Diagnostic]:
    """Errors for names that cannot exist: typos in bare signal names, wrong scope for event names, shadowing."""
    known = signal_names(extra or ())
    candidates = known | set(script.variables) | set(EVENT_NAMES)
    errors: list[Diagnostic] = []

    def problem(line: int, col: int, msg: str, sugg: tuple[str, ...] = ()) -> None:
        if len(errors) < L.MAX_ERRORS:
            errors.append(Diagnostic(line, col, msg, sugg))

    for v in sorted(script.variables):
        if v in known or v.lower() in known:
            for s in iter_statements(script):
                if isinstance(s, SetVar) and s.name == v:
                    problem(s.line, s.col, f'"{v}" is al een signaal. Kies een andere naam voor je variabele.')
                    break

    for trig, root in iter_exprs(script):
        stack: list[tuple[Node, bool]] = [(root, False)]
        while stack:
            n, under_since = stack.pop()
            if isinstance(n, Call):
                for a in n.args:
                    stack.append((a, n.fn == "tijd_sinds"))
                continue
            if isinstance(n, (Compare, Logic, Binary)):
                stack.append((n.left, False))
                stack.append((n.right, False))
                continue
            if isinstance(n, Unary):
                stack.append((n.operand, False))
                continue
            if not isinstance(n, Name):
                continue
            name = n.name
            if name in EVENT_NAMES:
                if not under_since:
                    problem(n.line, n.col, f'"{name}" kan alleen binnen tijd_sinds(...) staan.')
                continue
            if name == DTC_LOCAL:
                if not isinstance(trig, OnDtc):
                    problem(n.line, n.col, '"foutcode" bestaat alleen onder een regel "bij foutcode".')
                continue
            if name in script.variables:
                continue
            if "." in name:
                continue
            if name in known or name.lower() in known:
                continue
            hint, found = did_you_mean(name, candidates)
            problem(n.line, n.col, f'Signaal "{name}" ken ik niet.{hint}', found)

    for s in iter_statements(script):
        if isinstance(s, ReadPid) and s.name is not None and resolve_pid(s.name) is None:
            hint, found = did_you_mean(s.name, signal_names())
            problem(s.line, s.col, f'"{s.name}" is geen OBD-PID die ik kan opvragen.{hint}', found)

    return sorted(errors, key=lambda d: (d.line, d.col))


def parse(text: str, *, names: "set[str] | None" = None, strict: bool = True) -> Script:
    """Parse a script. Raises ScriptError with one Diagnostic per problem; never another exception on any input."""
    if not isinstance(text, str):
        raise ScriptError([Diagnostic(1, 1, "Dit script is geen tekst.")])
    script, errors = parse_syntax(text)
    if errors or script is None:
        raise ScriptError(errors or [Diagnostic(1, 1, "Dit script is niet geldig.")])
    if strict:
        problems = check_names(script, names)
        if problems:
            raise ScriptError(problems)
    return script


__all__ = ["parse", "parse_syntax", "check_names", "DOTTED_PREFIXES", "walk_expr"]
