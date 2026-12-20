"""GVRET binary-protocol emulator over TCP (like ESP32RET over WiFi), with up to 3 CAN buses of a VirtualCar.

Protocol sources (byte layouts copied from these files):
- ESP32RET src/gvret_comm.cpp (device side state machine; commit dcc9544 era) and src/commbuffer.cpp
  (frame to host): https://github.com/collin80/ESP32RET
- SavvyCAN connections/gvretserial.cpp (host side; commit 6620ecc era): https://github.com/collin80/SavvyCAN

Host -> device: 0xE7 0xE7 switches to binary mode; commands are 0xF1 <cmd> [args]:
  0  send frame: id u32 LE (bit 31 = extended), bus (&3), len (&0xF, max 8), data, 1 trailing byte
  1  time sync           -> F1 01 micros u32 LE
  5  setup CAN bus: 2x u32 LE (speed in bits 0-19; bit 31 = flags valid, bit 30 enabled, bit 29 listen-only)
  6  get bus params      -> F1 06 (en | lo<<4) speed u32 LE  (bus 0), same for bus 1
  7  get device info     -> F1 07 build u16 LE, eeprom ver, file type, autolog, singlewire
  9  keepalive           -> F1 09 DE AD
  12 get number of buses -> F1 0C n
  13 get extended buses  -> F1 0D + 15 bytes (SWCAN, LIN1, LIN2 slots: flags, speed u32 LE); bus 2 is reported
                            in the SWCAN slot (Macchina M2 / Flipper CAN3 style)
  14 set extended buses: 3x u32 LE
  22 get CAN FD settings -> F1 16 n + per bus: flags, rate u32 LE (all classic CAN here)
  2/3/4/8/10/11/21: digital/analog I/O, single wire, system type, echo, FD setup (accepted; echo is honoured)
Device -> host frame: F1 00 micros u32 LE, id u32 LE (bit 31 = extended), len | bus<<4, data, 0x00.
"""
from __future__ import annotations

import asyncio
import logging
import struct
import time
from dataclasses import dataclass

from ..core.model import CanFrame
from .bus import SimBus

log = logging.getLogger("autocan.sim.gvret")

BUILD_NUM = 618
SEND_BUFFER_LIMIT = 1024 * 1024
# argument byte counts after F1 <cmd> (the trailing check byte of cmd 0 is handled separately)
_FIXED_ARGS = {1: 0, 2: 0, 3: 0, 4: 1, 5: 8, 6: 0, 7: 0, 8: 1, 9: 0, 10: 1, 12: 0, 13: 0, 14: 12, 21: 6, 22: 0}


@dataclass
class _BusCfg:
    enabled: bool = True
    listen_only: bool = False
    speed: int = 500_000


class GvretEmulator:
    def __init__(self, bus: SimBus, host: str = "127.0.0.1", port: int = 2323):
        self.bus = bus
        self.host = host
        self.port = port
        self._server: asyncio.base_events.Server | None = None
        self._sessions: set[GvretSession] = set()
        self.t0 = time.monotonic()

    def micros(self) -> int:
        return int((time.monotonic() - self.t0) * 1_000_000) & 0xFFFFFFFF

    async def start(self) -> int:
        if self._server is not None:
            return self.port
        try:
            self._server = await asyncio.start_server(self._client, self.host, self.port)
        except OSError as e:
            raise OSError(f"GVRET-emulator kan poort {self.port} niet openen: {e.strerror or e}") from e
        self.port = self._server.sockets[0].getsockname()[1]
        log.info("GVRET-emulator luistert op %s:%d (%d bussen)", self.host, self.port, self.bus.car.buses)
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
                log.warning("GVRET-emulator: server sluit niet binnen 2 s")

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        session = GvretSession(self, reader, writer)
        self._sessions.add(session)
        try:
            await session.run()
        finally:
            self._sessions.discard(session)


