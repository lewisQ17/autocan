"""The agent audit log: every call an agent made, visible in the Agents screen (docs/V3.md rule 8).

A bounded in-memory list plus a JSON-lines file next to the settings (one file, rotated once at MAX_FILE_BYTES to
`<name>.1`). Writing is best effort: a full disk never makes an agent call fail, but it is logged. Entries never hold a
token; arguments are clipped (a script text can be 8000 characters).
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

from .untrusted import clean

log = logging.getLogger("autocan.agent.audit")

MAX_MEMORY = 500
MAX_FILE_BYTES = 1_000_000
ARG_LIMIT = 300


def summarize_args(args: Any) -> Any:
    return clean(args, limit=ARG_LIMIT)


class AuditLog:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time, maximum: int = MAX_MEMORY):
        self.path = path
        self._clock = clock
        self._items: deque[dict] = deque(maxlen=maximum)
        self._seq = 0
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue                              # a half line after a power cut
                    if isinstance(item, dict) and isinstance(item.get("n"), int):
                        self._items.append(item)
                        self._seq = max(self._seq, item["n"])
        except OSError as e:
            log.warning("Agentlogboek niet leesbaar: %s", e)

    def add(self, **fields: Any) -> dict:
        self._seq += 1
        entry = {"n": self._seq, "t": self._clock(), **fields}
        self._items.append(entry)
        self._write(entry)
        return entry

    def _write(self, entry: dict) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > MAX_FILE_BYTES:
                os.replace(self.path, self.path.with_name(self.path.name + ".1"))
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        except OSError as e:
            log.error("Agentlogboek bewaren mislukt: %s", e)

    def recent(self, n: int = 100) -> list[dict]:
        n = max(1, min(int(n), MAX_MEMORY))
        return [dict(e) for e in list(self._items)[-n:]][::-1]       # newest first
