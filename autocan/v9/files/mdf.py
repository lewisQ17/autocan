"""MDF measurement files (MF4 / MDF4 and MDF3): CAN bus logs to frames, signals to a log, and an MF4 writer for bus logs.

Own code after the public descriptions: ASAM MDF 4.x block layout and the ASAM bus logging layout (channel group
"CAN_DataFrame" with the members ID, IDE, DLC, DataLength, DataBytes, Dir, EDL, BRS, BusChannel), and the MDF 3.3 format
description. Checked against recordings of a CAN logger (MIT licence, tests/v9_files/data/mdf) and against files made here.

Read: plain, zipped and transposed data blocks (DT, SD, RD, DV, DZ, DL, HL, LD), sorted and unsorted records, variable length
data in signal blocks or in records, and files that were never closed (the last block runs to the end of the file).
The file is hostile until proven otherwise: every address, size and count is checked, lists cannot loop, and what is unpacked
is limited per block and in total. Nothing is ever read into memory as a whole.
"""
from __future__ import annotations

import bisect
import heapq
import math
import mmap
import re
import struct
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ...core.model import CanFrame
from ...i18n import t as _t
from ...session.errors import BadRequest

MAGIC = (b"MDF ", b"UnFi")
MAX_GROUPS = 20_000
MAX_CHANNELS = 200_000
MAX_PIECES = 2_000_000
MAX_BLOCK = 64 * 1024 * 1024            # one unpacked block (the description advises at most 4 MB)
MAX_UNPACKED = 4 * 1024 ** 3            # everything that is unpacked from one file
MAX_RECORD = 1 << 20
MAX_WAITING = 50_000                    # frames whose data has not come by yet (unsorted files)
MAX_TEXT = 4096
CHUNK = 1 << 20
DLC = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


class MdfError(BadRequest):
    """A file that cannot be read (Dutch text for the user)."""


def _damaged() -> MdfError:
    return MdfError(_t("Dit MDF-bestand is beschadigd of onvolledig."))


# ---- blocks --------------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class Block:
    id: bytes
    addr: int
    links: tuple[int, ...]
    at: int                             # first byte after the links
    end: int


@dataclass(slots=True)
class Channel:
    name: str
    kind: int                           # 0 value, 1 variable length, 2 master, 3 virtual master, 4 sync, 5 maximum length
    dtype: int                          # MDF4 numbering: 0/1 uint, 2/3 int, 4/5 float (even = low byte first), 6.. text or bytes
    byte: int
    bit: int
    bits: int
    unit: str = ""
    conv: Callable[[float], float | None] | None = None
    text: bool = False                  # the conversion gives a text: the raw number is kept
    data: int = 0                       # link to variable length data
    sync: int = 0
    bad_bit: int = -1                   # invalidation bit, or -1
    unusable: str = ""
    kids: list["Channel"] = field(default_factory=list)


@dataclass(slots=True)
class Group:
    rec_id: int
    size: int                           # data bytes of a record, invalidation bytes included
    data_bytes: int
    cycles: int
    name: str
    channels: list[Channel]
    addr: int = 0
    variable: bool = False              # a group that only holds variable length data

    def all(self) -> Iterator[Channel]:
        stack = list(reversed(self.channels))
        while stack:
            c = stack.pop()
            yield c
            stack.extend(reversed(c.kids))

    @property
    def master(self) -> Channel | None:
        return next((c for c in self.channels if c.kind in (2, 3) and c.sync in (0, 1)), None)


class Stream:
    """The bytes of a chain of data blocks. `pieces`: (start in the stream, size, address, packing)."""

    def __init__(self, f: "Mdf", addr: int):
        self.f = f
        self.pieces: list[tuple[int, int, int, tuple | None]] = []
        self.size = self.plain = 0
        self.cache: dict[int, bytes] = {}
        if addr:
            f._walk_data(addr, self)
        self.starts = [p[0] for p in self.pieces]

    def add(self, size: int, addr: int, packing: tuple | None) -> None:
        if len(self.pieces) >= MAX_PIECES:
            raise _damaged()
        if size > 0:
            self.pieces.append((self.size, size, addr, packing))
            self.size += size

    def piece(self, i: int) -> bytes:
        got = self.cache.get(i)
        if got is None:
            _start, size, addr, packing = self.pieces[i]
            got = self.f._unpack(addr, size, packing)
            while len(self.cache) >= 2:
                self.cache.pop(next(iter(self.cache)))
            self.cache[i] = got
        return got

    def chunks(self) -> Iterator[bytes]:
        for i, (_start, size, addr, packing) in enumerate(self.pieces):
            if packing is None:
                for off in range(0, size, CHUNK):
                    yield self.f.mm[addr + off:addr + min(size, off + CHUNK)]
            else:
                yield self.piece(i)

    def read(self, off: int, n: int) -> bytes | None:
        """n bytes at `off`, or None when they are not there."""
        if off < 0 or n < 0 or off + n > self.size:
            return None
        out = b""
        i = bisect.bisect_right(self.starts, off) - 1
        while len(out) < n:
            start, size, addr, packing = self.pieces[i]
            lo = off + len(out) - start
            take = min(size - lo, n - len(out))
            out += self.f.mm[addr + lo:addr + lo + take] if packing is None else self.piece(i)[lo:lo + take]
            i += 1
        return out


