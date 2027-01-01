"""Formatter: normalizes indentation, spacing and keyword case. Keeps comments and blank lines (max one in a row).

Works on tokens so comments survive. Refuses text with syntax errors (formatting a broken script would hide the break).
"""
from __future__ import annotations

from .errors import ScriptError
from .lexer import Token, split_lines, tokenize
from .parser import parse_syntax

INDENT = "  "
_NO_BEFORE = {")", ",", "]"}
_NO_AFTER = {"(", "["}


def _unary_minus(prev: Token | None, tok: Token) -> bool:
    if tok.kind != "op" or tok.value != "-":
        return False
    if prev is None:
        return True
    if prev.kind == "kw":
        return True
    return prev.kind == "op" and prev.value != ")"


def _in_time(toks: list[Token], i: int) -> bool:
    """The `:` of `bij tijd 07:30` and the digits after it stay glued."""
    for k in (i, i - 1):
        if 0 < k < len(toks) - 1 and toks[k].value == ":" and toks[k - 1].kind == toks[k + 1].kind == "number":
            return True
    return False


def _line_text(toks: list[Token]) -> str:
    out = ""
    prev: Token | None = None
    prev_unary = False
    code = [t for t in toks if t.kind != "comment"]
    last_code = code[-1] if code else None
    for i, t in enumerate(toks):
        if t.kind == "comment":
            out += (" " if out else "") + str(t.value)
            prev = t
            continue
        if t.kind == "op" and t.value == ":" and t is last_code:
            continue
        text = str(t.value) if t.kind == "kw" else t.raw
        if prev is None:
            out += text
        else:
            no_space = (t.kind == "op" and t.value in _NO_BEFORE) or (prev.kind == "op" and prev.value in _NO_AFTER) \
                or prev_unary or (t.kind == "op" and t.value == "(" and prev.kind == "name") \
                or (t.kind == "op" and t.value == "[" and (prev.kind == "name" or prev.value in (")", "]"))) \
                or _in_time(toks, i)
            out += ("" if no_space else " ") + text
        prev_unary = _unary_minus(prev, t)
        prev = t
    return out


def format_script(text: str, libs=None) -> str:
    """Canonical form of a valid script. Raises ScriptError with the syntax problems otherwise."""
    script, errors = parse_syntax(text, libs)
    if script is None or errors:
        raise ScriptError(errors)
    toks, _ = tokenize(text, keep_comments=True)
    by_line: dict[int, list[Token]] = {}
    depth_at: dict[int, int] = {}
    depth = 0
    for t in toks:
        if t.kind == "indent":
            depth += 1
        elif t.kind == "dedent":
            depth = max(0, depth - 1)
        elif t.kind not in ("newline", "eof"):
            if t.line not in by_line:
                depth_at[t.line] = depth
            by_line.setdefault(t.line, []).append(t)
    lines: list[str] = []
    n_lines = len(split_lines(text))
    for ln in range(1, n_lines + 1):
        if ln in by_line:
            lines.append(INDENT * depth_at[ln] + _line_text(by_line[ln]))
        elif lines and lines[-1] != "":
            lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""
