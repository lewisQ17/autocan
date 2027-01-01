"""The other side of the links in this area, simulated down to the byte. Every value in it is invented.

`add_modules(car, options)` puts extra modules on bus 0 of a simulated car (autocan.sim.car.VirtualCar):
  tp20=True        an engine computer (01) and a cluster (07) that speak VW TP2.0, always there with "alles"
  ext_module=True  a BMW-like car: two modules behind an address byte on 6F1
  gmlan=True       an Opel-like car: two GMLAN modules, and an ordinary message on 242 that must be left alone
`lose` (a set of numbers) drops the n-th frame a TP2.0 module sends, to prove that lost packets are asked again.
`DoipGateway(car)` offers the car's own modules over DoIP; `KkLine` is a K-line with old modules for a plain USB cable.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any, Callable, Generator

from ...adapters import doip, kline
from ...core.model import CanFrame
from ...sim.ecus import Dtc, EcuSpec, SimEcu, make_vin, neg
from ...sim.isotp import pad8

KWP_IDENT = {0x9B: b"SIM906032AB 0001SIMULATIE", 0x91: b"SIM-HW-1", 0x90: b"WVWZZZ1KZ6W000001"}


# ---- VW TP2.0 ----------------------------------------------------------------------------------------
class KwpBrain:
    """What an old Volkswagen module knows, whatever transport it sits behind."""

    def __init__(self, speed: Callable[[], float] = lambda: 0.0):
        self.codes = [(0x46, 0x5A, 0x23), (0x40, 0x71, 0xA3)]
        self.speed = speed

    def answer(self, p: bytes) -> bytes:
        sid = p[0]
        if p in (b"\x10\x89", b"\x10\x81", b"\x3e"):
            return bytes([sid + 0x40]) + p[1:]
        if sid == 0x1A and len(p) == 2 and p[1] in KWP_IDENT:
            return bytes([0x5A, p[1]]) + KWP_IDENT[p[1]]
        if p == b"\x18\x02\xff\x00":
            return bytes([0x58, len(self.codes)]) + b"".join(map(bytes, self.codes))
        if p == b"\x14\xff\x00":
            self.codes = []
            return b"\x54\xff\x00"
        if sid == 0x21 and len(p) == 2 and p[1] == 1:
            return b"\x61\x01" + bytes([1, 200, 21, 5, 10, 190, 7, 100, int(self.speed()) & 0xFF, 6, 100, 138, *[0x25, 0, 0] * 4])
        return neg(sid, 0x12)


class Tp20Module:
    """Module side of a TP2.0 channel (https://jazdw.net/tp20), written apart from the client so that they check each other."""

    def __init__(self, car: Any, address: int, brain: KwpBrain, lose: set[int] = frozenset(), block: int = 0x0F, tx_id: int = 0x740):
        self.car, self.address, self.brain, self.lose, self.block, self.listen_id = car, address, brain, set(lose), block, tx_id
        self.sent = 0
        self.log: list[str] = []
        self.ignore_acks = 0
        self.queue: asyncio.Queue = asyncio.Queue()
        self.task: asyncio.Task | None = None

    def _tx(self, arb: int, data: bytes) -> None:
        self.sent += 1
        self.log.append(f"> {arb:X} {data.hex()}")
        if self.sent not in self.lose:
            self.car.transmit(CanFrame(arb, data, bus=0))

    async def _next(self, timeout: float | None) -> bytes | None:
        try:
            d = await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            return None
        self.log.append(f"< {d.hex()}")
        return d

    async def run(self) -> None:
        while True:
            d = await self._next(None)
            if len(d) == 7 and d[0] == self.address and d[1] == 0xC0:
                answer_on = (d[5] & 0x0F) << 8 | d[4]
                self._tx(0x200 + self.address, bytes([0, 0xD0, d[4], d[5], self.listen_id & 0xFF, self.listen_id >> 8, 1]))
                await self.channel(answer_on)

    async def channel(self, out: int) -> None:
        rx = tx = 0
        message = bytearray()
        params = bytes([self.block, 0x8A, 0xFF, 0x4A, 0xFF])
        while (d := await self._next(5.0)) is not None:
            if not d:
                continue
            op = d[0] >> 4
            if d[0] in (0xA0, 0xA3):
                self._tx(out, b"\xa1" + params)
            elif d[0] == 0xA8:
                self._tx(out, b"\xa8")
                return
            elif d[0] == 0xC0 or (len(d) == 7 and d[1] == 0xC0):
                self.queue.put_nowait(d)           # the tester starts again
                return
            elif op <= 3:
                if d[0] & 0x0F != rx:
                    if op <= 1:
                        self._tx(out, bytes([0xB0 | rx]))
                    continue
                rx = (rx + 1) & 0x0F
                message += d[1:]
                if op <= 1:
                    self._tx(out, bytes([0xB0 | rx]))
                if op in (1, 3):
                    n = int.from_bytes(message[:2], "big")
                    answer, message = self.brain.answer(bytes(message[2:2 + n])), bytearray()
                    data = len(answer).to_bytes(2, "big") + answer
                    parts = [data[i:i + 7] for i in range(0, len(data), 7)]
                    for at in range(0, len(parts), self.block):
                        block = parts[at:at + self.block]
                        for _ in range(4):
                            for i, part in enumerate(block):
                                final = at + i == len(parts) - 1
                                code = (0x10 if final else 0x00) if i == len(block) - 1 else 0x20
                                self._tx(out, bytes([code | (tx + i) & 0x0F]) + part)
                                await asyncio.sleep(0.001)
                            want = 0xB0 | (tx + len(block)) & 0x0F
                            ack = await self._next(0.1)
                            if ack is not None and ack[0] == want and not self.ignore_acks:
                                break
                            self.ignore_acks = max(0, self.ignore_acks - 1)
                        else:
                            return
                        tx = (tx + len(block)) & 0x0F


class _Shared:
    """Several modules on one request id: the car hands a frame to this, and this to whoever it is for."""

    def __init__(self, takers: list[Callable[[CanFrame], None]]):
        self.takers = takers

    def feed(self, frame: CanFrame, functional: bool) -> None:
        for take in self.takers:
            take(frame)


# ---- an address byte in front of every frame -----------------------------------------------------------
class ExtModule(SimEcu):
    """UDS module on tester id 6F1 that only hears frames starting with its own address and answers on 6xx, starting with F1."""

    def __init__(self, car: Any, address: int, name: str, tx: int = 0x6F1, rx: int | None = None, reply: int = 0xF1):
        spec = EcuSpec(key=f"EXT{address:02X}", name=name, address=address, tx11=tx, rx11=0x600 | address if rx is None else rx, ext=False,
                       dids={0xF190: lambda e: e.car.vin.encode(), 0xF187: b"6T0000%02X" % address, 0xF197: name.upper().encode()},
                       dtcs=[Dtc("U0100", 0x00, 0x2F)])
        super().__init__(car, spec, extended=False)
        self.own, self.reply = address, reply
        self.frames: list[bytes] = []

    def take(self, frame: CanFrame) -> None:
        self.frames.append(frame.data)
        if len(frame.data) > 1 and frame.data[0] == self.own:
            super().feed(CanFrame(frame.arb_id, frame.data[1:], bus=0), False)

    def _tx(self, data: bytes) -> None:
        super()._tx(pad8((bytes([self.reply]) + data)[:8]))           # the shared helpers fill up to 8 themselves

    async def _on_frame(self, frame: CanFrame, functional: bool) -> None:
        d = frame.data
        if d[0] >> 4 == 0 and 0 < d[0] <= 6 and len(d) > d[0]:
            await self._serve(bytes(d[1:1 + d[0]]), False)

    async def _send_payload(self, payload: bytes) -> bool:
        if len(payload) <= 6:
            self._tx(bytes([len(payload)]) + payload)
            return True
        self._tx((0x1000 | len(payload)).to_bytes(2, "big") + payload[:5])
        if await self._wait_flow_control() is None:
            return False
        for n, i in enumerate(range(5, len(payload), 6), 1):
            self._tx(bytes([0x20 | n & 0x0F]) + payload[i:i + 6])
            await asyncio.sleep(0.0005)
        return True


# ---- GMLAN ---------------------------------------------------------------------------------------------
class GmlanModule(SimEcu):
    """1A and A9 81 as in protocols/gmlan.py. Refuses `3E 00` like a real one: that is the UDS form."""

    def __init__(self, car: Any, tx: int, name: str, codes: list[tuple[int, int, int, int]], lose_once: bool = False):
        super().__init__(car, EcuSpec(key=f"GM{tx:03X}", name=name, address=tx & 0xFF, tx11=tx, rx11=tx + 0x400, ext=False), extended=False)
        self.codes, self.lose_once = codes, lose_once

    async def _serve(self, p: bytes, functional: bool) -> None:
        if p == b"\x3e":
            await self._send_payload(b"\x7e")
        elif p == b"\x1a\x97":
            await self._send_payload(b"\x5a\x97" + self.name.encode())
        elif p == b"\x1a\xcb":
            await self._send_payload(b"\x5a\xcb" + (13312345).to_bytes(4, "big"))
        elif len(p) == 3 and p[:2] == b"\xa9\x81":
            hits = [c for c in self.codes if c[3] & p[2]]
            for i, c in enumerate(hits):
                if not (self.lose_once and i == len(hits) - 1):
                    self._loose(bytes([0x81, *c, 0, 0, 0]))
                await asyncio.sleep(0.002)
            if self.lose_once:
                self.lose_once = False
                return
            self._loose(b"\x81\0\0\0\x7e\0\0\0")
        else:
            await self._send_payload(neg(p[0], 0x12 if p[:1] in (b"\x3e", b"\x1a") else 0x11))

    def _loose(self, data: bytes) -> None:
        self.car.transmit(CanFrame(self.rx_id + 0x300, data, bus=0))


class Extras:
    def __init__(self, car: Any):
        self.car, self.modules, self.tasks, self.tp20 = car, [], [], []

    async def start(self) -> None:
        for m in self.modules:
            m.start()
        self.tasks += [asyncio.create_task(m.run()) for m in self.tp20]

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, *(m.stop() for m in self.modules), return_exceptions=True)
        self.tasks = []

    def chatter(self, arb: int, every: float) -> None:
        async def run() -> None:
            while True:
                self.car.transmit(CanFrame(arb, bytes(8), bus=0))
                await asyncio.sleep(every)
        self.tasks.append(asyncio.create_task(run()))


