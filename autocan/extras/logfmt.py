"""Log converters: ASC (Vector), candump -L, SavvyCAN CSV, CRTD, BLF (Vector), PCAN TRC, generic CSV <-> AutoCAN jsonl / csv,
plus read-only pcap/pcapng (SocketCAN), BusMaster, Microchip, IXXAT MiniLog and Vehicle Spy logs.

Streaming (generators, no whole file in memory) and tolerant of damaged lines (skipped and counted); runs in a worker thread,
never on the event loop. Nothing here touches a car.

Formats and where they come from (checked 2026-11):
* ASC, candump -L and BLF go through python-can (can.io.asc / can.io.canutils / can.io.blf, python-can >= 4.7), which is what
  the other tools read. Our ASC writer only repairs one thing: the `date` header carries the time of the FIRST frame (python-can
  writes "now"), so an absolute timestamp survives a round trip.
* SavvyCAN "native" CSV: header `Time Stamp,ID,Extended,Dir,Bus,LEN,D1..D8`, microseconds, ID as 8 hex digits, `true`/`false`,
  `Rx`/`Tx`, bus 0-based, always eight data columns. Read from the source of the tool: github.com/collin80/SavvyCAN,
  framefileio.cpp (saveNativeCSVFile / loadNativeCSVFile). Frames longer than 8 bytes cannot be written there: they are cut at 8
  bytes and counted in the warnings.
* CRTD (OVMS/SavvyCAN): first line `<seconds> CXX <banner>`, then `<seconds> <bus+1><R|T><11|29> <id 8 hex> <bytes hex...>`.
  Same source, saveCRTDFile / loadCRTDFile (the reader also takes lines without the bus digit).
* candump -L: `(<epoch>) <interface> <ID>#<DATA>` (python-can docs).
* PCAN TRC 1.0 - 2.1: python-can (can.io.trc.TRCReader, which follows PEAK's "PEAK CAN TRC File Format"); written as 2.1.
* pcap / pcapng with link type 227 (LINKTYPE_CAN_SOCKETCAN): the frame header of tcpdump.org/linktypes/LINKTYPE_CAN_SOCKETCAN.html
  (CAN id and flags big-endian, length, FD flags, 2 reserved bytes, data); blocks of pcapng from draft-ietf-opsawg-pcapng.
  Other link types (Linux "cooked" captures among them) and CAN XL frames are not read.
* BusMaster, Microchip CAN BUS Analyzer, IXXAT MiniLog, Vehicle Spy, generic "ID,data" CSV: read the way the public source of
  SavvyCAN reads them (framefileio.cpp: loadLogFile, loadMicrochipFile, loadIXXATFile, loadVehicleSpyFile,
  loadGenericCSVFile). BusMaster only in HEX mode with absolute or system times. No vendor specification was seen for these.
* MF4 (ASAM MDF 4.x with the CAN bus logging layout): our own reader and writer in v9/files/mdf.py.
* openpilot rlog/qlog (Cap'n Proto records, as they are, bz2 or zstd): v9/files/rlog.py.
* Cabana CSV: `time,addr,bus,data`, id and data with a 0x prefix; read from the public source of the tool (tools/cabana/utils/
  export.cc in github.com/commaai/openpilot v0.9.7, MIT).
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
    "trc": {"label": "PCAN TRC 2.1 (.trc)", "ext": "trc", "text": True},
    "generic": {"label": "CSV ID,D0..D7 (.csv)", "ext": "csv", "text": True},
    "mf4": {"label": "MF4, MDF4 bus logging (.mf4)", "ext": "mf4", "text": False},
    "cabana": {"label": "Cabana CSV (.csv)", "ext": "csv", "text": True},
}
# formats AutoCAN reads but does not write (kept apart: FORMATS is what the export screens offer as output)
READ_ONLY: dict[str, dict] = {
    "pcap": {"label": "pcap / pcapng SocketCAN", "ext": "pcap", "text": False},
    "busmaster": {"label": "BusMaster (.log)", "ext": "log", "text": True},
    "microchip": {"label": "Microchip CAN BUS Analyzer", "ext": "csv", "text": True},
    "ixxat": {"label": "IXXAT MiniLog (.csv)", "ext": "csv", "text": True},
    "vehiclespy": {"label": "Vehicle Spy (.csv)", "ext": "csv", "text": True},
    "rlog": {"label": "openpilot rlog / qlog (.bz2, .zst)", "ext": "bz2", "text": False},
}
EXTENSIONS = ("asc", "log", "csv", "crtd", "blf", "jsonl", "trc", "pcap", "pcapng", "txt", "mf4", "mdf", "dat", "bz2", "zst", "rlog", "qlog")
_PCAP_MAGIC = {b"\xd4\xc3\xb2\xa1": ("<", 1e-6), b"\xa1\xb2\xc3\xd4": (">", 1e-6),
               b"\x4d\x3c\xb2\xa1": ("<", 1e-9), b"\xa1\xb2\x3c\x4d": (">", 1e-9)}
_PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
LINKTYPE_SOCKETCAN = 227
MAX_BLOCK = 1 << 20
_MICROCHIP_LINE = re.compile(r"^\d+(\.\d+)?;(RX|TX);0x[0-9A-Fa-f]+;", re.I)
MAX_FRAMES = 30_000_000
SAVVY_HEADER = "Time Stamp,ID,Extended,Dir,Bus,LEN,D1,D2,D3,D4,D5,D6,D7,D8"
AUTOCAN_CSV_HEADER = "time_s,timestamp,bus,id,extended,direction,dlc,data,note"
CABANA_HEADER = "time,addr,bus,data"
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
        self.mark_list: list[tuple[float, str]] = []     # (time, note) of markers in an AutoCAN recording
        self.no_times = False                            # the file has no time column at all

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
    if head[:4] in _PCAP_MAGIC or head[:4] == _PCAPNG_MAGIC:
        return "pcap"
    from ..v9.files import mdf, rlog                   # local import: these readers use the errors of this module's users
    if mdf.is_mdf(head):
        return "mf4"
    if rlog.looks_like(head):
        return "rlog"
    text = head.decode("utf-8", errors="replace")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise LogError("Het bestand is leeg.")
    first = lines[0].lstrip("\ufeff")
    if first.startswith(";$FILEVERSION") or (first.startswith(";") and path.suffix.lower() == ".trc"):
        return "trc"
    if first.upper().startswith("***BUSMASTER"):
        return "busmaster"
    if first.startswith("ASCII Trace IXXAT"):
        return "ixxat"
    if any("CAN BUS Analyzer" in ln for ln in lines[:8]) or any(_MICROCHIP_LINE.match(ln) for ln in lines[:12]):
        return "microchip"
    if any(_is_vspy_header(ln) for ln in lines[:40]):
        return "vehiclespy"
    if first.startswith("{"):
        return "jsonl"
    low = first.lower()
    if low.startswith("time stamp,id"):
        return "savvycan"
    if low.startswith("time_s,timestamp"):
        return "csv"
    if low == CABANA_HEADER:
        return "cabana"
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
    if _generic_columns(next(csv.reader([first]), [])) is not None:
        return "generic"
    ext = path.suffix.lower().lstrip(".")
    guess = {"asc": "asc", "log": "candump", "blf": "blf", "crtd": "crtd", "jsonl": "jsonl", "trc": "trc"}.get(ext)
    if guess:
        return guess
    raise LogError("Dit bestandsformaat herkennen we niet. Ondersteund: ASC, BLF, candump en BusMaster (.log), PCAN TRC, "
                   "pcap/pcapng (SocketCAN), MF4, CSV (SavvyCAN, Cabana, Microchip, IXXAT, Vehicle Spy, ID en databytes), "
                   "CRTD, rlog/qlog en AutoCAN-opnames.")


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
    except (OSError, ValueError, struct.error, NotImplementedError, can.CanError) as e:
        raise LogError(f"Het bestand is geen geldig logbestand ({e}).") from None
    try:
        it = iter(reader)
        while True:
            try:
                m = next(it)
            except StopIteration:
                break
            except (ValueError, IndexError, struct.error, KeyError, NotImplementedError, can.CanError) as e:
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
            fd, brs = bool(fd_mark), False
            if fd:
                brs = data[:1] in ("1", "3", "5", "7", "9", "B", "D", "F", "b", "d", "f")
                data = data[1:]            # first hex digit = FD flags
            if len(data) % 2:
                st.skipped += 1
                continue
            bus = buses.get(chan)
            if bus is None:
                bus = buses[chan] = _bus_of(chan)
            yield CanFrame(arb_id=int(ident, 16), data=bytes.fromhex(data), ts=float(ts), bus=bus,
                           extended=len(ident) > 3, fd=fd, brs=brs, rx=direction != "T")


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
                    if len(st.mark_list) < 1000:
                        st.mark_list.append((float(o.get("t", 0)), str(o.get("note") or "")[:500]))
                    continue
                if "id" not in o:
                    continue
                f = CanFrame.from_json(o)
                f.brs = bool(o.get("brs", False))
                yield f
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
                if len(st.mark_list) < 1000:
                    try:
                        st.mark_list.append((float(c[1]), c[8][:500] if len(c) > 8 else ""))
                    except ValueError:
                        pass
                continue
            try:
                flags = c[8].split() if len(c) > 8 else []
                yield CanFrame(arb_id=int(c[3], 16), data=bytes.fromhex(c[7].replace(" ", "")), ts=float(c[1]), bus=int(c[2]),
                               extended=c[4] == "1", rx=c[5] != "tx", error="error" in flags, fd="fd" in flags,
                               brs="brs" in flags)
            except ValueError:
                st.skipped += 1


def _lines(path: Path) -> Iterator[str]:
    """Lines of a text log; a line without an end (a binary file) is cut off instead of read whole."""
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        while True:
            line = fh.readline(65536)
            if not line:
                return
            yield line.strip()


def _clock(text: str) -> float:
    """Seconds of "h:m:s.fff" (time of day)."""
    h, m, sec = text.split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def _data_frame(ident: int, data: bytes, ts: float, *, bus: int = 0, extended: bool | None = None, rx: bool = True) -> CanFrame:
    if not 0 <= ident <= 0x1FFFFFFF or len(data) > 64 or bus < 0 or bus > 255:
        raise ValueError("buiten bereik")
    return CanFrame(arb_id=ident, data=data, ts=ts, bus=bus, extended=ident > 0x7FF if extended is None else extended,
                    fd=len(data) > 8, rx=rx)


def _read_busmaster(path: Path, st: Stats) -> Iterator[CanFrame]:
    """"HH:MM:SS:ffff Rx <channel> 0x123 s 8 00 11 ..." (ffff = units of 100 microseconds); types s, x, sr, xr."""
    for line in _lines(path):
        if line.startswith("***"):
            up = line.upper()
            if up.startswith("***DEC***") or "RELATIVE MODE" in up:
                raise LogError("Van BusMaster lezen we alleen logs in HEX met absolute of systeemtijd.")
            continue
        t = line.split()
        if not t:
            continue
        try:
            h, m, sec, frac = t[0].split(":")
            kind = t[4].lower()
            if kind.endswith("r"):                       # remote request: carries no data
                st.skipped += 1
                continue
            n = int(t[5])
            yield _data_frame(int(t[3], 16), bytes(int(x, 16) for x in t[6:6 + n]),
                              int(h) * 3600 + int(m) * 60 + int(sec) + int(frac) / 1e4, bus=max(0, int(t[2]) - 1),
                              extended=kind == "x", rx=t[1].lower().startswith("r"))
        except (ValueError, IndexError):
            st.skipped += 1


def _read_microchip(path: Path, st: Stats) -> Iterator[CanFrame]:
    """"<ms>;RX;0x1A2;<len>;0x00;...": a line starting with // opens or closes a header block."""
    comment = False
    for line in _lines(path):
        if line.startswith("//"):
            comment = not comment
            continue
        if comment or not line:
            continue
        t = line.split(";")
        try:
            n = int(t[3])
            yield _data_frame(int(t[2], 0), bytes(int(x, 0) for x in t[4:4 + n]), float(t[0]) / 1000.0,
                              rx=t[1].strip().upper() != "TX")
        except (ValueError, IndexError):
            st.skipped += 1


