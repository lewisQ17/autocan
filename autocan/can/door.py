"""The live door: other programs on this computer can watch the CAN traffic of the monitor, over the GVRET protocol on TCP.

Off by default, bound to 127.0.0.1 only, and one way: a message that a program tries to send is read, thrown away and counted; it
never reaches a car. Bus settings from a program are ignored too. Every program has its own bounded buffer: a slow one loses
messages itself and never holds up the monitor or another program.

Port: 2323 by default. GVRET over the network normally uses port 23, and some programs only connect there, but macOS and Linux give
ports below 1024 on 127.0.0.1 to an administrator only. So 23 can be chosen (it works on Windows), and a refusal says so.
Byte layouts: see adapters/gvret.py, which is also the test client.
"""
from __future__ import annotations

import asyncio
import logging
import struct
import time
from typing import Any

from ..adapters.gvret import (CMD_ANA_IN, CMD_DEVICE_INFO, CMD_DIG_IN, CMD_FD_FRAME, CMD_FRAME, CMD_GET_CANBUS, CMD_GET_EXT_BUSES,
                              CMD_GET_FD, CMD_KEEPALIVE, CMD_NUM_BUSES, CMD_SET_EXT_BUSES, CMD_SETUP_CANBUS, CMD_SETUP_FD, CMD_TIME_SYNC)
from ..core.model import BusInfo, CanFrame
from ..i18n import t as _t
from ..session.errors import BadRequest
from .store import JsonFile

log = logging.getLogger("autocan.can.door")

HOST = "127.0.0.1"
DEFAULT_PORT = 2323
MAX_CLIENTS = 4
BUFFER_MAX = 1024 * 1024       # bytes waiting for one program (about 50 000 messages); more = that program loses messages
SOCKET_MAX = 256 * 1024        # bytes handed to the operating system at once
FLUSH_S = 0.02
BUILD = 618
CMD_ECHO = 0x0B
# bytes after F1 <cmd> of the commands with a fixed length (gvret_comm.cpp); frames are handled separately
_ARGS = {CMD_TIME_SYNC: 0, CMD_DIG_IN: 0, CMD_ANA_IN: 0, 0x04: 1, CMD_SETUP_CANBUS: 8, CMD_GET_CANBUS: 0, CMD_DEVICE_INFO: 0, 0x08: 1,
         CMD_KEEPALIVE: 0, 0x0A: 1, CMD_NUM_BUSES: 0, CMD_GET_EXT_BUSES: 0, CMD_SET_EXT_BUSES: 12, CMD_SETUP_FD: 6, CMD_GET_FD: 0}


def encode(f: CanFrame, micros: int) -> bytes:
    arb = f.arb_id | (0x80000000 if f.extended else 0)
    if f.fd or len(f.data) > 8:
        return b"\xf1\x14" + struct.pack("<II", micros, arb) + bytes([len(f.data) & 0x7F, f.bus & 0xFF]) + bytes(f.data) + b"\x00"
    return b"\xf1\x00" + struct.pack("<II", micros, arb) + bytes([len(f.data) | (f.bus & 0x0F) << 4]) + bytes(f.data) + b"\x00"