def add_modules(car: Any, options: dict) -> Extras:
    x = Extras(car)
    if options.get("tp20") or options.get("alles"):
        speed = lambda: car.state.speed_kmh                                               # noqa: E731
        x.tp20 = [Tp20Module(car, 0x01, KwpBrain(speed), options.get("lose") or set(), int(options.get("tp20_block", 0x0F))),
                  Tp20Module(car, 0x07, KwpBrain(speed), tx_id=0x741)]
        car._physical[(0x200, False)] = _Shared([m.queue_setup for m in map(_setup, x.tp20)])
        for m in x.tp20:
            car._physical[(m.listen_id, False)] = _Shared([lambda f, m=m: m.queue.put_nowait(f.data)])
    if options.get("ext_module"):
        car.vin = make_vin("WBAS1M00?00000012")
        mods = [ExtModule(car, 0x12, "Motor simulatie"), ExtModule(car, 0x60, "Instrumenten simulatie")]
        x.modules += mods
        car._physical[(0x6F1, False)] = _Shared([m.take for m in mods])
    if options.get("gmlan"):
        car.vin = make_vin("W0LS1M00?00000012")
        mods = [GmlanModule(car, 0x241, "BCM SIM", [(0x92, 0x34, 0x01, 0x12), (0xC1, 0x00, 0x00, 0x10), (0x91, 0x11, 0x02, 0x01)]),
                GmlanModule(car, 0x243, "ABS SIM", [(0x40, 0x35, 0x5A, 0x12), (0x40, 0x40, 0x5A, 0x10)], lose_once=True)]
        x.modules += mods
        for m in mods:
            car._physical[(m.rx_id, False)] = m
        x.chatter(0x242, 0.05)
    return x


class _setup:
    """Only the module whose address is in the first byte takes a frame on the shared setup id."""

    def __init__(self, module: Tp20Module):
        self.m = module

    def queue_setup(self, frame: CanFrame) -> None:
        if frame.data and frame.data[0] == self.m.address:
            self.m.queue.put_nowait(frame.data)


# ---- DoIP ----------------------------------------------------------------------------------------------
class DoipGateway(asyncio.DatagramProtocol):
    """The car's own simulated modules over DoIP: logical address = 1000 + their 29-bit address. Started on loopback only."""

    def __init__(self, car: Any, entity: int = 0x1001, obd: bool = False, refuse: bool = True, extra: dict[int, Any] | None = None):
        self.car, self.entity, self.obd, self.refuse = car, entity, obd, refuse
        self.ecus = {0x1000 | e.spec.address: e for e in car.ecus} | (extra or {})
        self.asked: list[int] = []
        self.server: asyncio.Server | None = None

    def connection_made(self, transport) -> None:
        self.udp = transport

    def datagram_received(self, data: bytes, addr) -> None:
        if data[2:4] == b"\x00\x01":
            self.udp.sendto(doip.pack(doip.VEHICLE_RES, self.car.vin.encode() + self.entity.to_bytes(2, "big") + bytes(13)), addr)

    async def start(self, port: int = 0) -> int:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", port)
        port = self.server.sockets[0].getsockname()[1]
        await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, local_addr=("127.0.0.1", port))
        return port

    def stop(self) -> None:
        self.server.close()
        self.udp.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def say(kind: int, p: bytes) -> None:
            writer.write(doip.pack(kind, p))
        try:
            while True:
                kind, n = doip.unpack_header(await reader.readexactly(8))
                p = await reader.readexactly(n)
                if kind == doip.ACTIVATE_REQ:
                    say(doip.ACTIVATE_RES, p[:2] + self.entity.to_bytes(2, "big") + b"\x10" + bytes(4))
                elif kind == doip.DIAG:
                    tester, target, data = p[:2], int.from_bytes(p[2:4], "big"), p[4:]
                    self.asked.append(target)
                    group = target == 0xE400
                    hit = {a: e for a, e in self.ecus.items() if a == target or (group and (data[0] >= 0x10 or (self.obd and e.spec.obd)))}
                    if not hit and not group:
                        if self.refuse:
                            say(doip.DIAG_NACK, p[2:4] + tester + b"\x03")
                        continue
                    say(doip.DIAG_ACK, p[2:4] + tester + b"\0")
                    for a, e in hit.items():
                        answer = await (e.handle_uds(data, group) if data[0] >= 0x10 else e.handle_obd(data, group))
                        if answer and not (group and answer[0] == 0x7F):
                            say(doip.DIAG, a.to_bytes(2, "big") + tester + answer)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass
        finally:
            writer.close()


