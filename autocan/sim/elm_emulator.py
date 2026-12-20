"""ELM327 v2.1 emulator over TCP (like a WiFi OBD dongle), talking to a VirtualCar through a SimBus.

Behaviour follows the ELM327 datasheet (ELM327DSJ, Elm Electronics, www.elmelectronics.com):
- every response line ends with CR (CR LF with AT L1); after the response an empty line and the '>' prompt;
- echo (E1 default), spaces (S1 default), headers (H0 default), DLC display (D0), CAN auto formatting (CAF1);
- a bare CR repeats the last command; spaces in commands are ignored; case does not matter;
- 'SEARCHING...' on the first request in automatic mode, 'NO DATA', 'UNABLE TO CONNECT', 'CAN ERROR', '?';
- 11-bit headers print as '7E8', 29-bit as '18 DA F1 10' (p. 41-43); with headers on every frame is shown with
  its PCI byte and all 8 data bytes ('7E8 06 41 00 BE 3F B8 13 00', p. 41); with headers off a multi-frame answer
  prints a length line and 'n:' lines ('014' / '0: 49 02 01 31 44 34', p. 42-44);
- AT MA monitors until any byte is received, then prints 'STOPPED' (p. 21, 48); the stopping byte is discarded;
- a byte received while a request is running interrupts it with 'STOPPED' (p. 88-89);
- '7F xx 78' responsePending replies are shown and extend the wait to 5 s (v2.1, p. 45);
- default receive filter: 7E8-7EF for 11-bit, 18 DA F1 xx for 29-bit (p. 47); AT CRA with X wildcards (p. 46);
- automatic flow control 30 00 00 (CFC1, FC SM 0) and user flow control with FC SH/SD/SM (p. 60);
- CAN filler byte 00 (PP 26 default, p. 69-71); ST default 32 (x 4 ms = 200 ms); adaptive timing AT1.
Clone behaviours (v3, for the adapter doctor): ElmEmulator(clone="kloon_halve_set" | ...) makes the emulator answer
like a cheap clone (missing AT commands -> '?', freezing on big answers, dropping out); see elm_clones.py. The default
"echt" changes nothing.
Simplifications (documented): with headers off, AT MA prints all data bytes; non-CAN protocols (1-5) never
connect; AT BRD/PP/... are accepted with OK where harmless.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

from ..core.model import OBD_FUNCTIONAL_11, OBD_FUNCTIONAL_29, CanFrame
from . import elm_clones, isotp
from .bus import SimBus

log = logging.getLogger("autocan.sim.elm")

VERSION = "ELM327 v2.1"
DEVICE_DESCRIPTION = "OBDII to RS232 Interpreter"
PROTOCOL_NAMES = {
    "1": "SAE J1850 PWM", "2": "SAE J1850 VPW", "3": "ISO 9141-2", "4": "ISO 14230-4 (KWP 5BAUD)",
    "5": "ISO 14230-4 (KWP FAST)", "6": "ISO 15765-4 (CAN 11/500)", "7": "ISO 15765-4 (CAN 29/500)",
    "8": "ISO 15765-4 (CAN 11/250)", "9": "ISO 15765-4 (CAN 29/250)", "A": "SAE J1939 (CAN 29/250)",
    "B": "USER1 (CAN 11/125)", "C": "USER2 (CAN 11/50)",
}
SEARCH_ORDER = ("6", "8", "7", "9", "1", "2", "3", "4", "5")
FILLER = 0x00
MAX_LINE = 256
BUFFER_FULL_BYTES = 256 * 1024
_INTERRUPT = object()


class _Frozen(Exception):
    """A clone profile froze on a big answer: the session stops answering (until the client reconnects)."""


@dataclass
class _Rx:
    """Multi-frame reassembly state of one responder (headers-off display)."""
    total: int
    got: int


@dataclass
class ElmSettings:
    echo: bool = True
    linefeeds: bool = False
    spaces: bool = True
    headers: bool = False
    dlc: bool = False
    caf: bool = True
    cfc: bool = True
    responses: bool = True
    st: int = 0x32
    adaptive: int = 1
    header: int | None = None          # ATSH header bytes (24 bits); None = default (7DF / DB 33 F1)
    cp: int = 0x18
    filt: int | None = None
    mask: int | None = None
    fc_mode: int = 0
    fc_header: int | None = None
    fc_data: bytes | None = None
    pb_options: int = 0xE0
    pb_divisor: int = 0x04             # 500 / 4 = 125 kbit/s (protocol B default)
    extra: dict = field(default_factory=dict)


class ElmEmulator:
    """TCP server; one ElmSession per client. All sessions share the SimBus (and thus the car)."""

    def __init__(self, bus: SimBus, host: str = "127.0.0.1", port: int = 35000, linefeeds: bool = False,
                 reset_delay: float = 0.05, clone: "str | elm_clones.CloneProfile | None" = None):
        self.bus = bus
        self.clone = elm_clones.get(clone)
        self.host = host
        self.port = port
        self.linefeeds_default = linefeeds
        self.reset_delay = reset_delay
        self.stored_protocol = "0"        # 'EEPROM' (AT SP saves here)
        self.stored_auto = True
        self._server: asyncio.base_events.Server | None = None
        self._sessions: set[ElmSession] = set()

    async def start(self) -> int:
        """Start listening; returns the bound port (useful with port=0)."""
        if self._server is not None:
            return self.port
        try:
            self._server = await asyncio.start_server(self._client, self.host, self.port)
        except OSError as e:
            raise OSError(f"ELM327-emulator kan poort {self.port} niet openen: {e.strerror or e}") from e
        self.port = self._server.sockets[0].getsockname()[1]
        log.info("ELM327-emulator luistert op %s:%d", self.host, self.port)
        return self.port

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
        for s in list(self._sessions):
            await s.close()
        if server is not None:
            try:
                await asyncio.wait_for(server.wait_closed(), 2.0)
            except asyncio.TimeoutError:
                log.warning("ELM327-emulator: server sluit niet binnen 2 s")

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session = ElmSession(self, reader, writer)
        self._sessions.add(session)
        try:
            await session.run()
        finally:
            self._sessions.discard(session)


class ElmSession:
    def __init__(self, emu: ElmEmulator, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.emu = emu
        self.bus = emu.bus
        self.reader = reader
        self.writer = writer
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) else str(peer)
        self.s = ElmSettings(linefeeds=emu.linefeeds_default)
        self.protocol = emu.stored_protocol
        self.auto = emu.stored_auto
        self.active: str | None = None
        self._inbox: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._pending = bytearray()
        self._busy = False
        self._interrupted = False
        self._rxq: asyncio.Queue | None = None
        self._token: int | None = None
        self._last_cmd = ""
        self._closed = False
        self._reader_task: asyncio.Task | None = None
        self.clone = emu.clone
        self._commands = 0
        self._frozen = False

    # ---- I/O ------------------------------------------------------------------------------------
    @property
    def eol(self) -> str:
        return "\r\n" if self.s.linefeeds else "\r"

    def _write(self, text: str) -> None:
        if self._closed or self.writer.is_closing():
            raise ConnectionError("client weg")
        self.writer.write(text.encode("ascii", "replace"))

    def _write_lines(self, lines: list[str]) -> None:
        if lines:
            self._write("".join(line + self.eol for line in lines))

    async def _drain(self) -> None:
        await asyncio.wait_for(self.writer.drain(), 5.0)

    async def _read_loop(self) -> None:
        try:
            while True:
                data = await self.reader.read(1024)
                if not data:
                    break
                if self._busy and not self._interrupted:
                    self._interrupted = True
                    data = data[1:]                      # the interrupting byte is discarded
                    if self._rxq is not None:
                        self._rxq.put_nowait(_INTERRUPT)
                if data:
                    await self._inbox.put(data)
        except (ConnectionError, OSError) as e:
            log.info("ELM-sessie %s: verbinding weg (%s)", self.peer, e)
        finally:
            await self._inbox.put(None)
            if self._rxq is not None:
                self._rxq.put_nowait(_INTERRUPT)

    async def _read_line(self) -> str | None:
        while True:
            idx = self._pending.find(b"\r")
            if idx >= 0:
                line = bytes(self._pending[:idx])
                del self._pending[:idx + 1]
                return line.decode("ascii", "replace")
            chunk = await self._inbox.get()
            if chunk is None:
                return None
            if self.s.echo:
                echo = chunk.replace(b"\n", b"")
                if self.s.linefeeds:
                    echo = echo.replace(b"\r", b"\r\n")
                if echo:
                    self._write(echo.decode("ascii", "replace"))
            self._pending += chunk.replace(b"\n", b"")
            if len(self._pending) > MAX_LINE * 4 and b"\r" not in self._pending:
                self._pending.clear()
                self._write("?" + self.eol + self.eol + ">")

    async def run(self) -> None:
        log.info("ELM-sessie geopend: %s", self.peer)
        self._reader_task = asyncio.get_running_loop().create_task(self._read_loop(), name="elm-reader")
        try:
            while True:
                line = await self._read_line()
                if line is None:
                    break
                await self._handle_line(line)
        except (ConnectionError, OSError, asyncio.TimeoutError) as e:
            log.info("ELM-sessie %s beëindigd: %s", self.peer, e or type(e).__name__)
        except Exception:  # noqa: BLE001 - log the bug, close this client, keep the server alive
            log.exception("ELM-sessie %s: interne fout", self.peer)
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.bus.unsubscribe(self._token)
        self._token = None
        if self._reader_task is not None and self._reader_task is not asyncio.current_task():
            self._reader_task.cancel()
            try:
                await asyncio.wait_for(self._reader_task, 1.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 1.0)
        except (ConnectionError, OSError, asyncio.TimeoutError):
            pass
        log.info("ELM-sessie gesloten: %s", self.peer)

    # ---- command dispatch -------------------------------------------------------------------------
    async def _handle_line(self, raw: str) -> None:
        if self._frozen:
            return                                       # a frozen clone says nothing at all
        clone = self.clone
        self._commands += 1
        if clone.drop_after_commands and self._commands > clone.drop_after_commands:
            raise ConnectionError("kloon verliest de verbinding")      # run() closes the session
        if clone.extra_latency_s:
            await asyncio.sleep(clone.extra_latency_s)
        cmd = "".join(ch for ch in raw if ch > " ").upper()
        if not cmd:
            cmd = self._last_cmd
            if not cmd:
                self._write(">")
                return
        self._last_cmd = cmd
        self._busy = True
        self._interrupted = False
        try:
            if len(cmd) > MAX_LINE:
                lines = ["?"]
            elif cmd.startswith("AT"):
                lines = await self._at(cmd[2:])
            elif re.fullmatch(r"[0-9A-F]+", cmd):
                lines = await self._request(cmd)
            else:
                lines = ["?"]
        except _Frozen:
            self._frozen = True
            log.info("ELM-sessie %s: kloon bevriest (simulatie)", self.peer)
            return
        finally:
            self._busy = False
        if lines is None:   # reset: banner already written
            return
        self._write_lines(lines)
        self._write(self.eol + ">")
        await self._drain()

    # ---- AT commands ----------------------------------------------------------------------------
    def _reset(self) -> None:
        self.s = ElmSettings(linefeeds=self.emu.linefeeds_default)
        self.protocol = self.emu.stored_protocol
        self.auto = self.emu.stored_auto
        self.active = None

    async def _at(self, a: str) -> list[str] | None:   # noqa: C901 - one branch per command
        s = self.s
        if self.clone.is_missing(a):
            return ["?"]
        if a in ("Z", "WS"):
            await asyncio.sleep(self.emu.reset_delay if a == "Z" else 0.002)
            self._reset()
            self._write(self.eol + self.eol + self.clone.banner + self.eol + self.eol + ">")
            await self._drain()
            return None
        if a == "":
            return ["OK"]
        if a == "D":
            self._reset()
            return ["OK"]
        if a == "I":
            return [self.clone.banner]
        if a == "@1":
            return [self.clone.device_description or DEVICE_DESCRIPTION]
        if a == "RV":
            return [f"{self.bus.car.battery_voltage:.1f}V"]
        m = re.fullmatch(r"(E|L|S|H|R|M|V|D|CAF|CFC|CSM|KW|JHF|JTM)([01])", a)
        if m:
            on = m.group(2) == "1"
            key = m.group(1)
            if key == "E":
                s.echo = on
            elif key == "L":
                s.linefeeds = on
            elif key == "S":
                s.spaces = on
            elif key == "H":
                s.headers = on
            elif key == "R":
                s.responses = on
            elif key == "D":
                s.dlc = on
            elif key == "CAF":
                s.caf = on
            elif key == "CFC":
                s.cfc = on
            return ["OK"]
        if a in ("AL", "NL", "AR", "BI", "SS", "FE", "PC", "CTM1", "CTM5", "IB10", "IB48", "IB96", "LP"):
            if a == "AR":
                s.filt = s.mask = None
            if a == "PC":
                self.active = None
            return ["OK"]
        m = re.fullmatch(r"AT([012])", a)
        if m:
            s.adaptive = int(m.group(1))
            return ["OK"]
        if a == "DP":
            return [self._describe_protocol()]
        if a == "DPN":
            if self.active:
                return [("A" if self.auto else "") + self.active]
            return [("A" if self.auto and self.protocol != "0" else "") + self.protocol]
        m = re.fullmatch(r"(SP|TP)(.+)", a)
        if m:
            parsed = self._parse_protocol(m.group(2))
            if parsed is None:
                return ["?"]
            self.protocol, self.auto = parsed
            self.active = None
            if m.group(1) == "SP":
                self.emu.stored_protocol, self.emu.stored_auto = parsed
            return ["OK"]
        m = re.fullmatch(r"SH([0-9A-F]{3}|[0-9A-F]{6}|[0-9A-F]{8})", a)
        if m:
            v = int(m.group(1), 16)
            n = len(m.group(1))
            # stored as the 3 header bytes; 'SH xyz' = 00 0x yz (p. 24); 'SH ww xx yy zz' also sets the
            # 5 priority bits that AT CP would set (p. 25)
            s.header = v & 0xFFFFFF
            if n == 8:
                s.cp = (v >> 24) & 0x1F
            return ["OK"]
        m = re.fullmatch(r"CP([0-9A-F]{2})", a)
        if m:
            s.cp = int(m.group(1), 16) & 0x1F
            return ["OK"]
        if a == "CRA":
            s.filt = s.mask = None
            return ["OK"]
        m = re.fullmatch(r"CRA([0-9A-FX]{3}|[0-9A-FX]{8})", a)
        if m:
            txt = m.group(1)
            s.filt = int(txt.replace("X", "0"), 16)
            s.mask = int("".join("0" if c == "X" else "F" for c in txt), 16) & (0x7FF if len(txt) == 3 else 0x1FFFFFFF)
            return ["OK"]
        m = re.fullmatch(r"(CF|CM)([0-9A-F]{3}|[0-9A-F]{8})", a)
        if m:
            v = int(m.group(2), 16) & (0x7FF if len(m.group(2)) == 3 else 0x1FFFFFFF)
            if m.group(1) == "CF":
                s.filt = v
                if s.mask is None:
                    s.mask = 0x1FFFFFFF if len(m.group(2)) == 8 else 0x7FF
            else:
                s.mask = v
                if s.filt is None:
                    s.filt = 0
            return ["OK"]
        m = re.fullmatch(r"ST([0-9A-F]{2})", a)
        if m:
            s.st = int(m.group(1), 16) or 0x32
            return ["OK"]
        m = re.fullmatch(r"FCSH([0-9A-F]{3}|[0-9A-F]{8})", a)
        if m:
            s.fc_header = int(m.group(1), 16) & (0x7FF if len(m.group(1)) == 3 else 0x1FFFFFFF)
            return ["OK"]
        m = re.fullmatch(r"FCSD((?:[0-9A-F]{2}){1,5})", a)
        if m:
            s.fc_data = bytes.fromhex(m.group(1))
            return ["OK"]
        m = re.fullmatch(r"FCSM([0-2])", a)
        if m:
            mode = int(m.group(1))
            if (mode == 1 and (s.fc_header is None or s.fc_data is None)) or (mode == 2 and s.fc_data is None):
                return ["?"]
            s.fc_mode = mode
            return ["OK"]
        m = re.fullmatch(r"PB([0-9A-F]{2})([0-9A-F]{2})", a)
        if m:
            div = int(m.group(2), 16)
            if div == 0:
                return ["?"]
            s.pb_options, s.pb_divisor = int(m.group(1), 16), div
            if self.active in ("B", "C"):
                self.active = None
            return ["OK"]
        if re.fullmatch(r"(SW|TA|SR|RA|AMT|IIA|CEA|SD|BRT|PPS?)[0-9A-F]{0,2}", a) or \
                re.fullmatch(r"PP[0-9A-F]{2}(ON|OFF|SV[0-9A-F]{2})", a) or re.fullmatch(r"CV\d{4}", a) or \
                re.fullmatch(r"WM(?:[0-9A-F]{2}){1,6}", a) or a == "CEA":
            return ["OK"]
        if a == "AMC":
            return ["00"]
        if a == "IGN":
            return ["ON"]                                 # IgnMon input level (ELM327 v1.4+); the virtual car has its ignition on
        if a == "RD":
            return ["00"]
        if a == "CS":
            return ["T:00 R:00 "]
        if a == "MA":
            return await self._monitor()
        return ["?"]

    @staticmethod
    def _parse_protocol(arg: str) -> tuple[str, bool] | None:
        valid = "0123456789ABC"
        if arg == "00":
            return "0", True
        if len(arg) == 1 and arg in valid:
            return arg, arg == "0"
        if len(arg) == 2 and "A" in arg:
            other = arg.replace("A", "", 1)
            if other in valid and other:
                return other, True
        return None

    def _describe_protocol(self) -> str:
        if self.active:
            name = PROTOCOL_NAMES[self.active]
            return f"AUTO, {name}" if self.auto else name
        if self.protocol == "0":
            return "AUTO"
        name = PROTOCOL_NAMES.get(self.protocol, "?")
        return f"AUTO, {name}" if self.auto else name

    # ---- protocol helpers -----------------------------------------------------------------------
    def _proto_params(self, p: str) -> tuple[bool, int] | None:
        """(29-bit, bitrate) for a CAN protocol; None for non-CAN protocols."""
        if p in ("6", "7", "8", "9"):
            return p in ("7", "9"), 500_000 if p in ("6", "7") else 250_000
        if p == "A":
            return True, 250_000
        if p in ("B", "C"):
            div = self.s.pb_divisor if p == "B" else 0x0A
            opts = self.s.pb_options if p == "B" else 0xE0
            return not bool(opts & 0x80), 500_000 // max(1, div)
        return None

    def _bus_ok(self, p: str) -> bool:
        params = self._proto_params(p)
        return params is not None and params[1] == self.bus.car.bitrate(0)

    def _tx_id(self, ext: bool) -> int:
        s = self.s
        if ext:
            low = 0xDB33F1 if s.header is None else s.header
            return ((s.cp & 0x1F) << 24) | (low & 0xFFFFFF)
        if s.header is None:
            return OBD_FUNCTIONAL_11
        return s.header & 0x7FF

    def _accept(self, frame: CanFrame, ext: bool, tx_id: int) -> bool:
        if frame.bus != 0 or frame.extended != ext:
            return False
        s = self.s
        if s.filt is not None and s.mask is not None:
            return (frame.arb_id & s.mask) == (s.filt & s.mask)
        if ext:
            return (frame.arb_id & 0x1FFFFF00) == 0x18DAF100 or \
                (frame.arb_id == ((tx_id & 0xFFFF0000) | ((tx_id & 0xFF) << 8) | ((tx_id >> 8) & 0xFF))
                 and tx_id != OBD_FUNCTIONAL_29)
        if 0x7E8 <= frame.arb_id <= 0x7EF:
            return True
        return tx_id != OBD_FUNCTIONAL_11 and frame.arb_id == tx_id + 8

    def _fc_target(self, rx_id: int, ext: bool, tx_id: int) -> int:
        if self.s.fc_mode == 1 and self.s.fc_header is not None:
            return self.s.fc_header
        if ext:
            return (rx_id & 0xFFFF0000) | ((rx_id & 0xFF) << 8) | ((rx_id >> 8) & 0xFF)
        if 0x7E8 <= rx_id <= 0x7EF:
            return rx_id - 8
        return tx_id

    # ---- formatting -----------------------------------------------------------------------------
    def _hex(self, data: bytes) -> str:
        sep = " " if self.s.spaces else ""
        return sep.join(f"{b:02X}" for b in data)

    def _id_text(self, frame: CanFrame) -> str:
        if frame.extended:
            return self._hex(frame.arb_id.to_bytes(4, "big"))
        return f"{frame.arb_id:03X}"

    def _with_header(self, frame: CanFrame, data: bytes) -> str:
        sep = " " if self.s.spaces else ""
        parts = [self._id_text(frame)]
        if self.s.dlc:
            parts.append(f"{len(frame.data):X}")
        if data:
            parts.append(self._hex(data))
        return sep.join(parts)

    def _format(self, frame: CanFrame, rx_state: dict[int, _Rx]) -> list[str]:
        """Lines for one received frame in a request window (CAF1 / CAF0, headers on / off)."""
        d = frame.data
        if self.s.headers or not self.s.caf:
            return [self._with_header(frame, d) if self.s.headers else self._hex(d)]
        kind = isotp.frame_type(d)
        sep = " " if self.s.spaces else ""
        if kind == 0:
            payload = isotp.parse_single(d)
            return [self._hex(payload)] if payload is not None else ["<DATA ERROR"]
        if kind == 1:
            ff = isotp.parse_first(d)
            if ff is None:
                return ["<DATA ERROR"]
            total, first = ff
            rx_state[frame.arb_id] = _Rx(total, len(first))
            return [f"{total:03X}", f"0:{sep}{self._hex(first)}"]
        if kind == 2:
            st = rx_state.get(frame.arb_id)
            n = 7 if st is None else max(0, min(7, st.total - st.got))
            if st is not None:
                st.got += n
            return [f"{d[0] & 0x0F:X}:{sep}{self._hex(d[1:1 + n])}"]
        return [self._hex(d)]

    # ---- requests -------------------------------------------------------------------------------
    async def _request(self, cmd: str) -> list[str]:
        count: int | None = None
        if len(cmd) % 2:
            if len(cmd) < 3:
                return ["?"]
            count = int(cmd[-1], 16) or None
            cmd = cmd[:-1]
        data = bytes.fromhex(cmd)
        if (self.s.caf and len(data) > 7) or len(data) > 8 or not data:
            return ["?"]
        if self.active is not None:
            lines, _ = await self._transact(data, self.active, count)
            return lines or ["NO DATA"]
        # protocol not active yet: fixed protocol or automatic search
        if not self.auto:
            return await self._try_fixed(data, count)
        order = ([self.protocol] if self.protocol != "0" else []) + [p for p in SEARCH_ORDER if p != self.protocol]
        self._write("SEARCHING..." + self.eol)
        await self._drain()
        for p in order:
            if self._interrupted:
                return ["STOPPED"]
            if not self._bus_ok(p):
                await asyncio.sleep(0.02)
                continue
            lines, got = await self._transact(data, p, count)
            if got:
                self.active = p
                return lines
        return ["UNABLE TO CONNECT"]

    async def _try_fixed(self, data: bytes, count: int | None) -> list[str]:
        p = self.protocol
        params = self._proto_params(p)
        if params is None:
            await asyncio.sleep(0.3)
            return ["BUS INIT: ...ERROR"] if p in ("3", "4", "5") else ["NO DATA"]
        if not self._bus_ok(p):
            await asyncio.sleep(0.05)
            return ["CAN ERROR"]
        self.active = p
        lines, _ = await self._transact(data, p, count)
        return lines or ["NO DATA"]

    async def _transact(self, data: bytes, p: str, count: int | None) -> tuple[list[str], bool]:
        """Send one request with protocol p and collect + format the answers. (lines, any answer seen)."""
        params = self._proto_params(p)
        assert params is not None
        ext = params[0]
        tx_id = self._tx_id(ext)
        payload = isotp.pad8(bytes([len(data)]) + data, FILLER) if self.s.caf else isotp.pad8(data, FILLER)
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=20000)
        self._rxq = q

        def on_frame(frame: CanFrame) -> None:
            if self._accept(frame, ext, tx_id):
                try:
                    q.put_nowait(frame)
                except asyncio.QueueFull:
                    pass

        self._token = self.bus.subscribe(on_frame)
        lines: list[str] = []
        got = False
        try:
            self.bus.send(CanFrame(arb_id=tx_id, data=payload, bus=0, extended=ext), origin=self._token)
            if not self.s.responses:
                return [], True
            st_s = max(0.004, self.s.st * 0.004)
            idle_s = st_s if self.s.adaptive == 0 else min(st_s, 0.1 if self.s.adaptive == 1 else 0.05)
            deadline = loop.time() + st_s
            rx_state: dict[int, _Rx] = {}
            done_msgs = 0
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                try:
                    item = await asyncio.wait_for(q.get(), remaining)
                except asyncio.TimeoutError:
                    break
                if item is _INTERRUPT or self._interrupted:
                    lines.append("STOPPED")
                    return lines, got
                frame: CanFrame = item
                got = True
                new = self._format(frame, rx_state)
                lines += new
                kind = isotp.frame_type(frame.data)
                if kind == 1 and self.clone.freeze_total_bytes:
                    ff = isotp.parse_first(frame.data)
                    if ff is not None and ff[0] >= self.clone.freeze_total_bytes:
                        raise _Frozen()
                if kind == 1 and self.clone.truncate_total_bytes:
                    ff = isotp.parse_first(frame.data)
                    if ff is not None and ff[0] >= self.clone.truncate_total_bytes:
                        return lines, got               # first frame only: the clone sends no flow control, the rest never comes
                next_wait = idle_s
                if kind == 1 and self.s.cfc:
                    fc_data = self.s.fc_data if self.s.fc_mode in (1, 2) and self.s.fc_data else b"\x30\x00\x00"
                    fc_id = self._fc_target(frame.arb_id, ext, tx_id)
                    self.bus.send(CanFrame(arb_id=fc_id, data=isotp.pad8(fc_data, FILLER), bus=0, extended=ext),
                                  origin=self._token)
                    next_wait = max(idle_s, 0.1)
                elif kind == 0:
                    sf = isotp.parse_single(frame.data) or b""
                    if len(sf) >= 3 and sf[0] == 0x7F and sf[2] == 0x78:
                        next_wait = 5.0                 # responsePending (ELM327 v2.1, p. 45)
                    else:
                        done_msgs += 1
                elif kind == 2:
                    st = rx_state.get(frame.arb_id)
                    if st is not None and st.got >= st.total:
                        done_msgs += 1
                    else:
                        next_wait = max(idle_s, 0.1)
                if count is not None and done_msgs >= count:
                    break
                deadline = max(deadline, loop.time() + next_wait) if next_wait == 5.0 else loop.time() + next_wait
            return lines, got
        finally:
            self.bus.unsubscribe(self._token)
            self._token = None
            self._rxq = None

    # ---- monitor --------------------------------------------------------------------------------
    async def _monitor(self) -> list[str]:
        if self.active is None:
            if self.auto:
                p = self.protocol if self.protocol != "0" and self._bus_ok(self.protocol) else "6"
                self.active = p if self._bus_ok(p) else None
            elif self._bus_ok(self.protocol):
                self.active = self.protocol
        if self.active is None:
            return ["CAN ERROR"]
        q: asyncio.Queue = asyncio.Queue(maxsize=20000)
        self._rxq = q
        overflow = False
        s = self.s

        def on_frame(frame: CanFrame) -> None:
            nonlocal overflow
            if frame.bus != 0:
                return
            if s.filt is not None and s.mask is not None and (frame.arb_id & s.mask) != (s.filt & s.mask):
                return
            try:
                q.put_nowait(frame)
            except asyncio.QueueFull:
                overflow = True

        self._token = self.bus.subscribe(on_frame)
        transport = self.writer.transport
        written = 0
        try:
            if self._interrupted:
                return ["STOPPED"]
            while True:
                item = await q.get()
                if item is _INTERRUPT or self._interrupted:
                    return ["STOPPED"]
                frame: CanFrame = item
                line = self._with_header(frame, frame.data) if s.headers else self._hex(frame.data)
                self._write(line + self.eol)
                if overflow or transport.get_write_buffer_size() > BUFFER_FULL_BYTES:
                    log.info("ELM-sessie %s: BUFFER FULL tijdens AT MA", self.peer)
                    return ["", "BUFFER FULL"]
                written += 1
                if q.empty() or written % 64 == 0:
                    await asyncio.sleep(0)       # let the reader see a stop byte
        finally:
            self.bus.unsubscribe(self._token)
            self._token = None
            self._rxq = None
