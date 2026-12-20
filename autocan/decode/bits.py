"""Bit bookkeeping shared by the decoder. Every field is a `Run`: a contiguous stretch of a payload in DBC numbering.

Payloads travel through the analysis as one big-endian int (first byte = most significant). `position` p of (byte, bit)
is its weight in that int. Field numbering is the DBC one, the same as `session.learned.extract_field`:
little: start is the least significant bit, byte*8 + bit; big: start is the most significant bit (byte 0 bit 7 = 7).
"""
from __future__ import annotations

from dataclasses import dataclass


def position(byte: int, bit: int, dlc: int) -> int:
    return (dlc - 1 - byte) * 8 + bit


def byte_bit(p: int, dlc: int) -> tuple[int, int]:
    return dlc - 1 - p // 8, p % 8


def swapped(v: int, dlc: int) -> int:
    """The same payload read little-endian (first byte = least significant)."""
    return int.from_bytes(v.to_bytes(dlc, "big"), "little")


@dataclass(frozen=True, slots=True)
class Run:
    order: str          # "big" | "little"
    start: int          # DBC start bit
    length: int
    dlc: int
    shift: int          # right shift in the int of this byte order (big int for "big", swapped int for "little")
    mask: int           # the field's bits in the BIG-endian int

    def raw(self, big: int, little: int) -> int:
        """Unsigned field value. `little` is `swapped(big, dlc)`; only used for little-endian fields."""
        return ((big if self.order == "big" else little) >> self.shift) & ((1 << self.length) - 1)

    @property
    def key(self) -> tuple[int, int, str]:
        return self.start, self.length, self.order


def iter_bits(mask: int):
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


def make_run(start: int, length: int, order: str, dlc: int) -> Run | None:
    """A Run from DBC numbering, or None when it does not fit in a payload of `dlc` bytes."""
    n_bits = dlc * 8
    if length <= 0 or start < 0 or order not in ("big", "little"):
        return None
    if order == "little":
        if start + length > n_bits:
            return None
        mask = 0
        for k in range(start, start + length):
            mask |= 1 << position(k // 8, k % 8, dlc)
        return Run(order, start, length, dlc, start, mask)
    byte, bit = start // 8, start % 8
    seq = byte * 8 + (7 - bit)
    shift = n_bits - seq - length
    if byte >= dlc or shift < 0:
        return None
    return Run(order, start, length, dlc, shift, ((1 << length) - 1) << shift)


def run_from_chain(chain: list[tuple[int, int]], order: str, dlc: int) -> Run:
    """`chain` lists (byte, bit) from the field's most to its least significant bit."""
    byte, bit = chain[0] if order == "big" else chain[-1]
    run = make_run(byte * 8 + bit, len(chain), order, dlc)
    if run is None:                     # a chain comes from this payload, so it always fits
        raise ValueError("veld past niet in het bericht")
    return run


def to_signed(raw: int, length: int) -> int:
    return raw - (1 << length) if raw >> (length - 1) else raw
