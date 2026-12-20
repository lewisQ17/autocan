"""Field boundaries and field kinds of an unknown CAN message, from bit-flip statistics. Pure functions.

Approach: READ (Marchetti & Stabili 2018, https://doi.org/10.1109/tifs.2018.2870826) and TANG (Nolan 2018), as summed up
in docs/research/datasources.md section 9. A physical value flips its low bits more often than its high bits, so walking
from most to least significant the flip rate rises; where it clearly falls again a new field starts. Counters and CRCs
are recognised first (READ phase 2). The CAN-D pipeline is deliberately not used (patent US 11780389, see V3.md).

Own choices, not taken from the papers (tuned on the simulator, see tests/decode/test_sim_truth.py):
- the drop test needs statistical weight (`_drop`), so three flips against one in a short capture is no boundary;
- byte order is chosen per message by how smooth the resulting values are.

Giorgio checksums are CRC-8 SAE J1850 (poly 0x1D, init 0) with a per-message final XOR (autocan/dbc/SOURCES.md, from
opendbc chryslercan.py): testing "crc ^ byte is constant" covers any final XOR. Same idea as session/learn.py.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from ..session.learn import crc8_j1850, detect_counters
from . import texts
from .bits import Run, iter_bits, position, run_from_chain, swapped, to_signed

MIN_SAMPLES_ANALYSIS = 30
DROP_LOG10 = 0.25               # a fall in flip rate of at least this many decades (factor 1.8) ...
DROP_SIGMA = 3.0                # ... that is also this many standard deviations of the flip count
COUNTER_WINDOW = 64
COUNTER_TOLERANCE = 1.5
CHECKSUM_WINDOW = 256
CHECKSUM_BFR = (0.35, 0.65)
ENUM_MAX_VALUES = 4
ENUM_MAX_BITS = 4
RANDOM_SMOOTHNESS = 0.67        # 1 - mean|step|/range of uniform noise (mean step = range/3)
MAX_UNCORRELATED_CONF = 0.7
FLAT_RATIO = 1.1                # bits this equal in flip count switch together: a group of flags
FIELD_COST = 0.5
ORPHAN_BITS = 3
ORPHAN_BFR = 0.02
ORPHAN_COST = 2.0
RISE_FACTOR = 4.0               # a jump this large after such a group starts a new field


@dataclass(slots=True)
class Found:
    run: Run
    kind: str                       # "waarde" | "teller" | "checksum" | "vlag" | "constant"
    signed: bool = False
    scale: float = 1.0
    offset: float = 0.0
    unit: str = ""
    name: str | None = None
    meaning: str | None = None
    confidence: float = 0.5
    source: str = "automatisch"
    enum: list[int] | None = None
    mux: tuple[Run, set[int]] | None = None      # (selector, values for which this field exists)
    is_float: bool = False

    def value(self, big: int, little: int) -> float | int | None:
        if self.is_float:
            return None
        if self.mux is not None and self.mux[0].raw(big, little) not in self.mux[1]:
            return None
        raw = self.run.raw(big, little)
        if self.signed:
            raw = to_signed(raw, self.run.length)
        if self.scale == 1.0 and self.offset == 0.0:
            return raw
        return round(raw * self.scale + self.offset, 6)


def chain_big(dlc: int) -> list[tuple[int, int]]:
    return [(b, bit) for b in range(dlc) for bit in range(7, -1, -1)]


def chain_little(dlc: int) -> list[tuple[int, int]]:
    return [(b, bit) for b in range(dlc - 1, -1, -1) for bit in range(7, -1, -1)]


def _drop(prev: int, cur: int) -> bool:
    """Does the flip count clearly fall from `prev` (more significant side) to `cur`?"""
    if prev - cur < DROP_SIGMA * math.sqrt(prev + cur + 1):
        return False
    return math.log10((prev + 0.5) / (cur + 0.5)) >= DROP_LOG10


def split(chain: list[tuple[int, int]], flips: list[int], dlc: int, reserved: int) -> list[list[tuple[int, int]]]:
    """Runs of active bits in chain order, cut where a bit is reserved or constant and where the flip rate falls."""
    runs: list[list[tuple[int, int]]] = []
    cur: list[tuple[int, int]] = []
    prev, low, high = 0, 0, 0
    for byte, bit in chain:
        p = position(byte, bit, dlc)
        f = flips[p]
        if f == 0 or (reserved >> p) & 1:
            if cur:
                runs.append(cur)
                cur = []
            continue
        flat_group = len(cur) >= 2 and high <= low * FLAT_RATIO
        if cur and (_drop(prev, f) or (flat_group and f >= prev * RISE_FACTOR)):
            runs.append(cur)
            cur = []
        if not cur:
            low, high = f, f
        cur.append((byte, bit))
        prev, low, high = f, min(low, f), max(high, f)
    if cur:
        runs.append(cur)
    return runs


def _flag_bits_apart(runs: list[list[tuple[int, int]]], samples: list[int], dlc: int) -> list[list[tuple[int, int]]]:
    """Cut short runs whose bits switch independently. Bits of one number flip together through carries; flags do not."""
    out: list[list[tuple[int, int]]] = []
    for run in runs:
        if not 2 <= len(run) <= 4:
            out.append(run)
            continue
        cur = [run[0]]
        for a, b in zip(run, run[1:]):
            pa, pb = position(a[0], a[1], dlc), position(b[0], b[1], dlc)
            only_a = both = 0
            for x, y in zip(samples, samples[1:]):
                d = x ^ y
                fa, fb = (d >> pa) & 1, (d >> pb) & 1
                only_a += fa and not fb
                both += fa and fb
            if only_a and only_a >= both:          # the higher bit moves on its own at least as often as with a carry
                out.append(cur)
                cur = [b]
            else:
                cur.append(b)
        out.append(cur)
    return out


def smoothness(values: list[int]) -> float:
    """1 for a slowly moving value, about 0.67 for noise, lower for a sawtooth."""
    if len(values) < 2:
        return 0.0
    span = max(values) - min(values)
    if span == 0:
        return 0.0
    total = 0
    prev = values[0]
    for v in values[1:]:
        total += abs(v - prev)
        prev = v
    return 1.0 - (total / (len(values) - 1)) / span


def _series(run: Run, samples: list[int], little: list[int]) -> list[int]:
    shift, mask = run.shift, (1 << run.length) - 1
    src = samples if run.order == "big" else little
    return [(v >> shift) & mask for v in src]


def _score(runs: list[Run], samples: list[int], little: list[int], flips: list[int], n: int) -> float:
    """Smooth bits count for an order; loose fast little fields count against it. A wrong byte order glues the top of one
    value to the bottom of another (still smooth) and leaves the real low bits behind as flags that flip far too often."""
    total = -FIELD_COST * len(runs)
    for run in runs:
        s = smoothness(_series(run, samples, little))
        total += max(0.0, s - RANDOM_SMOOTHNESS) / (1.0 - RANDOM_SMOOTHNESS) * run.length
        if run.length <= ORPHAN_BITS and max(flips[p] for p in iter_bits(run.mask)) / max(1, n - 1) > ORPHAN_BFR:
            total -= ORPHAN_COST * run.length
    return total


def _signed(values: list[int], length: int) -> bool:
    """Signed when two's complement removes jumps the unsigned reading has: a value crossing zero, not one crossing the middle."""
    if length < 4:
        return False
    half = 1 << (length - 1)
    un = sum(1 for a, b in zip(values, values[1:]) if abs(a - b) > half)
    if not un:
        return False
    sv = [to_signed(v, length) for v in values]
    si = sum(1 for a, b in zip(sv, sv[1:]) if abs(a - b) > half)
    return si < un


