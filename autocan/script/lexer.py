"""Hand-written lexer: physical lines -> tokens with INDENT/DEDENT. Never raises on input; problems become Diagnostics."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import Diagnostic
from .limits import MAX_ERRORS, MAX_LINES, MAX_NAME_LEN, MAX_NUMBER_LEN, MAX_SOURCE_CHARS, MAX_STRING_LEN, MAX_TOKENS

KEYWORDS = frozenset({
    "script", "als", "anders", "zolang", "elke", "bij", "doe", "melding", "log", "lees", "vraag", "start", "stop",
    "markeer", "wacht", "zet", "en", "of", "niet", "waar", "onwaar", "ja", "nee", "aan", "uit", "gedurende", "cooldown",
    "is", "verouderd",
})
# opening -> accepted closing quotes; curly quotes appear after pasting from chat or a phone
_QUOTES = {'"': '"', "“": "”\"", "”": "”\"", "„": "”“\""}
_UNITS = {"ms": 0.001, "s": 1.0, "sec": 1.0, "m": 60.0, "min": 60.0, "u": 3600.0, "uur": 3600.0}
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*")
_NUM = re.compile(r"0[xX][0-9a-fA-F]+|[0-9]+(?:\.[0-9]+)?")
_UNIT = re.compile(r"[A-Za-z]+")
_TWO = ("<=", ">=", "==", "!=", "<>")
_ONE = "<>=+-*/%(),:|[]"
TAB_WIDTH = 4


@dataclass(frozen=True, slots=True)
class Token:
    kind: str      # name number duration string op kw newline indent dedent eof comment
    value: object  # keyword/name text, float, decoded string, operator
    line: int
    col: int
    raw: str = ""

    def show(self) -> str:
        if self.kind == "newline" or self.kind == "eof":
            return "einde van de regel"
        if self.kind == "indent" or self.kind == "dedent":
            return "de inspringing"
        return f'"{self.raw}"'


def split_lines(text: str) -> list[str]:
    return text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def scan_line(s: str, ln: int, start: int, toks: list[Token], errs: list[Diagnostic], keep_comments: bool) -> None:
    """Tokens of one line (or of an expression inside a text) from index `start`. Appends to toks and errs."""
    i, n = start, len(s)
    while i < n:
        c = s[i]
        col = i + 1
        if c in " \t":
            i += 1
        elif c == "#":
            if keep_comments:
                toks.append(Token("comment", s[i:].rstrip(), ln, col, s[i:].rstrip()))
            return
        elif c in _QUOTES:
            i = _scan_string(s, i, ln, toks, errs)
        elif c.isascii() and (c.isalpha() or c == "_"):
            m = _NAME.match(s, i)
            word = m.group(0)
            i = m.end()
            if len(word) > MAX_NAME_LEN:
                errs.append(Diagnostic(ln, col, f"Deze naam is te lang (maximum {MAX_NAME_LEN} tekens)."))
                continue
            low = word.lower()
            toks.append(Token("kw", low, ln, col, word) if low in KEYWORDS else Token("name", word, ln, col, word))
        elif c.isascii() and c.isdigit():
            i = _scan_number(s, i, ln, toks, errs)
        elif s[i:i + 2] in _TWO:
            toks.append(Token("op", s[i:i + 2], ln, col, s[i:i + 2]))
            i += 2
        elif c in _ONE:
            toks.append(Token("op", c, ln, col, c))
            i += 1
        else:
            shown = c if c.isprintable() else f"U+{ord(c):04X}"
            errs.append(Diagnostic(ln, col, f'Dit teken ken ik niet: "{shown}".'))
            i += 1


def _scan_number(s: str, i: int, ln: int, toks: list[Token], errs: list[Diagnostic]) -> int:
    col = i + 1
    m = _NUM.match(s, i)
    text = m.group(0)
    j = m.end()
    if len(text) > MAX_NUMBER_LEN:
        errs.append(Diagnostic(ln, col, f"Dit getal is te lang (maximum {MAX_NUMBER_LEN} tekens)."))
        return j
    hexa = text[:2].lower() == "0x"
    value = float(int(text, 16)) if hexa else float(text)
    u = _UNIT.match(s, j) if not hexa else None
    if u:
        unit = u.group(0).lower()
        if unit not in _UNITS:
            errs.append(Diagnostic(ln, col, f'Eenheid "{u.group(0)}" ken ik niet. Gebruik ms, s, m of u.'))
            return u.end()
        toks.append(Token("duration", value * _UNITS[unit], ln, col, s[i:u.end()]))
        return u.end()
    toks.append(Token("number", value, ln, col, text))
    return j


def _scan_string(s: str, i: int, ln: int, toks: list[Token], errs: list[Diagnostic]) -> int:
    col = i + 1
    closing = _QUOTES[s[i]]
    j = i + 1
    out: list[str] = []
    while j < len(s):
        c = s[j]
        if c == "\\" and j + 1 < len(s):
            nxt = s[j + 1]
            out.append({"n": " ", "t": " ", '"': '"', "\\": "\\"}.get(nxt, "\\" + nxt))
            j += 2
        elif c in closing:
            value = "".join(out)
            if len(value) > MAX_STRING_LEN:
                errs.append(Diagnostic(ln, col, f"Deze tekst is te lang (maximum {MAX_STRING_LEN} tekens)."))
            else:
                toks.append(Token("string", value, ln, col, s[i:j + 1]))
            return j + 1
        else:
            out.append(c)
            j += 1
    errs.append(Diagnostic(ln, col, "Deze tekst wordt niet afgesloten met een aanhalingsteken."))
    return len(s)


def tokenize(text: str, keep_comments: bool = False) -> tuple[list[Token], list[Diagnostic]]:
    """Tokens plus problems. A source over the size limits gives one Diagnostic and no tokens."""
    if len(text) > MAX_SOURCE_CHARS:
        return [Token("eof", "", 1, 1)], [Diagnostic(1, 1, f"Dit script is te groot (maximum {MAX_SOURCE_CHARS // 1024} kB).")]
    lines = split_lines(text)
    if len(lines) > MAX_LINES:
        return [Token("eof", "", 1, 1)], [Diagnostic(1, 1, f"Dit script is te lang (maximum {MAX_LINES} regels).")]
    toks: list[Token] = []
    errs: list[Diagnostic] = []
    stack = [0]
    for ln, s in enumerate(lines, 1):
        width, i = 0, 0
        while i < len(s) and s[i] in " \t":
            width += TAB_WIDTH if s[i] == "\t" else 1
            i += 1
        if i == len(s) or s[i] == "#":
            if keep_comments and i < len(s):
                toks.append(Token("comment", s[i:].rstrip(), ln, i + 1, s[i:].rstrip()))
            continue
        if width > stack[-1]:
            stack.append(width)
            toks.append(Token("indent", width, ln, 1))
        elif width < stack[-1]:
            while width < stack[-1]:
                stack.pop()
                toks.append(Token("dedent", width, ln, 1))
            if width != stack[-1]:
                errs.append(Diagnostic(ln, 1, "Deze regel springt niet even ver in als de regels erboven."))
                stack.append(width)
                toks.append(Token("indent", width, ln, 1))
        before = len(toks)
        scan_line(s, ln, i, toks, errs, keep_comments)
        if len(toks) > before:
            toks.append(Token("newline", "", ln, len(s) + 1))
        if len(toks) > MAX_TOKENS:
            errs.append(Diagnostic(ln, 1, "Dit script bevat te veel onderdelen."))
            return [Token("eof", "", ln, 1)], errs
        if len(errs) >= MAX_ERRORS:
            break
    last = len(lines)
    while len(stack) > 1:
        stack.pop()
        toks.append(Token("dedent", 0, last, 1))
    toks.append(Token("eof", "", last, 1))
    return toks, errs
