"""Log converters: ASC (Vector), candump -L, SavvyCAN CSV, CRTD, BLF (Vector) <-> AutoCAN jsonl / csv.

Streaming (generators, no whole file in memory) and tolerant of damaged lines (skipped and counted); runs in a worker thread,
never on the event loop. Nothing here touches a car.

Formats and where they come from (checked 2026-11):
* ASC, candump -L and BLF go through python-can (can.io.asc / can.io.canutils / can.io.blf, python-can >= 4.4), which is what
  the other tools read. Our ASC writer only repairs one thing: the `date` header carries the time of the FIRST frame (python-can
  writes "now"), so an absolute timestamp survives a round trip.
* SavvyCAN "native" CSV: header `Time Stamp,ID,Extended,Dir,Bus,LEN,D1..D8`, microseconds, ID as 8 hex digits, `true`/`false`,
  `Rx`/`Tx`, bus 0-based, always eight data columns. Read from the source of the tool: github.com/collin80/SavvyCAN,
  framefileio.cpp (saveNativeCSVFile / loadNativeCSVFile). Frames longer than 8 bytes cannot be written there: they are cut at 8
  bytes and counted in the warnings.
* CRTD (OVMS/SavvyCAN): first line `<seconds> CXX <banner>`, then `<seconds> <bus+1><R|T><11|29> <id 8 hex> <bytes hex...>`.
  Same source, saveCRTDFile / loadCRTDFile (the reader also takes lines without the bus digit).
* candump -L: `(<epoch>) <interface> <ID>#<DATA>` (python-can docs).
Times: CSV and CRTD are written relative to the first frame; a file that only has relative times has an unknown start (the
result says so; give `start` to place it in time).
"""
from __future__ import annotations

import csv
import json
import logging
import re
import struct
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

import can

from ..core.model import CanFrame
from ..session.errors import BadRequest

log = logging.getLogger("autocan.extras.logfmt")

FORMATS: dict[str, dict] = {
    "asc": {"label": "Vector ASC (.asc)", "ext": "asc", "text": True},
    "candump": {"label": "candump -L (.log)", "ext": "log", "text": True},
    "savvycan": {"label": "SavvyCAN CSV (.csv)", "ext": "csv", "text": True},
    "crtd": {"label": "CRTD (.crtd)", "ext": "crtd", "text": True},
    "blf": {"label": "Vector BLF (.blf)", "ext": "blf", "text": False},
    "jsonl": {"label": "AutoCAN-opname (.jsonl)", "ext": "jsonl", "text": True},
    "csv": {"label": "AutoCAN CSV (.csv)", "ext": "csv", "text": True},
}
MAX_FRAMES = 30_000_000
SAVVY_HEADER = "Time Stamp,ID,Extended,Dir,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8"
AUTOCAN_CSV_HEADER = "time_s,timestamp,bus,id,extended,direction,dlc,data,note"
CRTD_BANNER = "CXX AutoCAN export (CRTD)"
_CANDUMP = re.compile(r"^\((\d+(?:\.\d+)?)\)\s+(\S+)\s+([0-9A-Fa-f]+)#(#?)([0-9A-Fa-f]*)(?:\s+([RT]))?\s*$")
_CRTD_TYPE = re.compile(r"^(\d?)([RT])(11|29)$", re.I)


class LogError(BadRequest):
    """A file that cannot be read or written (Dutch text for the user)."""


class Stats:
    """Counters filled while reading/writing; `relative` = the file's times have an unknown start."""

    def __init__(self) -> None:
        self.read = 0
        self.skipped = 0
        self.marks = 0
        self.relative = False
        self.warnings: list[str] = []
        self.first: float | None = None
        self.last: float | None = None
        self.ids: set[tuple[int, int, bool]] = set()
        self.truncated = 0

    def warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)


