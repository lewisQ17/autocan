"""Recursive-descent parser for the Dutch script language. Grammar: see README text in __init__.py docstring.

Every failure is a Diagnostic with line + column; the parser recovers per line so one run reports several problems.
"""
from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import Callable

from . import builtins as B
from . import limits as L
from .errors import Diagnostic, ScriptError
from .lexer import Token, scan_line, tokenize
from .names import (DOTTED_PREFIXES, DTC_LOCAL, EVENT_NAMES, FUNCTIONS, did_you_mean, resolve_pid, signal_names,
                    statement_words, trigger_words)
from .nodes import (EVENT_LOCALS, Binary, Bool, Call, CallStmt, Compare, Do, Every, Expect, FuncDef, If, Index,
                    ListLit, LogLine, Logic, Mark, Name, Node, Notify, Num, OnChange, OnControl, OnDtc, OnEngine,
                    OnFrame, OnKey, OnLink, OnOutside, OnTime, OnTimer, OnTrip, Publish, ReadCar, ReadPid, RecStart, RecStop,
                    Repeat, Return, Say, Script, SendFrame, SetVar, StartTimer, StopTimer, Str, Template, TestBlock,
                    Unary, UserCall, WaitFor, WaitUntil, When, While, WriteCsv, iter_exprs, iter_statements,
                    stmt_exprs, trigger_bodies, walk_block, walk_expr)

_DTC = re.compile(r"[PCBUpcbu][0-9A-Fa-f]{4}")
_ACTION = re.compile(r"[A-Za-z0-9_ \-]{1,64}")
_LEVELS = {"info": "info", "ok": "ok", "waarschuwing": "warn", "alarm": "error"}
_CMP = {"<": "<", "<=": "<=", ">": ">", ">=": ">=", "==": "==", "=": "==", "!=": "!=", "<>": "!="}
_STMT_KW = frozenset({"doe", "melding", "log", "lees", "vraag", "start", "stop", "markeer", "wacht", "zet", "als"})
_OWN_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
_OUTSIDE = re.compile(r"[a-z0-9_-]{1,40}")
Libs = Callable[[str], "tuple[str, str] | None"]        # name after `gebruik` -> (name, text) of a kept script
_LABEL = re.compile(r"[^\x00-\x1f]{1,40}")


class _Abort(Exception):
    """Current line failed; the Diagnostic is already recorded."""


def duration_text(seconds: float) -> str:
    if seconds >= 3600:
        return f"{seconds / 3600:g} u"
    if seconds >= 60:
        return f"{seconds / 60:g} m"
    return f"{seconds:g} s"


