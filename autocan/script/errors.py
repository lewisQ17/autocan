"""Script errors. ScriptError is a BadRequest so the server answers HTTP 400 with a Dutch message; the route adds `.errors`."""
from __future__ import annotations

from dataclasses import dataclass

from ..session.errors import BadRequest, NotFound


@dataclass(frozen=True, slots=True)
class Diagnostic:
    line: int
    col: int
    msg: str
    suggestions: tuple[str, ...] = ()
    level: str = "fout"        # "fout" | "waarschuwing" | "info"

    def to_json(self) -> dict:
        return {"line": self.line, "col": self.col, "msg": self.msg, "level": self.level,
                "suggestions": list(self.suggestions)}


class ScriptError(BadRequest):
    """The text is not a valid script. `errors` holds one Diagnostic per problem."""

    def __init__(self, errors: list[Diagnostic]):
        first = errors[0] if errors else None
        super().__init__(f"Regel {first.line}: {first.msg}" if first else "Dit script is niet geldig.")
        self.errors = errors

    def to_json(self) -> dict:
        return {"errors": [d.to_json() for d in self.errors]}


class ScriptNotFound(NotFound):
    pass


class ScriptLimit(Exception):
    """A run or tick went over a hard limit. str() is Dutch."""