# ---- detection ---------------------------------------------------------------------------------------------------------
def detect(path: Path) -> str:
    """Format of a file by its first bytes (the extension only breaks ties). Raises LogError when unknown."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError as e:
        raise LogError(f"Het bestand kan niet gelezen worden: {e.strerror or e}") from None
    if head[:4] == b"LOGG":
        return "blf"
    text = head.decode("utf-8", errors="replace")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise LogError("Het bestand is leeg.")
    first = lines[0]
    if first.startswith("{"):
        return "jsonl"
    low = first.lower()
    if low.startswith("time stamp,id"):
        return "savvycan"
    if low.startswith("time_s,timestamp"):
        return "csv"
    for ln in lines[:12]:
        if _CANDUMP.match(ln):
            return "candump"
    if any(re.match(r"^(date |base (hex|dec)|begin triggerblock|internal events)", ln, re.I) for ln in lines[:6]) or \
            any(re.match(r"^\s*\d+(\.\d+)?\s+(\d+|CANFD)\s+\S+\s+(Rx|Tx)\b", ln) for ln in lines[:12]):
        return "asc"
    for ln in lines[:8]:
        t = ln.split()
        if len(t) >= 3 and (t[1].upper().startswith("CXX") or _CRTD_TYPE.match(t[1])):
            return "crtd"
    ext = path.suffix.lower().lstrip(".")
    guess = {"asc": "asc", "log": "candump", "blf": "blf", "crtd": "crtd", "jsonl": "jsonl"}.get(ext)
    if guess:
        return guess
    raise LogError("Dit bestandsformaat herkennen we niet. Ondersteund: ASC, candump (.log), SavvyCAN CSV, CRTD, BLF en "
                   "AutoCAN-opnames.")


# ---- readers -----------------------------------------------------------------------------------------------------------
def _bus_of(channel: Any) -> int:
    if isinstance(channel, int) and not isinstance(channel, bool):
        return max(0, channel)
    m = re.search(r"(\d+)$", str(channel or ""))
    return int(m.group(1)) if m else 0


def _from_message(m: can.Message) -> CanFrame | None:
    if m.is_remote_frame:
        return None
    if m.is_error_frame:
        return CanFrame(arb_id=0, data=b"", ts=float(m.timestamp or 0.0), bus=_bus_of(m.channel), error=True)
    return CanFrame(arb_id=m.arbitration_id, data=bytes(m.data or b""), ts=float(m.timestamp or 0.0), bus=_bus_of(m.channel),
                    extended=bool(m.is_extended_id), fd=bool(m.is_fd), brs=bool(m.bitrate_switch), rx=bool(m.is_rx))


def _read_pycan(reader_cls: type, path: Path, st: Stats, **kw: Any) -> Iterator[CanFrame]:
    try:
        reader = reader_cls(str(path), **kw)
    except (OSError, ValueError, struct.error, can.CanError) as e:
        raise LogError(f"Het bestand is geen geldig logbestand ({e}).") from None
    try:
        it = iter(reader)
        while True:
            try:
                m = next(it)
            except StopIteration:
                break
            except (ValueError, IndexError, struct.error, KeyError, can.CanError) as e:
                st.skipped += 1
                st.warn(f"Het bestand is beschadigd of afgekapt; wat ervoor stond is wel overgenomen ({e}).")
                break
            f = _from_message(m)
            if f is None:
                st.skipped += 1
                continue
            yield f
    finally:
        try:
            reader.stop()
        except Exception:  # noqa: BLE001
            log.debug("reader stoppen mislukt", exc_info=True)


def _read_candump(path: Path, st: Stats) -> Iterator[CanFrame]:
    buses: dict[str, int] = {}          # a capture has a handful of channel names; a regex per frame is a quarter of the read
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            m = _CANDUMP.match(line)
            if not m:
                st.skipped += 1
                continue
            ts, chan, ident, fd_mark, data, direction = m.groups()
            fd = bool(fd_mark)
            if fd:
                data = data[1:]            # first hex digit = FD flags
            if len(data) % 2:
                st.skipped += 1
                continue
            bus = buses.get(chan)
            if bus is None:
                bus = buses[chan] = _bus_of(chan)
            yield CanFrame(arb_id=int(ident, 16), data=bytes.fromhex(data), ts=float(ts), bus=bus,
                           extended=len(ident) > 3, fd=fd, rx=direction != "T")


def _read_crtd(path: Path, st: Stats) -> Iterator[CanFrame]:
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            t = line.split()
            if len(t) < 3:
                continue
            m = _CRTD_TYPE.match(t[1])
            if not m:
                if not t[1].upper().startswith("C"):       # CXX/CER/CST ... are comments and status records
                    st.skipped += 1
                continue
            try:
                ts = float(t[0])
                data = bytes(int(x, 16) for x in t[3:])
                yield CanFrame(arb_id=int(t[2], 16), data=data, ts=ts, bus=int(m.group(1)) - 1 if m.group(1) else 0,
                               extended=m.group(3) == "29", rx=m.group(2).upper() == "R")
            except ValueError:
                st.skipped += 1


def _read_savvy(path: Path, st: Stats) -> Iterator[CanFrame]:
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd, None)
        if not header:
            return
        cols = [h.strip().lower() for h in header]
        try:
            i_ts, i_id, i_ext = cols.index("time stamp"), cols.index("id"), cols.index("extended")
            i_len = cols.index("len")
            i_bus = cols.index("bus") if "bus" in cols else None
            i_dir = cols.index("dir") if "dir" in cols else None
            i_d1 = cols.index("d1")
        except ValueError:
            raise LogError("Dit CSV-bestand heeft niet de kolommen van een SavvyCAN-bestand.") from None
        for row in rd:
            if len(row) <= i_d1 - 1 and len(row) <= i_len:
                continue
            try:
                n = int(row[i_len])
                data = bytes(int(x, 16) for x in row[i_d1:i_d1 + n] if x.strip() != "")
                ident = int(row[i_id], 16)
                yield CanFrame(arb_id=ident, data=data, ts=int(row[i_ts]) / 1e6, bus=int(row[i_bus]) if i_bus is not None else 0,
                               extended=row[i_ext].strip().lower() == "true" or ident > 0x7FF,
                               rx=(row[i_dir].strip().lower() != "tx") if i_dir is not None else True)
            except (ValueError, IndexError):
                st.skipped += 1


def _read_jsonl(path: Path, st: Stats) -> Iterator[CanFrame]:
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                o = json.loads(line)
                if o.get("type") == "mark":
                    st.marks += 1
                    continue
                if "id" not in o:
                    continue
                yield CanFrame.from_json(o)
            except (ValueError, KeyError, TypeError):
                st.skipped += 1


def _read_autocan_csv(path: Path, st: Stats) -> Iterator[CanFrame]:
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        rd = csv.reader(fh)
        next(rd, None)
        for c in rd:
            if len(c) < 8:
                continue
            if c[5] == "mark":
                st.marks += 1
                continue
            try:
                yield CanFrame(arb_id=int(c[3], 16), data=bytes.fromhex(c[7].replace(" ", "")), ts=float(c[1]), bus=int(c[2]),
                               extended=c[4] == "1", rx=c[5] != "tx", error=len(c) > 8 and c[8] == "error")
            except ValueError:
                st.skipped += 1


def read_frames(path: Path, fmt: str | None = None, *, st: Stats | None = None, start: float | None = None) -> Iterator[CanFrame]:
    """Frames of any supported file. `st` collects counters. `start` (epoch seconds) is added to files with relative times."""
    st = st if st is not None else Stats()
    fmt = fmt or detect(path)
    if fmt not in FORMATS:
        raise LogError("Onbekend formaat.")
    if fmt == "asc":
        src: Iterator[CanFrame] = _read_pycan(can.ASCReader, path, st, relative_timestamp=False)
    elif fmt == "blf":
        src = _read_pycan(can.BLFReader, path, st)
    elif fmt == "candump":
        src = _read_candump(path, st)
    elif fmt == "crtd":
        src = _read_crtd(path, st)
    elif fmt == "savvycan":
        src = _read_savvy(path, st)
    elif fmt == "jsonl":
        src = _read_jsonl(path, st)
    else:
        src = _read_autocan_csv(path, st)
    shift = float(start) if start else 0.0
    for i, f in enumerate(src):
        if i >= MAX_FRAMES:
            st.warn(f"Gestopt na {MAX_FRAMES:,} berichten (de rest is niet meegenomen).".replace(",", "."))
            break
        if i == 0:
            st.relative = f.ts < 1e8 and not start        # earlier than 1973: the file only has times since its own start
        if shift:
            f = CanFrame(f.arb_id, f.data, f.ts + shift, f.bus, f.extended, f.fd, f.brs, f.rx, f.error)
        st.read += 1
        st.first = f.ts if st.first is None else st.first
        st.last = f.ts
        if len(st.ids) < 5000:
            st.ids.add((f.bus, f.arb_id, f.extended))
        yield f


# ---- writers -----------------------------------------------------------------------------------------------------------
def _to_message(f: CanFrame) -> can.Message:
    if f.error:
        return can.Message(timestamp=f.ts, is_error_frame=True, channel=f.bus)
    return can.Message(timestamp=f.ts, arbitration_id=f.arb_id, data=f.data, is_extended_id=f.extended, is_fd=f.fd,
                       bitrate_switch=f.brs, is_rx=f.rx, channel=f.bus, check=False)


class _AscWriter(can.ASCWriter):
    """python-can's ASC writer, but the `date` header is the time of the first frame instead of the time of writing."""

    def __init__(self, file: Any, first_ts: float, **kw: Any):
        self._first_ts = first_ts
        self._header_calls = 0
        super().__init__(file, **kw)

    def _format_header_datetime(self, dt: datetime) -> str:
        self._header_calls += 1
        if self._header_calls == 1 and self._first_ts > 1e8:
            dt = datetime.fromtimestamp(self._first_ts)
        return super()._format_header_datetime(dt)


