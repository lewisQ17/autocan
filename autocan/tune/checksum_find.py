"""Checksum finder for the owner's OWN ECU dumps (docs/V7.md, owner policy 2026-12-20).

Goal: help the owner derive the checksum scheme of his own images (e.g. Marelli MM10JA) where no public source exists, by
testing common integrity checksums over candidate ranges and checking which stored values match, across 1..N images of the
same ECU family (different calibrations). Integrity checksums only: additive sums, CRC16, CRC32, Adler32.

Not in scope, by design: signatures (RSA/ECDSA) cannot be recomputed without the OEM private key. A block that looks like
one (a high-entropy run of about 128/256/512 bytes between structured data) is reported as "handtekening: kan niet nagemaakt
worden" and is never used as a checksum location. No seed-key, no encryption, no OEM algorithms are shipped here.

Speed: everything runs in C where the stdlib allows it. CRC-32 variants with polynomial 0x04C11DB7 use zlib (the
non-reflected ones through bit-reversed bytes), CRC-16 variants with polynomial 0x1021 use binascii.crc_hqx the same way,
sums use prefix-sum arrays (O(1) per range). CRC-16/ARC, CRC-16/MODBUS and CRC-32C have no stdlib helper; they run in pure
Python, only over aligned blocks and user ranges, and the time budget may cut them short (reported honestly).

Results are hypotheses about the owner's data. A match proves only that these bytes follow this formula in these images;
it does not prove the ECU accepts a corrected image. Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

from ..i18n import t as _t
import binascii
import re
import struct
import time
import zlib
from array import array
from dataclasses import dataclass
from itertools import accumulate
from typing import Any, Callable, Iterable

from .checksum import ChecksumError

M16 = 0xFFFF
M32 = 0xFFFFFFFF
MIN_LEN = 16                      # shortest data range tested
MAX_IMAGES = 16
MAX_SIZE = 32 * 1024 * 1024
MAX_LAYOUT_RUNS = 24              # longest padding runs whose edges become boundaries
PAD_RUN = 64                      # bytes of 0x00/0xFF that count as padding
SIG_SIZES = (128, 256, 512)
SIG_WINDOW = 32
SIG_DISTINCT = 27                 # distinct byte values in a 32-byte window that look random (random data: ~30)
SLOW_CHUNK = 1 << 16

SIG_TEXT = ("Mogelijke handtekening (hoge willekeur, ongeveer {n} bytes): handtekening: kan niet nagemaakt worden. "
            "AutoCAN zoekt of corrigeert hier niets.")

_REV = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _rev16(x: int) -> int:
    return int(f"{x & M16:016b}"[::-1], 2)


def _rev32(x: int) -> int:
    return int(f"{x & M32:032b}"[::-1], 2)


class _Timeout(Exception):
    pass


# ---- algorithms ---------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Crc:
    init: int
    update: Callable[[int, Any, Any, float], int]     # (state, data view, bit-reversed view, deadline) -> state
    final: Callable[[int], int]


def _refl_table(poly: int, bits: int) -> tuple[int, ...]:
    out = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ poly if c & 1 else c >> 1
        out.append(c & ((1 << bits) - 1))
    return tuple(out)


def _slow_refl(table: tuple[int, ...]) -> Callable[[int, Any, Any, float], int]:
    def upd(st: int, mv: Any, _rmv: Any, deadline: float) -> int:
        t = table
        for off in range(0, len(mv), SLOW_CHUNK):
            if time.monotonic() > deadline:
                raise _Timeout
            for b in mv[off:off + SLOW_CHUNK]:
                st = t[(st ^ b) & 0xFF] ^ (st >> 8)
        return st
    return upd


_T_ARC = _refl_table(0xA001, 16)
_T_C32C = _refl_table(0x82F63B78, 32)


def _zlib(st: int, mv: Any, _r: Any, _d: float) -> int:
    return zlib.crc32(mv, st)


def _zlib_rev(st: int, _mv: Any, rmv: Any, _d: float) -> int:
    return zlib.crc32(rmv, st)


def _hqx(st: int, mv: Any, _r: Any, _d: float) -> int:
    return binascii.crc_hqx(mv, st)


def _hqx_rev(st: int, _mv: Any, rmv: Any, _d: float) -> int:
    return binascii.crc_hqx(rmv, st)


def _adler(st: int, mv: Any, _r: Any, _d: float) -> int:
    return zlib.adler32(mv, st)


# Non-reflected CRC-32 (poly 0x04C11DB7, init I, no final xor) = bit-reverse of the reflected register over bit-reversed
# bytes; zlib computes the reflected one with pre/post inversion, so its state starts at ~rev32(I) and ends inverted.
_CRCS: dict[str, tuple[str, int, bool, _Crc]] = {
    # id: (Dutch label, bits, slow, stream)
    "crc32": ("CRC-32 (IEEE/zlib)", 32, False, _Crc(0, _zlib, lambda s: s & M32)),
    "crc32_mpeg2": ("CRC-32/MPEG-2 (0x04C11DB7, niet gespiegeld, begin FFFFFFFF)", 32, False,
                    _Crc(~_rev32(M32) & M32, _zlib_rev, lambda s: _rev32(~s & M32))),
    "crc32_msb0": ("CRC-32 0x04C11DB7, niet gespiegeld, begin 0, zonder eind-xor", 32, False,
                   _Crc(~_rev32(0) & M32, _zlib_rev, lambda s: _rev32(~s & M32))),
    "adler32": ("Adler-32", 32, False, _Crc(1, _adler, lambda s: s & M32)),
    "crc16_xmodem": ("CRC-16/XMODEM (0x1021, begin 0)", 16, False, _Crc(0, _hqx, lambda s: s & M16)),
    "crc16_ccitt_false": ("CRC-16/CCITT-FALSE (0x1021, begin FFFF)", 16, False, _Crc(M16, _hqx, lambda s: s & M16)),
    "crc16_kermit": ("CRC-16/KERMIT (0x1021 gespiegeld, begin 0)", 16, False,
                     _Crc(_rev16(0), _hqx_rev, lambda s: _rev16(s))),
    "crc16_x25": ("CRC-16/X-25 (0x1021 gespiegeld, begin en eind-xor FFFF)", 16, False,
                  _Crc(_rev16(M16), _hqx_rev, lambda s: _rev16(s) ^ M16)),
    "crc16_arc": ("CRC-16/ARC (0x8005 gespiegeld, begin 0)", 16, True, _Crc(0, _slow_refl(_T_ARC), lambda s: s & M16)),
    "crc16_modbus": ("CRC-16/MODBUS (0x8005 gespiegeld, begin FFFF)", 16, True,
                     _Crc(M16, _slow_refl(_T_ARC), lambda s: s & M16)),
    "crc32c": ("CRC-32C (Castagnoli)", 32, True, _Crc(M32, _slow_refl(_T_C32C), lambda s: (s ^ M32) & M32)),
}

_SUMS: dict[str, tuple[str, int, int, str]] = {
    # id: (Dutch label, bits of the stored value, unit in bytes, struct format of one unit)
    "sum8": ("Som van bytes in 8 bit", 8, 1, "B"),
    "sum16_bytes": ("Som van bytes in 16 bit", 16, 1, "B"),
    "sum32_bytes": ("Som van bytes in 32 bit", 32, 1, "B"),
    "sum16_words16_le": ("Som van 16-bitwoorden (little-endian) in 16 bit", 16, 2, "<H"),
    "sum16_words16_be": ("Som van 16-bitwoorden (big-endian) in 16 bit", 16, 2, ">H"),
    "sum32_words16_le": ("Som van 16-bitwoorden (little-endian) in 32 bit", 32, 2, "<H"),
    "sum32_words16_be": ("Som van 16-bitwoorden (big-endian) in 32 bit", 32, 2, ">H"),
    "sum32_words32_le": ("Som van 32-bitwoorden (little-endian) in 32 bit", 32, 4, "<I"),
    "sum32_words32_be": ("Som van 32-bitwoorden (big-endian) in 32 bit", 32, 4, ">I"),
}

TRANSFORMS_CRC = ("none", "not")
TRANSFORMS_SUM = ("none", "not", "neg")
_TRANSFORM_NL = {"none": "", "not": ", bitgewijs omgekeerd (one's complement)", "neg": ", negatief (two's complement)"}


def algorithms() -> list[dict]:
    out = [{"id": k, "label": v[0], "bits": v[1], "kind": "crc", "slow": v[2]} for k, v in _CRCS.items()]
    out += [{"id": k, "label": v[0], "bits": v[1], "kind": "som", "slow": False} for k, v in _SUMS.items()]
    return out


def bits_of(algo: str) -> int:
    if algo in _CRCS:
        return _CRCS[algo][1]
    if algo in _SUMS:
        return _SUMS[algo][1]
    raise ChecksumError(_t("Onbekend checksumalgoritme '{algo}'.", algo=algo))


def transforms_of(algo: str) -> tuple[str, ...]:
    return TRANSFORMS_CRC if algo in _CRCS else TRANSFORMS_SUM


def unit_of(algo: str) -> int:
    return _SUMS[algo][2] if algo in _SUMS else 1


def apply_transform(value: int, transform: str, bits: int) -> int:
    mask = (1 << bits) - 1
    if transform == "none":
        return value & mask
    if transform == "not":
        return ~value & mask
    if transform == "neg":
        return -value & mask
    raise ChecksumError(_t("Onbekende bewerking '{transform}'.", transform=transform))


def compute(algo: str, data: bytes) -> int:
    """Raw value of `algo` over all of `data` (no transform)."""
    data = bytes(data)
    if algo in _SUMS:
        _l, bits, unit, fmt = _SUMS[algo]
        if len(data) % unit:
            raise ChecksumError(_t("De lengte past niet bij de woordgrootte van deze som."))
        total = sum(data) if unit == 1 else sum(struct.unpack(f"{fmt[0]}{len(data) // unit}{fmt[1]}", data))
        return total & ((1 << bits) - 1)
    if algo in _CRCS:
        c = _CRCS[algo][3]
        return c.final(c.update(c.init, memoryview(data), memoryview(data.translate(_REV)), float("inf")))
    raise ChecksumError(_t("Onbekend checksumalgoritme '{algo}'.", algo=algo))


# ---- signatures ---------------------------------------------------------------------------------------------------------
def signature_candidates(data: bytes) -> list[tuple[int, int]]:
    """[(start, end)] of runs of random-looking 32-byte windows whose length is about 128/256/512 bytes and that sit
    between structured (non-random) data. A whole random image yields nothing (one long run)."""
    data = bytes(data)
    n = len(data) // SIG_WINDOW
    flags = [len(set(data[i * SIG_WINDOW:(i + 1) * SIG_WINDOW])) >= SIG_DISTINCT for i in range(n)]
    out = []
    i = 0
    while i < n:
        if not flags[i]:
            i += 1
            continue
        j = i
        while j < n and flags[j]:
            j += 1
        length = (j - i) * SIG_WINDOW
        if i > 0 and j < n and any(abs(length - s) <= SIG_WINDOW for s in SIG_SIZES):
            # widen by one window on each side: the block need not be aligned to the window grid
            out.append((max(0, (i - 1) * SIG_WINDOW), min(len(data), (j + 1) * SIG_WINDOW)))
        i = j
    return out


def _overlaps(a: int, b: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(a < e and s < b for s, e in spans)


# ---- candidate ranges ---------------------------------------------------------------------------------------------------
def _layout_boundaries(data: bytes) -> set[int]:
    runs = [(m.end() - m.start(), m.start(), m.end())
            for m in re.finditer(rb"\xff{%d,}|\x00{%d,}" % (PAD_RUN, PAD_RUN), data)]
    runs.sort(reverse=True)
    out: set[int] = set()
    for _n, s, e in runs[:MAX_LAYOUT_RUNS]:
        out.update((s, e))
    return out


def _aligned_blocks(size: int) -> set[tuple[int, int]]:
    out = set()
    b = 1 << (size.bit_length() - 1)
    smallest = max(256, size >> 8)
    while b >= smallest:
        for s in range(0, size - b + 1, b):
            out.add((s, s + b))
        b >>= 1
    return out


def _check_range(r: Any, size: int) -> tuple[int, int]:
    try:
        s, e = int(r[0]), int(r[1])
    except (TypeError, ValueError, IndexError):
        raise ChecksumError(_t("Een gebied is een paar (begin, einde).")) from None
    if not (0 <= s < e <= size) or e - s < MIN_LEN:
        raise ChecksumError(_t("Het gebied {s}-{e} ligt niet binnen het beeld of is korter dan {MIN_LEN} bytes.", s=s, e=e, MIN_LEN=MIN_LEN))
    return s, e


# ---- search -------------------------------------------------------------------------------------------------------------
@dataclass
class _Img:
    data: bytes
    rev: bytes | None = None
    prefix: dict | None = None

    def reversed(self) -> bytes:
        if self.rev is None:
            self.rev = self.data.translate(_REV)
        return self.rev

    def prefix_for(self, algo: str, phase: int) -> array:
        if self.prefix is None:
            self.prefix = {}
        _l, _bits, unit, fmt = _SUMS[algo]
        key = (unit, fmt, phase)
        p = self.prefix.get(key)
        if p is None:
            if unit == 1:
                p = array("Q", accumulate(self.data, initial=0))
            else:
                count = (len(self.data) - phase) // unit
                words = struct.unpack(f"{fmt[0]}{count}{fmt[1]}", self.data[phase:phase + count * unit])
                p = array("Q", accumulate(words, initial=0))
            self.prefix[key] = p
        return p

    def sum_range(self, algo: str, s: int, e: int) -> int | None:
        unit = _SUMS[algo][2]
        if (e - s) % unit:
            return None
        phase = s % unit
        p = self.prefix_for(algo, phase)
        return (p[(e - phase) // unit] - p[(s - phase) // unit]) & ((1 << _SUMS[algo][1]) - 1)

    def crc_range(self, algo: str, s: int, e: int) -> int:
        c = _CRCS[algo][3]
        mv = memoryview(self.data)[s:e]
        rmv = memoryview(self.reversed())[s:e]
        return c.final(c.update(c.init, mv, rmv, float("inf")))

    def value(self, algo: str, s: int, e: int) -> int | None:
        return self.sum_range(algo, s, e) if algo in _SUMS else self.crc_range(algo, s, e)


def _placements(ranges: Iterable[tuple[int, int]], width: int, size: int) -> list[tuple[int, int, int, str]]:
    """[(data_start, data_end, store_at, placement)] for each range: stored right after, in the last bytes, in the first
    bytes, or right before."""
    out = set()
    for s, e in ranges:
        for ds, de, at, label in ((s, e, e, "achter"), (s, e - width, e - width, "einde"),
                                  (s + width, e, s, "begin"), (s, e, s - width, "voor")):
            if de - ds >= MIN_LEN and 0 <= at and at + width <= size and not (at < de and ds < at + width):
                out.add((ds, de, at, label))
    return sorted(out)


def _stored(data: bytes, at: int, width: int) -> tuple[int, int] | None:
    raw = data[at:at + width]
    if raw in (b"\x00" * width, b"\xff" * width):
        return None                       # erased/empty bytes: no evidence
    return int.from_bytes(raw, "big"), int.from_bytes(raw, "little")


def find(images: list[bytes], *, ranges: Iterable[Any] | None = None, boundaries: Iterable[int] | None = None,
         budget_s: float = 120.0, max_results: int = 25, algorithms: Iterable[str] | None = None) -> dict:
    """Rank checksum hypotheses for 1..N same-size images of one ECU family. Read-only; changes nothing."""
    imgs = [bytes(x) for x in (images or [])]
    if not imgs:
        raise ChecksumError(_t("Geef minstens één beeld."))
    if len(imgs) > MAX_IMAGES:
        raise ChecksumError(_t("Te veel beelden (maximaal {MAX_IMAGES}).", MAX_IMAGES=MAX_IMAGES))
    size = len(imgs[0])
    if any(len(x) != size for x in imgs):
        raise ChecksumError(_t("Alle beelden moeten even groot zijn (zelfde ECU-familie, zelfde leesgebied)."))
    if size < 4 * MIN_LEN or size > MAX_SIZE:
        raise ChecksumError(_t("Het beeld is te klein of te groot (maximaal 32 MB)."))
    user = sorted({_check_range(r, size) for r in (ranges or [])})
    algos = list(algorithms) if algorithms is not None else list(_SUMS) + list(_CRCS)
    for a in algos:
        bits_of(a)
    t0 = time.monotonic()
    deadline = t0 + max(0.0, float(budget_s))

    base = _Img(imgs[0])
    others = [_Img(x) for x in imgs[1:]]
    sigs = sorted({s for x in imgs for s in signature_candidates(x)})
    bounds = {0, size} | _layout_boundaries(imgs[0])
    for b in boundaries or []:
        if isinstance(b, int) and not isinstance(b, bool) and 0 <= b <= size:
            bounds.add(b)
    blist = sorted(bounds)
    pairs = {(a, b) for i, a in enumerate(blist) for b in blist[i + 1:] if b - a >= MIN_LEN}
    blocks = _aligned_blocks(size)
    fast_ranges = sorted(pairs | blocks | set(user))
    slow_ranges = sorted(blocks | set(user))

    hits: dict[tuple, dict] = {}
    tested = 0
    skipped: list[str] = []
    partial: list[str] = []

    def check(algo: str, bits: int, ds: int, de: int, at: int, label: str, value: int) -> None:
        nonlocal tested
        width = bits // 8
        st = _stored(base.data, at, width)
        if st is None or _overlaps(at, at + width, sigs):
            return
        be, le = st
        for t in transforms_of(algo):
            tested += 1
            x = apply_transform(value, t, bits)
            for order, stored in (("be", be), ("le", le)):
                if x == stored and (order == "be" or width > 1 and be != le):
                    key = (algo, ds, de, at, order if width > 1 else "be", t)
                    hits.setdefault(key, {"placement": label})

    # sums first (cheap), then fast CRCs, slow CRCs last
    order = ([a for a in algos if a in _SUMS] + [a for a in algos if a in _CRCS and not _CRCS[a][2]]
             + [a for a in algos if a in _CRCS and _CRCS[a][2]])
    for algo in order:
        if time.monotonic() > deadline:
            skipped.append(algo)
            continue
        bits = bits_of(algo)
        if bits == 8 and len(imgs) == 1:
            continue                       # 8 bits on one image: pure chance, never evidence
        slow = algo in _CRCS and _CRCS[algo][2]
        plc = _placements(slow_ranges if slow else fast_ranges, bits // 8, size)
        try:
            if algo in _SUMS:
                for n, (ds, de, at, label) in enumerate(plc):
                    if n % 4096 == 0 and time.monotonic() > deadline:
                        raise _Timeout
                    v = base.sum_range(algo, ds, de)
                    if v is not None:
                        check(algo, bits, ds, de, at, label, v)
            else:
                c = _CRCS[algo][3]
                by_start: dict[int, list[tuple[int, int, str]]] = {}
                for ds, de, at, label in plc:
                    by_start.setdefault(ds, []).append((de, at, label))
                mv, rmv = memoryview(base.data), memoryview(base.reversed())
                for ds in sorted(by_start):
                    if time.monotonic() > deadline:
                        raise _Timeout
                    st, pos = c.init, ds
                    for de, at, label in sorted(by_start[ds]):
                        if de > pos:
                            st = c.update(st, mv[pos:de], rmv[pos:de], deadline)
                            pos = de
                        check(algo, bits, ds, de, at, label, c.final(st))
        except _Timeout:
            partial.append(algo)

    hyps = []
    n_img = len(imgs)
    for (algo, ds, de, at, order_, t), meta in hits.items():
        bits = bits_of(algo)
        width = bits // 8
        stored_vals = [int.from_bytes(base.data[at:at + width], "big" if order_ == "be" else "little")]
        for o in others:
            v = o.value(algo, ds, de)
            raw = int.from_bytes(o.data[at:at + width], "big" if order_ == "be" else "little")
            if v is not None and apply_transform(v, t, bits) == raw and _stored(o.data, at, width) is not None:
                stored_vals.append(raw)
        matches = len(stored_vals)
        independent = len(set(stored_vals))
        eff = bits * independent
        if eff < 16:
            continue
        sterk = matches == n_img and eff >= 32
        label = _CRCS[algo][0] if algo in _CRCS else _SUMS[algo][0]
        text = (f"{label} over 0x{ds:X}-0x{de:X}, opgeslagen op 0x{at:X} "
                f"({'big' if order_ == 'be' else 'little'}-endian{_TRANSFORM_NL[t]}). "
                f"Klopt in {matches} van {n_img} beelden ({independent} verschillende waarden). "
                + ("Sterk vermoeden." if sterk else "Zwak: kan toeval zijn; voeg meer verschillende beelden toe."))
        hyps.append({"algorithm": algo, "label": label, "start": ds, "end": de, "store_at": at, "width": width,
                     "order": order_, "transform": t, "placement": meta["placement"], "bits": bits,
                     "matches": matches, "images": n_img, "independent": independent, "sterk": sterk, "text": text})
    hyps.sort(key=lambda h: (not h["sterk"], -(h["matches"] == n_img), -h["bits"] * h["independent"], -h["bits"],
                             -(h["end"] - h["start"]), h["start"], h["algorithm"]))
    complete = not skipped and not partial
    notes = []
    if not complete:
        notes.append("Tijdslimiet bereikt: niet alles is doorzocht"
                     + (f" (overgeslagen: {', '.join(skipped)})" if skipped else "")
                     + (f" (deels: {', '.join(partial)})" if partial else "") + ". Geef meer tijd of eigen gebieden.")
    if n_img == 1:
        notes.append("Met één beeld is elke treffer onzeker; vergelijk met meer beelden van dezelfde ECU.")
    notes.append("Een treffer zegt alleen dat deze bytes deze formule volgen, niet dat de ECU een gecorrigeerd beeld "
                 "aanvaardt. Niet getest op een echte auto.")
    return {"hypotheses": hyps[:max(1, int(max_results))], "total": len(hyps),
            "signatures": [{"start": s, "end": e, "text": SIG_TEXT.format(n=e - s)} for s, e in sigs],
            "complete": complete, "tested": tested, "seconds": round(time.monotonic() - t0, 2),
            "note": " ".join(notes)}
