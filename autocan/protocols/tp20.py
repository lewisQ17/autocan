"""VW TP2.0: the transport of Volkswagen, Audi, SEAT and Skoda modules of about 2003-2012. It carries KWP2000 (protocols/kwp.py).

Checked against https://jazdw.net/tp20 (the public description this follows byte by byte, its example exchange is a test), and for
the keep-alive and the order of messages against the TP2.0 channel in the public Rust crate ecu_diagnostics. Never tried on a car.

  channel setup   200: `dest C0 00 10 00 03 01` (we listen on 300)  ->  200+dest: `00 D0 rx_lo rx_hi tx_lo tx_hi 01`
                  an id is two bytes, low first; bit 4 of the high byte = not valid. The module says where to send (usually 740).
  parameters      `A0 BS T1 FF T3 FF` -> `A1 BS T1 FF T3 FF`: packets before an acknowledge, its time limit, gap between packets
  times           bits 7-6 unit (0.1, 1, 10, 100 ms), bits 5-0 number
  data            first byte: 0 more, wants ACK / 1 last, wants ACK / 2 more / 3 last + sequence number 0-F, then 7 bytes. The first two
                  bytes of a message are its length. ACK `Bn` (n = next number expected), `9n` = wait.
  A3 -> A1 alive test; A4 throw away since the last ACK; A8 close (answered with A8)

Only one channel is open at a time: gateways of these cars do not allow more.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, DiagRequest, DiagResponse, NoData
from ..i18n import t as _t

log = logging.getLogger("autocan.tp20")

SETUP_ID = 0x200
OUR_RX = 0x300                          # the description: ask the module to send on 300-310
BLOCK_SIZE = 0x0F
T1, T3 = 0x8A, 0x32                     # 100 ms to acknowledge, 5 ms between packets (the values of the public example)
SETUP_TIMEOUT = 0.25
RETRIES = 3
KEEP_ALIVE_S = 1.0
IDLE_CLOSE_S = 20.0
PENDING_S = 5.0
MAX_MESSAGE = 0x7FFF
MODULES = range(0x01, 0x80)             # logical addresses asked when searching


def seconds(t: int) -> float:
    return (0.0001, 0.001, 0.01, 0.1)[t >> 6] * (t & 0x3F)


def _id(lo: int, hi: int) -> int | None:
    return None if hi & 0x10 else (hi & 0x07) << 8 | lo


class Tp20Error(AdapterError):
    pass


class Channel:
    """One open conversation with one module. Use `Tp20` for requests; this is the packet level."""

    def __init__(self, conv, dest: int):
        self._c, self.dest = conv, dest
        self.tx_id = 0
        self._tx_seq = self._rx_seq = 0
        self._bs, self._ack_s, self._gap = BLOCK_SIZE, seconds(T1), seconds(T3)
        self._last_sent = 0.0
        self._held = None                    # first packet of an answer that came while we still waited for the acknowledge
        self.open = False

    async def connect(self) -> None:
        self._c.listen(SETUP_ID + self.dest, OUR_RX)
        for _ in range(RETRIES):
            await self._c.send(SETUP_ID, bytes([self.dest, 0xC0, 0x00, 0x10, OUR_RX & 0xFF, OUR_RX >> 8, 0x01]))
            f = await self._wait(lambda f: f.arb_id == SETUP_ID + self.dest and len(f.data) >= 7 and f.data[1] >= 0xD0, SETUP_TIMEOUT)
            if f is None:
                continue
            if f.data[1] != 0xD0:
                raise Tp20Error(_t("De module weigert het gesprek (code {code}).", code=f"{f.data[1]:02X}"))
            to = _id(f.data[4], f.data[5])
            # never below the diagnostic band: a wrong answer must not make us write on a brake or steering message
            if to is None or not 0x700 <= to <= 0x7FF:
                raise Tp20Error(_t("De module noemt een adres waar AutoCAN niet naartoe stuurt."))
            self.tx_id = to
            break
        else:
            raise NoData(_t("Geen antwoord van de module."))
        self._c.listen(OUR_RX)
        for _ in range(RETRIES):
            await self._send(bytes([0xA0, BLOCK_SIZE, T1, 0xFF, T3, 0xFF]))
            f = await self._wait(lambda f: len(f.data) >= 6 and f.data[0] == 0xA1, SETUP_TIMEOUT)
            if f is not None:
                self._bs = max(1, min(0x0F, f.data[1]))
                self._ack_s = max(0.02, min(2.0, seconds(f.data[2])))
                self._gap = min(0.5, seconds(f.data[4]))
                self.open = True
                return
        raise Tp20Error(_t("De module opent het gesprek niet helemaal. Probeer het opnieuw."))

    def _seen(self, head: int) -> bool:
        """The last packet of a block we already have, sent again because our acknowledge got lost."""
        return head >> 4 <= 1 and head & 0x0F == (self._rx_seq - 1) & 0x0F

    async def _send(self, data: bytes) -> None:
        self._last_sent = asyncio.get_running_loop().time()
        await self._c.send(self.tx_id, data)

    async def _wait(self, want: Callable, timeout: float):
        """The next matching frame; alive tests and a goodbye of the module are handled on the way."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while (left := end - loop.time()) > 0:
            f, self._held = self._held, None
            f = f or await self._c.recv(left)
            if f is None:
                return None
            if not f.data:
                continue
            if want(f):
                return f
            if self.open and f.data[0] == 0xA3:
                await self._send(bytes([0xA1, BLOCK_SIZE, T1, 0xFF, T3, 0xFF]))
            elif self.open and self._seen(f.data[0]):
                await self._send(bytes([0xB0 | self._rx_seq]))
            elif self.open and f.data[0] == 0xA8:
                self.open = False
                await self._send(b"\xA8")
                raise Tp20Error(_t("De module heeft het gesprek gesloten."))
        return None

    async def alive(self) -> None:
        await self._send(b"\xA3")
        if await self._wait(lambda f: f.data[0] == 0xA1, 0.5) is None:
            self.open = False

    async def write(self, payload: bytes) -> None:
        """One message; a block the module does not acknowledge is sent again."""
        if not payload or len(payload) > MAX_MESSAGE:
            raise AdapterError(_t("Lege diagnose-aanvraag."))
        data = len(payload).to_bytes(2, "big") + payload
        parts = [data[i:i + 7] for i in range(0, len(data), 7)]
        at = 0
        while at < len(parts):
            block = parts[at:at + self._bs]
            for attempt in range(RETRIES):
                for i, part in enumerate(block):
                    if i:
                        await asyncio.sleep(self._gap)
                    last, wants = at + i == len(parts) - 1, i == len(block) - 1
                    op = (0x10 if last else 0x00) if wants else 0x20
                    await self._send(bytes([op | (self._tx_seq + i) & 0x0F]) + part)
                if await self._acknowledged((self._tx_seq + len(block)) & 0x0F, at + len(block) == len(parts)):
                    break
                log.info("TP2.0 %02X: geen bevestiging (poging %d)", self.dest, attempt + 1)
            else:
                self.open = False
                raise Tp20Error(_t("De module bevestigt de vraag niet."))
            self._tx_seq = (self._tx_seq + len(block)) & 0x0F
            at += len(block)

    async def _acknowledged(self, expected: int, complete: bool) -> bool:
        def first_of_answer(f) -> bool:     # the module answers already: then it has the question, only its acknowledge got lost
            return complete and f.data[0] >> 4 <= 3 and f.data[0] & 0x0F == self._rx_seq
        for _ in range(10):                 # `9n` = not ready yet, at most this often
            f = await self._wait(lambda f: f.data[0] >> 4 in (0x9, 0xB) or first_of_answer(f), self._ack_s + 0.1)
            if f is None:
                return False
            if first_of_answer(f):
                self._held = f
                return True
            if f.data[0] >> 4 == 0xB:
                if f.data[0] & 0x0F == expected:
                    return True
        return False

    async def read(self, timeout: float) -> bytes:
        """One message. A lost packet: no acknowledge, and the module sends the block again."""
        buf, need, mark = bytearray(), None, 0          # mark: what was complete at the last acknowledge
        first = self._rx_seq
        wait = timeout
        while True:
            f = await self._wait(lambda f: f.data[0] >> 4 <= 0x3 or f.data[0] == 0xA4, wait)
            if f is None:
                raise NoData(_t("Geen antwoord van de module.") if not buf else _t("De module stopte midden in haar antwoord."))
            op, seq = f.data[0] >> 4, f.data[0] & 0x0F
            if f.data[0] == 0xA4:
                del buf[mark:]
                self._rx_seq = first
                continue
            wait = 1.0
            if seq != self._rx_seq:
                if len(buf) == mark and self._seen(f.data[0]):
                    await self._send(bytes([0xB0 | self._rx_seq]))       # our acknowledge got lost: say it again
                elif op <= 1:
                    del buf[mark:]                                        # a hole in this block: wait for it to come again
                    self._rx_seq = first
                continue
            self._rx_seq = (seq + 1) & 0x0F
            buf += f.data[1:]
            if len(buf) > MAX_MESSAGE or (need is not None and len(buf) > need + 2):
                raise Tp20Error(_t("De module stuurde meer dan ze aankondigde."))
            if need is None and len(buf) >= 2:
                need = int.from_bytes(buf[:2], "big") & 0x7FFF
            if op <= 1:
                await self._send(bytes([0xB0 | self._rx_seq]))
                first, mark = self._rx_seq, len(buf)
            if op in (1, 3):
                if need is None or len(buf) - 2 < need:
                    raise Tp20Error(_t("De module stuurde een onvolledig antwoord."))
                return bytes(buf[2:2 + need])

    async def close(self) -> None:
        if self.open:
            self.open = False
            await self._send(b"\xA8")
            await self._wait(lambda f: f.data[0] == 0xA8, 0.2)