def _read_ixxat(path: Path, st: Stats) -> Iterator[CanFrame]:
    """Header, then the column line, then "h:m:s.fff","00000123","Std","","00 11 ..."."""
    started = False
    for row in csv.reader(_lines(path)):
        if not started:
            started = any("identifier" in c.lower() for c in row)
            continue
        if not row:
            continue
        try:
            yield _data_frame(int(row[1], 16), bytes(int(x, 16) for x in row[4].split()), _clock(row[0]),
                              extended=not row[2].strip().lower().startswith("s"))
        except (ValueError, IndexError):
            st.skipped += 1


def _is_vspy_header(line: str) -> bool:
    cols = [c.strip().lower() for c in line.split(",")]
    return "arb id" in cols and "b1" in cols


def _read_vehiclespy(path: Path, st: Stats) -> Iterator[CanFrame]:
    """Columns by name: "Abs Time(Sec)", "Tx", "Network", "Arb ID", "Xtd" (T/F), "B1".."B8"; a preamble precedes them."""
    cols: dict[str, int] | None = None
    networks: dict[str, int] = {}
    for row in csv.reader(_lines(path)):
        if cols is None:
            names = [c.strip().lower() for c in row]
            if "arb id" in names and "b1" in names:
                cols = {c: i for i, c in enumerate(names)}
            continue
        if not row:
            continue

        def cell(name: str) -> str:
            i = cols.get(name)
            return row[i].strip() if i is not None and i < len(row) else ""

        try:
            data = bytearray()
            for k in range(1, 9):
                x = cell(f"b{k}")
                if not x:
                    break
                data.append(int(x, 16))
            bus = networks.setdefault(cell("network"), len(networks))
            yield _data_frame(int(cell("arb id"), 16), bytes(data), float(cell("abs time(sec)")), bus=min(bus, 255),
                              extended=cell("xtd").upper().startswith("T"), rx=not cell("tx").upper().startswith("T"))
        except ValueError:
            st.skipped += 1