class Client:
    def __init__(self, door: "Door", reader: asyncio.StreamReader, writer: asyncio.StreamWriter, buses: list[BusInfo]):
        self.door, self.reader, self.writer, self.buses = door, reader, writer, buses
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) else str(peer)
        self.since = time.time()
        self.binary = False
        self.frames = self.dropped = self.ignored = 0
        self._in = bytearray()
        self._out = bytearray()
        self._timer: asyncio.TimerHandle | None = None
        self.closed = False

    # ---- to the program -----------------------------------------------------------------------
    def push(self, data: bytes) -> None:
        """Hot path: append only; the socket is written by a timer."""
        if not self.binary or self.closed:
            return
        if len(self._out) > BUFFER_MAX:
            self.dropped += 1
            return
        self._out += data
        self.frames += 1
        if self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(FLUSH_S, self._flush)

    def _flush(self) -> None:
        self._timer = None
        if self.closed or self.writer.is_closing():
            return
        if self._out and self.writer.transport.get_write_buffer_size() < SOCKET_MAX:
            self.writer.write(bytes(self._out[:SOCKET_MAX]))
            del self._out[:SOCKET_MAX]
        if self._out:
            self._timer = asyncio.get_running_loop().call_later(FLUSH_S, self._flush)

    def _reply(self, data: bytes) -> None:
        self._out += data
        if self._timer is None:
            self._flush()

    # ---- from the program ---------------------------------------------------------------------
    async def run(self) -> None:
        try:
            while True:
                data = await self.reader.read(4096)
                if not data:
                    return
                self._in += data
                self._parse()
                if len(self._out) > 2 * BUFFER_MAX:       # asks and asks but never reads
                    log.info("%s leest zijn antwoorden niet: verbinding gesloten", self.peer)
                    return
        except (ConnectionError, OSError):
            return

    def _parse(self) -> None:
        buf = self._in
        while buf:
            if buf[0] == 0xE7:
                self.binary = True
                del buf[0]
                continue
            if buf[0] != 0xF1:
                del buf[0]
                continue
            if len(buf) < 2:
                return
            cmd = buf[1]
            if cmd in (CMD_FRAME, CMD_ECHO, CMD_FD_FRAME):
                if len(buf) < 8:
                    return
                n = min(buf[7] & 0x7F, 64) if cmd == CMD_FD_FRAME else min(buf[7] & 0x0F, 8)
                if len(buf) < 8 + n + 1:
                    return
                del buf[:8 + n + 1]
                self.ignored += 1                         # receive-only: it stops here, there is no path to an adapter
                if self.ignored == 1:
                    log.info("%s probeerde een bericht te zenden: genegeerd, deze ingang is alleen om te kijken", self.peer)
                continue
            n = _ARGS.get(cmd)
            if n is None:
                del buf[0]
                continue
            if len(buf) < 2 + n:
                return
            del buf[:2 + n]
            self._command(cmd)

    def _bus(self, i: int) -> bytes:
        if i >= len(self.buses):
            return bytes(5)
        return bytes([0x11]) + struct.pack("<I", self.buses[i].bitrate or 0)      # on, listen only

    def _command(self, cmd: int) -> None:
        n = max(1, len(self.buses))
        if cmd == CMD_TIME_SYNC:
            self._reply(b"\xf1\x01" + struct.pack("<I", self.door.micros(time.time())))
        elif cmd == CMD_DIG_IN:
            self._reply(b"\xf1\x02\x00\x00")
        elif cmd == CMD_ANA_IN:
            self._reply(b"\xf1\x03" + bytes(15))
        elif cmd == CMD_GET_CANBUS:
            self._reply(b"\xf1\x06" + self._bus(0) + self._bus(1))
        elif cmd == CMD_DEVICE_INFO:
            self._reply(b"\xf1\x07" + struct.pack("<H", BUILD) + bytes([0x20, 0, 0, 0]))
        elif cmd == CMD_KEEPALIVE:
            self._reply(b"\xf1\x09\xde\xad")
        elif cmd == CMD_NUM_BUSES:
            self._reply(bytes([0xF1, CMD_NUM_BUSES, min(n, 8)]))
        elif cmd == CMD_GET_EXT_BUSES:
            self._reply(b"\xf1\x0d" + self._bus(2) + bytes(10))
        elif cmd == CMD_GET_FD:
            out = bytearray([0xF1, CMD_GET_FD, min(n, 8)])
            for i in range(min(n, 8)):
                b = self.buses[i] if i < len(self.buses) else None
                out += bytes([3 if b is not None and b.fd else 0]) + struct.pack("<I", (b.data_bitrate or 0) if b is not None else 0)
            self._reply(bytes(out))
        # every setting (bitrate, outputs, FD) is accepted without effect: a program can not change how AutoCAN listens

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._out.clear()
        self.writer.transport.abort()                    # a program that does not read must not keep us waiting

    def to_json(self) -> dict:
        return {"peer": self.peer, "since": round(self.since, 1), "sent": self.frames, "dropped": self.dropped, "ignored": self.ignored}