def _pycan_write(frames: Iterator[CanFrame], make: Any, st: Stats) -> int:
    n = 0
    writer = None
    try:
        for f in frames:
            if writer is None:
                writer = make(f)
            writer.on_message_received(_to_message(f))
            n += 1
    finally:
        if writer is not None:
            writer.stop()
    return n


def _write_text(frames: Iterator[CanFrame], path: Path, fmt: str, st: Stats) -> int:
    n = 0
    base: float | None = None
    with open(path, "w", encoding="utf-8", newline="") as fh:
        if fmt == "savvycan":
            fh.write(SAVVY_HEADER + "\n")
        elif fmt == "csv":
            fh.write(AUTOCAN_CSV_HEADER + "\n")
        elif fmt == "candump":
            pass
        for f in frames:
            if base is None:
                base = f.ts
                if fmt == "crtd":
                    fh.write(f"{0.0:.6f} {CRTD_BANNER}\n")
            rel = f.ts - base
            if fmt == "jsonl":
                if n == 0:
                    fh.write(json.dumps({"type": "header", "format": "autocan-jsonl", "version": 1, "started": base,
                                         "note": "Geconverteerd door AutoCAN", "adapter": None, "buses": None}) + "\n")
                fh.write(json.dumps(f.to_json(), separators=(",", ":")) + "\n")
            elif fmt == "savvycan":
                if f.error:
                    st.skipped += 1
                    continue
                if len(f.data) > 8:
                    st.truncated += 1
                d = f.data[:8]
                cells = [f"{x:02X}" for x in d] + ["00"] * (8 - len(d))
                fh.write(f"{int(round(rel * 1e6))},{f.arb_id:08X},{'true' if f.extended else 'false'},"
                         f"{'Rx' if f.rx else 'Tx'},{f.bus},{len(d)},{','.join(cells)},\n")
            elif fmt == "crtd":
                if f.error:
                    st.skipped += 1
                    continue
                fh.write(f"{rel:.6f} {f.bus + 1}{'R' if f.rx else 'T'}{'29' if f.extended else '11'} {f.arb_id:08X} "
                         + "".join(f"{x:02X} " for x in f.data) + "\n")
            else:                                                # AutoCAN csv
                fh.write(f"{rel:.6f},{f.ts:.6f},{f.bus},{f.arb_id:X},{int(f.extended)},{'rx' if f.rx else 'tx'},"
                         f"{len(f.data)},{f.data.hex(' ').upper()},{'error' if f.error else ''}\n")
            n += 1
    if st.truncated:
        st.warn(f"{st.truncated} bericht(en) langer dan 8 bytes zijn in dit formaat afgekapt op 8 bytes.")
    return n