def _generic_columns(header: list[str]) -> dict | None:
    """Columns of an "ID + data" CSV, or None when the header is not one."""
    names = [c.strip().lower().lstrip("\ufeff") for c in header]
    find = {c: i for i, c in enumerate(names)}

    def first(*options: str) -> int | None:
        return next((find[o] for o in options if o in find), None)

    ident = first("id", "can id", "can_id", "identifier", "arbitration_id", "addr", "address")
    if ident is None:
        return None
    start = 0 if "d0" in find else 1
    bytes_at: list[int] = []
    while f"d{start + len(bytes_at)}" in find and len(bytes_at) < 64:
        bytes_at.append(find[f"d{start + len(bytes_at)}"])
    blob = first("data", "data bytes", "databytes", "payload")
    if not bytes_at and blob is None:
        return None
    time_at, unit = None, 1.0
    for name, factor in (("time", 1.0), ("timestamp", 1.0), ("time_s", 1.0), ("time (s)", 1.0), ("time_ms", 1e-3),
                         ("time (ms)", 1e-3), ("time_us", 1e-6), ("time (us)", 1e-6)):
        if name in find:
            time_at, unit = find[name], factor
            break
    return {"id": ident, "bytes": bytes_at, "blob": blob, "time": time_at, "unit": unit, "len": first("len", "dlc", "length"),
            "bus": first("bus", "channel"), "ext": first("extended", "ide"), "dir": first("dir", "direction")}


