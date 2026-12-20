"""Adapter contract. Every way of talking to a car implements `Adapter`.

Rules every adapter MUST follow (the session layer and UI rely on them):

1. `connect()` returns a filled-in `AdapterInfo`; it raises an `AdapterError` subclass with a short Dutch
   message when it cannot connect. It must never hang: every I/O wait has a timeout.
2. `request()` is safe to call concurrently: the adapter serialises internally (asyncio.Lock).
   It returns ALL responses (several ECUs may answer a functional request). Zero responses -> raise NoData.
   Negative response 0x7F xx 0x78 (responsePending) is swallowed: keep waiting up to 5 s (P2*) for the
   final answer; the caller never sees a 0x78.
3. Monitor: `start_monitor(on_frame)` calls `on_frame(frame)` from the event loop for every frame.
   Adapters with Capability.EXCLUSIVE_MONITOR (ELM327 family) pause the monitor, run the request and resume
   it when `request()` is called while monitoring (frames during the gap are lost; that is acceptable).
4. Link loss (cable pulled, BLE dropped, TCP reset): call `self._lost(reason)` exactly once. The session
   layer then reconnects by calling `close()` + `connect()` again; adapters must support that cycle.
5. Never transmit anything on the bus except what `request()`/`send_frame()` were asked to send
   (plus mandatory protocol frames: ISO-TP flow control, adapter init). Listen-only buses stay listen-only.
6. No blocking calls on the event loop. Blocking libraries (pyserial, python-can) run in a thread and hand
   results back with `loop.call_soon_threadsafe`.
"""
from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Callable, ClassVar

from .model import (AdapterInfo, CanFrame, Capability, DiagRequest, DiagResponse, NotConnected,
                    Unsupported)

log = logging.getLogger("autocan.adapter")

FrameCallback = Callable[[CanFrame], None]
LostCallback = Callable[[str], None]


class Adapter(ABC):
    kind: ClassVar[str] = "base"

    def __init__(self, address: str, options: dict | None = None):
        self.address = address
        self.options = dict(options or {})
        self.info: AdapterInfo | None = None
        self.on_lost: LostCallback | None = None   # set by the session layer
        self._lost_reported = False

    # ---- lifecycle -------------------------------------------------------------------------
    @abstractmethod
    async def connect(self) -> AdapterInfo: ...

    @abstractmethod
    async def close(self) -> None: ...

    @property
    @abstractmethod
    def connected(self) -> bool: ...

    def _lost(self, reason: str) -> None:
        if self._lost_reported:
            return
        self._lost_reported = True
        log.warning("verbinding verloren: %s", reason)
        if self.on_lost:
            self.on_lost(reason)

    def _reset_lost(self) -> None:
        self._lost_reported = False

    # ---- capabilities ----------------------------------------------------------------------
    def has(self, cap: Capability) -> bool:
        return bool(self.info and cap in self.info.capabilities)

    def _require(self, cap: Capability) -> None:
        if not self.connected or self.info is None:
            raise NotConnected("Geen adapter verbonden.")
        if cap not in self.info.capabilities:
            raise Unsupported(f"Deze adapter kan dit niet ({cap.value}).")

    # ---- diagnostics -----------------------------------------------------------------------
    @abstractmethod
    async def request(self, req: DiagRequest) -> list[DiagResponse]: ...

    # ---- raw CAN ---------------------------------------------------------------------------
    async def start_monitor(self, on_frame: FrameCallback, bus: int | None = None,
                            filters: list[tuple[int, int]] | None = None) -> None:
        """filters: list of (id, mask); frame passes when (frame.id & mask) == (id & mask). None = all."""
        raise Unsupported("Deze adapter kan geen ruwe CAN-berichten meelezen.")

    async def stop_monitor(self) -> None:
        return None

    @property
    def monitoring(self) -> bool:
        return False

    async def send_frame(self, frame: CanFrame) -> None:
        raise Unsupported("Deze adapter kan geen ruwe CAN-berichten zenden.")

    async def configure_bus(self, bus: int, bitrate: int | None = None, listen_only: bool | None = None,
                            fd: bool | None = None, data_bitrate: int | None = None) -> None:
        raise Unsupported("Deze adapter laat geen businstellingen toe.")

    async def battery_voltage(self) -> float | None:
        return None


# Raw-frame adapters (python-can, GVRET, simulator) share `autocan.adapters.raw_base.RawCanAdapter`:
# subclasses implement `_open() -> AdapterInfo`, `_close()`, `_send(frame)` and call `self._dispatch(frame)`
# for EVERY received frame (on the event loop). The base implements request() via ISO-TP, the monitor
# fan-out, filters and 0x78 handling. See docs/ARCHITECTURE.md.


ADAPTERS: dict[str, type[Adapter]] = {}


def register(cls: type[Adapter]) -> type[Adapter]:
    ADAPTERS[cls.kind] = cls
    return cls


async def wait_for(aw, timeout: float, what: str):
    """asyncio.wait_for with a Dutch AdapterTimeout message."""
    from .model import AdapterTimeout
    try:
        return await asyncio.wait_for(aw, timeout)
    except asyncio.TimeoutError as e:
        raise AdapterTimeout(f"Geen antwoord binnen {timeout:.1f} s ({what}).") from e