class Parser:
    def __init__(self, toks: list[Token], errors: list[Diagnostic], counter: list[int] | None = None, libs: Libs | None = None,
                 is_lib: bool = False):
        self.libs: list[tuple[str, str]] = []
        self._find, self._is_lib = libs, is_lib
        self.toks = toks
        self.i = 0
        self.errors = errors
        self.expr_depth = 0
        self.block_depth = 0
        self.nodes = counter if counter is not None else [0]
        self.stmt_count = 0
        self.variables: set[str] = set()
        self.persisted: dict[str, Node] = {}
        self.functions: dict[str, FuncDef] = {}
        self.in_function = False
        self.in_test = False
        self.func_names = {str(b.value).lower() for a, b in zip(toks, toks[1:])
                           if a.kind == "name" and str(a.value).lower() == "functie" and b.kind == "name"}
        # the imported names must be known before the first line is read: a call may stand above the `gebruik`
        starts = (i for i, a in enumerate(toks[:-1]) if a.kind == "name" and str(a.value).lower() == "gebruik" and toks[i + 1].kind == "string"
                  and (i == 0 or toks[i - 1].kind in ("newline", "dedent", "indent")))
        for i in starts:
            self._import(toks[i + 1])

    def _import(self, t: Token) -> None:
        if self._is_lib:
            return self.error(t, '"gebruik" kan niet in een script dat zelf gebruikt wordt.')
        if len(self.libs) >= L.MAX_LIBS:
            return self.error(t, f"Te veel scripts in gebruik (maximum {L.MAX_LIBS}).")
        name = str(t.value).strip()
        hit = self._find(name) if self._find is not None else None
        if hit is None:
            return self.error(t, f'Er is geen bewaard script "{name}" om functies uit te gebruiken.')
        if any(hit[0] == n for n, _ in self.libs):
            return None
        lib, errors = parse_syntax(hit[1], is_lib=True)
        if lib is None or errors:
            return self.error(t, f'In script "{name}" staat een fout op regel {errors[0].line}: {errors[0].msg}' if errors else f'Script "{name}" is niet geldig.')
        if not lib.functions:
            return self.error(t, f'Script "{name}" heeft geen functies.')
        shared = {n.name for f in lib.functions.values() for n in _names_of(f)} & set(lib.variables)
        if shared:
            return self.error(t, f'De functies van "{name}" rekenen met "{sorted(shared)[0]}" van dat script. Geef zo\'n waarde mee als invoer.')
        for key, f in lib.functions.items():
            if key in self.functions or key in self.func_names:
                return self.error(t, f'Functie "{key}" uit "{name}" bestaat hier al.')
        if len(self.functions) + len(lib.functions) > L.MAX_FUNCTIONS:
            return self.error(t, f"Te veel functies (maximum {L.MAX_FUNCTIONS}).")
        self.libs.append(hit)
        # read again with every word at the `gebruik` line: a message about a borrowed function must not name a line of another text
        again = Parser([Token(k.kind, k.value, t.line, t.col, k.raw) for k in tokenize(hit[1])[0]], [], is_lib=True).script(hit[1])
        for key, f in again.functions.items():
            self.functions[key] = replace(f, source=name)
        self.func_names |= set(lib.functions)
        return None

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
                elif t.kind == "name" and str(t.value).lower() == "onthoud":
                    self.next()
                    self.top_persisted(t)
                elif t.kind == "name" and str(t.value).lower() == "functie":
                    self.next()
                    self.top_function(t)
                elif t.kind == "name" and str(t.value).lower() == "gebruik":
                    self.next()
                    if self.peek().kind != "string":
                        raise self.fail(self.peek(), 'Na "gebruik" hoort de naam van een bewaard script, bijvoorbeeld: gebruik "Rekenhulp"')
                    self.next()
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
        if not triggers and not self.errors and not any(not f.source for f in self.functions.values()):     # only functions: a script to share
            self.errors.append(Diagnostic(1, 1, 'Dit script doet niets: er staat geen regel met "als", "zolang", "elke" of "bij" in.'))
        shared = frozenset(self.variables | set(self.persisted))
        functions = {k: FuncDef(f.line, f.col, f.name, f.params, f.body,
                                frozenset(f.locals - shared - set(f.params))) if not f.source else f for k, f in self.functions.items()}
        script = Script(name, triggers, cooldown, per_min, stale, shared, text, has_header,
                        tuple(self.persisted.items()), functions, tuple(self.libs))
        step = script.car_step() if script.outside_names() else None
        if step is not None:
            self.error(Token("op", "", step.line, step.col), "Dit script luistert naar een signaal van buiten AutoCAN. Zo'n script mag niets naar de auto sturen "
                       "en er niets uit opvragen; wel rekenen, melden, loggen en opnemen.")
        return script

    # ---- top level: onthoud, functie ----------------------------------------------------------------------------
    def plain_name(self, what: str) -> Token:
        n = self.peek()
        if n.kind == "kw":
            raise self.fail(n, f'"{n.raw}" is een vast woord en kan geen naam zijn.')
        if n.kind != "name" or "." in str(n.value):
            raise self.fail(n, f"Hier hoort de naam van {what}.")
        self.next()
        return n

    def top_persisted(self, t: Token) -> None:
        n = self.plain_name("een waarde, bijvoorbeeld: onthoud teller = 0")
        if not self.at_op("=", "=="):
            raise self.fail(self.peek(), "Schrijf: onthoud naam = beginwaarde")
        self.next()
        value = self.expr()
        for x in walk_expr(value):
            if not isinstance(x, (Num, Str, Bool, ListLit, Unary)):
                raise self.fail(n, "De beginwaarde van 'onthoud' is een vaste waarde: getal, tekst, ja/nee of lijst.")
        self.end_line()
        name = str(n.value)
        if name in self.persisted:
            raise self.fail(n, f'"{name}" wordt al onthouden.')
        if len(self.persisted) >= L.MAX_PERSISTED:
            raise self.fail(n, f"Te veel onthouden waarden (maximum {L.MAX_PERSISTED}).")
        self.persisted[name] = value

    def top_function(self, t: Token) -> None:
        n = self.plain_name("de functie, bijvoorbeeld: functie dubbel(x)")
        name = str(n.value).lower()
        if name in FUNCTIONS:
            raise self.fail(n, f'"{name}" bestaat al als ingebouwde functie.')
        if name in self.functions:
            raise self.fail(n, f'Functie "{name}" staat er al.')
        if len(self.functions) >= L.MAX_FUNCTIONS:
            raise self.fail(n, f"Te veel functies (maximum {L.MAX_FUNCTIONS}).")
        if not self.at_op("("):
            raise self.fail(self.peek(), "Na de naam van een functie horen haakjes, bijvoorbeeld: functie dubbel(x)")
        self.next()
        params: list[str] = []
        while not self.at_op(")"):
            p = self.plain_name("een invoer van de functie")
            if str(p.value) in params or len(params) >= L.MAX_PARAMS:
                raise self.fail(p, f"Elke invoer heeft een eigen naam, hoogstens {L.MAX_PARAMS}.")
            params.append(str(p.value))
            if self.at_op(","):
                self.next()
            elif not self.at_op(")"):
                raise self.fail(self.peek(), "Hier ontbreekt een sluithaakje.")
        self.next()
        self.end_header()
        outer, self.variables = self.variables, set()
        self.in_function = True
        try:
            body = self.block("functie")
        finally:
            self.in_function = False
            inner, self.variables = self.variables, outer
        self.functions[name] = FuncDef(t.line, t.col, name, tuple(params), body, frozenset(inner))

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
        if t.kind == "name" and str(t.value).lower() == "test":
            self.next()
            name = self.label('Na "test" hoort een naam, bijvoorbeeld: test "Lampen"')
            self.end_header()
            self.in_test = True
            try:
                return TestBlock(t.line, t.col, name, self.block("test"))
            finally:
                self.in_test = False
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
        word = str(w.value).lower() if w.kind in ("name", "kw") else ""
        if word == "bericht":
            self.next()
            ident = self.whole_in(0, 0x1FFFFFFF, 'Na "bij bericht" hoort het nummer, bijvoorbeeld 0x123.')
            bus = None
            if self.at_word("bus"):
                self.next()
                bus = self.whole_in(0, 15, 'Na "bus" hoort een busnummer.')
            self.end_header()
            return OnFrame(t.line, t.col, ident, bus, self.block("bij bericht"))
        if word == "verandering":
            self.next()
            n = self.peek()
            if n.kind != "name":
                raise self.fail(n, 'Na "bij verandering" hoort een signaal, bijvoorbeeld: bij verandering versnelling')
            self.next()
            self.end_header()
            return OnChange(t.line, t.col, str(n.value), self.block("bij verandering"))
        if word in ("verbonden", "verbroken"):
            self.next()
            self.end_header()
            return OnLink(t.line, t.col, word, self.block("bij " + word))
        if word == "motor":
            self.next()
            x = self.peek()
            which = str(x.value).lower() if x.kind in ("name", "kw") else ""
            if which not in ("start", "stop"):
                raise self.fail(x, 'Na "bij motor" hoort "start" of "stop".')
            self.next()
            self.end_header()
            return OnEngine(t.line, t.col, which, self.block("bij motor " + which))
        if word == "tijd":
            self.next()
            bad = 'Schrijf de tijd als 07:30.'
            hour = self.whole_in(0, 23, bad)
            if not self.at_op(":"):
                raise self.fail(self.peek(), bad)
            self.next()
            minute = self.whole_in(0, 59, bad)
            self.end_header()
            return OnTime(t.line, t.col, hour, minute, self.block("bij tijd"))
        if word == "toets":
            self.next()
            s = self.peek()
            key = str(s.value).lower() if s.kind in ("string", "name") else ""
            if not (len(key) == 1 and key.isprintable() and key != " "):
                raise self.fail(s, 'Na "bij toets" hoort één toets, bijvoorbeeld: bij toets "m"')
            self.next()
            self.end_header()
            return OnKey(t.line, t.col, key, self.block("bij toets"))
        if word == "signaal":
            self.next()
            self.expect_word("van")
            self.expect_word("buiten")
            s = self.peek()
            if s.kind != "string" or not _OUTSIDE.fullmatch(str(s.value)):
                raise self.fail(s, 'Na "bij signaal van buiten" hoort een naam (kleine letters, cijfers, - en _), bijvoorbeeld: bij signaal van buiten "starten"')
            self.next()
            self.end_header()
            return OnOutside(t.line, t.col, str(s.value), self.block("bij signaal van buiten"))
        if word == "timer":
            self.next()
            name = str(self.plain_name("een timer, bijvoorbeeld: bij timer koelen").value)
            self.end_header()
            return OnTimer(t.line, t.col, name, self.block("bij timer"))
        if word in ("knop", "schakelaar", "schuif"):
            self.next()
            name = self.label(f'Na "bij {word}" hoort een naam, bijvoorbeeld: bij {word} "Meten"')
            low, high, step = 0.0, 100.0, 1.0
            if word == "schuif":
                if self.at_word("van"):
                    self.next()
                    low = self.signed_number()
                    self.expect_word("tot")
                    high = self.signed_number()
                if self.at_word("stap"):
                    self.next()
                    step = self.signed_number()
                if not (low < high and 0 < step <= high - low):
                    raise self.fail(w, "Een schuif loopt van een laag naar een hoger getal, met een stap groter dan nul.")
            self.end_header()
            return OnControl(t.line, t.col, word, name, low, high, step, self.block("bij " + word))
        raise self.fail(w, 'Na "bij" hoort "foutcode", "start rit", "einde rit", "bericht", "verandering", "verbonden", '
                           '"verbroken", "motor", "tijd", "toets", "timer", "knop", "schakelaar", "schuif" of "signaal van buiten".')

    def label(self, msg: str) -> str:
        s = self.peek()
        if s.kind != "string" or not _LABEL.fullmatch(str(s.value).strip()):
            raise self.fail(s, msg)
        self.next()
        return str(s.value).strip()

    def whole_in(self, low: int, high: int, msg: str) -> int:
        n = self.peek()
        if n.kind != "number" or n.value != int(n.value) or not low <= n.value <= high:
            raise self.fail(n, msg)
        self.next()
        return int(n.value)

    def signed_number(self) -> float:
        sign = 1.0
        if self.at_op("-"):
            self.next()
            sign = -1.0
        n = self.peek()
        if n.kind != "number" or not math.isfinite(n.value):
            raise self.fail(n, "Hier hoort een getal.")
        self.next()
        return sign * float(n.value)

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
        if t.kind == "name" and str(t.value).lower() in _WORD_STATEMENTS:
            self.next()
            return _WORD_STATEMENTS[str(t.value).lower()](self, t)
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
        to = ""
        if self.at_word("naar"):
            self.next()
            to = self.label('Na "naar" hoort de naam van een ontvanger uit Instellingen, bijvoorbeeld: melding "Te heet" naar "telefoon"')
        self.end_line()
        return Notify(t.line, t.col, level, tpl, to)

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

    def read_car(self, t: Token) -> Node | None:
        """`lees uds 0x7E0 "22 F1 90" [van 0x7E8] als x`, `lees obd snelheid als x`, `lees foutcodes als x`."""
        a = self.peek()
        word = str(a.value).lower() if a.kind == "name" else ""
        after = self.toks[min(self.i + 1, len(self.toks) - 1)]
        if word not in ("uds", "obd", "foutcodes") or after.kind == "newline" or after.kind == "eof":
            return None
        self.next()
        tx, rx, data, name = 0, None, None, ""
        if word == "uds":
            tx = self.whole_in(0, 0x1FFFFFFF, 'Na "lees uds" hoort het zend-ID, bijvoorbeeld 0x7E0.')
            data = self.expr()
            if isinstance(data, Str):
                self.check_read_service(data)
            if self.at_word("van"):
                self.next()
                rx = self.whole_in(0, 0x1FFFFFFF, 'Na "van" hoort het antwoord-ID.')
        elif word == "obd":
            n = self.peek()
            if n.kind != "name":
                raise self.fail(n, 'Na "lees obd" hoort een signaal, bijvoorbeeld: lees obd koelvloeistof als temp')
            self.next()
            name = str(n.value)
        if not self.at_word("als"):
            if not self.at_kw("als"):
                raise self.fail(self.peek(), 'Zeg waar het antwoord komt: ... als naam')
        self.next()
        var = self.new_variable(self.plain_name("een variabele"))
        self.end_line()
        return ReadCar(t.line, t.col, word, var, tx, rx, data, name)

    def check_read_service(self, node: Str) -> None:
        text = node.value.replace(" ", "")
        if not re.fullmatch(r"(?:[0-9A-Fa-f]{2}){1,64}", text):
            raise self.fail(Token("op", "", node.line, node.col), 'Een verzoek is hex-tekst, bijvoorbeeld "22 F1 90".')
        if int(text[:2], 16) not in READ_SERVICES:
            raise self.fail(Token("op", "", node.line, node.col),
                            f"Dienst {text[:2].upper()} kan iets veranderen. Een script leest alleen.")

    def new_variable(self, n: Token) -> str:
        name = str(n.value)
        if name not in self.variables and len(self.variables) >= L.MAX_VARIABLES:
            raise self.fail(n, f"Te veel variabelen (maximum {L.MAX_VARIABLES}).")
        self.variables.add(name)
        return name

    def w_herhaal(self, t: Token) -> Node:
        count = self.expr()
        self.expect_word("keer")
        var = None
        if self.at_word("met"):
            self.next()
            var = str(self.plain_name("de teller").value)
        if isinstance(count, Num) and not (0 <= count.value <= L.MAX_REPEAT):
            raise self.fail(t, f"Herhalen kan hoogstens {L.MAX_REPEAT} keer.")
        self.end_header()
        return Repeat(t.line, t.col, count, var, self.block("herhaal"))

    def w_roep(self, t: Token) -> Node:
        n = self.plain_name("een functie, bijvoorbeeld: roep waarschuw(5)")
        name = str(n.value).lower()
        if not self.at_op("("):
            raise self.fail(self.peek(), "Na de naam van een functie horen haakjes.")
        self.next()
        args = self.arguments(n)
        self.end_line()
        return CallStmt(t.line, t.col, name, args)

    def w_geef(self, t: Token) -> Node:
        if not self.in_function:
            raise self.fail(t, '"geef" hoort alleen in een functie.')
        value = self.expr()
        self.end_line()
        return Return(t.line, t.col, value)

    def w_stuur(self, t: Token, answer: bool = False) -> Node:
        if not answer:
            self.expect_word("bericht")
        ident = self.e_atom()          # no [..] here: `0x123 [1, 2]` is a number and a list
        data = self.expr()
        bus, ext = 0, False
        while self.at_word("bus", "uitgebreid"):
            if str(self.next().value).lower() == "bus":
                bus = self.whole_in(0, 15, 'Na "bus" hoort een busnummer.')
            else:
                ext = True
        self.end_line()
        return SendFrame(t.line, t.col, ident, data, bus, ext, answer)

    def w_antwoord(self, t: Token) -> Node:
        return self.w_stuur(t, answer=True)

    def w_verwacht(self, t: Token) -> Node:
        if not self.in_test:
            raise self.fail(t, '"verwacht" hoort alleen onder een regel "test".')
        cond, frame = None, None
        after = self.toks[min(self.i + 1, len(self.toks) - 1)]
        if self.at_word("bericht") and after.kind == "number":
            self.next()
            frame = self.whole_in(0, 0x1FFFFFFF, "Na \"verwacht bericht\" hoort het nummer.")
        else:
            cond = self.expr()
        self.expect_word("binnen")
        timeout = self.duration_in("binnen", 0.1, L.MAX_WAIT)
        label = ""
        if self.peek().kind == "string":
            label = str(self.next().value)
        self.end_line()
        return Expect(t.line, t.col, cond, frame, timeout, label)

    def w_schrijf(self, t: Token) -> Node:
        s = self.peek()
        if s.kind != "string" or not _OWN_NAME.fullmatch(str(s.value)):
            raise self.fail(s, 'Na "schrijf" hoort de naam van het bestand (kleine letters, cijfers, _), bijvoorbeeld: schrijf "rit" snelheid, toerental')
        self.next()
        values = [self.expr()]
        while self.at_op(","):
            self.next()
            values.append(self.expr())
        if len(values) > L.MAX_CSV_COLUMNS:
            raise self.fail(s, f"Te veel kolommen (maximum {L.MAX_CSV_COLUMNS}).")
        self.end_line()
        return WriteCsv(t.line, t.col, str(s.value), tuple(values))

    def w_publiceer(self, t: Token) -> Node:
        n = self.plain_name("de waarde, bijvoorbeeld: publiceer verbruik = 5.2")
        if not _OWN_NAME.fullmatch(str(n.value)):
            raise self.fail(n, "Een gepubliceerde naam heeft kleine letters, cijfers en _ (hoogstens 32).")
        if not self.at_op("=", "=="):
            raise self.fail(self.peek(), "Schrijf: publiceer naam = waarde")
        self.next()
        value = self.expr()
        unit = str(self.next().value)[:12] if self.peek().kind == "string" else ""
        self.end_line()
        return Publish(t.line, t.col, str(n.value), value, unit)

    def w_zeg(self, t: Token) -> Node:
        tpl = self.expect_text("zeg")
        self.end_line()
        return Say(t.line, t.col, tpl)

    def s_read(self, t: Token) -> Node:
        car = self.read_car(t)
        if car is not None:
            return car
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
        if self.at_word("timer"):
            self.next()
            name = str(self.plain_name("de timer").value)
            secs = self.duration_in("timer", 0.1, L.MAX_INTERVAL)
            self.end_line()
            return StartTimer(t.line, t.col, name, secs)
        self.expect_word("opname")
        note = None
        if self.peek().kind == "string":
            note = self.template(self.next())
        self.end_line()
        return RecStart(t.line, t.col, note)

    def s_stop(self, t: Token) -> Node:
        if self.at_word("timer"):
            self.next()
            name = str(self.plain_name("de timer").value)
            self.end_line()
            return StopTimer(t.line, t.col, name)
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
        return SetVar(t.line, t.col, self.new_variable(n), value)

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
        return self.e_post()

    def e_post(self) -> Node:
        node = self.e_atom()
        while self.at_op("["):
            t = self.next()
            self.enter(t)
            try:
                index = self.e_or()
            finally:
                self.expr_depth -= 1
            if not self.at_op("]"):
                raise self.fail(self.peek(), "Hier ontbreekt een ].")
            self.next()
            node = self.mk(Index, t, node, index, children=(node, index))
        return node

    def e_atom(self) -> Node:
        t = self.peek()
        if t.kind == "op" and t.value == "[":
            self.next()
            items: list[Node] = []
            self.enter(t)
            try:
                while not self.at_op("]"):
                    items.append(self.e_or())
                    if len(items) > L.MAX_LIST:
                        raise self.fail(t, f"Deze lijst is te lang (maximum {L.MAX_LIST}).")
                    if not self.at_op(","):
                        break
                    self.next()
            finally:
                self.expr_depth -= 1
            if not self.at_op("]"):
                raise self.fail(self.peek(), "Hier ontbreekt een ].")
            self.next()
            return self.mk(ListLit, t, tuple(items), children=tuple(items))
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

    def arguments(self, name: Token) -> tuple[Node, ...]:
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
        return tuple(args)

    def call(self, name: Token) -> Node:
        fn = str(name.value).lower()
        self.next()     # (
        if fn not in FUNCTIONS and fn not in self.func_names:
            hint, found = did_you_mean(fn, set(FUNCTIONS) | self.func_names)
            raise self.fail(name, f'Functie "{name.raw}" ken ik niet.{hint}', found)
        args = list(self.arguments(name))
        if fn not in FUNCTIONS:
            return self.mk(UserCall, name, fn, tuple(args), children=tuple(args))
        if fn in B.TABLE:
            low, high = B.TABLE[fn][:2]
            if not low <= len(args) <= high:
                raise self.fail(name, f"{fn}: schrijf {B.TABLE[fn][3]}.")
            return self.mk(Call, name, fn, tuple(args), None, children=tuple(args))
        if fn in ("schakelaar", "schuif"):
            if len(args) != 1 or not isinstance(args[0], Str):
                raise self.fail(name, f'{fn} heeft de naam van de bediening nodig, bijvoorbeeld {FUNCTIONS[fn][0]}.')
            return self.mk(Call, name, fn, tuple(args), None, children=tuple(args))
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
        sub.func_names = self.func_names
        node = sub.expr()
        if sub.peek().kind != "eof":
            raise sub.fail(sub.peek(), f"Ik begrijp {sub.peek().show()} tussen de {{ en }} niet.")
        return node


