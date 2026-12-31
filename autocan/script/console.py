"""One line against the live values: a calculation, never a statement, so it cannot do anything."""
from __future__ import annotations

from .errors import ScriptError
from .interp import RateWindow, ScriptRuntime, value_text
from .lexer import tokenize
from .nodes import Every, Script, SetVar
from .parser import Parser, check_names


class _NoPort:
    def warning(self, *_args) -> None:
        pass


def evaluate(engine, line: str) -> dict:
    toks, errors = tokenize(line)
    parser = Parser(toks, errors)
    node = None
    if not errors:
        try:
            node = parser.expr()
            if parser.peek().kind == "newline":
                parser.next()
            if parser.peek().kind != "eof":
                parser.fail(parser.peek(), "Hier hoort één berekening of signaal, geen opdracht.")
        except Exception:  # noqa: BLE001 - the parser's own abort; its message is in `errors`
            node = None
    if errors or node is None:
        raise ScriptError(errors)
    script = Script(None, [], 1.0, 1, 3.0, frozenset())
    problems = check_names(_with(node), engine._known())
    if problems:
        raise ScriptError(problems)
    rt = ScriptRuntime(script, engine._view, _NoPort(), RateWindow())
    rt.now = engine.clock()
    value = rt.ev(node)
    return {"value": value_text(value), "warnings": [w["msg"] for w in rt.warnings.values()]}


def _with(node) -> Script:
    """The expression inside a tiny script, so the name check of the editor applies to it too."""
    return Script(None, [Every(1, 1, 1.0, (SetVar(1, 1, "_console", node),))], 1.0, 1, 3.0, frozenset({"_console"}))
