"""What goes over the wire during one read or write of a computer: the transfer log on disk, the keep-alive message and the
adapter's own voltage reading (docs/V8.md, area flashtools).

Everything here is a side feature of a job that may be half-way through erased flash memory, so nothing in this file ever raises into
the job: a full disk stops the log, a slow or failing voltage reading stops the measuring, a missed keep-alive is ignored.

The log never holds a seed or a key: the content of SecurityAccess (27/67), Authentication (29/69) and SecuredDataTransmission
(84/C4) is replaced by its length. Flash data is logged as length + CRC32, not as bytes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import time
import zlib
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..core.model import AdapterError
from ..protocols.uds import Uds

log = logging.getLogger("autocan.flashtools.buslog")

LOG_DIR = ("tune", "flashlogs")
LOG_ID = re.compile(r"^\d{8}-\d{6}_(?:backup|schrijven|lezen)_[0-9a-f]{6}$")
MAX_LOG_BYTES = 24 * 1024 * 1024
KEEP_LOGS = 40
SHOWN_BYTES = 16
_SECRET = {0x27, 0x67, 0x29, 0x69, 0x84, 0xC4}
_DATA = {0x36: 2, 0x76: 2, 0x63: 1}                  # service -> bytes shown before the data

BATTERY_EVERY = 10.0                                 # s between two voltage readings during a transfer
BATTERY_SLOW = 1.0                                   # s; an adapter that takes longer is not asked again during this job


def describe(p: bytes) -> str:
    """One request or answer as text, without seed, key or flash content."""
    p = bytes(p)
    if not p:
        return "(leeg)"
    sid = p[0]
    if sid in _SECRET:
        head = p[:2].hex(" ").upper()
        return f"{head} [{len(p) - 2} bytes verborgen]" if len(p) > 2 else head
    if sid in _DATA and len(p) > _DATA[sid]:
        k = _DATA[sid]
        return f"{p[:k].hex(' ').upper()} [{len(p) - k} bytes, crc32 {zlib.crc32(p[k:]) & 0xFFFFFFFF:08x}]"
    text = p[:SHOWN_BYTES].hex(" ").upper()
    return text if len(p) <= SHOWN_BYTES else f"{text} ... ({len(p)} bytes)"


class JobLog:
    """One text file per job in <home>/tune/flashlogs/. Never raises."""

    def __init__(self, home: Path, kind: str, header: dict[str, Any], clock: Callable[[], float] = time.time):
        self.id = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(clock()))}_{kind}_{secrets.token_hex(3)}"
        self._t0 = time.monotonic()
        self._size = 0
        self._fh: Any = None
        try:
            folder = Path(home).joinpath(*LOG_DIR)
            folder.mkdir(parents=True, exist_ok=True)
            self._prune(folder)
            fd = os.open(folder / f"{self.id}.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self._fh = os.fdopen(fd, "w", encoding="utf-8", buffering=1)
        except OSError as e:
            log.warning("overdrachtslog kon niet gemaakt worden: %s", e)
        self.line("AutoCAN overdrachtslog; sleutels en seeds zijn verborgen")
        for k, v in header.items():
            self.line(f"{k}: {v}")

    @staticmethod
    def _prune(folder: Path) -> None:
        old = sorted(p for p in folder.glob("*.log") if LOG_ID.match(p.stem))
        for p in old[:max(0, len(old) - KEEP_LOGS + 1)]:
            p.unlink(missing_ok=True)

    def line(self, text: str) -> None:
        if self._fh is None:
            return
        try:
            row = f"{time.monotonic() - self._t0:10.3f}  {' '.join(str(text).split())}\n"
            self._size += len(row)
            if self._size > MAX_LOG_BYTES:
                self._fh.write("           (log vol: de rest is niet bewaard)\n")
                self.close()
                return
            self._fh.write(row)
        except (OSError, ValueError) as e:
            log.warning("overdrachtslog stopt: %s", e)
            self.close()

    def exchange(self, request: bytes, answer: bytes | None, error: BaseException | None = None) -> None:
        self.line("> " + describe(request))
        if error is not None:
            secret = bool(request) and request[0] in _SECRET         # the text of an odd answer could hold the seed
            self.line(f"! {type(error).__name__}" + ("" if secret else f": {error}"))
        elif answer is not None:
            self.line("< " + describe(answer))

    def close(self) -> None:
        fh, self._fh = self._fh, None
        if fh is not None:
            try:
                fh.close()
            except (OSError, ValueError):
                pass


def list_logs(home: Path) -> list[dict]:
    out = []
    for p in sorted(Path(home).joinpath(*LOG_DIR).glob("*.log"), reverse=True):
        if not LOG_ID.match(p.stem):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        out.append({"id": p.stem, "kind": p.stem.split("_")[1], "created": st.st_mtime, "size": st.st_size})
    return out


def log_path(home: Path, log_id: Any) -> Path | None:
    if not isinstance(log_id, str) or not LOG_ID.match(log_id):
        return None
    p = Path(home).joinpath(*LOG_DIR, f"{log_id}.log")
    return p if p.is_file() and not p.is_symlink() else None


class JobUds(Uds):
    """The computer as one job sees it. Same interface as Uds; every request passes through request(), one at a time."""

    def __init__(self, inner: Any, joblog: JobLog | None = None, *,
                 battery: Callable[[], Awaitable[float | None]] | None = None,
                 on_battery: Callable[[float], None] | None = None):
        self.adapter = getattr(inner, "adapter", None)
        self.tx_id = getattr(inner, "tx_id", 0)
        self.rx_id = getattr(inner, "rx_id", None)
        self.extended = getattr(inner, "extended", False)
        self.bus = getattr(inner, "bus", 0)
        self._inner = inner
        self._log = joblog
        self._battery = battery
        self._on_battery = on_battery
        self._battery_at = time.monotonic()
        self._lock = asyncio.Lock()
        self._last = time.monotonic()
        self._alive: asyncio.Task | None = None
        self.alive_sent = 0

    async def request(self, payload: bytes, timeout: float = 1.0) -> bytes:
        async with self._lock:
            answer = await self._exchange(payload, timeout)
            # Only between two data blocks: never between a seed and its key, an erase and its download, or a check and a reset.
            if payload[:1] == b"\x36":
                await self._measure()
            return answer

    async def _exchange(self, payload: bytes, timeout: float) -> bytes:
        try:
            answer = await self._inner.request(payload, timeout=timeout)
        except BaseException as e:
            if self._log is not None:
                self._log.exchange(payload, None, e)
            raise
        finally:
            self._last = time.monotonic()
        if self._log is not None:
            self._log.exchange(payload, answer)
        return answer

    async def _measure(self) -> None:
        """The adapter's own reading (never a question to a module). The first failure or slow answer ends it for this job."""
        now = time.monotonic()
        if self._battery is None or now - self._battery_at < BATTERY_EVERY:
            return
        try:
            volts = await self._battery()
        except Exception as e:  # noqa: BLE001 - see module docstring
            log.info("spanning meten tijdens de overdracht stopt: %s", type(e).__name__)
            volts = None
        self._battery_at = time.monotonic()
        if isinstance(volts, bool) or not isinstance(volts, (int, float)) or self._battery_at - now > BATTERY_SLOW:
            self._battery = None
        if isinstance(volts, (int, float)) and not isinstance(volts, bool) and self._on_battery is not None:
            self._on_battery(float(volts))
            if self._log is not None:
                self._log.line(f"accu {volts:.1f} V (adapter)")

    # ---- keep-alive ----
    def keep_alive(self, every: float) -> None:
        """TesterPresent (3E 00) whenever nothing was sent for `every` seconds, until stop()."""
        if self._alive is None:
            self._alive = asyncio.get_running_loop().create_task(self._alive_loop(max(0.05, float(every))),
                                                                 name="flash-keep-alive")

    async def _alive_loop(self, every: float) -> None:
        while True:
            await asyncio.sleep(max(0.01, every - (time.monotonic() - self._last)))
            if self._lock.locked() or time.monotonic() - self._last < every:
                continue
            async with self._lock:
                try:
                    await self._exchange(b"\x3e\x00", 1.0)
                    self.alive_sent += 1
                except AdapterError:
                    pass                          # the real request that follows shows whether the link is gone

    async def stop(self) -> None:
        """Ends the keep-alive without cutting a request in half: it waits for the lock first."""
        task, self._alive = self._alive, None
        if task is None:
            return
        async with self._lock:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