# ---- counters and checksums -----------------------------------------------------------------------
def _sum8(b: bytes) -> int:
    return sum(b) & 0xFF


def _xor8(b: bytes) -> int:
    out = 0
    for x in b:
        out ^= x
    return out


def find_checksum(payloads: Counter[bytes], candidates: list[int]) -> tuple[int, int] | None:
    """(byte position, number of different bodies) of a byte that is a CRC-8 J1850 / sum / XOR of the bytes before it.

    A sum or XOR over one moving byte is just a mirror of that byte, so those two need at least two moving bytes."""
    total = sum(payloads.values())
    for pos in candidates:
        bodies = {d[:pos] + d[pos + 1:] for d in payloads}
        if len(bodies) < 3:
            continue
        moving = sum(1 for column in zip(*bodies) if len(set(column)) > 1)
        for fn in (crc8_j1850, _sum8, _xor8):
            if fn is not crc8_j1850 and moving < 2:
                continue
            votes: Counter[int] = Counter()
            for d, c in payloads.items():
                votes[fn(d[:pos] if pos else d[1:]) ^ d[pos]] += c
            if votes.most_common(1)[0][1] / total >= 0.98:
                return pos, len(bodies)
    return None


def _byte_bfr(flips: list[int], n: int, dlc: int, byte: int) -> list[float]:
    return [flips[position(byte, bit, dlc)] / max(1, n - 1) for bit in range(8)]


def _checksum_field(flips: list[int], n: int, samples: list[int], dlc: int) -> Found | None:
    if dlc < 2:
        return None
    window = samples[-CHECKSUM_WINDOW:]
    payloads = Counter(v.to_bytes(dlc, "big") for v in window)
    candidates = [b for b in range(dlc - 1, -1, -1) if sum(r > 0 for r in _byte_bfr(flips, n, dlc, b)) >= 4]
    hit = find_checksum(payloads, candidates)
    if hit is not None:
        pos, bodies = hit
        return Found(_byte_run(pos, dlc), "checksum", meaning=texts.CHECKSUM_NL, confidence=0.95 if bodies >= 8 else 0.7)
    # READ's fallback: every bit of the last byte flips about half the time. Not proof, so it says so.
    last = dlc - 1
    prev_lsb = flips[position(last - 1, 0, dlc)] / max(1, n - 1)
    if n >= 100 and all(CHECKSUM_BFR[0] <= r <= CHECKSUM_BFR[1] for r in _byte_bfr(flips, n, dlc, last)) and not 0.05 < prev_lsb < CHECKSUM_BFR[0]:
        return Found(_byte_run(last, dlc), "checksum", meaning=texts.CHECKSUM_GUESS_NL, confidence=0.4)
    return None


