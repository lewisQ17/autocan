"""LIN description files (.ldf): frames, signals and how a raw value reads. Own small reader.

Written from the LIN 2.1/2.2A file format (public example file of the specification, and the grammar and test files of ldfparser, MIT,
Copyright (C) 2020 Balazs Eszes, read as a reference). Not read: schedules, node attributes and diagnostic signals, they carry no values.
"""
from __future__ import annotations

import re

from ...i18n import t as _t
from ...session.errors import BadRequest
from . import described
from .described import Described, message, signal

MAX_TOKENS = 2_000_000
_TOKEN = re.compile(r'"[^"\n]*"|[{};:,=]|[^\s{};:,="]+')
_COMMENT = re.compile(r'/\*|//[^\n]*|"[^"\n]*"')


def _bare(text: str) -> str:
    """The text without comments, in one pass: a pattern that looks for the end of every `/*` again takes hours on a damaged file."""
    out, at = [], 0
    while (m := _COMMENT.search(text, at)) is not None:
        if m.group(0).startswith('"'):
            out.append(text[at:m.end()])
            at = m.end()
            continue
        out.append(text[at:m.start()] + " ")
        at = m.end()
        if m.group(0) == "/*":
            end = text.find("*/", at)
            if end < 0:
                raise BadRequest(_t("Dit LDF-bestand is beschadigd."))
            at = end + 2
    return "".join(out) + text[at:]


def decode(ident: int, data: bytes) -> tuple[str, list[dict]] | None:
    """A LIN frame (0 to 63) with the LDF files that are loaded."""
    return described.decode("lin", ident & 0x3F, data)


def protected_id(ident: int) -> int:
    """The id with its two parity bits, as it goes over the wire."""
    b = [(ident >> i) & 1 for i in range(6)]
    return ident & 0x3F | (b[0] ^ b[1] ^ b[2] ^ b[4]) << 6 | (1 ^ b[1] ^ b[3] ^ b[4] ^ b[5]) << 7


def checksum(ident: int, data: bytes, enhanced: bool = True) -> int:
    """Sum with the carry added back, inverted. Enhanced also counts the protected id (not for the diagnostic frames 3C and 3D)."""
    total = protected_id(ident) if enhanced and ident < 0x3C else 0
    for byte in data:
        total += byte
        total = total - 255 if total > 255 else total
    return ~total & 0xFF


def _num(word: str) -> float:
    return int(word, 16) if word.lower().startswith("0x") else float(word)


def _tree(text: str) -> list:
    """Nested blocks: [words before '{', [children]] and statements [words]; words keep their order, separators are dropped except ':'."""
    root: list = []
    stack, words = [root], []
    for n, m in enumerate(_TOKEN.finditer(_bare(text))):
        tok = m.group(0)
        if n > MAX_TOKENS:
            raise BadRequest(_t("Dit bestand is te groot."))
        if tok == "{":
            if len(stack) > 20:
                raise BadRequest(_t("Dit LDF-bestand is beschadigd."))
            child: list = []
            stack[-1].append((words, child))
            stack.append(child)
            words = []
        elif tok == "}":
            if words:
                stack[-1].append((words, None))
                words = []
            if len(stack) == 1:
                raise BadRequest(_t("Dit LDF-bestand is beschadigd."))
            stack.pop()
        elif tok == ";":
            if words:
                stack[-1].append((words, None))
            words = []
        elif tok not in ",=":
            words.append(tok)
    return root


def parse(text: str) -> Described:
    if "LIN_description_file" not in text[:20000]:
        raise BadRequest(_t("Dit is geen LDF-bestand."))
    try:
        return _read(text)
    except (ValueError, IndexError, OverflowError):         # a size or scale that is no number: refuse, or values would be wrong
        raise BadRequest(_t("Dit LDF-bestand is beschadigd.")) from None


def _read(text: str) -> Described:
    blocks: dict[str, list] = {}
    for words, child in _tree(text):
        if child is not None and words:
            blocks.setdefault(words[0], []).extend(child)

    sizes = {}                                                               # name: size, first value, sender, receivers ({..} = bytes)
    for words, child in blocks.get("Signals", []):
        if len(words) > 2 and words[1] == ":":
            sizes[words[0]] = int(_num(words[2]))
    encodings: dict[str, tuple[dict[int, str], set[tuple[float, float, str]]]] = {}
    for words, child in blocks.get("Signal_encoding_types", []):
        choices, scales = {}, set()
        for w, _ in child or []:
            if w[0] == "logical_value" and len(w) > 1:
                choices[int(_num(w[1]))] = w[2].strip('"') if len(w) > 2 else w[1]
            elif w[0] == "physical_value" and len(w) > 4:
                scales.add((_num(w[3]), _num(w[4]), w[5].strip('"') if len(w) > 5 else ""))
        encodings[words[0]] = (choices, scales)
    coded = {}
    for words, _ in blocks.get("Signal_representation", []):
        for name in words[2:]:
            coded[name] = encodings.get(words[0], ({}, set()))

    out = Described("lin", [])
    for words, child in blocks.get("Frames", []):                            # name: id, sender, bytes { signal, first bit; }
        try:
            name, ident = words[0], int(_num(words[2]))
            length = int(_num(words[4])) if len(words) > 4 else 2 if ident < 32 else 4 if ident < 48 else 8      # LIN 1.3: the id says it
            if words[1] != ":" or not 0 <= ident <= 0x3F or not 1 <= length <= 8:
                raise ValueError
            signals = []
            for w, _ in child or []:
                size, start = sizes[w[0]], int(_num(w[1]))
                if not 1 <= size <= 64 or start + size > length * 8:
                    raise ValueError
                choices, scales = coded.get(w[0], ({}, set()))
                # one signal can have several scales for several ranges; then the raw number is shown, never a guess
                factor, offset, unit = next(iter(scales)) if len(scales) == 1 and next(iter(scales))[0] else (1, 0, "")
                signals.append(signal(w[0], start, size, factor=factor, offset=offset, unit=unit, choices=choices))
            out.messages.append(message(ident, name, length, signals))
        except (ValueError, KeyError, IndexError, OverflowError):
            out.left_out.append(words[0] if words else "?")
    return out
