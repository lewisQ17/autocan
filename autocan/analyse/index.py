"""A recording on disk in a form that can be asked questions without a car and without loading it into memory.

Building an index reads the recording once and writes one small binary file per CAN id (fixed-size records: time, length,
flags, data) plus meta.json. Every view (table, the values at a moment, graphs, compare, search) then reads only the ids
and the time span it needs through mmap. Nothing here talks to a car.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mmap
import os
import shutil
import struct
import threading
from pathlib import Path
from typing import Callable, Iterator

from ..safejson import loads as safe_loads
from ..extras import logfmt
from ..i18n import t as _t
from ..session import recorder
from ..session.errors import BadRequest
from ..session.paths import home

log = logging.getLogger("autocan.analyse.index")

VERSION = 1
HEAD = struct.Struct("<dBB")            # time, length, flags
FD, BRS, TX = 1, 2, 4
WIDE = 64
MAX_IDS = 5000
BUFFER = 8 * 1024 * 1024
KEEP = 3                                # indexes kept on disk ...
KEEP_BYTES = 2 * 1024 ** 3              # ... and never more than this together


class Cancelled(Exception):
    pass


def cache_root() -> Path:
    p = home() / "analyse-cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _folder(name: str) -> Path:
    return cache_root() / hashlib.sha1(name.encode("utf-8")).hexdigest()[:16]


def forget(name: str) -> None:
    """Drop the index of a recording (it was deleted)."""
    shutil.rmtree(_folder(name), ignore_errors=True)


def _source(path: Path) -> dict:
    st = path.stat()
    return {"name": path.name, "size": st.st_size, "mtime": int(st.st_mtime)}


class Track:
    """The frames of one id, in time order."""

    def __init__(self, path: Path, info: dict):
        self.info = info
        self.width = info["width"]
        self.rec = HEAD.size + self.width
        with open(path, "rb") as fh:
            self.mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        self.n = len(self.mm) // self.rec

    def time(self, i: int) -> float:
        return struct.unpack_from("<d", self.mm, i * self.rec)[0]

    def frame(self, i: int) -> tuple[float, int, bytes]:
        """(time, flags, data)"""
        off = i * self.rec
        t, length, flags = HEAD.unpack_from(self.mm, off)
        return t, flags, self.mm[off + HEAD.size:off + HEAD.size + length]

    def after(self, t: float) -> int:
        """Index of the first frame later than t."""
        lo, hi = 0, self.n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.time(mid) <= t:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def span(self, t0: float | None, t1: float | None) -> tuple[int, int]:
        """Frame indexes [a, b) with t0 <= time <= t1."""
        a = 0 if t0 is None else self.after(t0 - recorder.SAME_MOMENT)
        b = self.n if t1 is None else self.after(t1 + recorder.SAME_MOMENT)
        return a, max(a, b)

    def column(self, byte: int, a: int, b: int, step: int = 1) -> bytes:
        """The value of one data byte in frames a..b that have that byte."""
        start = a * self.rec + HEAD.size + byte
        raw = self.mm[start:b * self.rec:self.rec * step]
        if byte < self.info["min_len"]:
            return raw
        lengths = self.mm[a * self.rec + 8:b * self.rec:self.rec * step]
        return bytes(v for v, n in zip(raw, lengths) if n > byte)

    def close(self) -> None:
        self.mm.close()


class Index:
    def __init__(self, folder: Path, meta: dict):
        self.folder = folder
        self.meta = meta
        self.ids: list[dict] = meta["ids"]
        self.start: float = meta["start"]
        self.duration: float = meta["end"] - meta["start"]
        self._tracks: dict[int, Track] = {}
        self._lock = threading.Lock()
        self._by_key = {(e["bus"], e["id"], e["x"]): i for i, e in enumerate(self.ids)}

    def find(self, bus: int, arb_id: int, extended: bool) -> int | None:
        return self._by_key.get((bus, arb_id, extended))

    def track(self, n: int) -> Track:
        with self._lock:
            tr = self._tracks.get(n)
            if tr is None:
                if len(self._tracks) >= 256:            # open files are limited; old maps close with their last user
                    self._tracks.clear()
                tr = self._tracks[n] = Track(self.folder / f"{n}.bin", self.ids[n])
            return tr

    def frames(self, keys: list[int], t0: float | None = None, t1: float | None = None) -> Iterator[tuple[float, int, int, bytes]]:
        """(time, id number, flags, data) of several ids, merged in time order."""
        import heapq

        def one(n: int) -> Iterator[tuple[float, int, int, bytes]]:
            tr = self.track(n)
            a, b = tr.span(t0, t1)
            for i in range(a, b):
                t, flags, data = tr.frame(i)
                yield t, n, flags, data

        return heapq.merge(*[one(n) for n in keys])

    def close(self) -> None:
        with self._lock:
            self._tracks.clear()


def load(path: Path) -> Index | None:
    """The index of a recording when it is there and belongs to this version of the file."""
    folder = _folder(path.name)
    try:
        meta = safe_loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if meta.get("version") != VERSION or meta.get("source") != _source(path):
        return None
    return Index(folder, meta)


def _asc_marks(path: Path) -> list[tuple[float, str]]:
    """Markers that the AutoCAN recorder writes into an ASC file as comments."""
    base = recorder._started_of(path) or 0.0
    out: list[tuple[float, str]] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("//") and "Markering:" in line and len(out) < 1000:
                head, note = line[2:].split("Markering:", 1)
                try:
                    out.append((base + float(head), note.strip()[:500]))
                except ValueError:
                    continue
    return out


def build(path: Path, *, progress: Callable[[int], None] | None = None, cancel: threading.Event | None = None) -> Index:
    """Read a recording once and write its index. Runs in a worker thread."""
    source = _source(path)
    final = _folder(path.name)
    tmp = final.with_name(final.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    if shutil.disk_usage(tmp).free < source["size"] + 256 * 1024 * 1024:
        shutil.rmtree(tmp, ignore_errors=True)
        raise BadRequest(_t("De schijf is te vol om deze opname te openen."))
    try:
        meta = _build(path, tmp, progress, cancel)
        meta["source"] = source
        (tmp / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        shutil.rmtree(final, ignore_errors=True)
        os.replace(tmp, final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _prune(final)
    return Index(final, meta)


def _build(path: Path, folder: Path, progress: Callable[[int], None] | None, cancel: threading.Event | None) -> dict:
    st = logfmt.Stats()
    keys: dict[tuple[int, int, bool], int] = {}
    ids: list[dict] = []
    buffers: list[bytearray] = []
    pending = 0
    frames = errors = dropped = 0
    start = end = None

    def flush() -> None:
        nonlocal pending
        for n, buf in enumerate(buffers):
            if buf:
                with open(folder / f"{n}.bin", "ab") as fh:
                    fh.write(buf)
                buf.clear()
        pending = 0

    fmt = path.suffix.lstrip(".")
    for f in logfmt.read_frames(path, None if fmt == "csv" else fmt, st=st):
        if f.error:
            errors += 1
            continue
        key = (f.bus, f.arb_id, f.extended)
        n = keys.get(key)
        data = f.data[:WIDE]
        length = len(data)
        if n is None:
            if len(ids) >= MAX_IDS:
                dropped += 1
                continue
            n = keys[key] = len(ids)
            ids.append({"bus": f.bus, "id": f.arb_id, "x": f.extended, "width": 8 if length <= 8 else WIDE, "count": 0,
                        "first": f.ts, "last": f.ts, "min_len": length, "max_len": length, "fd": False, "tx": False,
                        "sorted": True})
            buffers.append(bytearray())
        e = ids[n]
        if length > e["width"]:                       # a longer frame than seen before: widen what is already there
            flush()
            old = HEAD.size + e["width"]
            with open(folder / f"{n}.bin", "rb") as src, open(folder / f"{n}.wide", "wb") as dst:
                while chunk := src.read(old * 4096):
                    dst.write(b"".join(chunk[i:i + old] + bytes(WIDE - e["width"]) for i in range(0, len(chunk), old)))
            os.replace(folder / f"{n}.wide", folder / f"{n}.bin")
            e["width"] = WIDE
        flags = (FD if f.fd else 0) | (BRS if f.brs else 0) | (0 if f.rx else TX)
        rec = HEAD.pack(f.ts, length, flags) + data + bytes(e["width"] - length)
        buffers[n] += rec
        pending += len(rec)
        e["count"] += 1
        if f.ts < e["last"]:
            e["sorted"] = False
            e["first"] = min(e["first"], f.ts)
        else:
            e["last"] = f.ts
        if length < e["min_len"]:
            e["min_len"] = length
        elif length > e["max_len"]:
            e["max_len"] = length
        if f.fd:
            e["fd"] = True
        if not f.rx:
            e["tx"] = True
        frames += 1
        start = f.ts if start is None else min(start, f.ts)
        end = f.ts if end is None else max(end, f.ts)
        if pending >= BUFFER:
            flush()
        if not frames % 20000:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if progress:
                progress(frames)
    flush()
    if not frames:
        raise BadRequest(_t("In dit bestand zijn geen berichten gevonden die we kunnen lezen."))
    for n, e in enumerate(ids):
        if not e.pop("sorted"):
            rec = HEAD.size + e["width"]
            raw = (folder / f"{n}.bin").read_bytes()
            rows = sorted((raw[i:i + rec] for i in range(0, len(raw), rec)), key=lambda r: struct.unpack_from("<d", r)[0])
            (folder / f"{n}.bin").write_bytes(b"".join(rows))
        tr = Track(folder / f"{n}.bin", e)
        changed = bytearray(e["max_len"])
        for byte in range(e["max_len"]):
            values = set(tr.column(byte, 0, tr.n))
            ones, zeros = 0, 0
            for v in values:
                ones |= v
                zeros |= ~v & 0xFF
            changed[byte] = ones & zeros
        e["changed"] = changed.hex()
        tr.close()
    # order: bus, then id (the files keep their numbers)
    order = sorted(range(len(ids)), key=lambda i: (ids[i]["bus"], ids[i]["x"], ids[i]["id"]))
    for new, old in enumerate(order):
        os.replace(folder / f"{old}.bin", folder / f"{new}.tmpbin")
    for new in range(len(order)):
        os.replace(folder / f"{new}.tmpbin", folder / f"{new}.bin")
    marks = _asc_marks(path) if path.suffix == ".asc" else st.mark_list
    warnings = list(st.warnings)
    if st.skipped:
        warnings.append(_t("{n} regels of berichten konden niet gelezen worden en zijn overgeslagen.", n=st.skipped))
    if dropped:
        warnings.append(_t("Meer dan {n} verschillende ID's: de rest is niet meegenomen.", n=MAX_IDS))
    return {"version": VERSION, "frames": frames, "errors": errors, "start": start, "end": end, "no_times": st.no_times,
            "relative": bool(start < 1e8), "marks": [[t, note] for t, note in sorted(marks)], "warnings": warnings,
            "ids": [ids[i] for i in order]}


def _prune(keep: Path) -> None:
    folders = sorted((p for p in cache_root().iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    total, count = 0, 0
    for p in [keep] + [p for p in folders if p != keep]:
        total += sum(x.stat().st_size for x in p.iterdir())
        count += 1
        if p != keep and (count > KEEP or total > KEEP_BYTES):
            shutil.rmtree(p, ignore_errors=True)
