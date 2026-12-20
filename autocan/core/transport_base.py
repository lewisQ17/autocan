"""Byte-stream transport contract (lead-owned). Concrete classes live in core/transport.py.

Used by adapters that speak a byte protocol: ELM327/STN (text) and GVRET (binary).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable


class Transport(ABC):
    kind: str = "base"          # "serial" | "ble" | "tcp"

    def __init__(self, address: str, options: dict | None = None):
        self.address = address
        self.options = dict(options or {})
        self.on_lost: Callable[[str], None] | None = None   # called once when the link dies unexpectedly

    @abstractmethod
    async def open(self) -> None:
        """Open the link. Raises AdapterError (Dutch message) on failure; never hangs (own timeout)."""

    @abstractmethod
    async def close(self) -> None:
        """Idempotent. After close(), open() may be called again."""

    @abstractmethod
    async def write(self, data: bytes) -> None: ...

    @abstractmethod
    async def read(self, max_bytes: int = 4096, timeout: float | None = None) -> bytes:
        """Return available bytes (at least 1) or b"" when `timeout` expires. Raises NotConnected when closed."""

    def flush_input(self) -> None:
        """Drop buffered, unread input."""

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @property
    def description(self) -> str:
        return f"{self.kind} {self.address}"
