"""Linter: non-fatal advice on valid scripts. Errors are the parser's job (check_names)."""
from __future__ import annotations

from typing import Iterable

from .errors import Diagnostic
from .names import DOTTED_PREFIXES, did_you_mean
from .nodes import (Bool, Do, Every, FuncDef, Name, Node, Notify, Num, OnKey, OnTimer, Script, SendFrame, SetVar, StartTimer,
                    TestBlock, CallStmt, UserCall, When, While, iter_exprs, iter_statements, trigger_bodies, walk_block,
                    walk_expr)


def _w(line: int, col: int, msg: str, sugg: tuple[str, ...] = (), level: str = "waarschuwing") -> Diagnostic:
    return Diagnostic(line, col, msg, sugg, level)


def _names_in(script: Script) -> list[Name]:
    out: list[Name] = []
    for _, root in iter_exprs(script):
        for n in walk_expr(root):
            if isinstance(n, Name):
                out.append(n)
    return out


def _doe_lines(block: Iterable[Node]) -> list[Do]:
    return [s for s in walk_block(tuple(block)) if isinstance(s, Do)]


def lint(script: Script, actions: Iterable[str] = (), signals: Iterable[str] = (), receivers: Iterable[str] | None = None) -> list[Diagnostic]:
    known_actions = set(actions)
    known_signals = set(signals)
    out: list[Diagnostic] = []

    for s in iter_statements(script):
        if isinstance(s, Do) and s.action not in known_actions:
            hint, found = did_you_mean(s.action, known_actions)
            out.append(_w(s.line, s.col, f'Actie "{s.action}" is nog niet geleerd. Tot dan wordt ze geweigerd (zie Ontdekken: knop "Dit was ik").{hint}', found))

        if isinstance(s, Notify) and s.to and receivers is not None and s.to not in receivers:
            out.append(_w(s.line, s.col, f'Er is geen ontvanger "{s.to}". Voeg hem toe bij Instellingen, Koppelingen.'))
    if not script.triggers:
        out.append(_w(1, 1, 'Dit script heeft alleen functies. Een ander script gebruikt ze met: gebruik "naam van dit script"', level="info"))

    names = _names_in(script)
    read = {n.name for n in names}
    for s in iter_statements(script):
        if isinstance(s, SetVar) and s.name not in read:
            out.append(_w(s.line, s.col, f'Variabele "{s.name}" wordt nergens gebruikt.', level="info"))

    for n in names:
        if "." in n.name:
            if not n.name.startswith(DOTTED_PREFIXES):
                out.append(_w(n.line, n.col, f'"{n.name}" begint niet met dbc., geleerd. of afgeleid.; zo komt er nooit een waarde binnen.'))
            elif known_signals and n.name not in known_signals:
                out.append(_w(n.line, n.col, f'Signaal "{n.name}" is nu niet actief. Zolang het niet binnenkomt, gebeurt hier niets.', level="info"))

    started = {s.name for s in iter_statements(script) if isinstance(s, StartTimer)}
    used = {s.fn for s in iter_statements(script) if isinstance(s, CallStmt)}
    used |= {n.fn for _, root in iter_exprs(script) for n in walk_expr(root) if isinstance(n, UserCall)}
    for f in script.functions.values():
        if f.name not in used and not f.source and script.triggers:
            out.append(_w(f.line, f.col, f'Functie "{f.name}" wordt nergens gebruikt.', level="info"))
    for t in script.triggers:
        if isinstance(t, OnTimer) and t.name not in started:
            out.append(_w(t.line, t.col, f'Timer "{t.name}" wordt nergens gestart, dus dit blok loopt nooit.'))
        if isinstance(t, OnKey):
            out.append(_w(t.line, t.col, "Een toets werkt alleen terwijl AutoCAN open en zichtbaar is, niet terwijl je in een invulveld typt.", level="info"))
    for s in iter_statements(script):
        if isinstance(s, SendFrame):
            if isinstance(s.ident, Num) and (0x600 <= s.ident.value <= 0x7FF or int(s.ident.value) >> 16 in (0x18DA, 0x18DB, 0x17FC, 0x1DD0)):
                out.append(_w(s.line, s.col, "Dit is een diagnose-adres. Een script verstuurt daar nooit iets; dit wordt geweigerd."))
            out.append(_w(s.line, s.col, 'Een antwoord gaat alleen naar de simulator. Keur het versturen eerst goed.' if s.answer else
                          'Zelf berichten versturen mag pas na jouw goedkeuring van precies deze tekst, met zenden aan, en de beveiliging kijkt elk bericht na.', level="info"))

    for t in script.triggers:
        cond = t.cond if isinstance(t, (When, While)) else None
        if isinstance(cond, Bool):
            out.append(_w(t.line, t.col, "Deze voorwaarde is altijd hetzelfde." + (" Een 'als' reageert dan nooit." if isinstance(t, When) else ""), level="info"))
        if isinstance(t, (While, Every)):
            for body in trigger_bodies(t):
                for d in _doe_lines(body):
                    out.append(_w(d.line, d.col, f'"{d.action}" wordt hier herhaald uitgevoerd. Meestal hoort een geleerde actie onder "als".', level="info"))
        if isinstance(t, When) and cond is not None:
            has_doe = bool(_doe_lines(t.body) or _doe_lines(t.orelse))
            if has_doe:
                refs = {n.name for n in walk_expr(cond) if isinstance(n, Name)}
                if not refs:
                    out.append(_w(t.line, t.col, "Deze actie hangt niet af van een signaal.", level="info"))

    if script.actions_used():
        d = _doe_lines([s for t in script.triggers for b in trigger_bodies(t) for s in b])
        if d:
            out.append(_w(d[0].line, d[0].col, "Geleerde acties gaan pas door als de snelheid bekend en laag genoeg is, en als versturen aanstaat in de instellingen.", level="info"))

    if not script.has_header:
        out.append(_w(1, 1, 'Tip: geef dit script een naam met script "Mijn naam" op de eerste regel.', level="info"))

    seen: set[tuple[int, int, str]] = set()
    unique: list[Diagnostic] = []
    for d in sorted(out, key=lambda x: (x.line, x.col)):
        key = (d.line, d.col, d.msg)
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique
