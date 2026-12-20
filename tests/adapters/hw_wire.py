"""Byte-level test double for adapters that talk text or binary over a byte stream.

Unlike tests/elm/fake_elm.py (a chip model), this replays *literal transcripts*: for every command the adapter
writes, the script decides which exact bytes come back, in which chunks and after which delays. That is how real
adapters misbehave (echo, reply split over reads, late reply, garbage), so the adapter code is exercised on the
byte level.

Script items (what a reply is made of):
  bytes   emitted right away, as one read chunk
  float   pause this many seconds before the next item
  DROP    the link dies at this point (cable pulled / Bluetooth gone)
"""
from __future__ import annotations

import asyncio
from typing import Callable

from autocan.core.transport import _BufferedTransport

DROP = object()
Item = bytes | float | object


class ScriptedWire(_BufferedTransport):
    def __init__(self, on_command: Callable[[bytes, "ScriptedWire"], list[Item] | None], kind: str = "tcp"):
        super().__init__("scripted", {})
        self.kind = kind
        self.on_command = on_command
        self.written: list[bytes] = []          # every write() call, as the adapter made it
        self.commands: list[bytes] = []         # CR-terminated commands (without CR) and lone b" " interrupts
        self._line = bytearray()
        self._pump: asyncio.Task | None = None
        self._queue: asyncio.Queue = asyncio.Queue()

    async def open(self) -> None:
        self._prepare_open()
        self._open = True
        self._pump = asyncio.create_task(self._run())

    async def close(self) -> None:
        self._closing = True
        self._open = False
        if self._pump:
            self._pump.cancel()
        if self._event is not None:
            self._event.set()

    def drop(self, reason: str = "kabel eruit") -> None:
        self._fire_lost(reason)

    def inject(self, *items: Item) -> None:
        for it in items:
            self._queue.put_nowait(it)

    async def write(self, data: bytes) -> None:
        from autocan.core.model import NotConnected
        if not self._open:
            raise NotConnected("Verbinding met de adapter is verbroken.")
        self.written.append(bytes(data))
        for b in data:
            if b == 0x0D:
                cmd = bytes(self._line)
                self._line.clear()
                self._command(cmd)
            elif b == 0x20 and not self._line:
                self._command(b" ")               # the "stop what you are doing" byte
            else:
                self._line.append(b)

    def _command(self, cmd: bytes) -> None:
        self.commands.append(cmd)
        items = self.on_command(cmd, self)
        for it in items or ():
            self._queue.put_nowait(it)

    async def _run(self) -> None:
        while True:
            it = await self._queue.get()
            if it is DROP:
                self._fire_lost("verbinding weg")
            elif isinstance(it, float):
                await asyncio.sleep(it)
            elif it:
                self._feed(bytes(it))
                await asyncio.sleep(0)


def split(data: bytes, size: int = 1, gap: float = 0.0) -> list[Item]:
    """Cut a reply into read chunks of `size` bytes (BLE notifications are 20, a slow UART gives 1)."""
    out: list[Item] = []
    for i in range(0, len(data), size):
        out.append(data[i:i + size])
        if gap:
            out.append(gap)
    return out
