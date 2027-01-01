"""NMEA 2000 (boats): names and values of the standard messages, and the fast packets that spread one message over several frames.

The message table is made from CANboat (Apache-2.0, see data/LICENSE-canboat-Apache-2.0). Frame layout of a fast packet, from the same
source: first byte = sequence (3 bits) + frame number (5 bits); frame 0 carries the length and 6 bytes, every next frame 7 bytes.
"""
from __future__ import annotations

import gzip
import json
import math
import struct
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from .described import Described, message, signal

NAME = "nmea2000"
FIRST_PGN, LAST_PGN = 0x1ED00, 0x1FFFF
MAX_LEN, MAX_OPEN, MAX_REPEAT, GAP = 223, 256, 32, 1.0


@lru_cache(maxsize=1)
def table() -> dict:
    with gzip.open(Path(__file__).parent / "data" / "nmea2000.json.gz", "rt", encoding="utf-8") as fh:
        return json.load(fh)


def pgn_of(arb_id: int) -> int:
    from ...obdx.j1939 import split_id
    return split_id(arb_id)[1]


def maybe(arb_id: int, extended: bool) -> bool:
    """Could be a boat message: 29 bits, data page 1, in the range of the standard messages. O(1), for the frame path."""
    return extended and (arb_id >> 24) & 3 == 1 and (arb_id >> 16) & 0xFF >= 0xED


def entry(pgn: int) -> dict | None:
    return (table()["pgns"].get(str(pgn)) or [None])[0]


def _variant(pgn: int, data: bytes) -> dict | None:
    """Some numbers have several layouts; the first byte says which one."""
    options = table()["pgns"].get(str(pgn)) or []
    for p in options:
        want = p["f"][0][9]
        if want is None or (data and data[0] == want):
            return p
    return None


class FastPackets:
    def __init__(self) -> None:
        self._open: dict[tuple, list] = {}

    def feed(self, key: tuple, data: bytes, ts: float) -> bytes | None:
        """`key` = (bus, id). The whole message when its last part arrives."""
        if len(data) < 3:
            return None
        seq, n = data[0] >> 5, data[0] & 0x1F
        k = (key, seq)
        if n == 0:
            if not 7 <= data[1] <= MAX_LEN:                          # shorter also happens with one frame, longer never
                return bytes(data[2:2 + data[1]]) if 0 < data[1] < 7 else None
            if len(self._open) >= MAX_OPEN:
                self._open.clear()
            self._open[k] = [data[1], bytearray(data[2:]), 1, ts]
            return None
        s = self._open.get(k)
        if s is None or n != s[2] or ts - s[3] > GAP:
            self._open.pop(k, None)
            return None
        s[1] += data[1:]
        s[2], s[3] = n + 1, ts
        if len(s[1]) < s[0]:
            return None
        del self._open[k]
        return bytes(s[1][:s[0]])


def _text(raw: bytes) -> str:
    raw = raw.split(b"\0")[0].split(b"\xff")[0]
    return "".join(c for c in raw.decode("latin-1").rstrip("@ ") if c.isprintable())


def _number(row: list, raw: int) -> float | int | None:
    _name, _kind, bits, factor, offset, signed, _unit, _words, tops, _m = row
    if tops and raw in range(((1 << (bits - 1)) if signed else (1 << bits)) - tops, (1 << (bits - 1)) if signed else (1 << bits)):
        return None                                                  # "no value", "out of range" and "reserved" are the highest numbers
    v = raw - (1 << bits) if signed and raw >> (bits - 1) else raw
    v = v * factor + offset
    return round(v, max(0, min(9, 2 - math.floor(math.log10(abs(factor)))))) if factor != 1 or offset % 1 else v


