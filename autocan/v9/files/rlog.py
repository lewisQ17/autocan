"""openpilot drive logs (rlog / qlog): the CAN messages out of a row of Cap'n Proto messages, as they are, bz2 or zstd.

Own code after the public Cap'n Proto encoding description and the message list cereal/log.capnp of openpilot v0.9.7 (MIT):
`Event` has logMonoTime (nanoseconds since the computer started) in its first data word and the number of its contents in the
16 bits after it; number 4 is `can`, a list of `CanData` (address, busTime, src, and the data as a pointer). Other contents are
skipped. A bus number from 128 on means "sent by the computer itself on bus n - 128", from 192 on "not sent": those are left out.

Every pointer is checked against its segment; sizes, counts and unpacking are limited.
"""
from __future__ import annotations

import bz2
import io
import struct
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from ...core.model import CanFrame
from ...i18n import t as _t
from ...session.errors import BadRequest

ZSTD = b"\x28\xb5\x2f\xfd"
MAX_SEGMENTS = 512
MAX_MESSAGE = 64 * 1024 * 1024
MAX_UNPACKED = 4 * 1024 ** 3
MAX_LIST = 100_000
CAN = 4                                 # place of `can` among the contents of an Event, in the order of the field numbers


class RlogError(BadRequest):
    """A file that cannot be read (Dutch text for the user)."""


def looks_like(head: bytes) -> bool:
    if head[:3] == b"BZh" and head[4:10] == b"1AY&SY" or head[:4] == ZSTD:
        return True
    try:
        sizes, size = _table(io.BytesIO(head))
    except (RlogError, EOFError):
        return False
    body = head[size:size + 8]
    # the first message is a struct with a small data part, straight after the table
    return len(body) == 8 and bool(sizes[0]) and _struct(body) is not None


def _struct(pointer: bytes) -> tuple[int, int, int] | None:
    """(offset in words, data words, pointers) of a struct pointer, or None."""
    low, data, ptrs = struct.unpack("<iHH", pointer)
    return (low >> 2, data, ptrs) if low & 3 == 0 and low >= 0 and 2 <= data <= 64 and 1 <= ptrs <= 64 else None


def _table(fh: BinaryIO) -> tuple[list[int], int]:
    """Sizes of the segments in words, and the length of the table itself."""
    first = fh.read(4)
    if not first:
        raise EOFError
    if len(first) < 4:
        raise RlogError(_t("Dit rijlogboek is beschadigd of onvolledig."))
    count = struct.unpack("<I", first)[0] + 1
    if count > MAX_SEGMENTS:
        raise RlogError(_t("Dit rijlogboek is beschadigd of onvolledig."))
    length = 4 * count + (0 if count % 2 else 4)
    raw = fh.read(length)
    if len(raw) < length:
        raise RlogError(_t("Dit rijlogboek is beschadigd of onvolledig."))
    sizes = list(struct.unpack_from(f"<{count}I", raw))
    if sum(sizes) * 8 > MAX_MESSAGE:
        raise RlogError(_t("Dit rijlogboek is beschadigd of onvolledig."))
    return sizes, 4 + length