# ---- K-line --------------------------------------------------------------------------------------------
class _Gone(Exception):
    """The simulated module broke off the conversation."""


class KkLine:
    """A K-line with its modules, in the shape of a pyserial port: what is written comes back (echo), then the modules answer. The
    5-baud address is read from the break pulses themselves, so wrong timing or parity means silence, as in a car.

    obd: "kwp" | "iso9141" | None (silent); kw: addresses that speak KW1281. `faults`: "no_echo_no_car", "bad_checksum" (once),
    "bad_complement" (once), "hang_up" (stops in the middle of a block), "slow" (asks patience first)."""

    def __init__(self, address: str = "sim", obd: str | None = "kwp", kw: tuple[int, ...] = (0x01, 0x17), kw_baud: int = 9600,
                 echo: bool = True, faults: set[str] = frozenset(), speed: int = 0, **serial_args):
        self.baudrate, self.timeout = serial_args.get("baudrate"), serial_args.get("timeout")
        self.obd, self.kw, self.kw_baud, self.echo, self.faults, self.speed = obd, kw, kw_baud, echo, set(faults), speed
        self.codes = [(0x46, 0x5A, 0xA3), (0x40, 0x71, 0x23), (0x46, 0x1E, 0x23), (0x46, 0x20, 0x23), (0x42, 0x00, 0x1D)]
        self.out: deque[tuple[float, int]] = deque()
        self.pulses: list[tuple[float, bool]] = []
        self.low = False
        self.talk: Generator[None, int, None] | None = None
        self.awake: str | None = None
        self.frame = bytearray()
        self.heard = 0.0
        self.inits: list[int] = []
        self.closed = False

    # ---- pyserial's side ----
    @property
    def break_condition(self) -> bool:
        return self.low

    @break_condition.setter
    def break_condition(self, on: bool) -> None:
        now = time.monotonic()
        if on and (not self.pulses or now - self.pulses[-1][0] > 10.5 * kline.BIT_S):
            self.pulses = []
        self.pulses.append((now, on))
        self.low = on

    def reset_input_buffer(self) -> None:
        now = time.monotonic()
        while self.out and self.out[0][0] <= now:
            self.out.popleft()
        self._decode_pulses(now)

    def write(self, data: bytes) -> int:
        now = time.monotonic()
        for b in data:
            if self.echo:
                self.out.append((now, b))
            self._on_byte(b, now)
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, n: int = 1) -> bytes:
        end, got = time.monotonic() + (self.timeout or 0), bytearray()
        while len(got) < n:
            now = time.monotonic()
            if self.out and self.out[0][0] <= now:
                got.append(self.out.popleft()[1])
            elif now >= end:
                break
            else:
                time.sleep(max(0.0002, min(end - now, (self.out[0][0] - now) if self.out else 0.002)))
        return bytes(got)

    def close(self) -> None:
        self.closed = True

    # ---- the modules ----
    def _say(self, data: bytes, delay: float = 0.002) -> None:
        at = max(time.monotonic(), self.out[-1][0] if self.out else 0) + delay
        noise = 0xA5 if self.talk is not None and self.baudrate != self.kw_baud else 0      # listened to at another speed
        for i, b in enumerate(data):
            self.out.append((at + i * 0.001, b ^ noise))

    def _decode_pulses(self, now: float) -> None:
        if not self.pulses:
            return
        start = self.pulses[0][0]
        bit = kline.BIT_S
        if now - start > 9.5 * bit:                    # ten bits of 200 ms: look at the middle of each
            def level(t: float) -> int:
                state = [on for at, on in self.pulses if at <= t]
                return int(not state[-1]) if state else 1
            bits = [level(start + (i + 0.5) * bit) for i in range(10)]
            self.pulses = []
            if bits[0] == 0 and bits[9] == 1:
                self._wake(sum(b << i for i, b in enumerate(bits[1:9])))
        elif 0.045 < now - start < 0.2 and len(self.pulses) >= 2 and 0.020 < self.pulses[1][0] - start < 0.035:
            self.pulses = []
            self.awake, self.frame = ("fast" if self.obd == "kwp" else None), bytearray()

    def _wake(self, address: int) -> None:
        self.inits.append(address)
        self.talk, self.awake, self.frame = None, None, bytearray()
        plain = address & 0x7F
        if address == 0x33 and self.obd:
            keys = b"\xe9\x8f" if self.obd == "kwp" else b"\x08\x08"
            self._say(b"\x55" + keys, 0.1)
            self.awake = "keys"
        elif plain in self.kw and address.bit_count() % 2 == 1:
            self.talk = self._kw1281()
            self._say(b"\x55\x01\x8a", 0.1)
            next(self.talk)

    def _on_byte(self, b: int, now: float) -> None:
        if self.talk is not None:
            if now - self.heard > 0.6 and self.heard and self.inits and self.awake == "kw":
                self.talk = None                       # too long silent: the module hung up
                return
            self.heard, self.awake = now, "kw"
            if self.baudrate != self.kw_baud:
                return
            try:
                self.talk.send(b)
            except (StopIteration, _Gone):
                self.talk = None
            return
        if self.awake == "keys":
            self.awake = self.obd if b == (0x8F if self.obd == "kwp" else 0x08) ^ 0xFF else None
            self._say(b"\xcc", 0.03)
        elif self.awake:
            if now - self.heard > 0.05:
                self.frame.clear()
            self.heard = now
            self.frame.append(b)
            self._on_frame(now)

    def _on_frame(self, now: float) -> None:
        f = bytes(self.frame)
        if self.awake == "iso9141":
            size = {1: 6, 3: 5, 4: 5, 7: 5, 9: 6}.get(f[3] if len(f) > 3 else 0, 99)
            if len(f) < size:
                return
            head, body = b"\x48\x6b\x10", f[3:-1]
        else:
            if len(f) < 4 or len(f) < (f[0] & 0x3F) + 4:
                return
            body = f[3:-1]
            head = b""
        self.frame.clear()
        if f[-1] != sum(f[:-1]) & 0xFF:
            return
        if self.awake != "iso9141" and f[1] not in (0x33, 0x10):
            return
        for p in self._obd(body):
            if "slow" in self.faults:
                self.faults.discard("slow")
                self._frame(head, bytes([0x7F, body[0], 0x78]), 0.03)
                self._frame(head, p, 0.5)
            else:
                self._frame(head, p, 0.03)

    def _frame(self, head: bytes, p: bytes, delay: float) -> None:
        m = (head or bytes([0x80 | len(p), 0xF1, 0x10])) + p
        cs = sum(m) & 0xFF
        if "bad_checksum" in self.faults:
            self.faults.discard("bad_checksum")
            cs ^= 0xFF
        self._say(m + bytes([cs]), delay)

    def _obd(self, p: bytes) -> list[bytes]:
        table = {b"\x81": b"\xc1\xe9\x8f", b"\x3e": b"\x7e", b"\x10\x81": b"\x50\x81", b"\x01\x00": b"\x41\x00\x18\x18\x00\x00",
                 b"\x01\x0c": b"\x41\x0c\x0b\xb8", b"\x01\x0d": bytes([0x41, 0x0D, self.speed]), b"\x01\x05": b"\x41\x05\x7b",
                 b"\x01\x04": b"\x41\x04\x40", b"\x03": b"\x43\x04\x20\0\0\0\0", b"\x1a\x91": b"\x5a\x91SIM-KL",
                 b"\x18\x00\xff\x00": b"\x58\x01\x12\x34\x60"}
        if p == b"\x09\x02":
            vin = b"\0\0\0WVWZZZ1KZ6W000001"
            return [bytes([0x49, 0x02, i + 1]) + vin[i * 4:i * 4 + 4] for i in range(5)]
        return [table[p]] if p in table else ([] if self.awake == "iso9141" else [bytes([0x7F, p[0], 0x12])])

    def _kw1281(self) -> Generator[None, int, None]:
        """Module side of KW1281: every byte we get or give is answered with its complement."""
        counter = 0
        if (yield) != 0x75:
            return

        def give(title: int, data: bytes = b""):
            nonlocal counter
            counter = (counter + 1) & 0xFF
            for i, b in enumerate(bytes([3 + len(data), counter, title]) + data):
                if "hang_up" in self.faults and title == 0xFC and i == 4:
                    while True:
                        yield
                self._say(bytes([b]))
                if (yield) != b ^ 0xFF:
                    raise _Gone
            self._say(b"\x03")

        def take():
            nonlocal counter
            n, got = None, bytearray()
            while n is None or len(got) < n:
                got.append(b := (yield))
                n = n or b
                back = b ^ 0xFF
                if "bad_complement" in self.faults and len(got) == 3 and b == 0x07:
                    self.faults.discard("bad_complement")
                    back ^= 1
                self._say(bytes([back]))
            if (yield) != 0x03:
                return 0x06, b""
            counter = got[1]
            return got[2], bytes(got[3:])

        for text in (b"030906032E  ", b"ME7.5.10    "):
            yield from give(0xF6, text)
            if (yield from take())[0] != 0x09:
                return
        yield from give(0x09)
        while True:
            title, data = yield from take()
            if title == 0x06:
                return
            if title == 0x07:
                rows = self.codes or [(0xFF, 0xFF, 0x88)]
                for i in range(0, len(rows), 4):
                    yield from give(0xFC, b"".join(map(bytes, rows[i:i + 4])))
                    yield from take()
                yield from give(0x09)
            elif title == 0x05:
                self.codes = []
                yield from give(0x09)
            elif title == 0x29 and data[0] in (2, 5):
                yield from give(0xE7, bytes([1, 200, 0, 33, 133, 133, 15, 41, 0, 18, 250, 90]) if data[0] == 2 else
                                bytes([7, 100, self.speed, 5, 10, 200, 6, 100, 138, 44, 12, 34]))
            else:
                yield from give(0x09)