class Tp20(Adapter):
    """Looks like an adapter to `Kwp`: tx_id is the logical address of the module. Opens the channel on the first request, keeps
    it alive while `async with` lasts and says goodbye at the end."""

    kind = "tp20"

    def __init__(self, adapter: Adapter, bus: int = 0):
        super().__init__(adapter.address)
        if not hasattr(adapter, "conversation"):
            raise AdapterError(_t("TP2.0 kan alleen met een CAN-adapter die losse berichten verstuurt, niet met een ELM327 of via J2534 K-lijn."))
        self._ad, self._bus = adapter, bus
        self._cm = self._conv = None
        self._channel: Channel | None = None
        self._lock = asyncio.Lock()
        self._keeper: asyncio.Task | None = None

    async def connect(self):                       # part of the Adapter contract; the real adapter is connected already
        return self._ad.info

    @property
    def connected(self) -> bool:
        return self._ad.connected

    async def __aenter__(self) -> "Tp20":
        self._cm = self._ad.conversation(self._bus, set())
        self._conv = await self._cm.__aenter__()
        self._keeper = asyncio.create_task(self._keep_alive(), name="tp20-alive")
        return self

    async def __aexit__(self, *exc) -> None:
        self._keeper.cancel()
        await asyncio.gather(self._keeper, return_exceptions=True)
        try:
            await self.close()
        finally:
            await self._cm.__aexit__(*exc)

    async def close(self) -> None:
        ch, self._channel = self._channel, None
        if ch is not None and self._ad.connected:
            try:
                await ch.close()
            except AdapterError as e:
                log.debug("TP2.0 afsluiten: %s", e)

    async def _keep_alive(self) -> None:
        while True:
            await asyncio.sleep(KEEP_ALIVE_S / 2)
            async with self._lock:
                ch = self._channel
                if ch is not None and ch.open and asyncio.get_running_loop().time() - ch._last_sent >= KEEP_ALIVE_S:
                    try:
                        await ch.alive()
                    except AdapterError as e:
                        log.debug("TP2.0 levenstest: %s", e)
                        ch.open = False

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        dest = req.tx_id
        if dest is None or not 0x01 <= dest <= 0xFE:
            raise AdapterError(_t("Ongeldig adres of bloknummer."))
        async with self._lock:
            ch = self._channel
            if ch is None or not ch.open or ch.dest != dest:
                await self.close()
                ch = self._channel = Channel(self._conv, dest)
                try:
                    await ch.connect()
                except AdapterError:
                    self._channel = None
                    raise
            await ch.write(req.payload)
            timeout = max(req.timeout, 1.0)
            for _ in range(32):
                p = await ch.read(timeout)
                if len(p) >= 3 and p[0] == 0x7F and p[1] == req.payload[0] and p[2] == 0x78:
                    timeout = PENDING_S
                elif p and (p[0] == req.payload[0] + 0x40 or p[:2] == bytes([0x7F, req.payload[0]])):
                    return [DiagResponse(dest, p)]
            raise NoData(_t("Geen antwoord van de module."))


async def find_modules(adapter: Adapter, bus: int = 0, progress: Callable[[int, int], None] | None = None) -> list[int]:
    """Logical addresses that accept a channel. Opens one at a time and closes it again at once; asks nothing else."""
    found = []
    async with Tp20(adapter, bus) as link:
        for i, dest in enumerate(MODULES):
            ch = Channel(link._conv, dest)
            ch._c.listen(SETUP_ID + dest)
            await ch._c.send(SETUP_ID, bytes([dest, 0xC0, 0x00, 0x10, OUR_RX & 0xFF, OUR_RX >> 8, 0x01]))
            f = await ch._wait(lambda f, d=dest: f.arb_id == SETUP_ID + d and len(f.data) >= 7 and f.data[1] >= 0xD0, 0.06)
            if f is not None:
                found.append(dest)
                to = _id(f.data[4], f.data[5])
                if f.data[1] == 0xD0 and to is not None and 0x700 <= to <= 0x7FF:
                    ch.tx_id, ch.open = to, True
                    ch._c.listen(OUR_RX)
                    await ch.close()
            if progress:
                progress(i + 1, len(MODULES))
    return found
