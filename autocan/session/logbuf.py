"""Ring buffer of recent log lines for GET /api/log and the WebSocket 'log' message.

Thread-safe: records may come from reader threads (pyserial, python-can); the live listener is always called on
the event loop.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from typing import Callable

_LEVELS = {"WARNING": "WARNING", "WARN": "WARNING"}
MAX_WS_PER_SECOND = 40


class LogRing(logging.Handler):
    def __init__(self, capacity: int = 2000, level: int = logging.INFO):
        super().__init__(level)
        self._lines: deque[dict] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self.listener: Callable[[dict], None] | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._window = 0.0
        self._sent = 0
        self.suppressed = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                msg = f"{msg} ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
            line = {"t": round(record.created, 3), "level": _LEVELS.get(record.levelname, record.levelname),
                    "msg": msg[:2000]}
        except Exception:  # noqa: BLE001 - logging must never raise
            self.handleError(record)
            return
        with self._lock:
            self._lines.append(line)
        self._forward(line)

    def _forward(self, line: dict) -> None:
        cb, loop = self.listener, self.loop
        if cb is None or loop is None or loop.is_closed():
            return
        now = time.monotonic()
        with self._lock:
            if now - self._window >= 1.0:
                self._window, self._sent = now, 0
            if self._sent >= MAX_WS_PER_SECOND:
                self.suppressed += 1
                return
            self._sent += 1
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        try:
            if running is loop:
                cb(line)
            else:
                loop.call_soon_threadsafe(cb, line)
        except RuntimeError:
            pass   # loop shutting down: the line is still in the ring buffer

    def lines(self, n: int = 200) -> list[dict]:
        n = max(1, min(int(n), self._lines.maxlen or 2000))
        with self._lock:
            return list(self._lines)[-n:]