def _byte_run(byte: int, dlc: int) -> Run:
    return run_from_chain([(byte, bit) for bit in range(7, -1, -1)], "big", dlc)


def _counter_width(flips: list[int], n: int, dlc: int, byte: int, lsb: int, width: int) -> int:
    """READ's counter rule: the flip rate halves with every bit up from the lsb (1, 0.5, 0.25 ...). A detection over a
    whole byte whose upper part is really a slow neighbouring value is narrowed to the bits that follow this rule."""
    first = flips[position(byte, lsb, dlc)] / max(1, n - 1)
    if first < 0.5:
        return width
    for j in range(1, width):
        rate = flips[position(byte, lsb + j, dlc)] / max(1, n - 1)
        expected = first / (1 << j)
        if not expected / COUNTER_TOLERANCE <= rate <= expected * COUNTER_TOLERANCE:
            return j
    return width


def _counter_fields(flips: list[int], n: int, samples: list[int], dlc: int, reserved: int) -> list[Found]:
    seq = [v.to_bytes(dlc, "big") for v in samples[-COUNTER_WINDOW:]]
    out = []
    for byte, lsb, width in sorted(detect_counters(seq), key=lambda c: -c[2]):     # the widest of overlapping detections
        width = _counter_width(flips, n, dlc, byte, lsb, width)
        if width < 2:
            continue
        run = run_from_chain([(byte, bit) for bit in range(lsb + width - 1, lsb - 1, -1)], "big", dlc)
        if not run.mask & reserved:
            reserved |= run.mask
            out.append(Found(run, "teller", meaning=texts.COUNTER_NL, confidence=0.9))
    return out


# ---- one message ----------------------------------------------------------------------------------
def analyse(dlc: int, flips: list[int], n: int, samples: list[int], long_samples: list[int] | None = None) -> list[Found]:
    """Every field of an unknown message, sorted by first bit. `samples` are consecutive payloads; `long_samples` a
    slower, longer series (the shape of slow values only shows over time). Constants are returned as fields too."""
    if n < MIN_SAMPLES_ANALYSIS or len(samples) < 2:
        return []
    found: list[Found] = []
    reserved = 0
    chk = _checksum_field(flips, n, samples, dlc)
    if chk is not None:
        found.append(chk)
        reserved |= chk.run.mask
    for c in _counter_fields(flips, n, samples, dlc, reserved):
        found.append(c)
        reserved |= c.run.mask

    shape = long_samples if long_samples and len(long_samples) >= 30 else samples
    shape_le = [swapped(v, dlc) for v in shape]
    options: list[tuple[float, str, list[Run]]] = []
    for order, chain in (("big", chain_big(dlc)), ("little", chain_little(dlc))):
        cut = _flag_bits_apart(split(chain, flips, dlc, reserved), samples, dlc)
        runs = [run_from_chain(r, order, dlc) for r in cut]
        options.append((_score(runs, shape, shape_le, flips, n), order, runs))
    best = max(options, key=lambda o: (round(o[0], 6), o[1] == "big"))
    for run in best[2]:
        found.append(_classify(run, n, shape, shape_le))
        reserved |= run.mask

    found.extend(_constants(dlc, flips, reserved))
    found.sort(key=lambda f: _first_bit(f.run))
    return found


def _first_bit(run: Run) -> int:
    return run.dlc * 8 - run.mask.bit_length()


def _classify(run: Run, n: int, shape: list[int], shape_le: list[int]) -> Found:
    values = _series(run, shape, shape_le)
    distinct = sorted(set(values))
    if run.length == 1:
        return Found(run, "vlag", enum=distinct, confidence=0.6)
    if len(distinct) <= ENUM_MAX_VALUES and run.length <= ENUM_MAX_BITS:
        return Found(run, "vlag", enum=distinct, confidence=0.5)
    s = smoothness(values)
    conf = min(MAX_UNCORRELATED_CONF, 0.3 + 0.3 * max(0.0, (s - RANDOM_SMOOTHNESS) / (1 - RANDOM_SMOOTHNESS)) + min(0.1, n / 50000))
    return Found(run, "waarde", signed=_signed(values, run.length), confidence=round(conf, 2))


def _constants(dlc: int, flips: list[int], taken: int) -> list[Found]:
    out: list[Found] = []
    cur: list[tuple[int, int]] = []

    def flush() -> None:
        nonlocal cur
        if cur:
            out.append(Found(run_from_chain(cur, "big", dlc), "constant", confidence=0.9))
            cur = []

    for byte, bit in chain_big(dlc):
        p = position(byte, bit, dlc)
        if flips[p] == 0 and not (taken >> p) & 1:
            cur.append((byte, bit))
        else:
            flush()
    flush()
    return out