def _read_generic(path: Path, st: Stats) -> Iterator[CanFrame]:
    """A header line with an id column and data (D0..D7, D1..D8 or one "data" column); ids and bytes are hexadecimal."""
    rd = csv.reader(_lines(path))
    c = _generic_columns(next(rd, []))
    if c is None:
        raise LogError("Dit CSV-bestand heeft geen kolom ID met databytes (D0..D7 of data).")
    st.no_times = c["time"] is None
    n = 0
    for row in rd:
        if not row:
            continue

        def cell(key: str) -> str:
            i = c[key]
            return row[i].strip() if i is not None and i < len(row) else ""

        try:
            if c["bytes"]:
                cells = [row[i].strip() for i in c["bytes"] if i < len(row)]
                if cell("len"):
                    cells = cells[:int(cell("len"))]
                data = bytes(int(x, 16) for x in cells if x != "")
            else:
                blob = cell("blob").removeprefix("0x").removeprefix("0X")
                data = bytes(int(x, 16) for x in blob.split()) if " " in blob else bytes.fromhex(blob)
            text = cell("id")
            digits = text[2:] if text.lower().startswith("0x") else text
            ident = int(digits, 16)
            # without times the order is all we know: 1 ms apart, and the views say that rates mean nothing
            ts = float(cell("time")) * c["unit"] if c["time"] is not None else n * 0.001
            n += 1
            yield _data_frame(ident, data, ts, bus=int(cell("bus") or 0),
                              extended=(cell("ext").lower() in ("1", "true", "yes")) if c["ext"] is not None
                              else ident > 0x7FF or len(digits) > 4, rx=cell("dir").lower() != "tx")
        except (ValueError, IndexError):
            st.skipped += 1


