"""MoTeC .ld logs: read into a log, write a log or a lap session.

There is no public description from the maker. The layout (header, event, venue and vehicle records, a linked list of channels with
sample rate, number type and the four scaling numbers) is the one worked out by the community and written down in
github.com/gotzl/ldparser (GPL-3.0, commit 57935b7, read 2027-01-01); own code. So this is unofficial: a file made here was not
opened in MoTeC's own program, and every screen that offers it says that.

Scaling: value = (number / scale * 10^-decimals + shift) * multiplier.
"""
from __future__ import annotations

import math
import struct
from datetime import datetime
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest
from .trackfiles import solid

HEAD = struct.Struct("<I4xII20xI24xHHHI8sHHI4x16s16x16s16x64s64s64x64s64x1024xI66x64s126x")
EVENT = struct.Struct("<64s64s1024sH")
CHAN = struct.Struct("<IIIIHHHHhhhh32s8s12s40x")
MARK = 0x40
MAX_CHANNELS = 2000
MAX_SAMPLES = 5_000_000                                        # of all channels together
TYPES = {(7, 2): "e", (7, 4): "f", (0, 2): "h", (0, 4): "i", (3, 2): "h", (3, 4): "i", (5, 2): "h", (5, 4): "i", (8, 8): "d"}


def is_ld(head: bytes) -> bool:
    return len(head) >= 16 and head[:8] == b"\x40\0\0\0\0\0\0\0" and HEAD.size <= struct.unpack_from("<I", head, 8)[0] < 1 << 31


def _s(raw: bytes) -> str:
    return " ".join(raw.split(b"\0", 1)[0].decode("latin-1").split())


def parse(data: bytes) -> dict:
    """{"groups": one per channel, "start", "notes", "venue", "vehicle"} of an .ld file."""
    if not is_ld(data[:16]) or len(data) < HEAD.size:
        raise BadRequest(_t("Dit is geen .ld-log."))
    h = HEAD.unpack_from(data)
    groups, notes, seen, at, budget, odd = [], [], set(), h[1], MAX_SAMPLES, 0
    while at:
        if at in seen or len(seen) >= MAX_CHANNELS or at + CHAN.size > len(data):
            raise BadRequest(_t("Deze .ld-log is beschadigd of onvolledig."))
        seen.add(at)
        _prev, nxt, where, count, _n, family, width, rate, shift, mul, scale, dec, name, _short, unit = CHAN.unpack_from(data, at)
        at = nxt
        kind = TYPES.get((family, width))
        if kind is None or not scale or not mul or not 1 <= rate <= 10_000 or abs(dec) > 12 or not count:
            odd += 1
            continue
        if where + count * width > len(data) or count > budget:
            raise BadRequest(_t("Deze .ld-log is beschadigd of onvolledig."))
        budget -= count
        raw = struct.unpack_from(f"<{count}{kind}", data, where)
        ten = 10.0 ** -dec
        plain = (shift, mul, scale, dec) == (0, 1, 1, 0)
        vals = [None if not math.isfinite(x) else x if plain else (x / scale * ten + shift) * mul for x in raw]
        groups.append({"t": [i / rate for i in range(count)], "cols": [(_s(name) or f"kanaal {len(seen)}", _s(unit), vals)]})
    if not groups:
        raise BadRequest(_t("In deze .ld-log staan geen metingen die AutoCAN kan lezen."))
    if odd:
        notes.append(_t("{n} kanalen met een onbekend soort getal zijn weggelaten.", n=odd))
    start = 0.0
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            start = datetime.strptime(f"{_s(h[12])} {_s(h[13])}", fmt).timestamp()
            break
        except (ValueError, OSError, OverflowError):
            continue
    return {"groups": groups, "start": start, "notes": notes, "vehicle": _s(h[15]), "venue": _s(h[16])}


def _b(text: Any, n: int) -> bytes:
    return str(text or "").encode("latin-1", "replace")[:n - 1]


def write(t: list[float], cols: list[tuple[str, str, list]], *, start: float, rate: float, vehicle: str = "", venue: str = "",
          comment: str = "") -> tuple[bytes, list[str]]:
    """(.ld file, names of columns left out because too much was missing). `t` counts from 0 in steps of 1/rate."""
    hz = max(1, min(1000, round(rate)))
    good, left = [], []
    for name, unit, vals in cols:
        v = solid(t, vals)
        (good.append((name, unit, v)) if v is not None else left.append(name))
    if not good or len(t) < 2:
        raise BadRequest(_t("Er zijn te weinig meetpunten om een bestand te maken."))
    event_at = HEAD.size
    chan_at = event_at + EVENT.size
    data_at = chan_at + len(good) * CHAN.size
    when = datetime.fromtimestamp(start)
    out = bytearray(HEAD.pack(MARK, chan_at, data_at, event_at, 1, 0x4240, 0xF, 0x1F44, b"ADL", 420, 0xADB0, len(good),
                              when.strftime("%d/%m/%Y").encode(), when.strftime("%H:%M:%S").encode(), b"", _b(vehicle, 64), _b(venue, 64),
                              0xC81A4, _b(comment, 64)))
    out += EVENT.pack(b"AutoCAN", b"", _b(comment, 1024), 0)
    blob = bytearray()
    for i, (name, unit, v) in enumerate(good):
        place = unit == "deg" and all(abs(x) <= 200 for x in v)            # a position needs more digits than a 32 bit float has
        raw = struct.pack(f"<{len(v)}i", *[round(x * 1e7) for x in v]) if place else \
            struct.pack(f"<{len(v)}f", *[max(-3.4e38, min(3.4e38, x)) for x in v])
        out += CHAN.pack(chan_at + (i - 1) * CHAN.size if i else 0, chan_at + (i + 1) * CHAN.size if i + 1 < len(good) else 0,
                         data_at + len(blob), len(v), 0x2EE1 + i, 5 if place else 7, 4, hz, 0, 1, 1, 7 if place else 0,
                         _b(name, 32), _b(name, 8), _b(unit, 12))
        blob += raw
    return bytes(out + blob), left
