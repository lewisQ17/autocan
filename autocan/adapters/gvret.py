"""GVRET binary protocol (SavvyCAN / ESP32RET / M2RET / our Flipper CAN3 rev6 over USB CDC 0483:5740).

Sources (read 2026-11-08):
- SavvyCAN connections/gvretserial.cpp (github.com/collin80/SavvyCAN): host side; deviceConnected() sends
  E7 E7 F1 0C F1 06 F1 07 F1 01 F1 09; procRXChar() parses replies; piSendFrame() and piSetBusSettings()
  build the TX/config commands; handleTick() sends F1 09 every 250 ms and drops the link after 10 misses.
- ESP32RET src/gvret_comm.cpp + src/commbuffer.cpp (github.com/collin80/ESP32RET): device side.

Wire format (all multi-byte values little endian):
  host -> device
    E7 E7                                   enter binary mode
    F1 00 ID[4] BUS LEN DATA[LEN] 00        send classic frame; ID bit 31 = extended; BUS & 3
    F1 01                                   time sync          -> F1 01 MICROS[4]
    F1 05 CFG0[4] CFG1[4] 00                setup CAN0/CAN1    (CFG: speed | 0x80000000 "flags valid"
                                                                | 0x40000000 enabled | 0x20000000 listen-only)
    F1 06                                   bus params         -> F1 06 (EN|LO<<4) SPEED[4] (EN|LO<<4) SPEED[4]
    F1 07                                   device info        -> F1 07 BUILD[2] EEVER FILETYPE AUTOLOG SWMODE
    F1 09                                   keepalive          -> F1 09 DE AD
    F1 0C                                   number of buses    -> F1 0C N
    F1 0D                                   extended buses     -> F1 0D (EN|LO<<4) SPEED[4] EN SPEED[4] EN SPEED[4]
    F1 0E CFG2[4] LIN1[4] LIN2[4] 00        setup 3rd bus (SWCAN slot, as SavvyCAN does for bus index 2)
    F1 14 ID[4] BUS LEN|BRS<<7 DATA 00      send CAN FD frame
    F1 15 BUS FLAGS RATE[4]                 setup FD (flags bit 1 = FD on)
    F1 16                                   FD settings        -> F1 16 N (FLAGS RATE[4])*N
  device -> host
    F1 00 MICROS[4] ID[4] LEN|BUS<<4 DATA[LEN] 00
    F1 14 MICROS[4] ID[4] LEN BUS DATA[LEN] 00
The trailing 00 after frames is not consumed by SavvyCAN either: the parser resynchronises on the next F1.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import time
from dataclasses import dataclass

from ..core.adapter import register
from ..core.model import (AdapterError, AdapterInfo, BusInfo, CanFrame, Capability, NotConnected, Unsupported)
from ..core.transport_base import Transport
from .raw_base import RawCanAdapter

log = logging.getLogger("autocan.adapters.gvret")

CMD_FRAME = 0x00
CMD_TIME_SYNC = 0x01
CMD_DIG_IN = 0x02
CMD_ANA_IN = 0x03
CMD_SETUP_CANBUS = 0x05
CMD_GET_CANBUS = 0x06
CMD_DEVICE_INFO = 0x07
CMD_KEEPALIVE = 0x09
CMD_NUM_BUSES = 0x0C
CMD_GET_EXT_BUSES = 0x0D
CMD_SET_EXT_BUSES = 0x0E
CMD_FD_FRAME = 0x14
CMD_SETUP_FD = 0x15
CMD_GET_FD = 0x16

# fixed reply lengths after the opcode (variable ones handled in the parser)
_REPLY_LEN = {CMD_TIME_SYNC: 4, CMD_DIG_IN: 2, CMD_ANA_IN: 15, CMD_GET_CANBUS: 10, CMD_DEVICE_INFO: 6,
              CMD_KEEPALIVE: 2, CMD_NUM_BUSES: 1, CMD_GET_EXT_BUSES: 15}

FLAG_VALID = 0x80000000
FLAG_ENABLED = 0x40000000
FLAG_LISTEN_ONLY = 0x20000000
RESTORE_TIMEOUT = 1.0          # best-effort "back to listen-only" write on close
OWN_BUILDS = range(0xCA30, 0xCA40)   # GVRET build numbers of our own firmware (Flipper CAN3 family; CAN3-lite = 0xCA31)
# (address, bus) pairs that this process itself put in listen-only (at connect or on close): on a reconnect those are ours to lift again.
_RESTORED: set[tuple[str, int]] = set()
_DEVICE_AT: dict[str, bytes | None] = {}      # address -> what the device there said about itself; another device = nothing remembered


# ---- encoding -----------------------------------------------------------------------------------
def encode_frame(arb_id: int, data: bytes, bus: int = 0, extended: bool = False) -> bytes:
    if len(data) > 8:
        raise ValueError("classic CAN frame > 8 bytes")
    ident = (arb_id & 0x1FFFFFFF) | (0x80000000 if extended else 0)
    return bytes([0xF1, CMD_FRAME]) + ident.to_bytes(4, "little") + bytes([bus & 3, len(data)]) + data + b"\x00"


def encode_fd_frame(arb_id: int, data: bytes, bus: int = 0, extended: bool = False, brs: bool = True) -> bytes:
    if len(data) > 64:
        raise ValueError("CAN FD frame > 64 bytes")
    ident = (arb_id & 0x1FFFFFFF) | (0x80000000 if extended else 0)
    return (bytes([0xF1, CMD_FD_FRAME]) + ident.to_bytes(4, "little")
            + bytes([bus & 3, len(data) | (0x80 if brs else 0)]) + data + b"\x00")


def bus_word(bitrate: int, enabled: bool = True, listen_only: bool = False) -> int:
    w = FLAG_VALID | (bitrate & 0xFFFFF)
    if enabled:
        w |= FLAG_ENABLED
    if listen_only:
        w |= FLAG_LISTEN_ONLY
    return w


def encode_setup_canbus(cfg0: int, cfg1: int) -> bytes:
    return bytes([0xF1, CMD_SETUP_CANBUS]) + cfg0.to_bytes(4, "little") + cfg1.to_bytes(4, "little") + b"\x00"


def encode_setup_ext(cfg2: int) -> bytes:
    return bytes([0xF1, CMD_SET_EXT_BUSES]) + cfg2.to_bytes(4, "little") + bytes(8) + b"\x00"


def encode_setup_fd(bus: int, fd_on: bool, data_bitrate: int) -> bytes:
    return bytes([0xF1, CMD_SETUP_FD, bus & 0xFF, 0x02 if fd_on else 0]) + (data_bitrate or 0).to_bytes(4, "little")


HANDSHAKE = bytes([0xE7, 0xE7, 0xF1, CMD_NUM_BUSES, 0xF1, CMD_GET_CANBUS, 0xF1, CMD_DEVICE_INFO,
                   0xF1, CMD_TIME_SYNC, 0xF1, CMD_KEEPALIVE])
KEEPALIVE = bytes([0xF1, CMD_KEEPALIVE])


# ---- decoding -----------------------------------------------------------------------------------
@dataclass(slots=True)
class RxFrame:
    micros: int
    arb_id: int
    extended: bool
    bus: int
    data: bytes
    fd: bool = False


@dataclass(slots=True)
class Reply:
    cmd: int
    data: bytes


class GvretParser:
    """Incremental GVRET binary stream parser. feed(bytes) -> list[RxFrame | Reply]."""

    MAX_BUF = 1 << 16

    def __init__(self) -> None:
        self._buf = bytearray()
        self.resyncs = 0

    def feed(self, chunk: bytes) -> list[RxFrame | Reply]:
        buf = self._buf
        buf += chunk
        out: list[RxFrame | Reply] = []
        pos = 0
        n = len(buf)
        while True:
            start = buf.find(0xF1, pos)
            if start < 0:
                pos = n
                break
            if start > pos:
                self.resyncs += 1
            pos = start
            if pos + 1 >= n:
                break
            cmd = buf[pos + 1]
            body = pos + 2
            if cmd == CMD_FRAME:
                if body + 9 > n:
                    break
                lb = buf[body + 8]
                dlen = lb & 0x0F
                if dlen > 8:
                    pos += 1
                    continue
                end = body + 9 + dlen
                if end > n:
                    break
                ident = int.from_bytes(buf[body + 4:body + 8], "little")
                out.append(RxFrame(int.from_bytes(buf[body:body + 4], "little"), ident & 0x1FFFFFFF,
                                   bool(ident & 0x80000000), lb >> 4, bytes(buf[body + 9:end])))
                pos = end
            elif cmd == CMD_FD_FRAME:
                if body + 10 > n:
                    break
                dlen = buf[body + 8] & 0x7F
                if dlen > 64:
                    pos += 1
                    continue
                end = body + 10 + dlen
                if end > n:
                    break
                ident = int.from_bytes(buf[body + 4:body + 8], "little")
                out.append(RxFrame(int.from_bytes(buf[body:body + 4], "little"), ident & 0x1FFFFFFF,
                                   bool(ident & 0x80000000), buf[body + 9], bytes(buf[body + 10:end]), True))
                pos = end
            elif cmd == CMD_GET_FD:
                if body + 1 > n:
                    break
                end = body + 1 + 5 * buf[body]
                if end > n:
                    break
                out.append(Reply(cmd, bytes(buf[body:end])))
                pos = end
            elif cmd in _REPLY_LEN:
                end = body + _REPLY_LEN[cmd]
                if end > n:
                    break
                out.append(Reply(cmd, bytes(buf[body:end])))
                pos = end
            else:
                pos += 1          # unknown opcode: skip the marker, rescan from the next byte
                self.resyncs += 1
        del buf[:pos]
        if len(buf) > self.MAX_BUF:
            log.warning("GVRET-buffer liep vol; %d bytes weggegooid", len(buf))
            buf.clear()
        return out


class TimestampMapper:
    """Maps the device's 32-bit microsecond counter to host epoch seconds.

    offset = min(host_rx_time - device_time) tracks the smallest transport latency; it may creep up slowly to
    follow clock drift and resets after a jump (device reboot) larger than `jump` seconds.
    """

    def __init__(self, drift_per_s: float = 200e-6, jump: float = 1.0):
        self.drift_per_s = drift_per_s
        self.jump = jump
        self._offset: float | None = None
        self._last_raw: int | None = None
        self._wraps = 0
        self._last_host = 0.0

    def map(self, micros: int, host_now: float | None = None) -> float:
        now = time.time() if host_now is None else host_now
        if self._last_raw is not None and micros < self._last_raw and self._last_raw - micros > 0x80000000:
            self._wraps += 1
        self._last_raw = micros
        dev = (self._wraps * 0x100000000 + micros) / 1e6
        cand = now - dev
        if self._offset is None or abs(cand - self._offset) > self.jump:
            if self._offset is not None:
                log.info("GVRET-klok sprong %.3f s (herstart van de adapter?); tijdbasis opnieuw gezet",
                         cand - self._offset)
            self._offset = cand
        elif cand < self._offset:
            self._offset = cand
        else:
            dt = max(0.0, now - self._last_host) if self._last_host else 0.0
            self._offset += min(cand - self._offset, self.drift_per_s * dt)
        self._last_host = now
        return min(dev + self._offset, now)


def _per_bus(value, n: int, default):
    if isinstance(value, (list, tuple)):
        vals = list(value) + [None] * n
        return [default if v is None else v for v in vals[:n]]
    return [default if value is None else value] * n


def _looks_tcp(address: str) -> bool:
    if address.startswith(("/", "COM", "com", "\\\\")):
        return False
    host = address.rsplit(":", 1)[0]
    return ":" in address or host.replace(".", "").isdigit() or host.endswith(".local")


@register
class GvretAdapter(RawCanAdapter):
    kind = "gvret"

    def __init__(self, address: str, options: dict | None = None, *, transport: Transport | None = None):
        super().__init__(address, options)
        self._transport_override = transport
        self.transport: Transport | None = None
        self._parser = GvretParser()
        self._ts = TimestampMapper()
        self._reader: asyncio.Task | None = None
        self._keeper: asyncio.Task | None = None
        self._replies: dict[int, asyncio.Future] = {}
        self._last_byte = 0.0
        self._fd_buses: set[int] = set()
        self._cfg: list[tuple[int, bool, bool]] = []     # per bus index: (bitrate, enabled, listen_only)
        self.keepalive_s = float(self.options.get("keepalive_s", 1.0))
        self.dead_after = float(self.options.get("dead_after_s", 3.5))
        self.handshake_timeout = float(self.options.get("handshake_timeout", 2.5))

    # ---- transport plumbing -----------------------------------------------------------------------
    def _make_transport(self) -> tuple[Transport, str]:
        if self._transport_override is not None:
            t = self._transport_override
            return t, getattr(t, "kind", "serial")
        from ..core import transport as tr                 # lazy: written in parallel by ELM
        guess = getattr(tr, "guess_transport", None)
        kind = self.options.get("transport") or (guess(self.address) if guess else
                                                 ("tcp" if _looks_tcp(self.address) else "serial"))
        address = self.address
        topts = dict(self.options.get("transport_options") or {})
        if kind == "tcp" and ":" not in address.split("://")[-1]:
            address = f"{address}:23"                     # ESP32RET GVRET TCP port (SavvyCAN connectToHost(.., 23))
        if kind == "serial":
            topts.setdefault("baud", self.options.get("baud", 1_000_000))   # CDC ignores it; ESP32 needs 1M
        return tr.make_transport(kind, address, topts), kind

    async def _write(self, data: bytes) -> None:
        t = self.transport
        if t is None or not t.is_open:
            raise NotConnected(_t("GVRET-adapter is niet verbonden."))
        await t.write(data)

    def _expect(self, cmd: int) -> asyncio.Future:
        """Future for the next reply to `cmd` (created before the command is written, so no reply is missed)."""
        fut = self._replies.get(cmd)
        if fut is None or fut.cancelled():
            fut = asyncio.get_running_loop().create_future()
            self._replies[cmd] = fut
        return fut

    async def _wait_reply(self, cmd: int, timeout: float) -> bytes | None:
        fut = self._expect(cmd)
        try:
            async with asyncio.timeout(timeout):
                data = await asyncio.shield(fut)
        except TimeoutError:
            return None
        if self._replies.get(cmd) is fut:
            del self._replies[cmd]
        return data

    async def _read_loop(self) -> None:
        t = self.transport
        assert t is not None
        loop = asyncio.get_running_loop()
        try:
            while True:
                data = await t.read(4096, timeout=0.5)
                if not data:
                    continue
                self._last_byte = loop.time()
                for item in self._parser.feed(data):
                    if isinstance(item, RxFrame):
                        self._dispatch(CanFrame(arb_id=item.arb_id, data=item.data, ts=self._ts.map(item.micros),
                                                bus=item.bus, extended=item.extended, fd=item.fd))
                    else:
                        if item.cmd == CMD_TIME_SYNC:
                            self._ts.map(int.from_bytes(item.data, "little"))
                        fut = self._replies.get(item.cmd)
                        if fut is not None and not fut.done():
                            fut.set_result(item.data)
        except asyncio.CancelledError:
            raise
        except (AdapterError, OSError) as e:
            log.warning("GVRET lezen faalde: %s", e)
            self._lost("Verbinding met de GVRET-adapter verbroken.")
        except Exception:
            log.exception("GVRET-lezer crashte")
            self._lost("GVRET-lezer crashte; opnieuw verbinden.")

    async def _keepalive_loop(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while True:
                await asyncio.sleep(self.keepalive_s)
                if loop.time() - self._last_byte > self.dead_after:
                    self._lost("GVRET-adapter antwoordt niet meer (keepalive).")
                    return
                try:
                    async with asyncio.timeout(2.0):
                        await self._write(KEEPALIVE)
                except (TimeoutError, AdapterError, OSError) as e:
                    log.warning("GVRET keepalive zenden faalde: %s", e)
                    self._lost("GVRET-adapter niet meer bereikbaar.")
                    return
        except asyncio.CancelledError:
            raise

    def _on_transport_lost(self, reason: str) -> None:
        self._lost(reason or "Verbinding met de GVRET-adapter verbroken.")

    # ---- RawCanAdapter hooks ----------------------------------------------------------------------
    async def _open(self) -> AdapterInfo:
        self._parser = GvretParser()
        self._ts = TimestampMapper()
        self._replies = {}
        self._cfg = []          # nothing is "ours to restore" until _configure has written it
        t, tkind = self._make_transport()
        self.transport = t
        t.on_lost = self._on_transport_lost
        await t.open()
        try:
            t.flush_input()
        except Exception:
            log.debug("flush_input niet ondersteund", exc_info=True)
        loop = asyncio.get_running_loop()
        self._last_byte = loop.time()
        self._reader = asyncio.create_task(self._read_loop(), name="gvret-reader")

        for cmd in (CMD_NUM_BUSES, CMD_GET_CANBUS, CMD_DEVICE_INFO, CMD_TIME_SYNC, CMD_KEEPALIVE):
            self._expect(cmd)
        alive = None
        for attempt, wait in enumerate((self.handshake_timeout, self.handshake_timeout + 1.0)):
            await self._write(HANDSHAKE)
            alive = await self._wait_reply(CMD_KEEPALIVE, wait)
            if alive is not None:
                break
            log.info("geen GVRET-antwoord (poging %d); ESP32 kan aan het herstarten zijn", attempt + 1)
        if alive is None:
            raise AdapterError(_t("Geen GVRET-antwoord van {description}. Is dit wel een GVRET-adapter (SavvyCAN-protocol)?", description=t.description))
        nb = await self._wait_reply(CMD_NUM_BUSES, 0.3)
        params = await self._wait_reply(CMD_GET_CANBUS, 0.3)
        devinfo = await self._wait_reply(CMD_DEVICE_INFO, 0.2)

        nbus = int(self.options.get("buses") or (nb[0] if nb and 1 <= nb[0] <= 8 else 2))
        dev_cfg: list[tuple[bool, bool, int]] = []        # (enabled, listen_only, bitrate)
        if params:
            for k in (0, 5):
                flags, speed = params[k], int.from_bytes(params[k + 1:k + 5], "little")
                dev_cfg.append((bool(flags & 0x0F), bool(flags & 0x10), speed))
        if nbus > 2 and len(dev_cfg) == 2:
            self._expect(CMD_GET_EXT_BUSES)
            await self._write(bytes([0xF1, CMD_GET_EXT_BUSES]))
            ext = await self._wait_reply(CMD_GET_EXT_BUSES, 0.3)
            if ext:
                dev_cfg.append((bool(ext[0] & 0x0F), bool(ext[0] & 0x10), int.from_bytes(ext[1:5], "little")))
        fd_info: dict[int, tuple[bool, bool, int]] = {}
        if self.options.get("probe_fd", True):
            self._expect(CMD_GET_FD)
            await self._write(bytes([0xF1, CMD_GET_FD]))
            fdr = await self._wait_reply(CMD_GET_FD, 0.25)
            if fdr:
                for i in range(min(fdr[0], (len(fdr) - 1) // 5)):
                    f = fdr[1 + 5 * i]
                    fd_info[i] = (bool(f & 1), bool(f & 2), int.from_bytes(fdr[2 + 5 * i:6 + 5 * i], "little"))

        build0 = int.from_bytes(devinfo[0:2], "little") if devinfo and len(devinfo) >= 2 else None
        own_fw = self.options.get("profile") == "flipper_can3" or build0 in OWN_BUILDS
        if _DEVICE_AT.setdefault(self.address, devinfo) != devinfo:
            _DEVICE_AT[self.address] = devinfo
            _RESTORED.difference_update({x for x in _RESTORED if x[0] == self.address})
        buses = await self._configure(nbus, dev_cfg, fd_info, own_fw)
        self._keeper = asyncio.create_task(self._keepalive_loop(), name="gvret-keepalive")

        build = int.from_bytes(devinfo[0:2], "little") if devinfo else None
        caps = {Capability.SET_BITRATE}
        if self._fd_buses or any(v[0] for v in fd_info.values()):   # FD on now, or a bus that can be switched to FD
            caps.add(Capability.FD)
        name = self.options.get("name") or ("GVRET" + (f" (build {build})" if build else ""))
        return AdapterInfo(kind=self.kind, name=name, transport=tkind, address=self.address,
                           firmware=str(build) if build is not None else None, capabilities=caps, buses=buses,
                           extra={"gvret_buses": nbus, "device_info": devinfo.hex() if devinfo else None,
                                  "fd": {str(k): v[1] for k, v in fd_info.items()},
                                  "link": t.description})

    async def _configure(self, nbus: int, dev_cfg: list[tuple[bool, bool, int]],
                         fd_info: dict[int, tuple[bool, bool, int]], own_fw: bool = False) -> list[BusInfo]:
        o = self.options
        user_rate = o.get("bitrates", o.get("bitrate"))
        user_lo = o.get("listen_only")
        rates = _per_bus(user_rate, nbus, None)
        los = _per_bus(user_lo, nbus, None)
        fds = _per_bus(o.get("fd"), nbus, None)
        dbrs = _per_bus(o.get("data_bitrate"), nbus, None)
        names = list(o.get("bus_names") or [])
        if not names and o.get("profile") == "flipper_can3":
            names = ["OBD 6/14", "OBD 3/11", "OBD 12/13"]
        # Passive by default: a bus is only switched to active (ACK + transmit) when a diagnostic request or send
        # is made on it (RawCanAdapter._ensure_tx). Buses the device reports as disabled stay disabled unless the
        # user gave a bitrate for them; we never invent a bitrate for a bus of unknown speed (except bus 0 when
        # nothing at all is enabled: then bus 0 is the OBD bus and gets the requested/default rate).
        final: list[tuple[int, bool, bool]] = []          # (bitrate, enabled, listen_only)
        changed = False
        any_enabled = any(c[0] for c in dev_cfg)
        self._auto_passive = set()
        ours: list[tuple[str, int]] = []                  # the device sent on these; we make them listen-only now
        for i in range(nbus):
            known = i < len(dev_cfg)
            en, lo, speed = dev_cfg[i] if known else (False, False, 0)
            # a single bitrate (UI default) never enables a disabled bus; only a per-bus list entry does
            explicit = isinstance(user_rate, (list, tuple)) and i < len(user_rate) and user_rate[i] is not None
            enable = en or explicit or (i == 0 and not any_enabled)
            # A guessed rate (500k) is harmless for listening; it is never trusted for activation: _ensure_tx only
            # leaves listen-only after valid frames were heard on the bus at this rate (RawCanAdapter._require_traffic).
            want_rate = int(rates[i]) if rates[i] else (speed if speed else 500_000)
            if los[i] is not None:
                want_lo = bool(los[i])
                _RESTORED.discard((self.address, i))      # from now on it is the choice of a person
            elif enable:
                # Always passive at connect. A bus the device reports as listen-only is only ours to lift when we put it
                # there (in this process) or when it is our own firmware, whose power-up default is
                # listen-only. On a third-party device it is the owner's choice and stays (configure_bus can change it).
                want_lo = True
                if not lo or own_fw or (self.address, i) in _RESTORED:
                    self._auto_passive.add(i)
            else:
                want_lo = False
            if enable != en or (enable and (want_rate != speed or want_lo != lo)) or not known and enable:
                changed = True
            if enable and known and not lo and want_lo and los[i] is None:
                ours.append((self.address, i))
            final.append((want_rate, enable, want_lo))
        self._cfg = final
        if changed:
            await self._write_bus_config()
            _RESTORED.update(ours)
            log.info("GVRET-bussen ingesteld: %s", final)
        self._fd_buses = set()
        for i in range(nbus):
            capable = fd_info.get(i, (False, False, 0))[0]
            if fds[i] and capable:
                await self._write(encode_setup_fd(i, True, int(dbrs[i] or 2_000_000)))
                self._fd_buses.add(i)
            elif fd_info.get(i, (False, False, 0))[1]:
                self._fd_buses.add(i)
        out = []
        for i, (rate, enable, lo) in enumerate(final):
            if not enable:
                continue
            out.append(BusInfo(index=i, name=names[i] if i < len(names) else f"CAN{i}", bitrate=rate,
                               fd=i in self._fd_buses,
                               data_bitrate=(int(dbrs[i] or 2_000_000) if i in self._fd_buses else None),
                               listen_only=lo))
        return out

    async def _write_bus_config(self) -> None:
        w = [bus_word(r, en, lo) for r, en, lo in self._cfg]
        nbus = len(w)
        if nbus >= 1:
            await self._write(encode_setup_canbus(w[0], w[1] if nbus > 1 else 0))
        if nbus >= 3:
            await self._write(encode_setup_ext(w[2]))

    async def _restore_listen_only(self) -> None:
        """Best effort on close: every bus we made active goes back to listen-only so the dongle does not keep
        ACKing on the car. Never raises."""
        t = self.transport
        if t is None or not t.is_open or not self._cfg:
            return
        active = [i for i, (_r, en, lo) in enumerate(self._cfg) if en and not lo]
        if not active:
            return
        for i in active:
            r, en, _lo = self._cfg[i]
            self._cfg[i] = (r, en, True)
            _RESTORED.add((self.address, i))
        try:
            async with asyncio.timeout(RESTORE_TIMEOUT):
                await self._write_bus_config()
        except Exception as e:        # noqa: BLE001 - closing must never fail because of this
            log.warning("terugzetten naar luistermodus mislukt (bus %s): %s", ", ".join(map(str, active)), e)

    async def _close(self) -> None:
        await self._restore_listen_only()
        for task in (self._keeper, self._reader):
            if task is not None and not task.done():
                task.cancel()
        for task in (self._keeper, self._reader):
            if task is not None:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    log.exception("GVRET-taak faalde bij sluiten")
        self._keeper = self._reader = None
        for fut in self._replies.values():
            if not fut.done():
                fut.cancel()
        self._replies = {}
        t, self.transport = self.transport, None
        if t is not None:
            t.on_lost = None
            await t.close()

    async def _send(self, frame: CanFrame) -> None:
        if frame.fd or len(frame.data) > 8:
            if frame.bus not in self._fd_buses:
                raise Unsupported(_t("Deze bus staat niet in CAN FD-modus."))
            await self._write(encode_fd_frame(frame.arb_id, frame.data, frame.bus, frame.extended, frame.brs))
        else:
            await self._write(encode_frame(frame.arb_id, frame.data, frame.bus, frame.extended))

    async def configure_bus(self, bus: int, bitrate: int | None = None, listen_only: bool | None = None,
                            fd: bool | None = None, data_bitrate: int | None = None) -> None:
        self._require(Capability.SET_BITRATE)
        info = self._bus_info(bus)
        if bitrate is not None:
            if info.bitrate != int(bitrate):
                self._forget_activity(bus)        # traffic heard at the old rate proves nothing about the new one
            info.bitrate = int(bitrate)
        if listen_only is not None:
            info.listen_only = bool(listen_only)
            self._auto_passive.discard(bus)
            _RESTORED.discard((self.address, bus))
        rate, _en, lo = self._cfg[bus]
        self._cfg[bus] = (info.bitrate or rate or 500_000, True, info.listen_only)
        await self._write_bus_config()
        if fd is not None:
            await self._write(encode_setup_fd(bus, fd, int(data_bitrate or info.data_bitrate or 2_000_000)))
            info.fd = bool(fd)
            info.data_bitrate = int(data_bitrate or info.data_bitrate or 2_000_000) if fd else None
            (self._fd_buses.add if fd else self._fd_buses.discard)(bus)
