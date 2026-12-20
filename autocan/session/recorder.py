"""CAN recorder (jsonl native / Vector ASC / CSV), recording list, and frame readers for replay.

Formats
- jsonl (AutoCAN): line 1 = {"type": "header", "format": "autocan-jsonl", "version": 1, "started", "note",
  "adapter", "buses"}; every frame = CanFrame.to_json(); markers = {"type": "mark", "t", "note"}.
- asc (Vector ASCII log), written like python-can's ASCWriter (can/io/asc.py, python-can 4.x):
  "date <Day Mon DD HH:MM:SS.mmm YYYY>", "base hex  timestamps absolute", "internal events logged",
  "Begin Triggerblock <date>", then per frame "{t:9.6f} {channel}  {id:<15} {Rx|Tx:<4} d {dlc:x} {data}" with
  1-based channel, hex id and an 'x' suffix for 29-bit ids, "End TriggerBlock" at the end. Markers are ASC
  comment lines ("// ...").
- csv: header "time_s,timestamp,bus,id,extended,direction,dlc,data,note"; markers are rows with direction "mark".
Writing happens in a worker thread every 0.5 s so file I/O never blocks the event loop.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import json
import logging
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

from ..core.model import CanFrame
from .errors import BadRequest, NotFound
from .paths import recording_path, recordings_dir

log = logging.getLogger("autocan.session.recorder")

FORMATS = ("jsonl", "asc", "csv")
FLUSH_EVERY = 0.5
BUFFER_MAX = 500_000        # lines waiting for the disk before we start dropping
MAX_BYTES = 512 * 1024 * 1024       # a recording stops by itself at this size ...
MAX_SECONDS = 4 * 3600              # ... or this age (a forgotten recording must not fill the disk)
MIN_FREE_BYTES = 256 * 1024 * 1024  # ... or when the disk has less than this free
SCRIPT_MAX_SECONDS = 30 * 60        # a recording that a script started stops by itself after this long


def _asc_date(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    return dt.strftime(f"%a %b %d %H:%M:%S.{dt.microsecond // 1000:03d} %Y")


class Recorder:
    def __init__(self) -> None:
        self.running = False
        self.name: str | None = None
        self.format = "jsonl"
        self.frames = 0
        self.bytes = 0
        self.dropped = 0
        self.started = 0.0
        self._path: Path | None = None
        self._fh = None
        self._buf: list[str] = []
        self._task: asyncio.Task | None = None
        self._first_ts: float | None = None
        self._last_ts: float | None = None
        self._io_error: str | None = None
        self._lock = asyncio.Lock()
        self.max_seconds = MAX_SECONDS
        self.limit_reason: str | None = None
        self._limit_fired = False
        self._limit_task: asyncio.Task | None = None
        # called (sync) with a Dutch reason when a limit is hit; without one the recorder just stops itself
        self.on_limit: Callable[[str], None] | None = None

    def status(self) -> dict:
        return {"running": self.running, "name": self.name, "frames": self.frames, "bytes": self.bytes,
                "started": round(self.started, 3) if self.running else None}

    # ---- lifecycle --------------------------------------------------------------------------
    async def start(self, fmt: str = "jsonl", note: str | None = None, adapter: dict | None = None,
                    max_seconds: float | None = None) -> str:
        if fmt not in FORMATS:
            raise BadRequest(_t("Kies jsonl, asc of csv als formaat."))
        if note is not None and not isinstance(note, str):
            raise BadRequest(_t("De notitie moet tekst zijn."))
        async with self._lock:
            if self.running:
                await self._stop_locked()
            self.started = time.time()
            base = "rit-" + datetime.fromtimestamp(self.started).strftime("%Y-%m-%d-%H%M%S")
            d = recordings_dir()
            name, i = f"{base}.{fmt}", 1
            while (d / name).exists():
                i += 1
                name = f"{base}-{i}.{fmt}"
            path = d / name
            try:
                self._fh = await asyncio.to_thread(open, path, "w", encoding="utf-8", newline="")
            except OSError as e:
                raise BadRequest(_t("Opname kan niet gestart worden: {v}", v=e.strerror or e)) from e
            self._path, self.name, self.format = path, name, fmt
            self.frames = self.bytes = self.dropped = 0
            self._first_ts = self._last_ts = None
            self._io_error = None
            self.limit_reason, self._limit_fired = None, False
            self.max_seconds = min(float(max_seconds), MAX_SECONDS) if max_seconds else MAX_SECONDS
            self._buf = []
            note = (note or "").strip()[:500]
            if fmt == "jsonl":
                self._buf.append(json.dumps({"type": "header", "format": "autocan-jsonl", "version": 1,
                                             "started": self.started, "note": note or None, "adapter": adapter,
                                             "buses": (adapter or {}).get("buses")}) + "\n")
            elif fmt == "asc":
                self._buf.append(f"date {_asc_date(self.started)}\nbase hex  timestamps absolute\n"
                                 f"internal events logged\n// AutoCAN-opname{': ' + note if note else ''}\n"
                                 f"Begin Triggerblock {_asc_date(self.started)}\n"
                                 f"{0.0:9.6f} Start of measurement\n")
            else:
                self._buf.append("time_s,timestamp,bus,id,extended,direction,dlc,data,note\n")
                if note:
                    self._buf.append(f"0.000000,{self.started:.6f},,,,mark,,,{_csv(note)}\n")
            self.running = True
            self._task = asyncio.create_task(self._flush_loop(), name="recorder-flush")
            log.info("Opname gestart: %s", name)
            return name

    async def stop(self) -> dict:
        async with self._lock:
            return await self._stop_locked()

    async def _stop_locked(self) -> dict:
        if not self.running:
            return {"running": False, "name": self.name, "frames": self.frames}
        self.running = False
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await asyncio.wait_for(task, 5.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if self.format == "asc":
            self._buf.append("End TriggerBlock\n")
        await self._write_out()
        fh, self._fh = self._fh, None
        if fh is not None:
            try:
                await asyncio.wait_for(asyncio.to_thread(fh.close), 10.0)
            except (OSError, asyncio.TimeoutError) as e:
                log.error("Opnamebestand sluiten mislukt: %s", e)
        meta = {"name": self.name, "format": self.format, "frames": self.frames, "started": self.started,
                "duration_s": round((self._last_ts - self._first_ts) if self._first_ts and self._last_ts else
                                    time.time() - self.started, 3), "dropped": self.dropped}
        if self._path is not None:
            try:
                await asyncio.to_thread(_meta_path(self._path).write_text, json.dumps(meta), "utf-8")
            except OSError as e:
                log.warning("Opname-info niet bewaard: %s", e)
        log.info("Opname gestopt: %s (%d frames%s)", self.name, self.frames,
                 f", {self.dropped} verloren" if self.dropped else "")
        return {"running": False, "name": self.name, "frames": self.frames}

    # ---- frames -----------------------------------------------------------------------------
    def add(self, f: CanFrame) -> None:
        """Called from the monitor hot path for every frame. Only formats one line."""
        if not self.running:
            return
        if len(self._buf) >= BUFFER_MAX:
            self.dropped += 1
            return
        if self._first_ts is None:
            self._first_ts = f.ts
        self._last_ts = f.ts
        if self.format == "jsonl":
            line = json.dumps(f.to_json(), separators=(",", ":")) + "\n"
        elif self.format == "asc":
            rel = max(0.0, f.ts - self.started)
            arb = f"{f.arb_id:X}" + ("x" if f.extended else "")
            if f.error:
                line = f"{rel:9.6f} {f.bus + 1}  ErrorFrame\n"
            else:
                line = (f"{rel:9.6f} {f.bus + 1}  {arb:<15} {'Rx' if f.rx else 'Tx':<4} d {len(f.data):x} "
                        f"{f.data.hex(' ').upper()}\n")
        else:
            rel = max(0.0, f.ts - self.started)
            line = (f"{rel:.6f},{f.ts:.6f},{f.bus},{f.arb_id:X},{int(f.extended)},{'rx' if f.rx else 'tx'},"
                    f"{len(f.data)},{f.data.hex(' ').upper()},{'error' if f.error else ''}\n")
        self._buf.append(line)
        self.frames += 1

    def mark(self, note: str | None) -> None:
        if not self.running:
            raise BadRequest(_t("Er loopt geen opname."))
        if note is not None and not isinstance(note, str):
            raise BadRequest(_t("De notitie moet tekst zijn."))
        now = time.time()
        text = (note or "").strip()[:500] or "markering"
        if self.format == "jsonl":
            self._buf.append(json.dumps({"type": "mark", "t": round(now, 6), "note": text}) + "\n")
        elif self.format == "asc":
            self._buf.append(f"// {now - self.started:9.6f} Markering: {text.replace(chr(10), ' ')}\n")
        else:
            self._buf.append(f"{now - self.started:.6f},{now:.6f},,,,mark,,,{_csv(text)}\n")
        log.info("Markering in opname: %s", text)

    def _check_limits(self) -> str | None:
        """A Dutch reason when this recording must stop (size, age, free disk), else None."""
        if self.bytes >= MAX_BYTES:
            return f"De opname is {MAX_BYTES // (1024 * 1024)} MB groot geworden en is automatisch gestopt."
        if time.time() - self.started >= self.max_seconds:
            hours = self.max_seconds / 3600
            span = f"{hours:g} uur" if hours >= 1 else f"{self.max_seconds / 60:.0f} minuten"
            return f"De opname liep al {span} en is automatisch gestopt."
        try:
            free = shutil.disk_usage(self._path.parent if self._path else ".").free
        except OSError:
            return None
        if free < MIN_FREE_BYTES:
            return "De schijf is bijna vol: de opname is automatisch gestopt."
        return None

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(FLUSH_EVERY)
            await self._write_out()
            reason = self._check_limits()
            if reason and not self._limit_fired:
                self._limit_fired = True
                self.limit_reason = reason
                log.warning(reason)
                if self.on_limit is not None:
                    try:
                        self.on_limit(reason)
                    except Exception:  # noqa: BLE001 - the recording must still stop
                        log.exception("on_limit faalde")
                        self._limit_task = asyncio.create_task(self.stop(), name="recorder-limit-stop")
                else:
                    self._limit_task = asyncio.create_task(self.stop(), name="recorder-limit-stop")

    async def _write_out(self) -> None:
        if not self._buf or self._fh is None:
            return
        chunk, self._buf = self._buf, []
        text = "".join(chunk)
        try:
            await asyncio.wait_for(asyncio.to_thread(self._fh.write, text), 30.0)
            self.bytes += len(text.encode("utf-8"))
        except (OSError, asyncio.TimeoutError, ValueError) as e:
            self.dropped += len(chunk)
            msg = f"Schrijven naar opname mislukt: {e}"
            if msg != self._io_error:
                self._io_error = msg
                log.error(msg)


def _csv(text: str) -> str:
    return '"' + text.replace('"', '""').replace("\n", " ") + '"'


def _meta_path(p: Path) -> Path:
    return p.with_name(p.name + ".meta.json")


# ---- listing ------------------------------------------------------------------------------------
def _scan_file(p: Path) -> dict:
    """Frames/start/duration of a recording without meta file (crash, older version). Runs in a thread."""
    frames, first, last = 0, None, None
    fmt = p.suffix.lstrip(".")
    for f in iter_frames(p):
        frames += 1
        if first is None:
            first = f.ts
        last = f.ts
    started = first if first is not None and first > 1e9 else (_started_of(p) if fmt == "asc" else None)
    return {"frames": frames, "started": started or p.stat().st_mtime,
            "duration_s": round((last - first), 3) if first is not None and last is not None else 0.0}


def _started_of(p: Path) -> float | None:
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            head = fh.readline()
            if p.suffix == ".asc" and head.startswith("date "):
                return datetime.strptime(head[5:].strip().rsplit(" ", 1)[0].split(".")[0] + " "
                                         + head.strip().rsplit(" ", 1)[1], "%a %b %d %H:%M:%S %Y").timestamp()
    except (OSError, ValueError):
        return None
    return None


def list_recordings() -> list[dict]:
    """Runs in a thread (may scan files)."""
    out = []
    for p in sorted(recordings_dir().iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if not p.is_file() or p.suffix.lstrip(".") not in FORMATS or recording_path(p.name) is None:
            continue
        info = {"name": p.name, "size": p.stat().st_size, "format": p.suffix.lstrip("."), "frames": None,
                "started": p.stat().st_mtime, "duration_s": None}
        meta = _meta_path(p)
        try:
            if meta.exists():
                m = json.loads(meta.read_text(encoding="utf-8"))
                info.update(frames=m.get("frames"), started=m.get("started", info["started"]),
                            duration_s=m.get("duration_s"))
            elif p.stat().st_size <= 300 * 1024 * 1024:
                m = _scan_file(p)
                info.update(m)
                try:
                    meta.write_text(json.dumps({**m, "name": p.name, "format": info["format"]}), encoding="utf-8")
                except OSError as e:
                    log.debug("meta niet bewaard voor %s: %s", p.name, e)
        except (OSError, ValueError) as e:
            log.warning("Opname %s niet leesbaar: %s", p.name, e)
        out.append(info)
    return out


def resolve(name: str) -> Path:
    p = recording_path(name)
    if p is None:
        raise BadRequest(_t("Ongeldige naam voor een opname."))
    if not p.is_file():
        raise NotFound(_t("Opname '{name}' bestaat niet.", name=name))
    return p


def delete(name: str) -> None:
    p = resolve(name)
    p.unlink()
    meta = _meta_path(p)
    if meta.exists():
        meta.unlink()
    log.info("Opname verwijderd: %s", name)


# ---- readers (replay) ---------------------------------------------------------------------------
_ASC_LINE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s+(\d+)\s+([0-9A-Fa-f]+)(x?)\s+(Rx|Tx)\s+d\s+([0-9A-Fa-f]+)\s*(.*)$")


def read_header(p: Path) -> dict | None:
    if p.suffix != ".jsonl":
        return None
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
        o = json.loads(first)
        return o if isinstance(o, dict) and o.get("type") == "header" else None
    except (OSError, ValueError):
        return None


def iter_frames(p: Path) -> Iterator[CanFrame]:
    """Yield frames from a jsonl/asc/csv recording. Bad lines are skipped (counted in the debug log)."""
    fmt = p.suffix.lstrip(".")
    bad = 0
    base = 0.0
    with open(p, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                if fmt == "jsonl":
                    if not line.startswith("{"):
                        continue
                    o = json.loads(line)
                    if "id" not in o or o.get("type") in ("header", "mark"):
                        continue
                    yield CanFrame.from_json(o)
                elif fmt == "asc":
                    if line.startswith("date "):
                        base = _started_of(p) or 0.0
                        continue
                    m = _ASC_LINE.match(line)
                    if not m:
                        continue
                    t, ch, arb, x, d, _dlc, data = m.groups()
                    yield CanFrame(arb_id=int(arb, 16), data=bytes.fromhex(data.replace(" ", "")[:128]),
                                   ts=base + float(t), bus=max(0, int(ch) - 1), extended=bool(x), rx=d == "Rx")
                else:
                    if line.startswith("time_s"):
                        continue
                    cols = line.split(",")
                    if len(cols) < 8 or cols[5] not in ("rx", "tx"):
                        continue
                    yield CanFrame(arb_id=int(cols[3], 16), data=bytes.fromhex(cols[7].replace(" ", "")),
                                   ts=float(cols[1]), bus=int(cols[2]), extended=cols[4] == "1",
                                   rx=cols[5] == "rx", error=len(cols) > 8 and cols[8] == "error")
            except (ValueError, KeyError, TypeError):
                bad += 1
                if bad in (1, 100):
                    log.debug("onleesbare regel in %s: %r", p.name, line[:120])