class Mdf:
    """One file. `groups_of_data`: [(record id size, {record id: group}, address of the data)]."""

    def __init__(self, path: Path):
        try:
            with open(path, "rb") as fh:
                self.mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        except (OSError, ValueError):
            raise _damaged() from None
        self.n = len(self.mm)
        self.sets: list[tuple[int, dict[int, Group], int]] = []
        self.channels = 0
        self.unpacked = 0
        self.top = 0                    # highest address of a block that describes something
        self.notes: list[str] = []
        self.start = 0.0                # seconds since 1970, 0 when unknown
        try:
            if self.n < 64 or self.mm[:4] not in MAGIC:
                raise MdfError(_t("Dit is geen MDF-bestand."))
            self.old = self.mm[8:9] in (b"2", b"3")
            self.open_end = not self.old and self.mm[:8] == b"UnFinMF " and bool(struct.unpack_from("<H", self.mm, 60)[0] & 0x0C)
            (self._head3 if self.old else self._head4)()
        except (struct.error, IndexError, OverflowError):
            self.close()
            raise _damaged() from None
        except BadRequest:
            self.close()
            raise

    def close(self) -> None:
        self.mm.close()

    def __enter__(self) -> "Mdf":
        return self

    def __exit__(self, *_a: object) -> None:
        self.close()

    # ---- reading blocks ------------------------------------------------------------------------------------------------
    def block(self, addr: int, *want: bytes) -> Block:
        if not 64 <= addr <= self.n - 24:
            raise _damaged()
        ident, length, count = struct.unpack_from("<4s4xQQ", self.mm, addr)
        if ident[:2] != b"##" or (want and ident[2:] not in want) or length < 24 or count > (length - 24) // 8:
            raise _damaged()
        end = addr + length
        if end > self.n:
            if ident[2:] not in (b"DT", b"SD", b"RD", b"DV", b"DZ"):
                raise _damaged()
            end = self.n                # a torn last data block: what is there counts
        if ident[2:] not in (b"DT", b"SD", b"RD", b"DV", b"DZ"):
            self.top = max(self.top, addr)
        return Block(ident[2:], addr, struct.unpack_from(f"<{count}Q", self.mm, addr + 24), addr + 24 + 8 * count, end)

    def _chain(self, addr: int, kind: bytes, limit: int) -> Iterator[Block]:
        seen = set()
        while addr:
            if addr in seen or len(seen) >= limit:
                raise _damaged()
            seen.add(addr)
            b = self.block(addr, kind)
            yield b
            addr = b.links[0] if b.links else 0

    def text(self, addr: int) -> str:
        if not addr:
            return ""
        try:
            b = self.block(addr, b"TX", b"MD")
        except MdfError:
            return ""
        raw = self.mm[b.at:min(b.end, b.at + MAX_TEXT)].split(b"\0", 1)[0].decode("utf-8", "replace")
        if b.id == b"MD":
            m = re.search(r"<TX[^>]*>([^<]*)</TX>", raw)
            raw = m.group(1) if m else ""
        return " ".join(raw.split())[:200]

    def _walk_data(self, addr: int, out: Stream) -> None:
        """The data blocks behind one link, in order: a block, a list of blocks, or a list of zipped blocks."""
        seen: set[int] = set()
        leaves: set[int] = set()
        while addr:
            if addr in seen or len(seen) >= MAX_PIECES:
                raise _damaged()
            seen.add(addr)
            b = self.block(addr, b"DT", b"SD", b"RD", b"DV", b"DZ", b"DL", b"HL", b"LD")
            if b.id == b"HL":
                addr = b.links[0] if b.links else 0
                continue
            if b.id in (b"DL", b"LD"):
                if not b.links:
                    raise _damaged()
                count = struct.unpack_from("<I", self.mm, b.at + 4)[0]
                for link in b.links[1:1 + count]:
                    if link:
                        if link in leaves:                  # the same piece twice: a small file that promises a huge one
                            raise _damaged()
                        leaves.add(link)
                        self._leaf(self.block(link, b"DT", b"SD", b"RD", b"DV", b"DZ"), out)
                addr = b.links[0]
                continue
            self._leaf(b, out)
            return

    def _leaf(self, b: Block, out: Stream) -> None:
        if b.id == b"DZ":
            if b.end - b.at < 24:
                raise _damaged()
            kind, param, size, packed = struct.unpack_from("<2xBxIQQ", self.mm, b.at)
            if kind > 1 or size > MAX_BLOCK:
                raise MdfError(_t("Een deel van dit MDF-bestand is te groot of op een onbekende manier ingepakt."))
            out.add(size, b.at + 24, (kind, param, min(packed, b.end - b.at - 24)))
            return
        end = b.end
        if self.open_end and b.addr > self.top:            # the logger had no time to fill in the length
            end = self.n
        out.plain += end - b.at
        if out.plain > self.n:                             # pieces that are not packed cannot be more than the file
            raise _damaged()
        out.add(end - b.at, b.at, None)

    def _unpack(self, addr: int, size: int, packing: tuple | None) -> bytes:
        if packing is None:
            return self.mm[addr:addr + size]
        kind, param, packed = packing
        self.unpacked += size
        if self.unpacked > min(MAX_UNPACKED, 400 * self.n + MAX_BLOCK):
            raise MdfError(_t("Dit MDF-bestand is uitgepakt te groot."))
        z = zlib.decompressobj()
        try:
            out = z.decompress(self.mm[addr:addr + packed], size + 1)
        except zlib.error:
            raise _damaged() from None
        if len(out) != size:
            raise _damaged()
        if kind == 1 and 1 < param <= size:                # the bytes stand column by column
            rows = size // param
            flat = bytearray(out)
            for col in range(param):
                flat[col:rows * param:param] = out[col * rows:(col + 1) * rows]
            out = bytes(flat)
        return out

    # ---- MDF4 ------------------------------------------------------------------------------------------------------------
    def _head4(self) -> None:
        hd = self.block(64, b"HD")
        ns, tz, dst, flags = struct.unpack_from("<QhhB", self.mm, hd.at)
        if ns:
            self.start = ns / 1e9
            if flags & 1:                                  # local time of an unknown place: read as the time of this computer
                try:
                    self.start = datetime.fromtimestamp(self.start, timezone.utc).replace(tzinfo=None).timestamp()
                except (ValueError, OSError, OverflowError):
                    self.start = 0.0
        for dg in self._chain(hd.links[0] if hd.links else 0, b"DG", MAX_GROUPS):
            id_size = self.mm[dg.at]
            if id_size not in (0, 1, 2, 4, 8) or len(dg.links) < 3:
                raise _damaged()
            groups: dict[int, Group] = {}
            for cg in self._chain(dg.links[1], b"CG", MAX_GROUPS):
                if len(cg.links) < 4:
                    raise _damaged()
                rec_id, cycles, flag, _sep, size, bad = struct.unpack_from("<QQHH4xII", self.mm, cg.at)
                name = self.text(cg.links[2])
                if flag & 1:
                    groups[rec_id] = Group(rec_id, 0, 0, cycles, name, [], cg.addr, True)
                    continue
                if size + bad > MAX_RECORD:
                    raise _damaged()
                if not name and len(cg.links) > 3 and cg.links[3]:
                    si = self.block(cg.links[3], b"SI")
                    name = self.text(si.links[0] if si.links else 0)
                if id_size == 0 and groups:
                    raise _damaged()
                groups[rec_id] = Group(rec_id, size + bad, size, cycles, name, self._channels4(cg.links[1], size, bad, 0), cg.addr)
            if groups and dg.links[2]:
                self.sets.append((id_size, groups, dg.links[2]))

    def _channels4(self, addr: int, size: int, bad: int, depth: int) -> list[Channel]:
        out = []
        for cn in self._chain(addr, b"CN", MAX_CHANNELS):
            self.channels += 1
            if self.channels > MAX_CHANNELS or len(cn.links) < 8:
                raise _damaged()
            kind, sync, dtype, bit, byte, bits, flags, bad_pos = struct.unpack_from("<BBBBIIII", self.mm, cn.at)
            c = Channel(self.text(cn.links[2]), kind, dtype, byte, bit, bits, self.text(cn.links[6]), data=cn.links[5], sync=sync)
            if flags & 2 and bad and bad_pos < bad * 8:
                c.bad_bit = size * 8 + bad_pos
            if flags & 1:
                c.unusable = "ongeldig"
            if kind not in (3, 6) and not (kind == 1 and c.data) and byte + (bit + bits + 7) // 8 > size:
                c.unusable = "buiten de meting"
            if cn.links[4]:
                self._conversion4(cn.links[4], c)
            if cn.links[1] and depth < 8:
                head = self.mm[cn.links[1]:cn.links[1] + 4]
                if head == b"##CN":
                    c.kids = self._channels4(cn.links[1], size, bad, depth + 1)
                else:
                    c.unusable = "een reeks"
            out.append(c)
        return out

    def _conversion4(self, addr: int, c: Channel) -> None:
        cc = self.block(addr, b"CC")
        kind, _prec, _flags, _refs, count = struct.unpack_from("<BBHHH", self.mm, cc.at)
        if cc.at + 24 + 8 * count > cc.end:
            raise _damaged()
        v = struct.unpack_from(f"<{count}d", self.mm, cc.at + 24)
        if not c.unit and len(cc.links) > 1:
            c.unit = self.text(cc.links[1])
        formula = self.text(cc.links[4]) if kind == 3 and len(cc.links) > 4 else ""
        c.conv, c.text, known = _conversion({0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6}.get(kind, 7), v, formula)
        if not known:
            c.unusable = "onbekende omrekening"

    # ---- MDF3 ------------------------------------------------------------------------------------------------------------
    def _block3(self, addr: int, ident: bytes, size: int) -> tuple[int, int]:
        if not 64 <= addr <= self.n - size or self.mm[addr:addr + 2] != ident:
            raise _damaged()
        length = struct.unpack_from(self.order + "H", self.mm, addr + 2)[0]
        if length < size or addr + length > self.n:
            raise _damaged()
        return addr + 4, length

    def _list3(self, addr: int, ident: bytes, size: int, limit: int) -> Iterator[tuple[int, int]]:
        seen = set()
        while addr:
            if addr in seen or len(seen) >= limit:
                raise _damaged()
            seen.add(addr)
            at, length = self._block3(addr, ident, size)
            yield at, length
            addr = struct.unpack_from(self.order + "I", self.mm, at)[0]

    def _text3(self, addr: int) -> str:
        if not addr:
            return ""
        try:
            at, length = self._block3(addr, b"TX", 4)
        except MdfError:
            return ""
        return _latin(self.mm[at:addr + min(length, MAX_TEXT)])

    def _head3(self) -> None:
        self.order = "<" if struct.unpack_from("<H", self.mm, 24)[0] == 0 else ">"
        at, length = self._block3(64, b"HD", 164)
        day, clock = _latin(self.mm[at + 14:at + 24]), _latin(self.mm[at + 24:at + 32])
        stamp = struct.unpack_from(self.order + "Q", self.mm, at + 160)[0] if length >= 172 else 0
        try:
            # the long stamp counts local time as if it were UTC, like the two texts
            when = datetime.fromtimestamp(stamp / 1e9, timezone.utc).replace(tzinfo=None) if stamp \
                else datetime.strptime(f"{day} {clock}", "%d:%m:%Y %H:%M:%S")
            self.start = when.timestamp()
        except (ValueError, OSError, OverflowError):
            pass
        for dg, _l in self._list3(struct.unpack_from(self.order + "I", self.mm, at)[0], b"DG", 24, MAX_GROUPS):
            _next, first, _tr, data, _n, ids = struct.unpack_from(self.order + "IIIIHH", self.mm, dg)
            if ids not in (0, 1, 2):
                raise _damaged()
            groups: dict[int, Group] = {}
            for cg, _l2 in self._list3(first, b"CG", 26, MAX_GROUPS):
                _nx, cn, comment, rec_id, _nc, size, cycles = struct.unpack_from(self.order + "IIIHHHI", self.mm, cg)
                groups[rec_id] = Group(rec_id, size, size, cycles, self._text3(comment), self._channels3(cn, size), cg)
            if groups and data:
                if not 64 <= data <= self.n:
                    raise _damaged()
                if ids == 0 and len(groups) > 1:
                    raise _damaged()
                self.sets.append((ids, groups, data))

    def _channels3(self, addr: int, size: int) -> list[Channel]:
        out = []
        big = self.order == ">"
        kinds = {0: 1 if big else 0, 1: 3 if big else 2, 2: 5 if big else 4, 3: 5 if big else 4, 7: 6, 8: 10, 9: 1, 10: 3, 11: 5,
                 12: 5, 13: 0, 14: 2, 15: 4, 16: 4}
        for at, length in self._list3(addr, b"CN", 218, MAX_CHANNELS):
            self.channels += 1
            if self.channels > MAX_CHANNELS:
                raise _damaged()
            o = self.order
            _nx, cc, _ce, _cd, _tx, kind = struct.unpack_from(o + "IIIIIH", self.mm, at)
            name = _latin(self.mm[at + 22:at + 54])
            bit, bits, dtype = struct.unpack_from(o + "HHH", self.mm, at + 182)
            if length >= 222:
                name = self._text3(struct.unpack_from(o + "I", self.mm, at + 214)[0]) or name
            extra = struct.unpack_from(o + "H", self.mm, at + 222)[0] if length >= 228 else 0
            c = Channel(name, 2 if kind == 1 else 0, kinds.get(dtype, 99), extra + bit // 8, bit % 8, bits)
            if c.byte + (c.bit + bits + 7) // 8 > size:
                c.unusable = "buiten de meting"
            elif c.dtype in (1, 3, 5) and (c.bit or bits % 8):
                c.unusable = "hoge byte eerst, niet op een hele byte"
            if cc:
                p, clen = self._block3(cc, b"CC", 46)
                c.unit = _latin(self.mm[p + 18:p + 38])
                ctype, count = struct.unpack_from(o + "HH", self.mm, p + 38)
                kind4, per = {0: (1, 1), 1: (4, 2), 2: (5, 2), 9: (2, 1), 11: (7, 0), 12: (7, 0), 65535: (0, 0)}.get(ctype, (99, 0))
                if ctype == 10:
                    c.conv, c.text, known = _conversion(3, (), _latin(self.mm[p + 42:cc + min(clen, 300)]))
                elif p + 42 + 8 * count * per > cc + clen:
                    raise _damaged()
                else:
                    c.conv, c.text, known = _conversion(kind4, struct.unpack_from(f"{o}{count * per}d", self.mm, p + 42), "")
                if not known:
                    c.unusable = "onbekende omrekening"
            out.append(c)
        return out

    # ---- records ---------------------------------------------------------------------------------------------------------
    def stream(self, index: int) -> Stream:
        ids, groups, addr = self.sets[index]
        if not self.old:
            return Stream(self, addr)
        out = Stream(self, 0)
        want = sum(g.cycles * (g.size + ids) for g in groups.values())
        out.add(min(want, self.n - addr), addr, None)
        out.starts = [0]
        return out

    def records(self, index: int) -> Iterator[tuple[Group, bytes]]:
        """(group, record) of one data set, in the order of the file; records of a variable length group are its data alone."""
        ids, groups, _addr = self.sets[index]
        only = next(iter(groups.values())) if ids == 0 else None
        if only is not None and not only.size:
            return
        tail = 0
        if self.old and ids:                               # MDF3: one byte before every record, and with 2 also one after it
            ids, tail = 1, ids - 1
        buf = b""
        unpack_id = struct.Struct({1: "<B", 2: "<H", 4: "<I", 8: "<Q"}[ids]).unpack_from if ids else None
        for chunk in self.stream(index).chunks():
            buf = buf + chunk if buf else chunk
            at, n = 0, len(buf)
            if only is not None:
                size = only.size
                for at in range(0, n - size + 1, size):
                    yield only, buf[at:at + size]
                buf = buf[n - n % size:]
                continue
            while at + ids <= n:
                g = groups.get(unpack_id(buf, at)[0])
                if g is None:
                    self.notes.append(_t("Het bestand is beschadigd of afgekapt; wat ervoor stond is wel overgenomen."))
                    return
                if g.variable:
                    if at + ids + 4 > n:
                        break
                    size = int.from_bytes(buf[at + ids:at + ids + 4], "little")
                    if size > MAX_BLOCK:
                        raise _damaged()
                    first = at + ids + 4
                else:
                    first, size = at + ids, g.size
                if first + size + tail > n:
                    break
                yield g, buf[first:first + size]
                at = first + size + tail
            buf = buf[at:]


def _latin(raw: bytes) -> str:
    return " ".join(raw.split(b"\0", 1)[0].decode("latin-1").split())


def _conversion(kind: int, v: tuple, formula: str) -> tuple[Callable[[float], float | None] | None, bool, bool]:
    """(raw -> value or None for "as it is", gives text, understood). Kinds in MDF4 numbering."""
    if kind == 0 or (kind == 1 and v[:2] == (0.0, 1.0)):
        return None, False, True
    if kind == 1 and len(v) >= 2:
        return (lambda x, a=v[0], b=v[1]: a + b * x), False, True
    if kind == 2 and len(v) >= 6:
        a, b, c, d, e, f = v[:6]

        def rational(x: float) -> float | None:
            low = d * x * x + e * x + f
            return (a * x * x + b * x + c) / low if low else None
        return rational, False, True
    if kind == 3:
        from ...tune.scaling import ScaleError, compile_formula
        try:
            fn = compile_formula(formula.replace("X1", "x").replace("x1", "x"), ("x",))
        except ScaleError:
            return None, False, False
        return (lambda x: fn({"x": x})), False, True
    if kind in (4, 5) and len(v) >= 2:
        xs, ys = list(v[0::2]), list(v[1::2])
        if xs != sorted(xs) or len(xs) != len(ys):
            return None, False, False

        def table(x: float) -> float:
            i = bisect.bisect_right(xs, x)
            if i == 0 or i == len(xs):
                return ys[min(i, len(ys) - 1)]
            if kind == 5:                                  # no line between the points: the nearest one
                return ys[i] if xs[i] - x < x - xs[i - 1] else ys[i - 1]
            span = xs[i] - xs[i - 1]
            return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / span if span else ys[i]
        return table, False, True
    if kind == 6 and len(v) >= 4:
        rows = [v[i:i + 3] for i in range(0, len(v) - 1, 3)]
        return (lambda x: next((r[2] for r in rows if r[0] <= x <= r[1]), v[-1])), False, True
    return None, kind == 7, kind == 7


_FLOATS = {(4, 32): "<f", (5, 32): ">f", (4, 64): "<d", (5, 64): ">d", (4, 16): "<e", (5, 16): ">e"}
_INTS = {(0, 8): "B", (1, 8): "B", (2, 8): "b", (3, 8): "b", (0, 16): "<H", (1, 16): ">H", (2, 16): "<h", (3, 16): ">h",
         (0, 32): "<I", (1, 32): ">I", (2, 32): "<i", (3, 32): ">i", (0, 64): "<Q", (1, 64): ">Q", (2, 64): "<q", (3, 64): ">q"}


def getter(c: Channel) -> Callable[[bytes], float | int | None] | None:
    """record -> number, or None for a channel that holds no number."""
    if c.unusable or c.dtype > 5 or not 1 <= c.bits <= 64 or c.kind in (1, 3, 6):
        return None
    fmt = (_FLOATS if c.dtype in (4, 5) else _INTS).get((c.dtype, c.bits)) if c.bit == 0 else None
    at, conv = c.byte, c.conv
    if fmt:
        unpack = struct.Struct(fmt).unpack_from

        def raw(rec: bytes):
            return unpack(rec, at)[0]
    elif c.dtype in (4, 5):
        return None
    else:
        n, order = (c.bit + c.bits + 7) // 8, "little" if c.dtype % 2 == 0 else "big"
        shift, mask, half = c.bit, (1 << c.bits) - 1, 1 << (c.bits - 1)

        def raw(rec: bytes):
            v = int.from_bytes(rec[at:at + n], order) >> shift & mask
            return v - 2 * half if c.dtype in (2, 3) and v & half else v
    bad = c.bad_bit
    if conv is None and bad < 0 and c.dtype < 4:
        return raw

    def value(rec: bytes):
        if bad >= 0 and rec[bad >> 3] >> (bad & 7) & 1:
            return None
        x = raw(rec)
        if x == x and conv is not None:
            try:
                x = conv(x)
            except (ArithmeticError, ValueError):
                return None
        return x if x is not None and math.isfinite(x) else None
    return value


def is_mdf(head: bytes) -> bool:
    return head[:8] in (b"MDF     ", b"UnFinMF ")


# ---- CAN frames ---------------------------------------------------------------------------------------------------------
_OTHER_BUS = re.compile(r"(?:CAN|LIN|FLX|FR|ETH|MOST|K_LINE)_[A-Z]\w*(?:\.|$)")         # names of the bus logging layout


def _bus_member(name: str) -> tuple[str, str] | None:
    """("CAN_DataFrame", "ID") of a channel name such as "CAN_DataFrame.ID"."""
    m = re.search(r"(CAN_(?:Data|Error|Remote)Frame)(?:\.(\w+))?$", name)
    return (m.group(1), m.group(2) or "") if m else None


class _BusGroup:
    """How to read one channel group with CAN messages."""

    def __init__(self, f: Mdf, g: Group, groups: dict[int, Group]):
        self.g = g
        top = next((m for c in g.channels if c.kind not in (2, 3) for m in [_bus_member(c.name)] if m), None)
        self.kind = top[0] if top else ""
        parts: dict[str, Channel] = {}
        if top:
            for c in g.all():
                m = _bus_member(c.name)
                leaf = m[1] if m else c.name.rsplit(".", 1)[-1]
                if leaf:
                    parts.setdefault(leaf, c)
        self.data = parts.get("DataBytes")
        self.get = {k: getter(parts[k]) for k in ("ID", "IDE", "DLC", "DataLength", "Dir", "EDL", "BRS", "BusChannel") if k in parts}
        self.get = {k: v for k, v in self.get.items() if v}
        self.time = getter(g.master) if g.master is not None else None
        self.ok = self.time is not None and (self.kind == "CAN_ErrorFrame" or
                                             (self.kind == "CAN_DataFrame" and "ID" in self.get and self.data is not None))
        digits = re.search(r"(\d+)\s*$", g.name)
        self.bus = max(0, int(digits.group(1)[:3]) - 1) if digits else 0
        self.side: Group | None = None
        self.signal: Stream | None = None
        self.offset: Callable | None = None
        if self.ok and self.data is not None and self.data.kind == 1:
            d = self.data
            self.offset = getter(Channel("", 0, 0, d.byte, d.bit, d.bits))
            self.side = next((x for x in groups.values() if x.variable and x.addr == d.data), None)
            if self.side is None:
                self.signal = Stream(f, d.data)

    def frame(self, rec: bytes) -> tuple[CanFrame, int | None] | None:
        """(frame, place of its data when that comes from elsewhere)."""
        get = self.get
        ts = self.time(rec)
        if ts is None:
            return None
        bus = get["BusChannel"](rec) if "BusChannel" in get else None
        bus = self.bus if bus is None else max(0, min(255, int(bus) - 1))
        if self.kind == "CAN_ErrorFrame":
            return CanFrame(arb_id=0, data=b"", ts=ts, bus=bus, error=True), None
        word = get["ID"](rec)
        if word is None:
            return None
        word = int(word)
        wide = bool(get["IDE"](rec)) if "IDE" in get else bool(word >> 31 & 1) or (word & 0x1FFFFFFF) > 0x7FF
        word &= 0x1FFFFFFF
        if word > 0x7FF and not wide:
            return None
        fd = bool(get["EDL"](rec)) if "EDL" in get else False
        if "DataLength" in get:
            size = get["DataLength"](rec)
        else:
            dlc = get["DLC"](rec) if "DLC" in get else None
            size = None if dlc is None else DLC[int(dlc) & 15] if fd else min(8, int(dlc))
        f = CanFrame(arb_id=word, data=b"", ts=ts, bus=bus, extended=wide, fd=fd or (size or 0) > 8,
                     brs=bool(get["BRS"](rec)) if "BRS" in get else False, rx=not get["Dir"](rec) if "Dir" in get else True)
        if self.offset is not None:
            return f, self.offset(rec)
        d = self.data
        whole = d.bits // 8
        if size is not None and size > min(64, whole):
            return None
        f.data = rec[d.byte:d.byte + (whole if size is None else int(size))]
        return f, None


def _sized(f: CanFrame, data: bytes | None) -> CanFrame | None:
    if data is None or len(data) > 64:
        return None
    f.data = data
    f.fd = f.fd or len(data) > 8
    return f


def _bus_frames(f: Mdf, index: int, plans: dict[int, _BusGroup], skipped: list[int]) -> Iterator[CanFrame]:
    """Frames of one data set. Data that stands in its own records can come before or after the message it belongs to."""
    place: dict[int, int] = {}                                 # bytes seen per variable length group
    ready: dict[tuple[int, int], bytes] = {}
    waiting: dict[tuple[int, int], CanFrame] = {}
    sides = {p.side.rec_id for p in plans.values() if p.side is not None}
    for g, rec in f.records(index):
        if g.variable:
            if g.rec_id not in sides:
                continue
            at = place.get(g.rec_id, 0)
            place[g.rec_id] = at + 4 + len(rec)
            key = (g.rec_id, at)
            frame = waiting.pop(key, None)
            if frame is None:
                ready[key] = rec[:65]
                if len(ready) > MAX_WAITING:
                    ready.pop(next(iter(ready)))
                continue
        else:
            p = plans.get(g.rec_id)
            if p is None:
                continue
            got = p.frame(rec)
            if got is None:
                skipped[0] += 1
                continue
            frame, at = got
            if p.offset is None or p.kind == "CAN_ErrorFrame":
                yield frame
                continue
            if at is None:
                skipped[0] += 1
                continue
            if p.signal is not None:
                head = p.signal.read(at, 4)
                size = int.from_bytes(head, "little") if head else 65
                rec = p.signal.read(at + 4, size) if size <= 64 else None
            else:
                key = (p.side.rec_id, at)
                rec = ready.pop(key, None)
                if rec is None:
                    waiting[key] = frame
                    if len(waiting) > MAX_WAITING:
                        waiting.pop(next(iter(waiting)))
                        skipped[0] += 1
                    continue
        done = _sized(frame, rec)
        if done is None:
            skipped[0] += 1
        else:
            yield done
    skipped[0] += len(waiting)


def read_frames(path: Path, st: Any) -> Iterator[CanFrame]:
    """CAN messages of an MF4 file, for extras/logfmt.py (`st` = its counters)."""
    with Mdf(path) as f:
        sources, lin = [], False
        skipped = [0]
        for i, (_ids, groups, _addr) in enumerate(f.sets):
            plans = {g.rec_id: p for g in groups.values() if not g.variable for p in [_BusGroup(f, g, groups)] if p.ok}
            lin = lin or any(c.name.startswith("LIN_Frame") for g in groups.values() for c in g.channels)
            if plans:
                sources.append(_bus_frames(f, i, plans, skipped))
        if not sources:
            if lin:
                raise MdfError(_t("In dit MDF-bestand staan alleen LIN-berichten, geen CAN-berichten."))
            raise MdfError(_t("In dit MDF-bestand staan metingen en geen CAN-berichten. Lees het in bij Tunen, onder Logs."))
        try:
            for frame in heapq.merge(*sources, key=lambda x: x.ts) if len(sources) > 1 else sources[0]:
                frame.ts += f.start
                yield frame
        except MdfError as e:
            if st.read == 0:
                raise
            st.warn(str(e))
        except (struct.error, IndexError):
            if st.read == 0:
                raise _damaged() from None
            st.warn(str(_damaged()))
        st.skipped += skipped[0]
        for note in f.notes:
            st.warn(note)


# ---- signals --------------------------------------------------------------------------------------------------------------
def read_signals(path: Path, choose: Callable[[list[tuple[str, str]]], list[int]], max_rows: int) -> dict:
    """Measured signals as groups for align.py. `choose` picks channel numbers out of [(name, unit)]."""
    with Mdf(path) as f:
        found: list[tuple[int, int, Channel]] = []
        bus = texts = 0
        for i, (_ids, groups, _addr) in enumerate(f.sets):
            for g in groups.values():
                if g.variable or g.master is None or getter(g.master) is None and g.master.kind != 3:
                    continue
                for c in g.all():
                    if _OTHER_BUS.match(c.name) or _bus_member(c.name):
                        bus += 1
                    elif c is not g.master and c.kind in (0, 4) and getter(c) is not None and c.name:
                        found.append((i, g.rec_id, c))
                        texts += c.text
        if not found:
            if bus:
                raise MdfError(_t("Dit MDF-bestand bevat busberichten. Lees het in bij Opnames."))
            raise MdfError(_t("In dit MDF-bestand staan geen getallen die AutoCAN kan lezen."))
        picked = sorted(set(choose([(c.name, "" if c.text else c.unit) for _i, _r, c in found])))
        per: dict[tuple[int, int], list[Channel]] = {}
        for k in picked:
            i, rec_id, c = found[k]
            per.setdefault((i, rec_id), []).append(c)
        out = []
        for i in sorted({key[0] for key in per}):
            _ids, groups, _addr = f.sets[i]
            total = f.stream(i).size
            plan = {}
            for rec_id, g in groups.items():
                if (i, rec_id) not in per:
                    continue
                count = g.cycles or total // max(1, g.size)
                master = g.master
                clock = getter(master) if master.kind != 3 else None
                cols = per[(i, rec_id)]
                plan[rec_id] = {"step": max(1, -(-count // max_rows)), "n": 0, "clock": clock, "virtual": master.conv,
                                "t": [], "get": [getter(c) for c in cols], "cols": [[] for _ in cols], "src": cols}
            for g, rec in f.records(i):
                p = plan.get(g.rec_id)
                if p is None or g.variable:
                    continue
                n = p["n"]
                p["n"] = n + 1
                if n % p["step"]:
                    continue
                if len(p["t"]) >= max_rows:
                    if all(len(q["t"]) >= max_rows for q in plan.values()):
                        break
                    continue
                t = p["clock"](rec) if p["clock"] else p["virtual"](n) if p["virtual"] else float(n)
                if t is None:
                    continue
                p["t"].append(t)
                for get, col in zip(p["get"], p["cols"]):
                    col.append(get(rec))
            out += [{"t": p["t"], "sampled": p["step"] > 1,
                     "cols": [(c.name, "" if c.text else c.unit, v) for c, v in zip(p["src"], p["cols"])]} for p in plan.values() if p["t"]]
        return {"groups": out, "left_out": len(found) - len(picked), "texts": texts, "start": f.start, "notes": list(dict.fromkeys(f.notes))}


# ---- writing ---------------------------------------------------------------------------------------------------------------
_FILE_NOTE = "<FHcomment><TX>AutoCAN</TX><tool_id>AutoCAN</tool_id><tool_vendor>AutoCAN</tool_vendor><tool_version>1</tool_version></FHcomment>"
_MEMBERS = (                                                    # name, data type, byte, bit, bits
    ("BusChannel", 0, 8, 0, 8), ("ID", 0, 9, 0, 29), ("IDE", 0, 12, 7, 1), ("DLC", 0, 13, 0, 4), ("Dir", 0, 13, 4, 1),
    ("EDL", 0, 13, 5, 1), ("BRS", 0, 13, 6, 1), ("DataLength", 0, 14, 0, 7))
_HEAD = struct.Struct("<dBIBB")
_TO_DLC = {n: i for i, n in enumerate(DLC)}


class Mf4Writer:
    """A closed, sorted MF4 file with CAN messages: one group for messages up to 8 bytes, one for longer ones and one for error
    frames. Data goes out in zipped blocks as it comes; counts and addresses that are only known at the end are filled in then."""

    GROUPS = (("CAN_DataFrame", 8), ("CAN_DataFrame", 64), ("CAN_ErrorFrame", 0))

    def __init__(self, path: Path, start: float):
        self.fh = open(path, "wb")
        self.start = start if start > 1e8 else 0.0
        self.pending = [bytearray() for _ in self.GROUPS]
        self.count = [0, 0, 0]
        self.blocks: list[list[tuple[int, int]]] = [[], [], []]
        self.at_count: list[int] = []
        self.at_data: list[int] = []
        try:
            self._describe()
        except BaseException:
            self.fh.close()
            raise

    def _block(self, ident: bytes, links: list[int], data: bytes) -> int:
        self.fh.write(bytes(-self.fh.tell() % 8))
        at = self.fh.tell()
        self.fh.write(struct.pack(f"<4s4xQQ{len(links)}Q", b"##" + ident, 24 + 8 * len(links) + len(data), len(links), *links) + data)
        return at

    def _text(self, text: str, ident: bytes = b"TX") -> int:
        raw = text.encode("utf-8") + b"\0"
        return self._block(ident, [], raw + bytes(-len(raw) % 8))

    def _channel(self, name: str, nxt: int, *, kind: int = 0, sync: int = 0, dtype: int = 0, byte: int = 0, bit: int = 0, bits: int = 0,
                 kids: int = 0, unit: int = 0, data: int = 0) -> int:
        body = struct.pack("<BBBBIIIIBxH6d", kind, sync, dtype, bit, byte, bits, 0, 0, 0xFF, 0, *([0.0] * 6))
        return self._block(b"CN", [nxt, kids, self._text(name), 0, 0, data, unit, 0], body)

    def _describe(self) -> None:
        self.fh.write(struct.pack("<8s8s8s4xH30xHH", b"MDF     ", b"4.10    ", b"AutoCAN ", 410, 0, 0))
        hd_at = self._block(b"HD", [0] * 6, struct.pack("<QhhBBBxdd", round(self.start * 1e9), 0, 0, 2, 0, 0, 0.0, 0.0))
        history = self._block(b"FH", [0, self._text(_FILE_NOTE, b"MD")], struct.pack("<QhhB3x", round(self.start * 1e9), 0, 0, 2))
        seconds = self._text("s")
        source = self._block(b"SI", [self._text("CAN"), 0, 0], struct.pack("<BBB5x", 2, 2, 0))       # a bus, CAN
        first = 0
        spots = []
        for frame, size in reversed(self.GROUPS):
            kids = 0
            if size:
                # the length member is written first: the data member points to it ("at most this long")
                made = {}
                for name, dtype, byte, bit, bits in reversed(_MEMBERS):
                    kids = made[name] = self._channel(f"{frame}.{name}", kids, dtype=dtype, byte=byte, bit=bit, bits=bits)
                last = self._channel(f"{frame}.DataBytes", kids, kind=5, dtype=10, byte=15, bits=size * 8, data=made["DataLength"])
                kids = last
            else:
                kids = self._channel(f"{frame}.BusChannel", 0, byte=8, bits=8)
            width = 15 + size if size else 9
            body = self._channel(frame, 0, dtype=10, byte=8, bits=(width - 8) * 8, kids=kids)
            time = self._channel("Timestamp", body, kind=2, sync=1, dtype=4, bits=64, unit=seconds)
            cg = self._block(b"CG", [0, time, self._text("CAN"), source, 0, 0], struct.pack("<QQHH4xII", 0, 0, 6, ord("."), width, 0))
            dg = self._block(b"DG", [first, cg, 0, 0], bytes(8))
            spots.append((cg + 24 + 48 + 8, dg + 24 + 16))
            first = dg
        for count_at, data_at in reversed(spots):
            self.at_count.append(count_at)
            self.at_data.append(data_at)
        end = self.fh.tell()
        self.fh.seek(hd_at + 24)
        self.fh.write(struct.pack("<QQ", first, history))
        self.fh.seek(end)

    def add(self, f: CanFrame) -> None:
        bus = min(255, f.bus + 1)
        t = f.ts - self.start
        if f.error:
            i, rec = 2, struct.pack("<dB", t, bus)
        else:
            n = len(f.data)
            i, size = (0, 8) if n <= 8 and not f.fd else (1, 64)
            word = f.arb_id & 0x1FFFFFFF | (0x80000000 if f.extended else 0)
            dlc = _TO_DLC.get(n) if n in _TO_DLC else next(k for k, v in enumerate(DLC) if v >= n)
            rec = _HEAD.pack(t, bus, word, dlc | (not f.rx) << 4 | bool(f.fd) << 5 | bool(f.brs) << 6, n) + f.data.ljust(size, b"\0")
        buf = self.pending[i]
        buf += rec
        self.count[i] += 1
        if len(buf) >= CHUNK:
            self._flush(i)

    def _flush(self, i: int) -> None:
        raw = bytes(self.pending[i])
        if raw:
            z = zlib.compress(raw, 6)
            at = self._block(b"DZ", [], struct.pack("<2sBxIQQ", b"DT", 0, 0, len(raw), len(z)) + z)
            self.blocks[i].append((at, len(raw)))
            self.pending[i].clear()

    def close(self) -> None:
        try:
            for i in range(len(self.GROUPS)):
                self._flush(i)
                if not self.blocks[i]:
                    continue
                offsets, at = [], 0
                for _a, size in self.blocks[i]:
                    offsets.append(at)
                    at += size
                dl = self._block(b"DL", [0, *[a for a, _s in self.blocks[i]]],
                                 struct.pack(f"<B3xI{len(offsets)}Q", 0, len(offsets), *offsets))
                hl = self._block(b"HL", [dl], struct.pack("<HB5x", 0, 0))
                end = self.fh.tell()
                self.fh.seek(self.at_data[i])
                self.fh.write(struct.pack("<Q", hl))
                self.fh.seek(self.at_count[i])
                self.fh.write(struct.pack("<Q", self.count[i]))
                self.fh.seek(end)
        finally:
            self.fh.close()


def write_frames(frames: Iterator[CanFrame], path: Path) -> int:
    n = 0
    out: Mf4Writer | None = None
    try:
        for f in frames:
            if out is None:
                out = Mf4Writer(path, f.ts)
            out.add(f)
            n += 1
    finally:
        if out is not None:
            out.close()
    return n