_STATEMENTS = {
    "als": Parser.s_if, "doe": Parser.s_do, "melding": Parser.s_notify, "log": Parser.s_log, "markeer": Parser.s_mark,
    "lees": Parser.s_read, "vraag": Parser.s_read, "start": Parser.s_start, "stop": Parser.s_stop, "wacht": Parser.s_wait,
    "zet": Parser.s_set,
}

_WORD_STATEMENTS = {
    "herhaal": Parser.w_herhaal, "roep": Parser.w_roep, "geef": Parser.w_geef, "stuur": Parser.w_stuur,
    "antwoord": Parser.w_antwoord, "verwacht": Parser.w_verwacht, "schrijf": Parser.w_schrijf,
    "publiceer": Parser.w_publiceer, "zeg": Parser.w_zeg,
}

# Services a script may ask a module for: they only read.
READ_SERVICES = frozenset({0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x1A, 0x21, 0x22})


def _names_of(f: FuncDef) -> list[Node]:
    """Names a function reads, and the variables it writes that are not its own."""
    out = [n for s in walk_block(f.body) for e in stmt_exprs(s) for n in walk_expr(e) if isinstance(n, Name)]
    own = set(f.params) | set(f.locals)
    return [n for n in out if n.name not in own] + [Name(s.line, s.col, s.name) for s in walk_block(f.body) if isinstance(s, SetVar) and s.name not in own]