class Door:
    def __init__(self, session: Any, path):
        self.session = session
        self._file = JsonFile(path, "door")
        raw = self._file.read()
        raw = raw if isinstance(raw, dict) else {}
        self.enabled = raw.get("enabled") is True
        self.port = raw["port"] if self._port_ok(raw.get("port")) else DEFAULT_PORT
        self.problem: str | None = None
        self.clients: list[Client] = []
        self.ignored = 0                                 # from programs that are gone again
        self._server: asyncio.base_events.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self._t0 = time.time()

    @staticmethod
    def _port_ok(p: Any) -> bool:
        return isinstance(p, int) and not isinstance(p, bool) and (p == 23 or 1024 <= p <= 65535)

    def micros(self, ts: float) -> int:
        return int((ts - self._t0) * 1e6) & 0xFFFFFFFF

    @property
    def running(self) -> bool:
        return self._server is not None

    def status(self) -> dict:
        return {"enabled": self.enabled, "running": self.running, "host": HOST, "port": self.port, "problem": self.problem,
                "clients": [c.to_json() for c in self.clients], "ignored": self.ignored + sum(c.ignored for c in self.clients),
                "monitor": bool(self.session.monitor_running)}

    async def configure(self, body: dict) -> dict:
        port, enabled = body.get("port", self.port), body.get("enabled", self.enabled)
        if not isinstance(enabled, bool):
            raise BadRequest(_t("enabled moet true of false zijn."))
        if not self._port_ok(port):
            raise BadRequest(_t("Kies poort 23 of een poort van 1024 tot 65535."))
        await self.stop()
        self.enabled, self.port, self.problem = enabled, port, None
        if enabled:
            await self.start()
            if self.problem:
                self.enabled = False
        self._file.write_raw({"enabled": self.enabled, "port": self.port})
        if enabled and self.problem:
            raise BadRequest(self.problem)
        return self.status()

    async def start(self) -> None:
        """Never raises: a port that is taken must not stop AutoCAN from starting; `problem` says it."""
        if self._server is not None:
            return
        try:
            self._server = await asyncio.start_server(self._serve, HOST, self.port)
        except PermissionError:
            self.problem = _t("Poort {port} mag op deze computer alleen met beheerdersrechten. Kies {other}, of stel in het andere programma die poort in.",
                              port=self.port, other=DEFAULT_PORT)
        except (OSError, OverflowError) as e:
            self.problem = _t("Poort {port} kan niet geopend worden: waarschijnlijk gebruikt een ander programma hem al. Kies een andere.", port=self.port)
            log.warning("poort %d niet geopend: %s", self.port, e)
        if self._server is not None:
            self.problem = None
            self.session.agg.observers.append(self.on_frame)
            log.info("Meekijken voor andere programma's op %s:%d", HOST, self.port)

    async def stop(self) -> None:
        server, self._server = self._server, None
        if self.on_frame in self.session.agg.observers:
            self.session.agg.observers.remove(self.on_frame)
        if server is not None:
            server.close()
        for c in list(self.clients):
            await c.close()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=2.0)
        if server is not None:
            try:
                await asyncio.wait_for(server.wait_closed(), 2.0)
            except asyncio.TimeoutError:
                log.warning("poort %d sluit niet binnen 2 s", self.port)

    def on_frame(self, f: CanFrame) -> None:
        """Monitor observer: only there while the door is open."""
        if self.clients and not f.error:
            data = encode(f, self.micros(f.ts))
            for c in self.clients:
                c.push(data)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if len(self.clients) >= MAX_CLIENTS or self._server is None:
            writer.transport.abort()
            return
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        ad = self.session.conn.connected_adapter()
        client = Client(self, reader, writer, list(ad.info.buses) if ad is not None and ad.info else [])
        self.clients.append(client)
        log.info("Programma kijkt mee: %s", client.peer)
        try:
            await client.run()
        except asyncio.CancelledError:
            pass
        finally:
            await client.close()
            if client in self.clients:
                self.clients.remove(client)
            self.ignored += client.ignored
            if task is not None:
                self._tasks.discard(task)
            log.info("Programma weg: %s (%d berichten, %d gemist, %d genegeerd)", client.peer, client.frames, client.dropped, client.ignored)