class GvretSession:
    def __init__(self, emu: GvretEmulator, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.emu = emu
        self.reader = reader
        self.writer = writer
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) else str(peer)
        self.binary = False
        nbuses = emu.bus.car.buses
        self.cfg = [_BusCfg(speed=emu.bus.car.bitrate(i) or 500_000) for i in range(nbuses)]
        self._buf = bytearray()
        self._token: int | None = None
        self._closed = False
        self.dropped = 0
        self.frames_to_host = 0

    # ---- lifecycle ------------------------------------------------------------------------------
    async def run(self) -> None:
        log.info("GVRET-sessie geopend: %s", self.peer)
        self._token = self.emu.bus.subscribe(self._on_bus_frame)
        try:
            while True:
                data = await self.reader.read(4096)
                if not data:
                    break
                self._buf += data
                self._parse()
                await asyncio.wait_for(self.writer.drain(), 5.0)
        except (ConnectionError, OSError, asyncio.TimeoutError) as e:
            log.info("GVRET-sessie %s beëindigd: %s", self.peer, e or type(e).__name__)
        except Exception:  # noqa: BLE001 - log the bug, close this client, keep the server alive
            log.exception("GVRET-sessie %s: interne fout", self.peer)
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.emu.bus.unsubscribe(self._token)
        self._token = None
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 1.0)
        except (ConnectionError, OSError, asyncio.TimeoutError):
            pass
        log.info("GVRET-sessie gesloten: %s (%d frames, %d weggegooid)", self.peer, self.frames_to_host,
                 self.dropped)

    def _send(self, data: bytes) -> None:
        if self._closed or self.writer.is_closing():
            return
        self.writer.write(data)

    # ---- bus -> host ----------------------------------------------------------------------------
    def _on_bus_frame(self, frame: CanFrame) -> None:
        if not self.binary or self._closed or frame.fd or len(frame.data) > 8:
            return
        if frame.bus >= len(self.cfg):
            return
        cfg = self.cfg[frame.bus]
        if not cfg.enabled or cfg.speed != self.emu.bus.car.bitrate(frame.bus):
            return     # disabled bus or wrong bitrate: a real transceiver would see only errors
        transport = self.writer.transport
        if transport is None or transport.get_write_buffer_size() > SEND_BUFFER_LIMIT:
            self.dropped += 1
            if self.dropped in (1, 1000) or self.dropped % 100000 == 0:
                log.warning("GVRET-sessie %s: client leest te traag, %d frames weggegooid", self.peer, self.dropped)
            return
        self._send(self._frame_bytes(frame))
        self.frames_to_host += 1

    def _frame_bytes(self, frame: CanFrame) -> bytes:
        arb = frame.arb_id | (0x80000000 if frame.extended else 0)
        return (b"\xf1\x00" + struct.pack("<II", self.emu.micros(), arb)
                + bytes([len(frame.data) | (frame.bus << 4)]) + bytes(frame.data) + b"\x00")

    # ---- host -> device -------------------------------------------------------------------------
    def _parse(self) -> None:   # noqa: C901 - mirrors the firmware state machine
        buf = self._buf
        while buf:
            b = buf[0]
            if b == 0xE7:
                self.binary = True
                del buf[0]
                continue
            if b != 0xF1:
                del buf[0]              # console text in non-binary mode: ignored
                continue
            if len(buf) < 2:
                return
            cmd = buf[1]
            if cmd == 0:
                if len(buf) < 8:
                    return
                n = min(buf[7] & 0x0F, 8)
                need = 8 + n + 1
                if len(buf) < need:
                    return
                arb, = struct.unpack_from("<I", buf, 2)
                bus_idx = buf[6] & 0x03
                data = bytes(buf[8:8 + n])
                del buf[:need]
                self._host_tx(arb, bus_idx, data)
                continue
            if cmd == 11:                # echo frame: same layout as send, shown as received
                if len(buf) < 8:
                    return
                n = min(buf[7] & 0x0F, 8)
                need = 8 + n + 1
                if len(buf) < need:
                    return
                arb, = struct.unpack_from("<I", buf, 2)
                frame = CanFrame(arb_id=arb & 0x1FFFFFFF, data=bytes(buf[8:8 + n]), bus=buf[6] & 0x01,
                                 extended=bool(arb & 0x80000000))
                del buf[:need]
                if self.binary:
                    self._send(self._frame_bytes(frame))
                continue
            if cmd == 20:                # CAN FD frame: id u32, bus, len, data, trailing byte
                if len(buf) < 8:
                    return
                n = buf[7] & 0x7F
                if n > 64:
                    del buf[:2]
                    continue
                need = 8 + n + 1
                if len(buf) < need:
                    return
                del buf[:need]
                log.info("GVRET-sessie %s: CAN FD-frame genegeerd (simulatie is klassiek CAN)", self.peer)
                continue
            nargs = _FIXED_ARGS.get(cmd)
            if nargs is None:
                del buf[:2]              # unknown command: resync on the next 0xF1
                continue
            if len(buf) < 2 + nargs:
                return
            args = bytes(buf[2:2 + nargs])
            del buf[:2 + nargs]
            self._command(cmd, args)

    def _host_tx(self, arb: int, bus_idx: int, data: bytes) -> None:
        ext = bool(arb & 0x80000000)
        arb &= 0x1FFFFFFF if ext else 0x7FF
        if bus_idx >= len(self.cfg):
            log.info("GVRET-sessie %s: frame voor onbekende bus %d genegeerd", self.peer, bus_idx)
            return
        cfg = self.cfg[bus_idx]
        if not cfg.enabled or cfg.listen_only:
            log.info("GVRET-sessie %s: bus %d is uit of luister-alleen, frame niet verzonden", self.peer, bus_idx)
            return
        if cfg.speed != self.emu.bus.car.bitrate(bus_idx):
            log.info("GVRET-sessie %s: verkeerde bitsnelheid op bus %d, frame niet verzonden", self.peer, bus_idx)
            return
        self.emu.bus.send(CanFrame(arb_id=arb, data=data, bus=bus_idx, extended=ext), origin=self._token)

    def _bus_word(self, i: int) -> bytes:
        if i >= len(self.cfg):
            return b"\x00" + struct.pack("<I", 0)
        c = self.cfg[i]
        return bytes([int(c.enabled) | (int(c.listen_only) << 4)]) + struct.pack("<I", c.speed)

    def _apply_bus_word(self, i: int, word: int) -> None:
        if i >= len(self.cfg):
            return
        c = self.cfg[i]
        if word == 0:
            c.enabled = False
            return
        if word & 0x80000000:
            c.enabled = bool(word & 0x40000000)
            c.listen_only = bool(word & 0x20000000)
        else:
            c.enabled = True
        speed = word & 0xFFFFF
        if speed:
            c.speed = min(speed, 1_000_000)
        log.info("GVRET-sessie %s: bus %d %s, %d bit/s%s", self.peer, i, "aan" if c.enabled else "uit", c.speed,
                 ", luister-alleen" if c.listen_only else "")

    def _command(self, cmd: int, args: bytes) -> None:
        if cmd == 1:
            self._send(b"\xf1\x01" + struct.pack("<I", self.emu.micros()))
        elif cmd == 2:
            self._send(b"\xf1\x02\x00\x00")
        elif cmd == 3:
            self._send(b"\xf1\x03" + bytes(14) + b"\x00")
        elif cmd == 5:
            w0, w1 = struct.unpack("<II", args)
            self._apply_bus_word(0, w0)
            self._apply_bus_word(1, w1)
        elif cmd == 6:
            self._send(b"\xf1\x06" + self._bus_word(0) + self._bus_word(1))
        elif cmd == 7:
            self._send(b"\xf1\x07" + struct.pack("<H", BUILD_NUM) + bytes([0x20, 0, 0, 0]))
        elif cmd == 9:
            self._send(b"\xf1\x09\xde\xad")
        elif cmd == 12:
            self._send(bytes([0xF1, 12, len(self.cfg)]))
        elif cmd == 13:
            self._send(b"\xf1\x0d" + self._bus_word(2) + bytes(10))
        elif cmd == 14:
            w_swcan = struct.unpack_from("<I", args, 0)[0]
            self._apply_bus_word(2, w_swcan)
        elif cmd == 22:
            out = bytearray([0xF1, 22, len(self.cfg)])
            for _ in self.cfg:
                out += b"\x00" + struct.pack("<I", 0)
            self._send(bytes(out))
        # 4, 8, 10, 21: accepted without effect (no outputs / single wire / system type / FD in the simulation)
