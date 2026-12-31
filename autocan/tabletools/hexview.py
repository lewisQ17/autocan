"""Paged bytes and a whole-file overview of a calibration image. Read only."""
from __future__ import annotations

import math
import struct

from ..i18n import t as _t
from ..session.errors import BadRequest
from ..tune.model import DataType

PAGE_MAX = 1024
BUCKETS_MAX = 1024
VIEWS = ("u8", "s8", "u16", "s16", "u32", "f32")
_FMT = {"u8": "B", "s8": "b", "u16": "H", "s16": "h", "u32": "I", "s32": "i", "f32": "f"}


def _view(view: str) -> tuple[str, int]:
    v = {"i8": "s8", "i16": "s16", "float": "f32"}.get(view, view)
    if v not in VIEWS:
        raise BadRequest(_t("Kies als weergave u8, i8, u16, i16, u32 of float."))
    return v, DataType(v).size


def values_at(data: bytes, offset: int, count: int, view: str, big: bool) -> list:
    """`count` values of `view` from `offset`; fewer at the end of the file. A float that is no number is None (unknown)."""
    v, size = _view(view)
    n = max(0, min(count, (len(data) - offset) // size))
    out = list(struct.unpack_from(f"{'>' if big else '<'}{n}{_FMT[v]}", data, offset)) if n else []
    if v == "f32":
        out = [x if math.isfinite(x) else None for x in out]
    return out


def page(data: bytes, offset: int, length: int, view: str = "u8", big: bool = True, other: bytes | None = None) -> dict:
    v, size = _view(view)
    if not 0 <= offset < max(1, len(data)):
        raise BadRequest(_t("Dit adres ligt buiten het bestand (grootte {size} bytes).", size=len(data)))
    length = max(1, min(PAGE_MAX, length))
    chunk = data[offset:offset + length]
    diff = None
    if other is not None:
        diff = [i for i, b in enumerate(chunk) if offset + i >= len(other) or other[offset + i] != b]
    return {"offset": offset, "size": len(data), "view": v, "big_endian": big, "step": size, "bytes": chunk.hex(),
            "values": values_at(data, offset, len(chunk) // size, v, big), "diff": diff}


def overview(data: bytes, view: str = "u8", big: bool = True, buckets: int = 512, start: int = 0,
             length: int | None = None, other: bytes | None = None) -> dict:
    """The file (or a part) as at most `buckets` columns of lowest/highest value, with the columns that differ marked."""
    v, size = _view(view)
    start = max(0, min(start, max(0, len(data) - 1)))
    start -= start % size
    end = len(data) if length is None else min(len(data), start + max(size, length))
    buckets = max(1, min(BUCKETS_MAX, buckets))
    per = max(1, math.ceil((end - start) / size / buckets)) * size
    lo, hi, changed = [], [], []
    for a in range(start, end, per):
        b = min(end, a + per)
        vals = [x for x in values_at(data, a, (b - a) // size, v, big) if x is not None]
        lo.append(min(vals) if vals else None)
        hi.append(max(vals) if vals else None)
        changed.append(other is not None and data[a:b] != other[a:b])
    return {"start": start, "end": end, "size": len(data), "per_bucket": per, "view": v, "min": lo, "max": hi,
            "changed": changed}


def next_difference(data: bytes, other: bytes, after: int) -> int | None:
    """Offset of the next differing byte run after `after` (wraps), or None when the files are equal."""
    n = min(len(data), len(other))
    for lo, hi in ((after, n), (0, min(n, after))):
        for start in range(lo, hi, 4096):
            stop = min(hi, start + 4096)
            if data[start:stop] != other[start:stop]:
                return next(i for i in range(start, stop) if data[i] != other[i])
    return n if len(data) != len(other) and n < len(data) else None