class _Message:
    def __init__(self, segments: list[bytes]):
        self.seg = segments

    def follow(self, seg: int, at: int) -> tuple[int, int, int] | None:
        """(segment, byte the contents start at, pointer word) of the pointer at byte `at`; None = empty or not valid."""
        for _hop in range(2):
            raw = self.seg[seg][at:at + 8]
            if len(raw) < 8:
                return None
            word = struct.unpack("<Q", raw)[0]
            if not word:
                return None
            if word & 3 != 2:
                off = struct.unpack("<i", raw[:4])[0] >> 2
                return seg, at + 8 + 8 * off, word
            if word & 4:                                    # a double far pointer: the contents and their tag stand apart
                pad_seg, pad = word >> 32, (word >> 3 & 0x1FFFFFFF) * 8
                if pad_seg >= len(self.seg):
                    return None
                landing = self.seg[pad_seg][pad:pad + 16]
                if len(landing) < 16:
                    return None
                far, tag = struct.unpack("<QQ", landing)
                if far & 7 != 2 or far >> 32 >= len(self.seg):
                    return None
                return far >> 32, (far >> 3 & 0x1FFFFFFF) * 8, tag
            seg, at = word >> 32, (word >> 3 & 0x1FFFFFFF) * 8
            if seg >= len(self.seg):
                return None
        return None

    def can(self) -> tuple[float, list[tuple[int, int, bytes]]] | None:
        root = self.follow(0, 0)
        if root is None or root[2] & 3:
            return None
        seg, at, word = root
        data_words, ptrs = word >> 32 & 0xFFFF, word >> 48
        buf = self.seg[seg]
        if at < 0 or data_words < 2 or not ptrs or at + 8 * (data_words + 1) > len(buf):
            return None
        mono, which = struct.unpack_from("<QH", buf, at)
        if which != CAN:
            return None
        got = self.follow(seg, at + 8 * data_words)
        if got is None or got[2] & 3 != 1 or got[2] >> 32 & 7 != 7:
            return mono / 1e9, []
        lseg, lat, lword = got
        buf = self.seg[lseg]
        if lat < 0 or lat + 8 > len(buf):
            return None
        tag = struct.unpack_from("<Q", buf, lat)[0]
        count, dw, pw = (tag & 0xFFFFFFFF) >> 2, tag >> 32 & 0xFFFF, tag >> 48
        step = 8 * (dw + pw)
        if count > MAX_LIST or not dw or not pw or lat + 8 + count * step > len(buf):
            return None
        out = []
        for i in range(count):
            e = lat + 8 + i * step
            address, _bus_time, src = struct.unpack_from("<IHB", buf, e)
            d = self.follow(lseg, e + 8 * dw)
            data = b""
            if d is not None:
                dseg, dat, dword = d
                size = dword >> 35
                if dword & 3 != 1 or dword >> 32 & 7 != 2 or size > 64 or dat < 0 or dat + size > len(self.seg[dseg]):
                    continue
                data = self.seg[dseg][dat:dat + size]
            out.append((address, src, data))
        return mono / 1e9, out


class _Limited(io.RawIOBase):
    """A reader that stops a file that keeps on unpacking."""

    def __init__(self, fh: BinaryIO):
        self.fh, self.left = fh, MAX_UNPACKED

    def readable(self) -> bool:
        return True

    def readinto(self, b: Any) -> int:
        try:
            got = self.fh.read(len(b))
        except EOFError:                                    # a torn file: what came before it counts
            got = b""
        except (OSError, ValueError):
            raise RlogError(_t("Dit rijlogboek is beschadigd of onvolledig.")) from None
        self.left -= len(got)
        if self.left < 0:
            raise RlogError(_t("Dit rijlogboek is uitgepakt te groot."))
        b[:len(got)] = got
        return len(got)


def _open(path: Path) -> BinaryIO:
    with open(path, "rb") as fh:
        head = fh.read(4)
    if head[:3] == b"BZh":
        return bz2.open(path, "rb")
    if head == ZSTD:
        try:
            from compression import zstd              # Python 3.14 and later
        except ImportError:
            raise RlogError(_t("Dit rijlogboek is ingepakt met zstd. Deze versie van Python kan dat niet uitpakken. Pak het bestand "
                               "zelf uit en kies dan het uitgepakte bestand.")) from None
        return zstd.open(path, "rb")
    return open(path, "rb")


def read_frames(path: Path, st: Any) -> Iterator[CanFrame]:
    """CAN messages of a drive log, for extras/logfmt.py (`st` = its counters)."""
    with _open(path) as raw:
        fh = io.BufferedReader(_Limited(raw), 1 << 20)
        events = 0
        while True:
            try:
                sizes, _n = _table(fh)
                segments = [fh.read(n * 8) for n in sizes]
                if any(len(s) < n * 8 for s, n in zip(segments, sizes)):
                    raise RlogError(_t("Dit rijlogboek is beschadigd of onvolledig."))
            except EOFError:
                break
            except RlogError as e:
                if not events:
                    raise
                st.warn(str(e))
                break
            events += 1
            got = _Message(segments).can() if sizes[0] else None
            if got is None:
                continue
            ts, items = got
            for address, src, data in items:
                if src >= 192:
                    continue
                if address > 0x1FFFFFFF:
                    st.skipped += 1
                    continue
                yield CanFrame(arb_id=address, data=data, ts=ts, bus=src & 0x7F, extended=address > 0x7FF, fd=len(data) > 8, rx=src < 128)
        st.warn(_t("In dit rijlogboek krijgen berichten die samen binnenkwamen dezelfde tijd."))
