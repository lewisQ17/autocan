"""K-line with a plain USB cable ("KKL" / "VAG-COM 409" type): the cable only turns voltage levels round, the whole protocol is here.

What it speaks:
  ISO 9141-2       5-baud wake-up to 33, then `68 6A F1 data cs` -> `48 6B src data cs` (at most 7 data bytes, no length)
  ISO 14230 (KWP)  fast wake-up (25 ms low, 25 ms high, StartCommunication 81) or 5 baud; `Fmt tgt src [len] data cs`, low six bits
                   of Fmt = length (0: in the extra byte), cs = sum of everything before it
  KW1281           protocols/kw1281.py, one conversation at a time
Answer to a 5-baud wake-up: 55, two key bytes; we send the complement of the second, the module the complement of the address. Key bytes
08 08 and 94 94 mean ISO 9141-2, a second byte 8F means KWP. Checked against the public ISO 9141-2 / ISO 14230-2 descriptions in the
ELM327 datasheet ("Bus Initiation", keyword bytes) and https://www.blafusel.de/obd/obd2_kw1281.html (5 baud by switching the break on and
off every 200 ms, the echo of everything we send, the rest before each byte).

The K-line is one wire: everything we send comes back first. That echo is taken off, and its absence tells that the cable hangs in the air.
pyserial blocks, so one worker thread owns the port; KW1281 needs an answer on every byte within milliseconds.
Never tried on a real car. USB adds delays of up to 16 ms and macOS cannot promise exact 25 ms pulses: fast wake-up may fail where 5 baud works.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, TypeVar

from ..core.adapter import Adapter, register
from ..core.model import (AdapterError, AdapterInfo, AdapterTimeout, Capability, DiagRequest, DiagResponse, NoData, NotConnected,
                          Unsupported)
from ..core.transport import check_port_address
from ..i18n import t as _t
from .elm327 import normalise_legacy

log = logging.getLogger("autocan.adapters.kline")

BAUD = 10400
TESTER, OBD_TARGET = 0xF1, 0x33
BIT_S = 0.2                       # one bit at 5 baud
IDLE_S = 0.3                      # quiet before a wake-up (W5)
BETWEEN_BYTES = 0.005             # P4 of the tester
BEFORE_REQUEST = 0.055            # P3 minimum
GAP_S = 0.06                      # silence that ends an ISO 9141 answer: P1/P2 plus what a USB cable adds
KEEP_ALIVE_S = 2.5                # a module hangs up after 5 s of silence
P2_STAR = 5.0
LABELS = {"iso9141": "ISO 9141-2 (K-lijn, 10,4 kbaud)", "kwp": "ISO 14230 KWP2000 (K-lijn, 10,4 kbaud)"}
T = TypeVar("T")


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


class KlinePort:
    """The serial port with the tricks a K-line needs. Every method blocks; only the worker thread calls them."""

    def __init__(self, address: str, factory: Callable[..., Any] | None = None):
        if factory is None:
            import serial
            check_port_address(address)
            factory = serial.serial_for_url
        self._s = factory(address, baudrate=BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.05, write_timeout=2.0)
        self._timeout = 0.05
        self._early = b""                             # read while looking for an echo that a few cables do not give
        self.echo: bool | None = None                 # None = not known yet
        for line in ("dtr", "rts"):                   # many cables take their power from these
            try:
                setattr(self._s, line, line == "dtr")
            except (OSError, ValueError):
                log.debug("%s niet instelbaar", line)

    def close(self) -> None:
        self._s.close()

    def set_baud(self, baud: int) -> None:
        self._s.baudrate = baud

    def flush(self) -> None:
        self._early = b""
        self._s.reset_input_buffer()

    def read(self, n: int, timeout: float) -> bytes:
        if self._early:
            out, self._early = self._early[:n], self._early[n:]
            return out if len(out) == n else out + self.read(n - len(out), timeout)
        if timeout != self._timeout:                  # setting it talks to the driver every time
            self._s.timeout = self._timeout = timeout
        return bytes(self._s.read(n))

    def read1(self, timeout: float) -> int | None:
        b = self.read(1, timeout)
        return b[0] if b else None

    def write(self, data: bytes, gap: float = 0.0) -> None:
        for i, b in enumerate(data):
            if i and gap:
                time.sleep(gap)
            self._s.write(bytes([b]))
        self._s.flush()
        if self.echo is False:
            return
        back = self.read(len(data), 0.1 + len(data) * 0.002)
        if back == data:
            self.echo = True
        elif self.echo is None and back[:1] != data[:1]:
            self.echo, self._early = False, back      # a few cables swallow it: then this is the module already
        else:
            raise AdapterError(_t("De kabel hoort zichzelf niet goed. Zit hij in de auto en staat het contact aan?"))

    def five_baud(self, address: int, odd_parity: bool = False) -> None:
        """One byte at 5 baud, lowest bit first, by holding the line down for every 0."""
        if odd_parity:
            address = (address & 0x7F) | (0 if (address & 0x7F).bit_count() % 2 else 0x80)
        time.sleep(IDLE_S)
        start = time.monotonic()
        for i, bit in enumerate([0, *((address >> n) & 1 for n in range(8)), 1]):
            self._s.break_condition = not bit
            time.sleep(max(0.0, start + (i + 1) * BIT_S - time.monotonic()))
        self.flush()                                  # the pulses came back as noise

    def fast_pulse(self) -> None:
        time.sleep(IDLE_S)
        start = time.monotonic()
        self._s.break_condition = True
        time.sleep(0.025)
        self._s.break_condition = False
        time.sleep(max(0.0, start + 0.050 - time.monotonic()))
        self.flush()


class Link:
    """One woken-up K-line: requests in ISO 9141-2 or KWP framing."""

    def __init__(self, port: KlinePort):
        self.port = port
        self.kind: str | None = None                  # "iso9141" | "kwp"
        self.target: int | None = None
        self.ways = [self._fast, self._slow]
        self._last = 0.0

    def wake(self, target: int) -> None:
        """Try each way until the module answers; the way that worked goes first next time."""
        self.target = None
        self.port.set_baud(BAUD)
        for way in list(self.ways):
            if way(target):
                self.ways.sort(key=lambda w: w != way)
                self.target, self._last = target, time.monotonic()
                return
        raise NoData(_t("Geen antwoord op de K-lijn. Staat het contact aan en zit de kabel goed in de auto?"))

    def _fast(self, target: int) -> bool:
        self.port.fast_pulse()
        self.kind = "kwp"
        self._send(target, b"\x81", target == OBD_TARGET)
        return any(p[:1] == b"\xc1" for _, p in self._frames(0.3))

    def _slow(self, target: int) -> bool:
        self.port.five_baud(target)
        if self.port.read1(1.0) != 0x55:
            return False
        k1, k2 = self.port.read1(0.3), self.port.read1(0.3)
        if k1 is None or k2 is None or (k1 & 0x7F, k2 & 0x7F) == (0x01, 0x0A):
            return False                              # KW1281: that goes through its own conversation
        time.sleep(0.03)
        self.port.write(bytes([k2 ^ 0xFF]))
        if self.port.read1(0.5) is None:
            return False
        self.kind = "kwp" if k2 & 0x7F == 0x0F else "iso9141"
        return True

    def _send(self, target: int, payload: bytes, functional: bool) -> None:
        if self.kind == "iso9141":
            head = b"\x68\x6a\xf1"
        else:
            short = len(payload) < 0x40
            head = bytes([(0xC0 if functional else 0x80) | (len(payload) if short else 0), target, TESTER]) + (b"" if short else bytes([len(payload)]))
        self.port.flush()
        frame = head + payload
        self.port.write(frame + bytes([checksum(frame)]), BETWEEN_BYTES)

    def _frames(self, timeout: float):
        """(source, data) of every good message until the line stays quiet. Bad checksums are dropped, never repaired."""
        while True:
            first = self.port.read1(timeout)
            if first is None:
                return
            if self.kind == "iso9141":
                raw = bytearray([first])
                while len(raw) < 11 and (b := self.port.read1(GAP_S)) is not None:
                    raw.append(b)
                head = 3
            else:
                head = 1 + (2 if first & 0xC0 else 0) + (0 if first & 0x3F else 1)
                raw = bytearray([first]) + self.port.read(head - 1, GAP_S)
                if len(raw) < head:
                    return
                raw += self.port.read((first & 0x3F or raw[-1]) + 1, 0.3)
            if len(raw) > head + 1 and raw[-1] == checksum(raw[:-1]):
                yield (raw[2] if head >= 3 else self.target or 0), bytes(raw[head:-1])
            else:
                log.debug("K-lijn: beschadigd bericht %s", raw.hex())
                self.port.flush()
            timeout = GAP_S

    def request(self, payload: bytes, timeout: float, functional: bool) -> list[tuple[int, bytes]]:
        rest = self._last + BEFORE_REQUEST - time.monotonic()
        if rest > 0:
            time.sleep(rest)
        self._send(self.target, payload, functional)
        sid, out = payload[0], []
        wait: float | None = max(timeout, 0.2)
        while wait is not None:
            frames, wait = self._frames(wait), None
            for source, data in frames:
                if data[:3] == bytes([0x7F, sid, 0x78]):
                    wait = P2_STAR                    # it asked for patience: listen again after this silence
                elif data[:1] == bytes([(sid + 0x40) & 0xFF]) or data[:2] == bytes([0x7F, sid]):
                    out.append((source, data))
                    wait = None
                    if not functional:
                        break
        self._last = time.monotonic()
        return out


@register
class KlineAdapter(Adapter):
    kind = "kline"
    _factory: Callable[..., Any] | None = None        # tests put a simulated line here

    def __init__(self, address: str = "", options: dict | None = None):
        super().__init__(address, options)
        self._port: KlinePort | None = None
        self._link: Link | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._lock = asyncio.Lock()
        self._keeper: asyncio.Task | None = None

    @property
    def connected(self) -> bool:
        return self._port is not None and not self._lost_reported

    @property
    def kline(self) -> bool:
        """A single module can be addressed: always, a module that is not the OBD one gets its own wake-up."""
        return True

    async def _run(self, fn: Callable[..., T], *args) -> T:
        if self._pool is None:
            raise NotConnected(_t("Geen adapter verbonden."))
        try:
            # the copied context carries the language of the request that asked for this
            return await asyncio.get_running_loop().run_in_executor(self._pool, contextvars.copy_context().run, fn, *args)
        except AdapterError:
            raise
        except Exception as e:  # noqa: BLE001 - pyserial: SerialException, OSError, termios.error when the cable is pulled
            self._lost(f"De kabel viel weg: {e}")
            raise NotConnected(_t("Verbinding met de adapter verbroken.")) from e

    async def connect(self) -> AdapterInfo:
        await self.close()
        self._reset_lost()
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="autocan-kline")
        loop = asyncio.get_running_loop()
        try:
            async with asyncio.timeout(10.0):
                self._port = await loop.run_in_executor(self._pool, KlinePort, self.address, self._factory)
        except TimeoutError as e:
            await self.close()
            raise AdapterTimeout(_t("De seriële poort gaat niet open.")) from e
        except Exception as e:  # noqa: BLE001 - a wrong or busy port
            await self.close()
            raise AdapterError(_t("De seriële poort gaat niet open: {e}", e=e)) from e
        self.info = AdapterInfo(kind=self.kind, name=_t("K-lijn-kabel (USB)"), transport="serial", address=self.address,
                                capabilities={Capability.DIAG}, extra={"notes": [_t("Niet getest op een echte auto.")]})
        self._link = Link(self._port)
        try:
            await self._run(self._link.wake, OBD_TARGET)
            self.info.protocol = LABELS[self._link.kind]
        except NoData:
            # a car that only speaks KW1281 stays silent here; its modules are asked one by one
            self.info.extra["notes"].append(_t("De motorcomputer antwoordt niet op de standaardvragen. Losse modules kun je nog proberen bij Modules."))
        except AdapterError:
            await self.close()
            raise
        self._keeper = asyncio.create_task(self._keep_alive(), name="kline-alive")
        return self.info

    async def close(self) -> None:
        keeper, self._keeper = self._keeper, None
        if keeper:
            keeper.cancel()
            await asyncio.gather(keeper, return_exceptions=True)
        port, pool = self._port, self._pool
        self._port = self._link = self._pool = None
        if pool is not None:
            if port is not None:
                try:
                    await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(pool, port.close), 5.0)
                except Exception as e:  # noqa: BLE001 - the cable may be gone already
                    log.debug("K-lijn sluiten: %s", e)
            pool.shutdown(wait=False)

    async def _keep_alive(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            link = self._link
            if link is None or link.target is None or self._lock.locked() or time.monotonic() - link._last < KEEP_ALIVE_S:
                continue
            async with self._lock:
                try:
                    ping = b"\x3e" if link.kind == "kwp" else b"\x01\x00"
                    if not await self._run(link.request, ping, 0.3, link.target == OBD_TARGET):
                        link.target = None             # asleep: the next question wakes it up again
                except AdapterError as e:
                    log.debug("K-lijn wakker houden: %s", e)
                    link.target = None
                    if not self.connected:
                        return

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        self._require(Capability.DIAG)
        payload, link = bytes(req.payload), self._link
        functional = req.tx_id is None
        target = OBD_TARGET if functional else int(req.tx_id)
        if not payload or not 0 <= target <= 0xFF:
            raise Unsupported(_t("Op de K-lijn heeft een module een adres van twee tekens, tot FF."))

        def work() -> list[tuple[int, bytes]]:
            if link.target != target:
                link.wake(target)
            if link.kind == "iso9141" and (not functional or len(payload) > 7):
                raise Unsupported(_t("Deze auto spreekt ISO 9141: daar kunnen alleen de standaardvragen."))
            return link.request(payload, req.timeout, functional)

        async with self._lock:
            got = await self._run(work)
            if not got:
                link.target = None
        if not got:
            raise NoData(_t("Geen antwoord van de auto."))
        per: dict[int, list[bytes]] = {}
        for source, data in got:
            per.setdefault(source, []).append(data)
        return [DiagResponse(source, p) for source, msgs in per.items() for p in (normalise_legacy(msgs) if functional else msgs[:1])]

    async def kw1281(self, address: int, fn: Callable[..., T]) -> T:
        """Wake one module in KW1281 and run `fn(conversation)` in the worker thread; always says goodbye."""
        from ..protocols.kw1281 import Kw1281
        self._require(Capability.DIAG)
        if not 0x01 <= address <= 0x7F:
            raise AdapterError(_t("Ongeldig adres of bloknummer."))
        link, port = self._link, self._port

        def work() -> T:
            link.target = None
            talk = Kw1281(port)
            try:
                talk.connect(address)
                out = fn(talk)
                talk.end()
                return out
            finally:
                port.set_baud(BAUD)
        async with self._lock:
            return await self._run(work)