def _socketcan(packet: bytes, ts: float, bus: int, st: Stats) -> CanFrame | None:
    """One LINKTYPE_CAN_SOCKETCAN packet; None (and counted) for anything that is not a data or error frame."""
    if len(packet) < 8 or packet[4] & 0x80:              # too short, or CAN XL
        st.skipped += 1
        return None
    word = int.from_bytes(packet[:4], "big")
    length, flags = packet[4], packet[5]
    fd = bool(flags & 0x04) or len(packet) == 72
    if length > (64 if fd else 8) or 8 + length > len(packet) or (word & 0x40000000 and not fd):
        st.skipped += 1
        return None
    error = bool(word & 0x20000000)
    return CanFrame(arb_id=word & 0x1FFFFFFF, data=b"" if error else bytes(packet[8:8 + length]), ts=ts, bus=bus,
                    extended=bool(word & 0x80000000), fd=fd, brs=fd and bool(flags & 0x01), error=error)


def _read_pcap(path: Path, st: Stats) -> Iterator[CanFrame]:
    with open(path, "rb") as fh:
        magic = fh.read(4)
        if magic == _PCAPNG_MAGIC:
            fh.seek(0)
            yield from _read_pcapng(fh, st)
            return
        if magic not in _PCAP_MAGIC:
            raise LogError("Dit is geen pcap-bestand.")
        order, unit = _PCAP_MAGIC[magic]
        head = fh.read(20)
        if len(head) < 20:
            raise LogError("Het bestand is beschadigd of afgekapt.")
        if struct.unpack(order + "I", head[16:20])[0] & 0xFFFF != LINKTYPE_SOCKETCAN:
            raise LogError("Deze opname bevat geen CAN-verkeer in SocketCAN-vorm (linktype 227).")
        while True:
            rec = fh.read(16)
            if not rec:
                return
            if len(rec) < 16:
                break
            sec, frac, cap, _orig = struct.unpack(order + "IIII", rec)
            if cap > MAX_BLOCK:
                break
            packet = fh.read(cap)
            if len(packet) < cap:
                break
            f = _socketcan(packet, sec + frac * unit, 0, st)
            if f is not None:
                yield f
    st.warn("Het bestand is beschadigd of afgekapt; wat ervoor stond is wel overgenomen.")


def _read_pcapng(fh: Any, st: Stats) -> Iterator[CanFrame]:
    order = "<"
    faces: list[tuple[int, float]] = []                  # per interface: (link type, seconds per tick)
    other = False
    seen_can = False
    while True:
        head = fh.read(8)
        if not head:
            break
        if len(head) < 8:
            st.warn("Het bestand is beschadigd of afgekapt; wat ervoor stond is wel overgenomen.")
            break
        if head[:4] == _PCAPNG_MAGIC:                    # a section starts: its byte-order magic sets the order
            bom = fh.read(4)
            order = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">"
            fh.seek(-4, 1)
            faces = []
        kind, total = struct.unpack(order + "II", head)
        if total < 12 or total > MAX_BLOCK or total % 4:
            st.warn("Het bestand is beschadigd of afgekapt; wat ervoor stond is wel overgenomen.")
            break
        body = fh.read(total - 8)
        if len(body) < total - 8:
            st.warn("Het bestand is beschadigd of afgekapt; wat ervoor stond is wel overgenomen.")
            break
        body = body[:-4]
        if kind == 1 and len(body) >= 8:                 # interface description
            link = struct.unpack(order + "H", body[:2])[0]
            tick, off = 1e-6, 8
            while off + 4 <= len(body):
                code, size = struct.unpack(order + "HH", body[off:off + 4])
                if code == 0:
                    break
                if code == 9 and size >= 1 and off + 5 <= len(body):     # if_tsresol
                    v = body[off + 4]
                    tick = 2.0 ** -(v & 0x7F) if v & 0x80 else 10.0 ** -v
                off += 4 + size + (-size % 4)
            faces.append((link, tick))
        elif kind in (6, 3):                             # enhanced / simple packet
            if kind == 6 and len(body) >= 20:
                face, hi, lo, cap, _orig = struct.unpack(order + "IIIII", body[:20])
                packet = body[20:20 + cap]
            elif kind == 3 and len(body) >= 4:
                face, hi, lo = 0, 0, 0
                packet = body[4:4 + min(struct.unpack(order + "I", body[:4])[0], len(body) - 4)]
                st.no_times = True
            else:
                st.skipped += 1
                continue
            if face >= len(faces) or faces[face][0] != LINKTYPE_SOCKETCAN:
                other = True
                st.skipped += 1
                continue
            seen_can = True
            f = _socketcan(packet, ((hi << 32) | lo) * faces[face][1], min(face, 255), st)
            if f is not None:
                yield f
    if other and not seen_can:
        raise LogError("Deze opname bevat geen CAN-verkeer in SocketCAN-vorm (linktype 227).")