def write_frames(frames: Iterable[CanFrame], path: Path, fmt: str, st: Stats | None = None) -> int:
    st = st if st is not None else Stats()
    if fmt not in FORMATS:
        raise LogError("Onbekend uitvoerformaat.")
    it = iter(frames)
    path = Path(path)
    try:
        if fmt == "asc":
            def make_asc(first: CanFrame) -> Any:
                return _AscWriter(str(path), first.ts)
            return _pycan_write(it, make_asc, st)
        if fmt == "blf":
            return _pycan_write(it, lambda _f: can.BLFWriter(str(path)), st)
        if fmt == "candump":
            return _pycan_write(it, lambda _f: can.CanutilsLogWriter(str(path)), st)
        return _write_text(it, path, fmt, st)
    except OSError as e:
        raise LogError(f"Schrijven mislukt: {e.strerror or e}") from None


def convert(src: Path, dst: Path, to: str, *, from_fmt: str | None = None, start: float | None = None) -> dict:
    """Convert one file. Returns a summary with Dutch notes. A file without a single readable frame is refused (an empty
    result would look like success)."""
    if to not in FORMATS:
        raise LogError("Kies een uitvoerformaat: " + ", ".join(FORMATS) + ".")
    fmt = from_fmt or detect(src)
    st = Stats()
    n = write_frames(read_frames(src, fmt, st=st, start=start), dst, to, st)
    if n == 0:
        try:
            Path(dst).unlink(missing_ok=True)
        except OSError:
            pass
        raise LogError("In dit bestand zijn geen berichten gevonden die we kunnen lezen.")
    warns = list(st.warnings)
    if st.skipped:
        warns.append(f"{st.skipped} regel(s) of bericht(en) konden niet gelezen worden en zijn overgeslagen.")
    if st.marks:
        warns.append(f"{st.marks} markering(en) uit de opname zijn niet mee omgezet (alleen berichten).")
    if st.relative:
        warns.append("Dit bestand heeft alleen tijden sinds de start; het tijdstip van de opname is onbekend en blijft dat "
                     "(geef `start` mee om er een te kiezen).")
    return {"from": fmt, "to": to, "frames": n, "skipped": st.skipped, "ids": len(st.ids),
            "duration_s": round(st.last - st.first, 3) if st.first is not None and st.last is not None else None,
            "start": None if st.relative else st.first, "bytes_out": Path(dst).stat().st_size if Path(dst).exists() else None,
            "warnings": warns}


def catalog() -> list[dict]:
    return [{"id": k, "label": v["label"], "ext": v["ext"], "text": v["text"]} for k, v in FORMATS.items()]
