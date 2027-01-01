"""SENT (SAE J2716): the one-wire signal of pressure, angle and mass-air sensors, from a logic analyser or oscilloscope export (CSV).

One message, measured from falling edge to falling edge: 56 ticks to calibrate, a status nibble, one to six data nibbles, a check nibble.
A nibble of value v lasts 12 + v ticks; a tick is 3 to 90 µs. Optional: a pause to make every message equally long. The layout and the check
(x^4+x^3+x^2+1, start 0101) as Microchip describes them for its own hardware (onlinedocs.microchip.com, chapter "SENT") and Wikipedia
"SENT (protocol)". Some older sensors leave out the last zero nibble in the check: both ways are tried and the one that fits is named.
"""
from __future__ import annotations

import csv
import statistics
from typing import Iterator

from ...i18n import t as _t
from ...session.errors import BadRequest

MAX_ROWS, MAX_FRAMES = 4_000_000, 400_000
TICK_MIN, TICK_MAX = 2.4e-6, 110e-6             # 3 to 90 µs with the allowed 20 % clock error


def _step(crc: int, v: int) -> int:
    for _ in range(4):
        crc = (crc << 1) ^ (0x1D if crc & 8 else 0)
        crc &= 0x1F
    return (crc & 0xF) ^ v


def crc(nibbles: list[int], legacy: bool = False) -> int:
    """Recommended way: seed 5, every nibble, then one extra zero nibble. Legacy: without that last one."""
    c = 5
    for v in nibbles:
        c = _step(c, v)
    return c if legacy else _step(c, 0)


def _rows(text: str) -> Iterator[tuple[float, float]]:
    sep = next((c for c in ";\t" if c in text[:2000]), ",")
    for n, row in enumerate(csv.reader(text.replace("\0", "").splitlines(), delimiter=sep)):
        if n > MAX_ROWS:
            raise BadRequest(_t("Dit bestand is te groot."))
        try:
            cells = [float(x.replace(",", ".") if sep != "," else x) for x in row[:2]]
        except ValueError:
            continue                            # a header, or a line with words
        if len(cells) == 2:
            yield cells[0], cells[1]


def falling_edges(text: str) -> list[float]:
    """Moments (s) at which the line goes low. Also an oscilloscope voltage works: the middle between lowest and highest is the border."""
    rows = list(_rows(text))
    if len(rows) < 10:
        raise BadRequest(_t("Dit bestand heeft geen tijd in de eerste kolom en een niveau (0 of 1, of volt) in de tweede."))
    low, high = min(v for _t0, v in rows), max(v for _t0, v in rows)
    if high <= low:
        raise BadRequest(_t("De lijn verandert nooit in dit bestand."))
    border, gap = (low + high) / 2, (high - low) / 10
    out, up = [], rows[0][1] > border
    for ts, v in rows:
        if up and v < border - gap:
            out.append(ts)
            up = False
        elif not up and v > border + gap:
            up = True
    return out


def _runs(gaps: list[float], edges: list[float], near: float | None) -> list[tuple[float, float, list[int]]]:
    """(moment, tick, nibbles) of everything that looks like a message; `near` = the tick it must be close to."""
    runs: list[tuple[float, float, list[int]]] = []
    i = 0
    while i + 3 < len(gaps) and len(runs) < MAX_FRAMES:
        tick = gaps[i] / 56
        if not TICK_MIN <= tick <= TICK_MAX or (near and abs(tick / near - 1) > 0.25):
            i += 1
            continue
        nibbles, j = [], i + 1
        while j < len(gaps) and len(nibbles) < 8:
            n = round(gaps[j] / tick) - 12
            if not 0 <= n <= 15 or abs(gaps[j] / tick - n - 12) > 0.45:
                break
            nibbles.append(n)
            j += 1
        if len(nibbles) < 3:                    # no message started here: this was a pause or noise
            i += 1
            continue
        runs.append((edges[i], tick, nibbles))
        i = j
    return runs


def decode(edges: list[float]) -> dict:
    """{tick_us, frames: [{t, status, data, ok}], bad, legacy, slow}"""
    gaps = [b - a for a, b in zip(edges, edges[1:])]
    runs = _runs(gaps, edges, None)
    if runs:                                    # a long nibble can look like a calibration pulse: the usual tick decides
        runs = _runs(gaps, edges, statistics.median(t for _a, t, _n in runs))
    if not runs:
        raise BadRequest(_t("In dit bestand staat geen herkenbaar SENT-signaal."))
    length = statistics.mode(len(n) for _a, _b, n in runs)        # a last nibble that looks like a pause, or noise, must not decide
    good = [r for r in runs if len(r[2]) == length]
    score = {legacy: sum(crc(n[1:-1], legacy) == n[-1] for _a, _b, n in good) for legacy in (False, True)}
    legacy = score[True] > score[False]
    frames = [{"t": round(at - edges[0], 7), "status": n[0], "data": n[1:-1], "ok": crc(n[1:-1], legacy) == n[-1]} for at, _tick, n in good]
    return {"tick_us": round(statistics.median(t for _a, t, _n in good) * 1e6, 3), "nibbles": length - 2, "frames": frames, "legacy": legacy,
            "bad": sum(not f["ok"] for f in frames) + len(runs) - len(good), "slow": slow_messages(frames)}


def channels(data: list[int]) -> tuple[int, int | None]:
    """Two values of 12 bits: the first high nibble first, the second (when there are six nibbles) low nibble first, as sensors send it."""
    a = data[0] << 8 | data[1] << 4 | data[2] if len(data) >= 3 else int("".join(f"{x:X}" for x in data) or "0", 16)
    return a, (data[5] << 8 | data[4] << 4 | data[3]) if len(data) == 6 else None


def slow_messages(frames: list[dict]) -> list[dict]:
    """The short serial message: bit 3 of the status starts it, bit 2 carries one bit in each of 16 messages: number, 8 data bits, check."""
    out, bits = [], None
    for f in frames:
        if not f["ok"]:
            bits = None
            continue
        start, bit = f["status"] >> 3 & 1, f["status"] >> 2 & 1
        if start:
            bits = [bit]
        elif bits is not None:
            bits.append(bit)
            if len(bits) == 16:
                v = int("".join(map(str, bits)), 2)
                n = [v >> 12, v >> 8 & 15, v >> 4 & 15]
                if crc(n) == v & 15 or crc(n, True) == v & 15:
                    out.append({"t": f["t"], "id": v >> 12, "value": v >> 4 & 0xFF})
                bits = None
    return out


def to_csv(result: dict) -> str:
    lines = ["time_s,status,data_hex,signal_1,signal_2,check"]
    for f in result["frames"]:
        a, b = channels(f["data"])
        lines.append(f"{f['t']:.7f},{f['status']},{''.join(f'{x:X}' for x in f['data'])},{a},{'' if b is None else b},{'ok' if f['ok'] else 'wrong'}")
    return "\r\n".join(lines) + "\r\n"


def read(data: bytes) -> dict:
    from .described import text_of
    return decode(falling_edges(text_of(data)))