def read_frames(path: Path, fmt: str | None = None, *, st: Stats | None = None, start: float | None = None) -> Iterator[CanFrame]:
    """Frames of any supported file. `st` collects counters. `start` (epoch seconds) is added to files with relative times."""
    st = st if st is not None else Stats()
    fmt = fmt or detect(path)
    if fmt not in FORMATS and fmt not in READ_ONLY:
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
    elif fmt == "trc":
        src = _read_pycan(can.TRCReader, path, st)
    elif fmt == "pcap":
        src = _read_pcap(path, st)
    elif fmt == "busmaster":
        src = _read_busmaster(path, st)
    elif fmt == "microchip":
        src = _read_microchip(path, st)
    elif fmt == "ixxat":
        src = _read_ixxat(path, st)
    elif fmt == "vehiclespy":
        src = _read_vehiclespy(path, st)
    elif fmt in ("generic", "cabana"):
        src = _read_generic(path, st)
    elif fmt == "mf4":
        from ..v9.files import mdf
        src = mdf.read_frames(path, st)
    elif fmt == "rlog":
        from ..v9.files import rlog
        src = rlog.read_frames(path, st)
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
        elif fmt == "generic":
            fh.write("time,bus,id,dlc,d0,d1,d2,d3,d4,d5,d6,d7\n")
        elif fmt == "cabana":
            fh.write(CABANA_HEADER + "\n")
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
                o = f.to_json()
                if f.brs:
                    o["brs"] = True
                fh.write(json.dumps(o, separators=(",", ":")) + "\n")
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
            elif fmt == "cabana":
                if f.error:
                    st.skipped += 1
                    continue
                fh.write(f"{rel:.6f},0x{f.arb_id:x},{f.bus},0x{f.data.hex().upper()}\n")
            elif fmt == "generic":
                if f.error:
                    st.skipped += 1
                    continue
                if len(f.data) > 8:
                    st.truncated += 1
                d = f.data[:8]
                cells = [f"{x:02X}" for x in d] + [""] * (8 - len(d))
                ident = f"{f.arb_id:08X}" if f.extended else f"{f.arb_id:03X}"
                fh.write(f"{rel:.6f},{f.bus},{ident},{len(d)},{','.join(cells)}\n")
            else:                                                # AutoCAN csv
                flags = "error" if f.error else ("fd brs" if f.brs else "fd") if f.fd else ""
                fh.write(f"{rel:.6f},{f.ts:.6f},{f.bus},{f.arb_id:X},{int(f.extended)},{'rx' if f.rx else 'tx'},"
                         f"{len(f.data)},{f.data.hex(' ').upper()},{flags}\n")
            n += 1
    if st.truncated:
        st.warn(f"{st.truncated} bericht(en) langer dan 8 bytes zijn in dit formaat afgekapt op 8 bytes.")
    return n


def write_frames(frames: Iterable[CanFrame], path: Path, fmt: str, st: Stats | None = None) -> int:
    st = st if st is not None else Stats()
    if fmt in READ_ONLY:
        raise LogError("Dit formaat kan AutoCAN alleen lezen, niet schrijven.")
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
        if fmt == "trc":
            def counted() -> Iterator[CanFrame]:
                for f in it:
                    if f.error:                      # TRC 2.1 as written by python-can has no error records
                        st.skipped += 1
                        continue
                    yield f
            return _pycan_write(counted(), lambda _f: can.TRCWriter(str(path)), st)
        if fmt == "mf4":
            from ..v9.files import mdf
            return mdf.write_frames(it, path)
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
    if st.no_times:
        warns.append("Dit bestand heeft geen tijden: de berichten staan op volgorde, 1 ms uit elkaar. Frequentie en duur zeggen niets.")
    elif st.relative:
        warns.append("Dit bestand heeft alleen tijden sinds de start; het tijdstip van de opname is onbekend en blijft dat "
                     "(geef `start` mee om er een te kiezen).")
    return {"from": fmt, "to": to, "frames": n, "skipped": st.skipped, "ids": len(st.ids),
            "duration_s": round(st.last - st.first, 3) if st.first is not None and st.last is not None else None,
            "start": None if st.relative else st.first, "bytes_out": Path(dst).stat().st_size if Path(dst).exists() else None,
            "warnings": warns}


def catalog() -> list[dict]:
    return [{"id": k, "label": v["label"], "ext": v["ext"], "text": v["text"]} for k, v in FORMATS.items()]
