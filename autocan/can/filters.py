"""Filters of the CAN screen: an id filter ("7E8, 100-1FF, !3C0"), a byte pattern ("02 ?? 0D") and the saved filter sets.

Id filter: hex ids and ranges separated by commas or spaces; "!" in front leaves something out; an "x" behind it means only 29-bit ids
and "1:" in front only bus 1. A message passes when it is in the list (or the list only leaves things out) and is not left out.
web/js/screens/can/filter.js parses the same syntax; tests/v8_can compares the two.
"""
from __future__ import annotations

import re
from typing import Any

from ..i18n import t as _t
from ..session.errors import BadRequest
from .store import JsonFile

MAX_TEXT = 4000
MAX_TERMS = 400
MAX_SETS = 100
_TERM = re.compile(r"^(!?)(?:(\d{1,2}):)?(?:0x)?([0-9a-f]{1,8})(x?)(?:-(?:0x)?([0-9a-f]{1,8})(x?))?$", re.I)


class IdFilter:
    def __init__(self, text: str = ""):
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise BadRequest(_t("Dit ID-filter is ongeldig."))
        self.include: list[tuple[int | None, int, int, bool]] = []
        self.exclude: list[tuple[int | None, int, int, bool]] = []
        terms = [w for w in re.split(r"[\s,;]+", text.strip()) if w]
        if len(terms) > MAX_TERMS:
            raise BadRequest(_t("Dit ID-filter is te lang."))
        for w in terms:
            m = _TERM.match(w)
            if not m:
                raise BadRequest(_t("Ik begrijp '{w}' niet in het ID-filter. Schrijf bv. 7E8, 100-1FF of !3C0.", w=w[:30]))
            neg, bus, lo_s, x1, hi_s, x2 = m.groups()
            lo = int(lo_s, 16)
            hi = int(hi_s, 16) if hi_s else lo
            if hi < lo:
                lo, hi = hi, lo
            (self.exclude if neg else self.include).append((int(bus) if bus else None, lo, hi, bool(x1 or x2)))
        self._memo: dict[tuple[int, int, bool], bool] = {}

    def __bool__(self) -> bool:
        return bool(self.include or self.exclude)

    @staticmethod
    def _in(terms: list, bus: int, arb: int, ext: bool) -> bool:
        return any(lo <= arb <= hi and (b is None or b == bus) and (ext or not x) for b, lo, hi, x in terms)

    def passes(self, bus: int, arb: int, ext: bool) -> bool:
        key = (bus, arb, ext)
        hit = self._memo.get(key)
        if hit is None:
            hit = (not self.include or self._in(self.include, *key)) and not self._in(self.exclude, *key)
            if len(self._memo) < 20_000:
                self._memo[key] = hit
        return hit


def byte_pattern(text: str | None) -> list[int | None] | None:
    """'02 ?? 0D' -> [2, None, 13]: compared from byte 0; None (no filter) for an empty text."""
    if not text:
        return None
    s = re.sub(r"[\s,]+", "", text)
    if len(s) % 2 or len(s) > 128 or not re.fullmatch(r"(?:[0-9a-fA-F]{2}|\?\?|\.\.)*", s):
        raise BadRequest(_t("Schrijf de bytes als hex, met ?? voor een byte die er niet toe doet, bv. 02 ?? 0D."))
    return [None if s[i:i + 2] in ("??", "..") else int(s[i:i + 2], 16) for i in range(0, len(s), 2)]


class FilterSets:
    """Named id filters on disk (<home>/can/filters.json), shared by the table and the stream."""

    def __init__(self, path):
        self._file = JsonFile(path, "filters")

    def list(self) -> list[dict]:
        return [s for s in self._file.items() if isinstance(s.get("name"), str) and isinstance(s.get("filter"), str)]

    def save(self, body: dict[str, Any]) -> list[dict]:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            raise BadRequest(_t("Geef het filter een naam (hoogstens 60 tekens)."))
        text = body.get("filter")
        if not IdFilter(text if isinstance(text, str) else "!"):       # also checks the syntax
            raise BadRequest(_t("Dit filter is leeg."))
        name = name.strip()
        rest = [s for s in self.list() if s["name"] != name]
        if len(rest) >= MAX_SETS:
            raise BadRequest(_t("Er zijn al {n} bewaarde filters. Verwijder er eerst een.", n=MAX_SETS))
        self._file.write(sorted([*rest, {"name": name, "filter": text.strip()}], key=lambda s: s["name"].lower()))
        return self.list()

    def delete(self, name: str) -> list[dict]:
        self._file.write([s for s in self.list() if s["name"] != name])
        return self.list()