def parse_syntax(text: str, libs: Libs | None = None, is_lib: bool = False) -> tuple[Script | None, list[Diagnostic]]:
    """Script + problems. Only ever returns; `script` is None when the tree could not be built at all."""
    toks, errors = tokenize(text)
    try:
        p = Parser(toks, errors, libs=libs, is_lib=is_lib)
        script = p.script(text)
    except RecursionError:
        errors.append(Diagnostic(1, 1, "Dit script is te ingewikkeld om te lezen."))
        return None, errors
    return script, sorted(errors, key=lambda d: (d.line, d.col))


def check_names(script: Script, extra: "set[str] | None" = None) -> list[Diagnostic]:
    """Errors for names that cannot exist: typos in bare signal names, wrong scope for event names, shadowing."""
    known = signal_names(extra or ())
    persisted = {k for k, _ in script.persisted}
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

    scopes: dict[int, set[str]] = {}
    for t in script.blocks():
        local = set(EVENT_LOCALS.get(type(t), ()))
        if isinstance(t, FuncDef):
            local |= set(t.params) | set(t.locals)
        for body in trigger_bodies(t):
            local |= {s.var for s in walk_block(body) if isinstance(s, Repeat) and s.var}
        scopes[id(t)] = local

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
            if isinstance(n, UserCall):
                stack.extend((a, False) for a in n.args)
                continue
            if isinstance(n, ListLit):
                stack.extend((a, False) for a in n.items)
                continue
            if isinstance(n, Index):
                stack.append((n.base, False))
                stack.append((n.index, False))
                continue
            if not isinstance(n, Name):
                continue
            name = n.name
            if name in EVENT_NAMES:
                if not under_since:
                    problem(n.line, n.col, f'"{name}" kan alleen binnen tijd_sinds(...) staan.')
                continue
            if name in scopes.get(id(trig), ()):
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

    _check_functions(script, problem)
    for t in script.triggers:
        if isinstance(t, OnChange) and "." not in t.signal and t.signal not in known and t.signal.lower() not in known \
                and t.signal not in persisted:
            hint, found = did_you_mean(t.signal, known)
            problem(t.line, t.col, f'Signaal "{t.signal}" ken ik niet.{hint}', found)
    for s in iter_statements(script):
        if isinstance(s, ReadCar) and s.what == "obd" and resolve_pid(s.name) is None:
            hint, found = did_you_mean(s.name, signal_names())
            problem(s.line, s.col, f'"{s.name}" is geen OBD-PID die ik kan opvragen.{hint}', found)
        if isinstance(s, ReadPid) and s.name is not None and resolve_pid(s.name) is None:
            hint, found = did_you_mean(s.name, signal_names())
            problem(s.line, s.col, f'"{s.name}" is geen OBD-PID die ik kan opvragen.{hint}', found)

    return sorted(errors, key=lambda d: (d.line, d.col))