def _value(row: list, data: bytes, at: int) -> tuple[Any, str, int]:
    """(value, text, bits used) of the field at bit `at`. Value None = not available."""
    kind, bits, words = row[1], row[2], row[7]
    if kind == "STRING_LAU":                                         # length byte (itself included), 0 = UTF-16 / 1 = ASCII, text
        n = data[at // 8] if at // 8 < len(data) else 0
        raw = data[at // 8 + 2:at // 8 + n]
        text = raw.decode("utf-16-le", errors="replace").rstrip("\0") if n > 2 and data[at // 8 + 1] == 0 else _text(raw)
        return text or None, text, max(n, 1) * 8
    if kind == "STRING_LZ":
        n = data[at // 8] if at // 8 < len(data) else 0
        text = _text(data[at // 8 + 1:at // 8 + 1 + n])
        return text or None, text, (bits or (n + 1) * 8)
    if not bits or at + bits > len(data) * 8:
        raise IndexError
    if kind == "STRING_FIX":
        text = _text(data[at // 8:(at + bits) // 8])
        return text or None, text, bits
    raw = int.from_bytes(data, "little") >> at & ((1 << bits) - 1)
    if kind == "FLOAT":
        v = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
        return (None, "", bits) if not math.isfinite(v) else (round(v, 6), f"{v:.6g}".replace(".", ","), bits)
    if kind == "DECIMAL":
        text = "".join(f"{b:02d}" for b in raw.to_bytes(bits // 8, "little")) if all(b < 100 for b in raw.to_bytes(bits // 8, "little")) else ""
        return text or None, text, bits
    if kind == "BITLOOKUP":
        names = [v for k, v in table()["words"].get(words, {}).items() if raw >> int(k) & 1]
        return ", ".join(names) or "0", ", ".join(names) or "0", bits
    if kind in ("BINARY", "ISO_NAME"):
        text = raw.to_bytes((bits + 7) // 8, "little").hex(" ").upper()
        return text, text, bits
    v = _number(row, raw)
    if v is None:
        return None, "", bits
    if kind == "LOOKUP":
        word = table()["words"].get(words, {}).get(str(raw))
        return (word, word, bits) if word else (raw, str(raw), bits)
    if kind == "DATE":
        text = (date(1970, 1, 1) + timedelta(days=int(v))).isoformat()
        return text, text, bits
    if kind == "TIME":
        s = int(v) % 86400
        text = f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"
        return text, text, bits
    return v, (f"{v:.9f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)).replace(".", ","), bits


def decode(pgn: int, data: bytes) -> tuple[str, list[dict]] | None:
    """(name, signals) of a whole message. A field behind the end of a shorter message is left out."""
    p = _variant(pgn, data)
    if p is None:
        return None
    fields, rep = list(p["f"]), p["repeat"]
    head = fields[:rep[0]] if rep else fields
    out: list[dict] = []
    at, count = 0, None

    def read(rows: list, tail: str = "") -> None:
        nonlocal at, count
        for row in rows:
            value, text, bits = _value(row, data, at)
            at += bits
            if rep and rep[2] >= 0 and row is fields[rep[2]]:
                count = value
            if row[1] in ("RESERVED", "SPARE"):
                continue
            unit = row[6]
            out.append({"name": row[0] + tail, "value": value, "unit": unit, "text": f"{text} {unit}".strip() if value is not None else ""})
    try:
        read(head)
        if rep:
            for n in range(min(int(count) if isinstance(count, (int, float)) else MAX_REPEAT, MAX_REPEAT)):
                if at >= len(data) * 8:
                    break
                read(fields[rep[0]:rep[0] + rep[1]], f" {n + 1}")
    except (IndexError, ValueError, OverflowError, struct.error):
        pass                                                         # the message ends here
    return p["name"], [s for s in out if s["value"] is not None]


def described() -> Described:
    """As a loadable description: the one-frame messages can also be drawn as a graph."""
    messages = []
    for key, (p, *_more) in table()["pgns"].items():
        signals, at, seen = [], 0, set()
        for name, kind, bits, factor, offset, signed, unit, words, _tops, _m in p["f"]:
            if p["fast"] or not bits:
                break
            if kind in ("NUMBER", "LOOKUP", "DURATION", "TIME", "MMSI") and name not in seen:
                seen.add(name)
                choices = {int(k): v for k, v in table()["words"].get(words, {}).items()} if kind == "LOOKUP" else None
                signals.append(signal(name, at, bits, signed=bool(signed), factor=factor, offset=offset, unit=unit, choices=choices))
            at += bits
        messages.append(message(int(key) << 8, p["name"], p["len"] if p["fast"] else 8, signals, extended=True))
    return Described("n2k", messages, decoder=_row)


def _row(arb_id: int, data: bytes, whole: bytes | None = None) -> tuple[str, list[dict]] | None:
    """One line of the monitor or of a recording. A fast packet needs its whole message; a single frame of it only tells the name."""
    p = entry(pgn_of(arb_id))
    if p is None:
        return None
    if p["fast"]:
        return (decode(pgn_of(arb_id), whole) if whole else None) or (p["name"], [])
    return decode(pgn_of(arb_id), data)