def _check_functions(script: Script, problem) -> None:
    """Calls exist with the right number of values, no recursion, bounded depth, and a function used in a calculation
    only calculates (no effects, no waiting, no writing of shared values)."""
    funcs = script.functions
    calls: dict[str, set[str]] = {k: set() for k in funcs}
    in_expr: list[tuple[str, int, int]] = []
    for block, root in iter_exprs(script):
        for n in walk_expr(root):
            if isinstance(n, UserCall):
                in_expr.append((n.fn, n.line, n.col))
                if n.fn in funcs and len(n.args) != len(funcs[n.fn].params):
                    problem(n.line, n.col, f'Functie "{n.fn}" verwacht {len(funcs[n.fn].params)} waarde(n).')
                if isinstance(block, FuncDef):
                    calls[block.name].add(n.fn)
    for block in script.blocks():
        for body in trigger_bodies(block):
            for s in walk_block(body):
                if not isinstance(s, CallStmt):
                    continue
                if s.fn not in funcs:
                    hint, found = did_you_mean(s.fn, funcs)
                    problem(s.line, s.col, f'Functie "{s.fn}" ken ik niet.{hint}', found)
                elif len(s.args) != len(funcs[s.fn].params):
                    problem(s.line, s.col, f'Functie "{s.fn}" verwacht {len(funcs[s.fn].params)} waarde(n).')
                if isinstance(block, FuncDef):
                    calls[block.name].add(s.fn)

    def depth(name: str, seen: tuple[str, ...]) -> int:
        if name in seen or len(seen) >= L.MAX_CALL_DEPTH:
            return L.MAX_CALL_DEPTH + 1
        return 1 + max((depth(c, (*seen, name)) for c in calls.get(name, ()) if c in funcs), default=0)

    for name, f in funcs.items():
        if depth(name, ()) > L.MAX_CALL_DEPTH:
            problem(f.line, f.col, f'Functie "{name}" roept zichzelf aan of nest te diep (maximum {L.MAX_CALL_DEPTH}).')
            return

    def pure(name: str) -> bool:
        f = funcs.get(name)
        if f is None:
            return True
        return all(isinstance(s, (If, Repeat, Return)) or (isinstance(s, SetVar) and (s.name in f.locals or s.name in f.params))
                   for s in walk_block(f.body)) and all(pure(c) for c in calls[name])

    for name, line, col in in_expr:
        if not pure(name):
            problem(line, col, f'Functie "{name}" doet meer dan rekenen. Gebruik ze als opdracht: roep {name}(...)')


def parse(text: str, *, names: "set[str] | None" = None, strict: bool = True, libs: Libs | None = None) -> Script:
    """Parse a script. Raises ScriptError with one Diagnostic per problem; never another exception on any input."""
    if not isinstance(text, str):
        raise ScriptError([Diagnostic(1, 1, "Dit script is geen tekst.")])
    script, errors = parse_syntax(text, libs)
    if errors or script is None:
        raise ScriptError(errors or [Diagnostic(1, 1, "Dit script is niet geldig.")])
    if strict:
        problems = check_names(script, names)
        if problems:
            raise ScriptError(problems)
    return script


__all__ = ["parse", "parse_syntax", "check_names", "DOTTED_PREFIXES", "walk_expr"]
