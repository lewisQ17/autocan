"""ELM327 family adapter: ELM327 v1.0-v2.3, clones ("v1.5", fake "v2.1"), STN11xx/STN21xx (OBDLink), vLinker.

Protocol facts come from the ELM327 datasheet (ELM327DS, Elm Electronics, www.elmelectronics.com/wp-content/
uploads/2017/01/ELM327DS.pdf) unless noted otherwise:
  * prompt '>' ends every reply; a lone CR repeats the last command (so we never send one);
    spaces and control characters are ignored when idle, and ANY character interrupts a busy chip and is
    discarded ("MA" and "Monitoring" sections) -> a single space is our safe "stop/resync" byte.
  * AT ST timeout unit = 4 ms (max FF = 1020 ms); AT CP = 5 priority bits of a 29-bit id; AT SH xxyyzz.
  * AT FC SM 0/1/2 + FC SH + FC SD control ISO 15765 flow control ("Altering Flow Control Messages").
  * v2.1+ detects 7F xx 78 itself and extends its timeout to 5 s ("Response Pending Messages").
  * CAF1 + H1 shows the PCI byte of every frame; CAF1 + H0 prints multi-frame replies as a length line
    plus "n:" segment lines ("CAF0 and CAF1").
  * AT PB xx yy = PP 2C (b7 tx 11/29-bit, b6 variable DLC, b5 rx both, b4 x8/7, b2..0 format: 001 ISO 15765)
    and PP 2D = baud divisor (500 kbit/s / n) for user protocol B ("Programmable Parameter Summary").
  * Error messages: "Error Messages and Alerts" section.
  * Version history: v1.5 was never made by Elm Electronics (always a clone); AMC is v2.0+.
STN-specific (OBDLink): STI/STDI identification, STMA monitor, STP protocol numbers incl. MS-CAN
51..54 (ISO 11898 / ISO 15765, 11/29-bit, 125 kbit/s) and SW-CAN 61..64 (33.3 kbit/s, STCSWM) and STPBR baud - from "OBDLink MX protocol commands",
scantool.net/downloads/118/mx_protocol_commands.pdf.
Address byte in front of each frame ("Using CAN Extended Addresses"): AT CEA hh puts it in front of what we send and lets only
answers through that start with the receive address (default the tester F1; AT CER hh from v2.2, before that AT TA hh). Our own
flow control then needs the byte too (AT FC SD hh 30 00 00), and with headers on the byte stays in front of the printed data.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import math
import re
import time
from collections import deque
from typing import Any

from ..core.adapter import Adapter, FrameCallback, register, wait_for
from ..core.model import (AdapterError, AdapterInfo, AdapterTimeout, Blocked, BusError, BusInfo, CanFrame,
                          Capability, DiagRequest, DiagResponse, NoData, NotConnected, StillPending, OBD_FUNCTIONAL_11, OBD_FUNCTIONAL_29,
                          Unsupported, ext_reply_byte, physical_response_id)
from ..core.transport import AUTO_BAUDS, _looks_bluetooth, guess_transport, make_transport
from ..core.transport_base import Transport

log = logging.getLogger("autocan.adapters.elm327")

# ---- protocol table (ELM digit -> description) ------------------------------------------------
PROTOCOL_NAMES: dict[int, str] = {
    1: "SAE J1850 PWM (41,6 kbaud)",
    2: "SAE J1850 VPW (10,4 kbaud)",
    3: "ISO 9141-2 (5 baud init, 10,4 kbaud)",
    4: "ISO 14230-4 KWP (5 baud init, 10,4 kbaud)",
    5: "ISO 14230-4 KWP (fast init, 10,4 kbaud)",
    6: "ISO 15765-4 CAN (11 bit ID, 500 kbaud)",
    7: "ISO 15765-4 CAN (29 bit ID, 500 kbaud)",
    8: "ISO 15765-4 CAN (11 bit ID, 250 kbaud)",
    9: "ISO 15765-4 CAN (29 bit ID, 250 kbaud)",
    10: "SAE J1939 CAN (29 bit ID, 250 kbaud)",
    11: "Gebruiker 1 CAN (protocol B)",
    12: "Gebruiker 2 CAN (protocol C)",
}
CAN_PROTOCOLS = {6, 7, 8, 9, 10, 11, 12}
_PROTO_BITRATE = {6: 500000, 7: 500000, 8: 250000, 9: 250000, 10: 250000, 11: 125000, 12: 50000}
# STN's second and third CAN bus: index -> name, bit/s, protocol numbers (raw ISO 11898, ISO 15765) per id width.
_STN_BUS = {1: ("OBD 3/11 (MS-CAN)", 125000, {False: (51, 53), True: (52, 54)}),
            2: ("OBD 1 (SW-CAN)", 33333, {False: (61, 63), True: (62, 64)})}
_MS_CAN_CHIPS = ("STN1170", "STN2120", "STN2255")
_MS_CAN_DEVICES = ("OBDLINK MX", "OBDLINK EX")
_SW_CAN_CHIPS = ("STN1170", "STN2120")          # GM's single wire bus
_SW_CAN_DEVICES = ("OBDLINK MX",)
_SW_NORMAL = 3                                  # STCSWM: transceiver awake, normal speed

# Services that may be resent while an ECU keeps answering "responsePending" (read-only / idempotent).
_REPEATABLE_SIDS = {0x01, 0x02, 0x03, 0x05, 0x06, 0x07, 0x09, 0x0A, 0x10, 0x19, 0x1A, 0x21, 0x22, 0x3E}
# 0x10 (session control) is only repeatable for the harmless sessions: default (01) and extended (03). 02 (programming)
# and 04 (safety system) must never be resent automatically after a garbled reply or an NRC 0x78.
_REPEATABLE_SESSIONS = {0x01, 0x03}
_P2_STAR = 5.0


def _repeatable(payload: bytes) -> bool:
    """May this request be sent again automatically (garbled reply / responsePending)? Payload-aware."""
    if not payload or payload[0] not in _REPEATABLE_SIDS:
        return False
    if payload[0] == 0x10:
        return len(payload) > 1 and (payload[1] & 0x7F) in _REPEATABLE_SESSIONS
    return True

_HEX_RE = re.compile(r"^[0-9A-F]+$")
_HEX_SP_RE = re.compile(r"^[0-9A-F]{2,8}( [0-9A-F]{2,8})*$")
_SEG_RE = re.compile(r"^([0-9A-F]):\s*([0-9A-F ]*)$")
_PENDING_RE = re.compile(rb"7F ?[0-9A-F]{2} ?78")
_VERSION_RE = re.compile(r"v(\d+)\.(\d+)([a-z]?)", re.I)

# (prefix, exception class, Dutch message). Order matters: longer prefixes first.
_ERRORS: list[tuple[str, type[AdapterError], str]] = [
    ("NO DATA", NoData, "Geen antwoord van de auto (NO DATA)."),
    ("UNABLE TO CONNECT", NoData, "Geen verbinding met de auto. Staat het contact aan?"),
    ("CAN ERROR", BusError, "CAN-fout: geen CAN-bus gevonden of verkeerde snelheid. Staat het contact aan?"),
    ("BUS BUSY", BusError, "Bus bezet (BUS BUSY): te veel verkeer of een bedradingsprobleem."),
    ("BUS ERROR", BusError, "Busfout (BUS ERROR): ongeldig signaal, vaak een contactprobleem."),
    ("FB ERROR", BusError, "Terugkoppelfout (FB ERROR): probleem met de bedrading of de adapter."),
    ("DATA ERROR", BusError, "Beschadigd antwoord van de auto (DATA ERROR). Probeer opnieuw."),
    ("BUFFER FULL", AdapterError, "Adapterbuffer vol (BUFFER FULL): te veel data tegelijk."),
    ("STOPPED", AdapterError, "Adapter werd onderbroken (STOPPED)."),
    ("LV RESET", AdapterError, "Adapter herstartte door te lage spanning (LV RESET). Controleer of de adapter goed in de OBD-poort zit."),
    ("ERR94", BusError, "Ernstige CAN-fout (ERR94): de adapter is herstart. Controleer de verbinding."),
    ("ERR", AdapterError, "Interne adapterfout ({line})."),
    ("?", AdapterError, "De adapter begreep het verzoek niet."),
]
_IGNORED_LINES = ("SEARCHING", "OK", "ACT ALERT", "!ACT ALERT", "LP ALERT", "!LP ALERT", ">")


class _Garbled(AdapterError):
    """Internal: the byte stream is out of sync (garbage, runaway output, lost prompt)."""


class _PendingTimeout(StillPending):
    """An ECU kept answering 0x78 (responsePending) without a final answer. Not retried."""


class _ChipReset(AdapterError):
    """Internal: the chip reset itself (LV RESET / ERR94); settings must be re-applied."""


def _norm(s: str) -> str:
    return s.replace(" ", "").upper()


def _match_error(u: str) -> tuple[type[AdapterError], str] | None:
    if u.startswith("BUS INIT"):
        if "ERROR" in u:
            return BusError, "Initialisatie van de K-lijn mislukt (BUS INIT ERROR). Staat het contact aan?"
        return None
    for prefix, cls, msg in _ERRORS:
        if u == prefix or u.startswith(prefix):
            if prefix == "?" and u != "?":
                continue
            return cls, msg.format(line=u)
    return None


def _is_hex_line(u: str) -> bool:
    return bool(_HEX_RE.match(u) or _HEX_SP_RE.match(u) or _SEG_RE.match(u))


def _hex_bytes(s: str) -> bytes:
    s = s.replace(" ", "")
    if len(s) % 2:
        raise ValueError("odd hex")
    return bytes.fromhex(s)


def parse_frame_line(line: str) -> tuple[int, bool, bytes] | None:
    """Parse one headers-on CAN line ("7E8 06 41 0C ..", "7E806410C..", "18 DA F1 10 06 ..", "18DAF11006..").

    11-bit ids are 3 hex digits, 29-bit ids are 4 bytes; without spaces the length parity decides
    (3 + 2n is odd, 8 + 2n is even). Returns (id, extended, data) or None.
    """
    u = line.strip().upper()
    if not u:
        return None
    try:
        if " " in u:
            toks = u.split()
            if len(toks[0]) == 3:
                return int(toks[0], 16), False, bytes(int(t, 16) for t in toks[1:])
            if len(toks) >= 4 and all(len(t) == 2 for t in toks):
                can_id = int("".join(toks[:4]), 16)
                if can_id > 0x1FFFFFFF:
                    return None
                return can_id, True, bytes(int(t, 16) for t in toks[4:])
            if len(toks[0]) == 8:
                can_id = int(toks[0], 16)
                if can_id > 0x1FFFFFFF:
                    return None
                return can_id, True, bytes(int(t, 16) for t in toks[1:])
            return None
        if not _HEX_RE.match(u):
            return None
        if len(u) % 2 == 1 and len(u) >= 3:
            return int(u[:3], 16), False, bytes.fromhex(u[3:])
        if len(u) % 2 == 0 and len(u) >= 8:
            can_id = int(u[:8], 16)
            if can_id > 0x1FFFFFFF:
                return None
            return can_id, True, bytes.fromhex(u[8:])
    except ValueError:
        return None
    return None


def isotp_reassemble(frames: list[tuple[int, bytes]]) -> tuple[list[tuple[int, bytes]], list[str]]:
    """ISO 15765-2 reassembly per sender id. frames = [(id, data incl. PCI)].

    Returns ([(id, payload)] in arrival order, warnings)."""
    out: list[tuple[int, bytes]] = []
    warnings: list[str] = []
    state: dict[int, dict[str, Any]] = {}
    for can_id, data in frames:
        if not data:
            continue
        kind = data[0] >> 4
        if kind == 0:                                 # single frame
            n = data[0] & 0x0F
            body = data[1:1 + n]
            if n == 0 and len(data) > 1:              # CAN FD escape (length in byte 1)
                n = data[1]
                body = data[2:2 + n]
            if n == 0 or len(body) < n:
                warnings.append(f"{can_id:X}: ongeldig enkel frame")
                continue
            out.append((can_id, bytes(body)))
        elif kind == 1:                               # first frame
            if len(data) < 2:
                continue
            need = ((data[0] & 0x0F) << 8) | data[1]
            if need == 0:
                warnings.append(f"{can_id:X}: >4095 bytes niet ondersteund")
                continue
            state[can_id] = {"buf": bytearray(data[2:]), "need": need, "seq": 1}
        elif kind == 2:                               # consecutive frame
            st = state.get(can_id)
            if st is None:
                warnings.append(f"{can_id:X}: vervolgframe zonder begin")
                continue
            seq = data[0] & 0x0F
            if seq != st["seq"]:
                warnings.append(f"{can_id:X}: frame ontbreekt (verwacht {st['seq']}, kreeg {seq})")
                del state[can_id]
                continue
            st["buf"] += data[1:]
            st["seq"] = (seq + 1) & 0x0F
            if len(st["buf"]) >= st["need"]:
                out.append((can_id, bytes(st["buf"][:st["need"]])))
                del state[can_id]
        elif kind == 3:                               # flow control (from us or another tester)
            continue
        else:
            warnings.append(f"{can_id:X}: onbekend PCI {data[0]:02X}")
    for can_id, st in state.items():
        warnings.append(f"{can_id:X}: onvolledig antwoord ({len(st['buf'])}/{st['need']} bytes)")
    return out, warnings


def parse_headers_off(lines: list[str]) -> list[bytes]:
    """CAF1 + H0 format: single lines "41 0C 1A F8", multi-frame "014" + "0: 49 02 01 .." segments."""
    out: list[bytes] = []
    need: int | None = None
    buf = bytearray()
    for u in lines:
        m = _SEG_RE.match(u)
        if m and need is not None:
            buf += _hex_bytes(m.group(2))
            if len(buf) >= need:
                out.append(bytes(buf[:need]))
                need, buf = None, bytearray()
            continue
        s = u.replace(" ", "")
        if len(s) == 3 and _HEX_RE.match(s):
            if need is not None and buf:
                out.append(bytes(buf))
            need, buf = int(s, 16), bytearray()
            continue
        if _HEX_RE.match(s) and len(s) % 2 == 0:
            out.append(bytes.fromhex(s))
    if need is not None and buf:
        out.append(bytes(buf))
    return out


_MODE9_BITMAP_PIDS = {0x00, 0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0, 0xE0}
_MODE9_COUNT_PIDS = {0x01, 0x03, 0x05, 0x07, 0x09}
_MODE9_ITEM_SIZE = {0x02: 17, 0x04: 16, 0x06: 4, 0x08: 2, 0x0A: 20, 0x0B: 2}


def normalise_legacy(messages: list[bytes]) -> list[bytes]:
    """Turn the replies of one non-CAN ECU (J1850 / ISO 9141 / KWP) into the CAN (ISO 15765-4) layout so
    the protocol services stay adapter-agnostic:
      * mode 03/07/0A: 3 DTCs per message, no count byte  -> 43 <count> <dtc pairs without 0000>
      * mode 09: every message carries a sequence byte     -> 49 <pid> [NODI] <data>
    Other modes are already identical. Source: SAE J1979 / ISO 15031-5 message layouts."""
    if not messages:
        return messages
    sid = messages[0][0]
    if sid in (0x43, 0x47, 0x4A) and all(m and m[0] == sid for m in messages):
        pairs = bytearray()
        for m in messages:
            body = m[1:]
            for i in range(0, len(body) - 1, 2):
                if body[i] or body[i + 1]:
                    pairs += body[i:i + 2]
        return [bytes([sid, len(pairs) // 2]) + bytes(pairs)]
    if sid == 0x49 and all(len(m) >= 3 and m[0] == 0x49 for m in messages):
        pid = messages[0][1]
        if any(m[1] != pid for m in messages):
            return messages
        msgs = sorted(messages, key=lambda m: m[2])
        data = b"".join(m[3:] for m in msgs)
        if pid in _MODE9_BITMAP_PIDS or pid in _MODE9_COUNT_PIDS:
            return [bytes([0x49, pid]) + data]
        size = _MODE9_ITEM_SIZE.get(pid)
        if pid == 0x02:
            data = data.lstrip(b"\x00")
        nodi = max(1, len(data) // size) if size else 1
        return [bytes([0x49, pid, nodi]) + data]
    return messages


LEGACY_PROTOCOLS = {1: "J1850", 2: "J1850", 3: "K-lijn", 4: "K-lijn", 5: "K-lijn"}


def legacy_note_nl(proto: int | None) -> str | None:
    """Plain-Dutch limits for a car that does not use CAN (J1850, ISO 9141, KWP2000). None for CAN or unknown.

    What is true for these buses: OBD-II services only (mode 01/02/03/04/07/09), engine/emission ECUs, one request at a
    time, no raw monitoring, no physical addressing of other control units. Not tested on a real car."""
    kind = LEGACY_PROTOCOLS.get(proto or 0)
    if kind is None:
        return None
    return (f"Deze auto praat via een oudere bus ({kind}), niet via CAN. AutoCAN kan hier alleen de standaardvragen "
            "stellen: motorwaarden, foutcodes van de motor, wissen van foutcodes en het chassisnummer als de auto dat kent. "
            "Andere onderdelen (ABS, airbag, ...), meeluisteren op de bus, coderen en scripts die dat nodig hebben "
            "werken hier niet. Het eerste contact kan wel 10 seconden duren. Dit is nog niet op een echte auto uitgeprobeerd.")


def _answers(req: bytes, resp: bytes) -> bool:
    """Does `resp` look like an answer to `req`? Positive: SID + 0x40 (and for OBD modes 01/02/06/09 the PID/MID/infotype
    must be one that was asked for); negative: 7F + the same SID."""
    if not req or not resp:
        return False
    sid = req[0]
    if resp[0] == 0x7F:
        return len(resp) >= 2 and resp[1] == sid
    if resp[0] != (sid + 0x40) & 0xFF:
        return False
    if sid in (0x01, 0x02, 0x06, 0x09) and len(req) >= 2:
        return len(resp) >= 2 and resp[1] in req[1:]
    return True


def _st_value(timeout: float) -> int:
    """AT ST argument: units of 4 ms, 1..255 (ELM327DS 'ST hh')."""
    return max(1, min(255, math.ceil(timeout * 1000 / 4)))


@register
class Elm327Adapter(Adapter):
    kind = "elm327"

    def __init__(self, address: str, options: dict | None = None, transport: Transport | None = None):
        super().__init__(address, options)
        self._t: Transport | None = transport
        self._injected_transport = transport is not None
        self._lock = asyncio.Lock()
        self._rx = bytearray()
        self._connected = False
        self._closing = False
        self._dirty = False                 # True while a command is in flight / stream may be out of sync
        self._in_resync = False
        # chip facts
        self._banner = ""
        self._version: tuple[int, int] | None = None
        self._effective_version: tuple[int, int] | None = None
        self._clone = False
        self._is_stn = False
        self._stn_chip = ""
        self._stn_device = ""
        self._device_desc = ""
        self._stma_ok = True
        self._aux: set[int] = set()          # the STN buses this adapter has
        self._spaces = False
        self._headers = True
        # vehicle protocol / bus state
        self._proto: int | None = None       # ELM digit (1..12); STN MS-CAN handled via _active_bus
        self._proto_text: str | None = None
        self._proto_cmd = "ATSP0"            # command that (re)selects the configured protocol
        self._user_b_ext = False             # protocol B configured for 29-bit tx
        # id width (29-bit?) of the car's own bus, remembered before the first temporary 11<->29 switch; requests
        # without an explicit width (OBD, live, DTC) always return to it. None = never switched.
        self._native_ext: bool | None = None
        self._user_b_bitrate: int | None = None
        self._active_bus = 0
        self._aux_ext = False
        self._aux_raw = False
        self._aux_bitrate = {b: rate for b, (_name, rate, _p) in _STN_BUS.items()}
        self._listen_only = {0: True, 1: True, 2: True}
        # caches of adapter state, so repeated requests to one ECU do not resend AT commands
        self._cache: dict[str, Any] = {}
        self._cea: int | None = None         # address byte the chip inserts; not in _cache: only a chip reset switches it off
        # monitor
        self._mon_spec: tuple[FrameCallback, int, list[tuple[int, int]] | None] | None = None
        self._mon_task: asyncio.Task | None = None
        self._mon_halting = False
        self._mon_status = ""
        self._mon_hw_filter = False
        self.monitor_dropped = 0             # BUFFER FULL events since start_monitor (frames were lost)
        self.monitor_rx_errors = 0
        self.monitor_error: str | None = None
        self.battery: float | None = None

    # =========================================================================================
    # lifecycle
    # =========================================================================================
    @property
    def connected(self) -> bool:
        return self._connected and self._t is not None and self._t.is_open

    @property
    def monitoring(self) -> bool:
        return self._mon_spec is not None

    def _make_transport(self) -> Transport:
        if self._injected_transport and self._t is not None:
            return self._t
        kind = self.options.get("transport") or guess_transport(self.address)
        return make_transport(kind, self.address, self.options)

    async def connect(self) -> AdapterInfo:
        if self.connected and self.info is not None:
            return self.info
        self._reset_lost()
        self._closing = False
        self._rx.clear()
        self._cache.clear()
        self._dirty = False
        self._mon_spec = None
        self._mon_task = None
        self._active_bus = 0
        self._native_ext = None
        t = self._make_transport()
        self._t = t
        t.on_lost = self._on_transport_lost
        try:
            await t.open()
        except asyncio.CancelledError:
            await asyncio.shield(self._close_transport())    # Disconnect cancelled us mid-open
            raise
        try:
            info = await wait_for(self._initialise(), float(self.options.get("init_timeout", 90.0)),
                                  "adapter initialiseren")
        except AdapterError:
            await self._close_transport()
            raise
        except asyncio.CancelledError:
            await self._close_transport()
            raise
        except Exception as e:  # noqa: BLE001 - unexpected bug: log and turn into a Dutch error
            log.exception("ELM327 initialisation crashed")
            await self._close_transport()
            raise AdapterError(_t("Initialiseren van de adapter mislukt: {e}", e=e)) from e
        self._connected = True
        self.info = info
        log.info("verbonden: %s via %s (%s)", info.name, t.description, info.protocol or "geen protocol")
        return info

    async def close(self) -> None:
        self._closing = True
        task = self._mon_task
        if task is not None and not task.done() and self._t is not None and self._t.is_open:
            self._mon_halting = True
            try:
                await self._t.write(b" ")
                await asyncio.wait_for(asyncio.shield(task), 1.5)
            except (asyncio.TimeoutError, AdapterError):
                log.debug("monitor did not stop cleanly on close")
            except Exception:  # noqa: BLE001 - close must not raise
                log.debug("monitor stop on close failed", exc_info=True)
        await self._cancel_monitor_task()
        self._mon_spec = None
        await self._close_transport()
        self._connected = False

    async def _close_transport(self) -> None:
        t = self._t
        if t is None:
            return
        t.on_lost = None
        try:
            await asyncio.wait_for(t.close(), 5.0)
        except Exception:  # noqa: BLE001 - closing must never raise
            log.warning("transport sloot niet netjes", exc_info=True)

    def _on_transport_lost(self, reason: str) -> None:
        if self._closing:
            return
        if not self._connected:
            log.info("verbinding weg tijdens het verbinden: %s", reason)   # connect() raises instead
            return
        self._connected = False
        task = self._mon_task
        if task is not None and not task.done():
            task.cancel()
        self._lost(reason)

    async def _cancel_monitor_task(self) -> None:
        task, self._mon_task = self._mon_task, None
        if task is None:
            return
        if not task.done():
            task.cancel()
        try:
            await asyncio.wait_for(task, 2.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception:  # noqa: BLE001
            log.debug("monitor task ended with error", exc_info=True)

    # =========================================================================================
    # low-level I/O
    # =========================================================================================
    async def _write(self, text: str | bytes) -> None:
        if self._t is None:
            raise NotConnected(_t("Geen adapter verbonden."))
        data = text.encode("ascii") if isinstance(text, str) else text
        await self._t.write(data)

    async def _read_prompt(self, idle: float, cap: float, pending_aware: bool = False) -> str:
        """Read until '>' (prompt). `idle` = max silence, `cap` = absolute limit."""
        assert self._t is not None
        loop = asyncio.get_running_loop()
        start = last = loop.time()
        idle_cur = idle
        while True:
            i = self._rx.find(b">")
            if i >= 0:
                raw = bytes(self._rx[:i])
                del self._rx[:i + 1]
                return raw.decode("ascii", "replace")
            now = loop.time()
            if now - start >= cap or now - last >= idle_cur:
                raise AdapterTimeout(_t("Adapter gaf geen prompt binnen {v} s.", v=format(now - start, ".1f")))
            wait = min(0.25, cap - (now - start), idle_cur - (now - last))
            chunk = await self._t.read(4096, timeout=max(0.01, wait))
            if not chunk:
                continue
            chunk = chunk.replace(b"\x00", b"")
            self._rx += chunk
            last = loop.time()
            if len(self._rx) > 65536:
                self._rx.clear()
                raise _Garbled("Te veel onverwachte data van de adapter.")
            if pending_aware:
                up = bytes(self._rx).upper()
                if b"SEARCHING" in up or b"BUS INIT" in up:
                    idle_cur = max(idle_cur, 20.0)
                if _PENDING_RE.search(up):
                    idle_cur = max(idle_cur, _P2_STAR + 1.0)

    async def _exchange(self, cmd: str, idle: float = 1.5, cap: float | None = None,
                        pending_aware: bool = False) -> list[str]:
        """Send one command, return the reply lines (echo removed). Resyncs first if the stream is dirty."""
        if self._dirty and not self._in_resync:
            await self._resync("vorige opdracht niet afgerond")
        if self._rx:
            log.debug("stale input dropped: %r", bytes(self._rx[:80]))
            self._rx.clear()
        self._dirty = True
        await self._write(cmd + "\r")
        raw = await self._read_prompt(idle, cap if cap is not None else idle + 5.0, pending_aware)
        self._dirty = False
        lines = [ln.strip() for ln in raw.replace("\n", "\r").split("\r")]
        lines = [ln for ln in lines if ln]
        if lines and _norm(lines[0]) == _norm(cmd):
            lines = lines[1:]
        log.debug("%s -> %s", cmd, lines)
        return lines

    async def _at(self, cmd: str, timeout: float = 1.0, optional: bool = False) -> list[str] | None:
        """AT/ST command. '?' -> None when optional, else AdapterError."""
        lines = await self._exchange(cmd, idle=timeout)
        if any(ln == "?" for ln in lines):
            if optional:
                log.debug("adapter kent %s niet", cmd)
                return None
            raise Unsupported(_t("De adapter kent de opdracht {cmd} niet.", cmd=cmd))
        for ln in lines:
            u = ln.upper()
            if u in ("LV RESET",) or u.startswith("ERR94"):
                raise _ChipReset(_match_error(u)[1])  # type: ignore[index]
        return lines

    async def _at_retry(self, cmd: str, timeout: float = 1.0, optional: bool = False) -> list[str] | None:
        try:
            return await self._at(cmd, timeout, optional)
        except (AdapterTimeout, _Garbled):
            await self._resync(f"geen antwoord op {cmd}")
            return await self._at(cmd, timeout, optional)

    async def _drain_quiet(self, quiet: float, cap: float) -> bytes:
        assert self._t is not None
        loop = asyncio.get_running_loop()
        start = last = loop.time()
        got = bytearray(self._rx)
        self._rx.clear()
        while loop.time() - start < cap and loop.time() - last < quiet:
            chunk = await self._t.read(4096, timeout=quiet / 2)
            if chunk:
                got += chunk
                last = loop.time()
        return bytes(got)

    async def _resync(self, reason: str) -> None:
        """Bring the chip back to a clean prompt. The core of stability.

        1. send a single space: interrupts a busy chip (the char is discarded), ignored by an idle one;
        2. drain until quiet; 3. ATE0 must answer OK at a prompt; else 4. ATWS / ATZ and re-apply settings."""
        if self._t is None or not self._t.is_open:
            raise NotConnected(_t("Verbinding met de adapter is verbroken."))
        log.warning("hersynchroniseren met de adapter (%s)", reason)
        self._in_resync = True
        try:
            reset_seen = False
            for _attempt in range(2):
                self._rx.clear()
                self._t.flush_input()
                await self._write(b" ")
                junk = await self._drain_quiet(0.35, 2.5)
                up = junk.upper()
                if b"LV RESET" in up or b"ELM327" in up or b"ERR94" in up:
                    reset_seen = True
                try:
                    lines = await self._exchange("ATE0", idle=1.2, cap=2.5)
                except (AdapterTimeout, _Garbled):
                    continue
                if any(ln.upper().endswith("OK") for ln in lines):
                    self._cache.clear()
                    if reset_seen:
                        await self._apply_settings(after_reset=True)
                    return
            for cmd, t in (("ATWS", 3.0), ("ATZ", 4.0)):
                self._rx.clear()
                self._t.flush_input()
                try:
                    await self._exchange(cmd, idle=t, cap=t + 1.0)
                    await self._apply_settings(after_reset=True)
                    return
                except (AdapterTimeout, _Garbled):
                    continue
        finally:
            self._in_resync = False
        self._dirty = True
        reason_nl = "De adapter antwoordt niet meer."
        if self._connected:                  # during connect() the caller gets the exception instead
            self._connected = False
            self._lost(reason_nl)
        raise NotConnected(reason_nl + " Haal hem uit de OBD-poort en probeer opnieuw.")

    # =========================================================================================
    # initialisation
    # =========================================================================================
    async def _initialise(self) -> AdapterInfo:
        t = self._t
        assert t is not None
        if getattr(t, "supports_baud", False):
            await self._probe_baud()
        else:
            await self._wake()
        await self._reset_chip()
        await self._apply_settings(after_reset=True)
        await self._identify()
        proto = str(self.options.get("protocol", "auto") or "auto").strip().upper()
        if proto in ("AUTO", "0", "A"):
            self._proto_cmd = "ATSP0"
        else:
            proto = proto.lstrip("A") or "0"
            self._proto_cmd = f"ATTP{proto}"
        await self._at_retry(self._proto_cmd)
        self._proto = None
        if self.options.get("search", True):
            await self._detect_protocol()
        await self._read_battery()
        return self._build_info()

    async def _probe_baud(self) -> None:
        t = self._t
        assert t is not None
        opt = self.options.get("baud", "auto")
        bauds: list[int] = []
        if opt not in (None, "", "auto"):
            bauds.append(int(opt))
        bauds += [b for b in AUTO_BAUDS if b not in bauds]
        for baud in bauds:
            try:
                await t.set_baud(baud)  # type: ignore[attr-defined]
            except AdapterError as e:
                log.debug("baud %d niet mogelijk: %s", baud, e)
                continue
            for _ in range(2):
                self._rx.clear()
                t.flush_input()
                # A space first: stops a chip that is still busy (e.g. left in ATMA), harmless otherwise.
                await self._write(b" ATI\r")
                got = await self._drain_until(b">", 0.9)
                if b">" in got and all(b < 0x80 for b in got) and re.search(rb"ELM|STN|OBD|\?|OK", got.upper()):
                    log.info("adapter antwoordt op %d baud", baud)
                    self._rx.clear()
                    return
                if not got:
                    break               # silence: a second try at this baud will not help
            log.debug("geen geldig antwoord op %d baud", baud)
        raise AdapterError(_t("Geen ELM327-antwoord op {address}. Is het de juiste poort en zit de adapter in de OBD-poort?", address=self.address))

    async def _drain_until(self, token: bytes, timeout: float) -> bytes:
        assert self._t is not None
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        got = bytearray()
        while token not in got:
            rem = end - loop.time()
            if rem <= 0:
                break
            chunk = await self._t.read(4096, timeout=rem)
            if chunk:
                got += chunk.replace(b"\x00", b"")
        # keep anything after the token for the next reader
        i = got.find(token)
        if i >= 0:
            self._rx += got[i + len(token):]
            return bytes(got[:i + len(token)])
        return bytes(got)

    async def _wake(self) -> None:
        """BLE/TCP: make sure something answers before we reset it."""
        for _ in range(3):
            self._rx.clear()
            assert self._t is not None
            self._t.flush_input()
            await self._write(b" ATI\r")
            got = await self._drain_until(b">", 2.0)
            if b">" in got:
                self._rx.clear()
                return
        raise AdapterTimeout(_t("De adapter op {address} antwoordt niet. Zit hij in de OBD-poort en staat hij aan?", address=self.address))

    async def _reset_chip(self) -> None:
        mode = str(self.options.get("reset", "z")).lower()
        if mode == "none":
            return
        cmds = [("ATZ", 2.5), ("ATWS", 2.0)] if mode == "z" else [("ATWS", 2.0), ("ATZ", 2.5)]
        latency = 1.0 if self._t is not None and self._t.kind in ("ble", "tcp") else 0.3
        for cmd, t in cmds:
            try:
                lines = await self._exchange(cmd, idle=t + latency, cap=t + latency + 1.0)
                banner = next((ln for ln in lines if "ELM" in ln.upper() or "STN" in ln.upper()
                               or _VERSION_RE.search(ln)), "")
                if banner:
                    self._banner = banner
                # Some clones and BLE bridges print the banner + prompt a second time a moment later (reboot after a
                # voltage dip, or the bridge repeating its greeting). Left in the pipe it would be taken for the answer
                # to the next command, and then every later reply belongs to the previous command. Wait until quiet.
                await self._drain_quiet(0.6 if latency > 0.5 else 0.3, 3.0)
                return
            except (AdapterTimeout, _Garbled) as e:
                log.warning("%s gaf geen antwoord (%s)", cmd, e)
                try:
                    await self._resync(f"{cmd} mislukt")
                except NotConnected:
                    raise
        raise AdapterTimeout(_t("De adapter reageert niet op een reset (ATZ/ATWS)."))

    async def _apply_settings(self, after_reset: bool) -> None:
        """Echo off, linefeeds off, spaces off, headers on, adaptive timing, DLC off, CAN formatting on."""
        self._cache.clear()
        spaces = bool(self.options.get("spaces", False))
        adaptive = int(self.options.get("adaptive_timing", 1))
        required = {"ATE0", "ATH1"}
        for cmd in ("ATE0", "ATL0", "ATS1" if spaces else "ATS0", "ATH1", f"ATAT{adaptive}", "ATD0", "ATCAF1"):
            res = await self._at(cmd, timeout=1.5, optional=cmd not in required)
            if res is None and cmd == "ATS0":
                self._spaces = True
            elif cmd.startswith("ATS"):
                self._spaces = spaces
        self._headers = True
        if after_reset:
            self._cea = None
            self._active_bus = 0
            if self._proto_cmd != "ATSP0" or self._proto is not None:
                # restore the protocol selection (a reset falls back to the EEPROM default)
                if self._proto_cmd != "ATSP0":
                    await self._at(self._proto_cmd, optional=True)
                else:
                    self._proto = None

    async def _identify(self) -> None:
        ati = await self._at_retry("ATI", optional=True) or []
        banner = next((ln for ln in ati if ln.upper() != "OK"), "") or self._banner
        self._banner = banner
        m = _VERSION_RE.search(banner)
        self._version = (int(m.group(1)), int(m.group(2))) if m else None
        desc = await self._at_retry("AT@1", optional=True) or []
        self._device_desc = " ".join(ln for ln in desc if ln.upper() != "OK")
        sti = await self._at_retry("STI", optional=True)
        if sti:
            text = " ".join(ln for ln in sti if ln.upper() != "OK")
            if "STN" in text.upper():
                self._is_stn = True
                self._stn_chip = text
                stdi = await self._at_retry("STDI", optional=True) or []
                self._stn_device = " ".join(ln for ln in stdi if ln.upper() != "OK")
        self._effective_version = self._version
        if not self._is_stn and self._version is not None:
            await self._detect_clone()
        up_chip = self._stn_chip.upper()
        up_dev = self._stn_device.upper()
        self._aux.clear()
        for bus, option, chips, devices in ((1, "ms_can", _MS_CAN_CHIPS, _MS_CAN_DEVICES), (2, "sw_can", _SW_CAN_CHIPS, _SW_CAN_DEVICES)):
            if self.options.get(option) or (self._is_stn and (any(c in up_chip for c in chips) or any(d in up_dev for d in devices))):
                self._aux.add(bus)

    async def _detect_clone(self) -> None:
        """Honest version: Elm Electronics never made v1.5; AMC exists from v2.0, IGN from v1.4 (ELM327DS
        version history). A chip that claims a version but lacks its commands is a clone."""
        v = self._version
        assert v is not None
        if v == (1, 5):
            self._clone = True
            self._effective_version = (1, 4)
        if v >= (2, 0):
            if await self._at_retry("ATAMC", optional=True) is None:
                self._clone = True
                self._effective_version = (1, 4)
        if self._effective_version and self._effective_version >= (1, 4):
            if await self._at_retry("ATIGN", optional=True) is None:
                self._clone = True
                self._effective_version = (1, 3)

    async def _detect_protocol(self) -> bool:
        """Force the protocol search with 01 00 and read back ATDPN/ATDP. Never raises on 'no car'."""
        self._cache.pop("hdr", None)
        try:
            lines = await self._exchange("0100", idle=6.0, cap=45.0, pending_aware=True)
        except (AdapterTimeout, _Garbled) as e:
            log.warning("protocolzoektocht liep vast: %s", e)
            await self._resync("protocolzoektocht")
            lines = []
        ok = any(_is_hex_line(ln.upper()) for ln in lines)
        if not ok:
            log.info("geen voertuig gevonden bij 0100: %s", lines)
            self._proto = None
            self._proto_text = None
            self._refresh_info()
            return False
        await self._read_protocol()
        return self._proto is not None

    async def _read_protocol(self) -> None:
        dpn = await self._at_retry("ATDPN", optional=True) or []
        num = None
        for ln in dpn:
            s = ln.strip().upper()
            # ATDPN prints the protocol number, with a leading 'A' when it was found by the automatic search
            # (ELM327DS: "A6" = automatic, ISO 15765-4 11/500). A lone "A" is protocol 10 (SAE J1939), "AA" is J1939
            # found automatically; stripping every 'A' would make J1939 unreadable.
            if len(s) == 2 and s[0] == "A":
                s = s[1]
            if len(s) == 1 and s in "0123456789ABC":
                num = int(s, 16)
        self._proto = num if num else None
        self._native_ext = None            # fresh detection: this is the car's own width
        dp = await self._at_retry("ATDP", optional=True) or []
        text = next((ln for ln in dp if ln.upper() != "OK"), None)
        if text and text.upper().startswith("AUTO, "):
            text = text[6:]
        self._proto_text = (PROTOCOL_NAMES.get(self._proto) if self._proto and self._proto < 11 else text) or text
        self._refresh_info()

    async def _read_battery(self) -> float | None:
        try:
            lines = await self._at_retry("ATRV", timeout=1.5, optional=True) or []
        except AdapterError as e:
            log.info("ATRV mislukt: %s", e)
            return None
        for ln in lines:
            m = re.search(r"(\d{1,2}(?:\.\d+)?)\s*V?", ln)
            if m:
                self.battery = float(m.group(1))
                return self.battery
        return None

    # ---- info ------------------------------------------------------------------------------
    def _proto_ext(self) -> bool:
        if self._active_bus:
            return self._aux_ext
        if self._proto == 11:
            return self._user_b_ext
        return self._proto in (7, 9, 10)

    def _is_can(self) -> bool:
        return self._active_bus != 0 or self._proto in CAN_PROTOCOLS

    def _chip_label(self) -> str:
        if self._is_stn:
            chip = self._stn_chip
            return f"{self._stn_device} — {chip}" if self._stn_device else chip
        v = self._banner or "ELM327"
        label = v
        name_src = f"{self._device_desc} {self.address} {self.options.get('name', '')}".lower()
        if "vlink" in name_src or "vgate" in name_src:
            label = f"vLinker — {v}"
        if self._clone:
            label += " (kloon)"
        return label

    def _transport_name(self) -> str:
        t = self._t
        if t is None:
            return "serial"
        if t.kind == "serial":
            return "bluetooth" if _looks_bluetooth(t.address) else "serial"
        return t.kind

    def _build_info(self) -> AdapterInfo:
        extra: dict[str, Any] = {"banner": self._banner, "device": self._device_desc or None,
                                 "chip": "STN" if self._is_stn else "ELM327",
                                 "transport_detail": self._t.description if self._t else None}
        if self._is_stn:
            extra["stn"] = self._stn_chip
            extra["stn_device"] = self._stn_device or None
        if self._clone:
            ev = self._effective_version
            extra["clone"] = True
            extra["clone_note"] = (f"Meldt '{self._banner}', maar kent niet alle opdrachten van die versie: "
                                   f"waarschijnlijk een kloon (gedraagt zich als v{ev[0]}.{ev[1]})." if ev else
                                   "Waarschijnlijk een kloon.")
        if self.battery is not None:
            extra["battery_v"] = self.battery
        info = AdapterInfo(kind=self.kind, name=self._chip_label(), transport=self._transport_name(),
                           address=self.address, firmware=self._stn_chip or self._banner or None,
                           protocol=self._proto_text, extra=extra)
        self.info = info
        self._refresh_info()
        return info

    def _refresh_info(self) -> None:
        info = self.info
        if info is None:
            return
        caps = {Capability.DIAG, Capability.EXCLUSIVE_MONITOR}
        if self.battery is not None:
            caps.add(Capability.BATTERY)
        is_can = self._proto in CAN_PROTOCOLS
        if is_can or self._proto is None:
            caps.add(Capability.SNIFF)
        if is_can:
            caps.add(Capability.SEND)
        ev = self._effective_version or (1, 0)
        if self._is_stn or ev >= (1, 4):
            caps.add(Capability.SET_BITRATE)
        if self._aux:
            caps.add(Capability.MULTI_BUS)
        info.capabilities = caps
        info.protocol = self._proto_text
        note = legacy_note_nl(self._proto)
        if note:
            info.extra["bus_kind"] = LEGACY_PROTOCOLS[self._proto]
            info.extra["limits_nl"] = note
        else:
            info.extra.pop("bus_kind", None)
            info.extra.pop("limits_nl", None)
        b0 = _PROTO_BITRATE.get(self._proto) if self._proto else None
        if self._proto == 11:
            b0 = self._user_b_bitrate
        buses = [BusInfo(0, "OBD 6/14 (HS-CAN)", b0, listen_only=self._listen_only[0])]
        buses += [BusInfo(b, _STN_BUS[b][0], self._aux_bitrate[b], listen_only=self._listen_only[b]) for b in sorted(self._aux)]
        info.buses = buses

    # =========================================================================================
    # diagnostics
    # =========================================================================================
    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        self._require(Capability.DIAG)
        if not req.payload:
            raise AdapterError(_t("Leeg diagnoseverzoek."))
        req = self._addressed(req)
        # No listen-only check here on purpose: on an ELM327 `_listen_only` only decides whether the raw MONITOR
        # acknowledges frames (ATCSM). Both buses start with it True, and diagnostic requests on the OBD bus are
        # the adapter's core function (an ELM always transmits them); refusing them would make OBD reading
        # impossible. Raw frames are different: send_frame() does honour it.
        async with self._lock:
            resume = await self._suspend_monitor()
            try:
                cap = 60.0 if self._proto is None else max(15.0, req.timeout * 4 + 2 * _P2_STAR + 5.0)
                return await wait_for(self._request_locked(req), cap, "diagnoseverzoek")
            except _ChipReset as e:
                log.warning("adapter herstartte zichzelf: %s", e)
                await self._apply_settings(after_reset=True)
                raise AdapterError(str(e)) from None
            finally:
                await self._monitor_resume(resume)

    async def _request_locked(self, req: DiagRequest) -> list[DiagResponse]:
        """One retry after a resync when the stream got garbled or the chip stopped prompting."""
        for attempt in (0, 1):
            try:
                return await self._request_once(req)
            except _PendingTimeout:
                raise
            except (_Garbled, AdapterTimeout) as e:
                unreliable = AdapterTimeout(_t("De adapter antwoordt niet meer betrouwbaar. Controleer de verbinding."))
                if attempt:
                    raise unreliable from e
                await self._resync(str(e))
                self._cache.clear()
                if self._active_bus:
                    await self._apply_stn()
                if not _repeatable(bytes(req.payload)):
                    raise unreliable from e      # a write/security/routine service must never be sent twice
        raise AssertionError("unreachable")

    async def _request_once(self, req: DiagRequest) -> list[DiagResponse]:
        await self._select_bus(req.bus, raw=False, ext=req.extended)
        if self._proto is None and req.bus == 0:
            if not await self._detect_protocol():
                raise NoData(_t("Geen voertuig gevonden. Staat het contact aan en zit de adapter goed in de OBD-poort?"))
        is_can = self._is_can()
        payload = bytes(req.payload)
        if is_can:
            if req.extended is None:
                ext = self._native_ext if self._native_ext is not None and req.bus == 0 else self._proto_ext()
            else:
                ext = bool(req.extended)
            if ext != self._proto_ext():
                await self._switch_id_width(ext)
            if req.address_ext is not None and len(payload) > 6:
                raise Unsupported(_t("Verzoek te lang: naar deze module gaan via een ELM327 hoogstens 6 bytes."))
            if len(payload) > 7 and not self._is_stn:
                raise Unsupported(_t("Deze ELM327 kan geen verzoek langer dan 7 bytes sturen."))
            if len(payload) > 7 and not self._cache.get("tx_seg"):
                # An STN chip only builds ISO-TP first/consecutive frames after this command; it is off after a reset.
                if await self._at("STCSEGT1", optional=True) is None:
                    raise Unsupported(_t("Deze adapter kan geen verzoek langer dan 7 bytes sturen."))
                self._cache["tx_seg"] = True
            functional = req.tx_id is None
            tx = (OBD_FUNCTIONAL_29 if ext else OBD_FUNCTIONAL_11) if functional else int(req.tx_id)  # type: ignore[arg-type]
            rx = None if functional else (req.rx_id if req.rx_id is not None else physical_response_id(tx, ext))
            reply = None if req.address_ext is None else ext_reply_byte(tx, req.address_ext)
            await self._set_can_addressing(tx, rx, ext, req.address_ext, reply)
        else:
            if req.tx_id is not None and not (self.kline and 0 <= req.tx_id <= 0xFF):
                raise Unsupported(_t("Fysieke adressering werkt alleen op CAN-auto's; deze auto gebruikt {v}.", v=self._proto_text or 'een ouder protocol'))
            if len(payload) > 7:
                raise Unsupported(_t("Verzoek te lang voor dit protocol (max. 7 bytes)."))
            if req.tx_id is not None:
                await self._set_kline_module(req.tx_id)
            else:
                await self._set_legacy_header()
            ext, rx, reply = False, None, None
        await self._set_timeout(req.timeout)
        cmd = payload.hex().upper()
        if self._spaces:
            cmd = " ".join(f"{b:02X}" for b in payload)

        loop = asyncio.get_running_loop()
        start = loop.time()
        pending_deadline = start
        finals: list[DiagResponse] = []
        while True:
            lines = await self._exchange(cmd, idle=max(req.timeout, 0.2) + 1.5,
                                         cap=max(req.timeout, 0.2) * 3 + 2 * _P2_STAR + 10.0,
                                         pending_aware=True)
            msgs, pending = self._parse_reply(lines, is_can, rx, reply)
            kept = [m for m in msgs if _answers(payload, m.payload)]
            if len(kept) != len(msgs):
                # An ELM327 does not echo which request an answer belongs to. After a late reply or a resync an old
                # answer can end up here; passing it on would show the value of ANOTHER request.
                log.warning("antwoord hoort niet bij de vraag %s: %s", payload.hex(), [m.payload.hex() for m in msgs
                                                                                      if m not in kept])
                if not kept and not pending:
                    raise _Garbled("Het antwoord hoort niet bij de vraag (te laat aangekomen antwoord).")
            msgs = kept
            now = loop.time()
            finals += msgs
            if pending:
                pending_deadline = now + _P2_STAR
            answered = {r.rx_id for r in finals}
            waiting = {p for p in pending if p not in answered}
            if not waiting:
                break
            if _repeatable(payload) and now < pending_deadline and now - start < 3 * _P2_STAR:
                log.info("ECU %s meldt 'even geduld' (0x78); verzoek opnieuw", ",".join(
                    f"{p:X}" if p is not None else "?" for p in waiting))
                await asyncio.sleep(0.1)
                continue
            if finals:
                log.warning("geen eindantwoord van %s na 0x78; andere antwoorden worden teruggegeven", waiting)
                break
            ids = ", ".join(f"{p:X}" if p is not None else "?" for p in waiting)
            raise _PendingTimeout(f"ECU {ids} vroeg om geduld (0x78) maar gaf geen eindantwoord binnen "
                                 f"{_P2_STAR:.0f} s.")
        if not finals:
            raise NoData(_t("Geen antwoord van de auto."))
        # group by responder, keep arrival order inside a group
        order: dict[int | None, int] = {}
        for r in finals:
            order.setdefault(r.rx_id, len(order))
        return sorted(finals, key=lambda r: order[r.rx_id])

    async def loose(self, tx: int, data: bytes, rx: int, bus: int = 0, timeout: float = 0.5) -> list[bytes]:
        """One diagnostic question on an 11-bit id, and the loose messages (no ISO-TP) that come back on `rx` until it stays quiet.
        For reading GMLAN fault codes (protocols/gmlan.py); nothing else may be asked this way."""
        if bytes(data[:3]) != b"\x03\xa9\x81" or len(data) != 8:
            raise Blocked(_t("AutoCAN verstuurt dit niet: alleen foutcodes opvragen mag op deze manier."))
        self._require(Capability.DIAG)
        async with self._lock:
            resume = await self._suspend_monitor()
            try:
                return await wait_for(self._loose_locked(tx, data, rx, bus, timeout), 20.0, "foutcodes opvragen")
            finally:
                await self._monitor_resume(resume)

    async def _loose_locked(self, tx: int, data: bytes, rx: int, bus: int, timeout: float) -> list[bytes]:
        await self._select_bus(bus, raw=False, ext=False)
        if not self._is_can():
            raise Unsupported(_t("Zenden kan alleen op een CAN-bus."))
        if self._proto_ext():
            await self._switch_id_width(False)
        await self._set_can_addressing(tx, rx, False, None, None)
        await self._set_timeout(timeout)
        try:
            await self._at("ATCAF0")
            self._cache["caf"] = False
            lines = await self._exchange(data.hex().upper(), idle=timeout + 1.5, cap=15.0)
        finally:
            if self.connected:
                await self._at_retry("ATCAF1", optional=True)
                self._cache["caf"] = True
        frames = (parse_frame_line(ln.strip().upper()) for ln in lines)
        return [f[2] for f in frames if f is not None and f[0] == rx]

    def _parse_reply(self, lines: list[str], is_can: bool, want_rx: int | None, address: int | None = None
                     ) -> tuple[list[DiagResponse], set[int | None]]:
        data_lines: list[str] = []
        errors: list[tuple[type[AdapterError], str]] = []
        unknown: list[str] = []
        for ln in lines:
            u = ln.strip().upper()
            if not u:
                continue
            if u.endswith("<DATA ERROR") or u.endswith("<RX ERROR"):
                log.info("beschadigde regel genegeerd: %s", u)
                continue
            if _is_hex_line(u):
                data_lines.append(u)
                continue
            if u.startswith(_IGNORED_LINES) and not u.startswith("BUS INIT"):
                if "ALERT" in u:
                    log.info("adapter meldt %s", u)
                continue
            err = _match_error(u)
            if err is not None:
                if u == "LV RESET" or u.startswith("ERR94"):
                    raise _ChipReset(err[1])
                if u == "STOPPED":
                    raise _Garbled("Adapter werd onverwacht onderbroken.")
                errors.append(err)
                continue
            if u.startswith("BUS INIT"):
                continue
            unknown.append(u)
        if not data_lines:
            if errors:
                # most specific error first: bus errors beat NO DATA
                errors.sort(key=lambda e: 0 if e[0] is BusError else 1)
                cls, msg = errors[0]
                raise cls(msg)
            if unknown:
                raise _Garbled(f"Onverwacht antwoord van de adapter: {unknown[0][:40]}")
            raise NoData(_t("Geen antwoord van de auto."))
        if errors:
            log.info("antwoord met fouten: %s", [m for _, m in errors])
        ts = time.time()
        pending: set[int | None] = set()
        out: list[DiagResponse] = []
        if is_can:
            msgs = self._parse_can_lines(data_lines, address)
            for rid, payload in msgs:
                if want_rx is not None and rid is not None and rid != want_rx:
                    log.debug("antwoord van %X genegeerd (verwacht %X)", rid, want_rx)
                    continue
                if len(payload) >= 3 and payload[0] == 0x7F and payload[2] == 0x78:
                    pending.add(rid)
                    continue
                out.append(DiagResponse(rx_id=rid, payload=payload, ts=ts))
        else:
            for rid, payload in self._parse_legacy_lines(data_lines):
                if len(payload) >= 3 and payload[0] == 0x7F and payload[2] == 0x78:
                    pending.add(rid)
                    continue
                out.append(DiagResponse(rx_id=rid, payload=payload, ts=ts))
        if not out and not pending:
            raise NoData(_t("Geen bruikbaar antwoord van de auto."))
        return out, pending

    def _parse_can_lines(self, data_lines: list[str], address: int | None = None) -> list[tuple[int | None, bytes]]:
        frames: list[tuple[int, bytes]] = []
        bad = 0
        if self._headers:
            for u in data_lines:
                f = parse_frame_line(u)
                if f is None or not f[2]:
                    bad += 1
                    continue
                if address is None:
                    frames.append((f[0], f[2]))
                elif f[2][0] == address and len(f[2]) > 1:
                    frames.append((f[0], f[2][1:]))
        if frames:
            msgs, warnings = isotp_reassemble(frames)
            for w in warnings:
                log.warning("ISO-TP: %s", w)
            if msgs or not bad:
                return [(i, p) for i, p in msgs]
        # Headers-off layout (a clone that ignored ATH1, or headers disabled)
        try:
            return [(None, p) for p in parse_headers_off(data_lines)]
        except ValueError as e:
            raise _Garbled(f"Onleesbaar antwoord: {e}") from e

    def _parse_legacy_lines(self, data_lines: list[str]) -> list[tuple[int | None, bytes]]:
        """J1850 / ISO 9141 / KWP with headers: 3 header bytes (prio/format, target, source) + data + checksum."""
        per: dict[int | None, list[bytes]] = {}
        for u in data_lines:
            try:
                b = _hex_bytes(u)
            except ValueError:
                continue
            if self._headers and len(b) >= 5:
                hdr_len = 3
                if self._proto in (4, 5) and (b[0] & 0x3F) == 0 and len(b) >= 6:
                    hdr_len = 4                         # KWP: separate length byte
                per.setdefault(b[2], []).append(b[hdr_len:-1])
            else:
                per.setdefault(None, []).append(b)
        out: list[tuple[int | None, bytes]] = []
        for rid, msgs in per.items():
            for p in normalise_legacy(msgs):
                out.append((rid, p))
        return out

    # ---- adapter state helpers (cached) -----------------------------------------------------
    async def _set_timeout(self, timeout: float) -> None:
        st = _st_value(timeout)
        if self._cache.get("st") != st:
            await self._at(f"ATST{st:02X}", optional=True)
            self._cache["st"] = st

    async def _set_address_byte(self, address: int | None, reply: int | None) -> None:
        if self._cea == address:
            return
        if address is None:
            await self._at("ATCEA", optional=True)
        else:
            if await self._at(f"ATCEA{address:02X}", optional=True) is None:
                raise Unsupported(_t("Deze adapter kan geen modules aanspreken die een adres voor elk bericht zetten. Een CAN-adapter kan dat wel."))
            if await self._at(f"ATCER{reply:02X}", optional=True) is None:
                await self._at(f"ATTA{reply:02X}", optional=True)
        self._cea = address

    async def _set_can_addressing(self, tx: int, rx: int | None, ext: bool, address: int | None = None,
                                  reply: int | None = None) -> None:
        await self._set_address_byte(address, reply)
        if self._cache.get("caf") is not True:
            await self._at("ATCAF1", optional=True)
            self._cache["caf"] = True
        if ext:
            cp, sh = (tx >> 24) & 0x1F, tx & 0xFFFFFF
            if self._cache.get("cp") != cp:
                await self._at(f"ATCP{cp:02X}")
                self._cache["cp"] = cp
            if self._cache.get("hdr") != ("x", sh):
                await self._at(f"ATSH{sh:06X}")
                self._cache["hdr"] = ("x", sh)
        else:
            if self._cache.get("hdr") != ("s", tx):
                await self._at(f"ATSH{tx:03X}")
                self._cache["hdr"] = ("s", tx)
        if self._cache.get("cra", "unset") != rx:
            if rx is None:
                if await self._at("ATCRA", optional=True) is None:
                    # pre-v1.4b: reset by explicit filter/mask on the OBD response range
                    if ext:
                        await self._at("ATCF18DAF100", optional=True)
                        await self._at("ATCM1FFFFF00", optional=True)
                    else:
                        await self._at("ATCF7E8", optional=True)
                        await self._at("ATCM7F8", optional=True)
            else:
                await self._at(f"ATCRA{rx:08X}" if ext else f"ATCRA{rx:03X}")
            self._cache["cra"] = rx
        # Flow control: functional -> automatic (mode 0); physical -> our own FC to the request id (mode 1),
        # so non-standard pairs (e.g. 0x6F1/0x6F9, 0x740/0x760) also get a correct flow control frame.
        fc = "auto" if rx is None else (tx, ext, address)
        if self._cache.get("fc") != fc:
            if fc == "auto":
                await self._at("ATFCSM0", optional=True)
            else:
                ok = await self._at(f"ATFCSH{tx:08X}" if ext else f"ATFCSH{tx:03X}", optional=True)
                fcsd = "ATFCSD300000" if address is None else f"ATFCSD{address:02X}300000"
                ok = ok is not None and await self._at(fcsd, optional=True) is not None
                if not ok or await self._at("ATFCSM1", optional=True) is None:
                    log.info("eigen flow control niet mogelijk; automatische flow control blijft actief")
                    await self._at("ATFCSM0", optional=True)
            self._cache["fc"] = fc

    @property
    def kline(self) -> bool:
        """KWP2000 on the K-line (protocol 4 = 5-baud init, 5 = fast init): a single module can be addressed."""
        return self._proto in (4, 5)

    async def _set_kline_module(self, target: int) -> None:
        """One module on the K-line (ELM327DS "Setting the Headers", "Initialising the K-line"): header 81 target F1
        (physical addressing, the chip fills in the length), close the running link and initialise to that module:
        AT FI (fast init) on protocol 5, AT IIA + AT SI (5-baud init) on protocol 4."""
        hdr = f"81{target:02X}F1"
        if self._cache.get("hdr") == ("l", hdr):
            return
        await self._at("ATPC", optional=True)
        await self._at(f"ATSH{hdr}")
        if self._proto == 5:
            await self._at_retry("ATFI", timeout=5.0, optional=True)
        else:
            await self._at(f"ATIIA{target:02X}", optional=True)
            await self._at_retry("ATSI", timeout=8.0, optional=True)
        self._cache["hdr"] = ("l", hdr)

    async def _set_legacy_header(self) -> None:
        # SAE J1979 functional request headers per protocol (ELM327DS "Setting the Headers").
        hdr = {1: "616AF1", 2: "686AF1", 3: "686AF1", 4: "C133F1", 5: "C133F1"}.get(self._proto or 0)
        if hdr and self._cache.get("hdr") != ("l", hdr):
            await self._at(f"ATSH{hdr}", optional=True)
            self._cache["hdr"] = ("l", hdr)

    async def _switch_id_width(self, ext: bool) -> None:
        """Switch between the 11- and 29-bit variant of the current CAN protocol (ATTP: not saved to EEPROM)."""
        if self._active_bus:
            self._aux_ext = ext
            await self._apply_stn_ms()
            return
        pairs = {6: 7, 7: 6, 8: 9, 9: 8}
        if self._native_ext is None and (self._proto in pairs or self._proto == 11):
            self._native_ext = self._proto_ext()
        if self._proto in pairs:
            new = pairs[self._proto]
            await self._at(f"ATTP{new:X}")
            self._proto = new
            self._proto_cmd = f"ATTP{new:X}"
            self._proto_text = PROTOCOL_NAMES[new]
            self._cache.clear()
            self._refresh_info()
        elif self._proto == 11:
            await self._configure_user_b(self._user_b_bitrate or 125000, ext)
        else:
            raise Unsupported(_t("Deze adapter kan op dit protocol niet wisselen tussen 11- en 29-bit."))

    async def _select_bus(self, bus: int, raw: bool, ext: bool | None) -> None:
        if bus == 0:
            if self._active_bus != 0:
                await self._at(self._proto_cmd)
                self._active_bus = 0
                self._cache.clear()
                if self._proto_cmd == "ATSP0":
                    self._proto = None
            return
        if bus not in self._aux:
            raise Unsupported(_t("Bus {bus} bestaat niet op deze adapter.", bus=bus))
        want_ext = self._aux_ext if ext is None else bool(ext)
        if self._active_bus != bus or self._aux_raw != raw or self._aux_ext != want_ext:
            self._aux_raw, self._aux_ext, self._active_bus = raw, want_ext, bus
            await self._apply_stn()

    async def _apply_stn(self) -> None:
        bus = self._active_bus
        _name, rate, protocols = _STN_BUS[bus]
        if await self._at(f"STP{protocols[self._aux_ext][0 if self._aux_raw else 1]}", optional=True) is None:
            self._aux.discard(bus)
            self._refresh_info()
            self._active_bus = -1                # no longer sure which bus is on: the next question selects it again
            raise Unsupported(_t("Deze adapter ondersteunt geen MS-CAN (pinnen 3/11).") if bus == 1 else
                              _t("Deze adapter ondersteunt geen SW-CAN (pin 1)."))
        if bus == 2:
            await self._at(f"STCSWM{_SW_NORMAL}", optional=True)
        if self._aux_bitrate[bus] != rate:
            await self._at(f"STPBR{self._aux_bitrate[bus]}", optional=True)
        self._cache.clear()

    # =========================================================================================
    # monitor
    # =========================================================================================
    async def start_monitor(self, on_frame: FrameCallback, bus: int | None = None,
                            filters: list[tuple[int, int]] | None = None) -> None:
        self._require(Capability.SNIFF)
        spec = (on_frame, 0 if bus is None else int(bus), list(filters) if filters else None)
        async with self._lock:
            if self._mon_task is not None:
                await self._monitor_halt()
            self.monitor_dropped = 0
            self.monitor_rx_errors = 0
            self.monitor_error = None
            await self._monitor_begin(spec)
            self._mon_spec = spec

    async def stop_monitor(self) -> None:
        async with self._lock:
            self._mon_spec = None
            if self._mon_task is not None:
                await self._monitor_halt()

    async def _monitor_begin(self, spec: tuple[FrameCallback, int, list[tuple[int, int]] | None]) -> None:
        cb, bus, filters = spec
        await self._select_bus(bus, raw=True, ext=None)
        if bus == 0 and self._proto is None:
            if not await self._detect_protocol():
                raise NoData(_t("Geen CAN-bus herkend. Zet het contact aan of kies de bussnelheid."))
        if not self._is_can():
            raise Unsupported(_t("Ruwe CAN-berichten meelezen kan alleen op een CAN-auto."))
        if bus == 0 and self._native_ext is not None and self._proto_ext() != self._native_ext:
            await self._switch_id_width(self._native_ext)      # a deep scan may have left the other id width on
        await self._set_address_byte(None, None)               # else only frames that start with one module's byte come through
        await self._at("ATCAF0", optional=True)
        self._cache["caf"] = False
        if not self._listen_only.get(bus, True):
            await self._at("ATCSM0", optional=True)       # acknowledge frames (active monitor)
            self._cache["csm"] = 0
        self._mon_hw_filter = False
        # A request to one module leaves its receive filter (ATCRA) in the adapter: the monitor would then show only that
        # module, i.e. nothing. Clear it every time; the next diagnostic request sets its own filter again.
        if await self._at("ATCRA", optional=True) is None:
            await self._at("ATCM" + ("00000000" if self._proto_ext() else "000"), optional=True)
        self._cache.pop("cra", None)
        if filters:
            await self._set_hw_filter(filters)
        cmd = "STMA" if self._is_stn and self._stma_ok else "ATMA"
        self._mon_halting = False
        self._mon_status = ""
        self._rx.clear()
        self._dirty = True
        await self._write(cmd + "\r")
        self._mon_task = asyncio.create_task(self._monitor_loop(cb, bus, filters, cmd), name="elm-monitor")

    async def _set_hw_filter(self, filters: list[tuple[int, int]]) -> None:
        """Combine all (id, mask) pairs into one superset filter for ATCF/ATCM; exact match is in software."""
        ext = self._proto_ext()
        limit = 0x1FFFFFFF if ext else 0x7FF
        mask = limit
        for _, m in filters:
            mask &= m
        base = filters[0][0]
        diff = 0
        for i, _ in filters:
            diff |= (i ^ base)
        mask &= ~diff & limit
        if mask == 0:
            return
        if ext:
            a = await self._at(f"ATCF{base & mask:08X}", optional=True)
            b = await self._at(f"ATCM{mask:08X}", optional=True)
        else:
            a = await self._at(f"ATCF{base & mask:03X}", optional=True)
            b = await self._at(f"ATCM{mask:03X}", optional=True)
        self._mon_hw_filter = a is not None or b is not None
        self._cache.pop("cra", None)

    async def _monitor_loop(self, cb: FrameCallback, bus: int, filters: list[tuple[int, int]] | None,
                            cmd: str) -> None:
        restarts: deque[float] = deque()
        loop = asyncio.get_running_loop()
        cb_errors = 0
        started_at = loop.time()
        try:
            while True:
                line, prompt = await self._next_line()
                if line is not None:
                    u = line.upper()
                    f = parse_frame_line(u) if not u.endswith("ERROR") else None
                    if f is not None:
                        can_id, ext, data = f
                        if not filters or any((can_id & m) == (fid & m) for fid, m in filters):
                            frame = CanFrame(arb_id=can_id, data=data, ts=time.time(), bus=bus, extended=ext)
                            try:
                                cb(frame)
                            except Exception:  # noqa: BLE001 - a broken consumer must not stop the monitor
                                cb_errors += 1
                                if cb_errors <= 3 or cb_errors % 1000 == 0:
                                    log.exception("monitor-callback faalde (%d keer)", cb_errors)
                    elif u.endswith("<RX ERROR") or u.endswith("<DATA ERROR"):
                        self.monitor_rx_errors += 1
                    else:
                        self._mon_status = u
                        if u == "BUFFER FULL":
                            self.monitor_dropped += 1
                if not prompt:
                    continue
                # the chip left monitor mode
                if self._mon_halting:
                    self._dirty = False
                    return
                status = self._mon_status
                self._mon_status = ""
                if status == "?" and cmd == "STMA" and loop.time() - started_at < 2.0:
                    log.info("STMA niet ondersteund; terug naar ATMA")
                    self._stma_ok = False
                    cmd = "ATMA"
                elif status not in ("BUFFER FULL", "STOPPED", ""):
                    err = _match_error(status)
                    log.warning("meelezen gestopt door adapter: %s", status)
                    if status == "?" or err is None or err[0] is not BusError:
                        self.monitor_error = err[1] if err else f"Meelezen gestopt: {status}"
                        self._mon_spec = None
                        self._dirty = False
                        return
                now = loop.time()
                restarts.append(now)
                while restarts and now - restarts[0] > 10.0:
                    restarts.popleft()
                if len(restarts) > 30:
                    self.monitor_error = ("Meelezen stopt steeds (BUFFER FULL of busfout). Gebruik een filter "
                                          "of een snellere verbinding.")
                    log.warning(self.monitor_error)
                    self._mon_spec = None
                    self._dirty = False
                    return
                if self._mon_halting:
                    self._dirty = False
                    return
                await self._write(cmd + "\r")
        except asyncio.CancelledError:
            self._dirty = True
            raise
        except NotConnected:
            log.info("meelezen gestopt: verbinding weg")
            self._dirty = True
        except Exception as e:  # noqa: BLE001 - log and surface, never crash silently
            log.exception("monitor crashed")
            self.monitor_error = f"Meelezen gestopt door een fout: {e}"
            self._mon_spec = None
            self._dirty = True

    async def _next_line(self) -> tuple[str | None, bool]:
        """Next CR-terminated line from the monitor stream, or the prompt. (None, False) on an idle tick."""
        assert self._t is not None
        while True:
            for i, b in enumerate(self._rx):
                if b in (0x0D, 0x0A, 0x3E):
                    seg = bytes(self._rx[:i]).decode("ascii", "replace").strip()
                    del self._rx[:i + 1]
                    if b == 0x3E:
                        return (seg or None), True
                    if seg:
                        return seg, False
                    break
            else:
                chunk = await self._t.read(4096, timeout=0.5)
                if not chunk:
                    return None, False
                self._rx += chunk.replace(b"\x00", b"")
                if len(self._rx) > 65536:
                    log.warning("monitor: regel te lang, buffer gewist")
                    self._rx.clear()
                continue

    async def _monitor_halt(self) -> None:
        """Stop the running ATMA/STMA (send one char, wait for the prompt) and restore diag settings."""
        task = self._mon_task
        if task is None:
            return
        self._mon_halting = True
        try:
            if not task.done() and self._t is not None and self._t.is_open:
                await self._t.write(b" ")
                try:
                    await asyncio.wait_for(asyncio.shield(task), 3.0)
                except asyncio.TimeoutError:
                    log.warning("meelezen stopte niet binnen 3 s; hersynchroniseren")
                    self._dirty = True
        finally:
            await self._cancel_monitor_task()
            self._mon_halting = False
        if not self.connected:
            return
        self._rx.clear()
        await self._at_retry("ATCAF1", optional=True)
        self._cache["caf"] = True
        if self._cache.get("csm") == 0:
            await self._at("ATCSM1", optional=True)
            self._cache.pop("csm", None)
        if self._mon_hw_filter:
            if await self._at("ATCRA", optional=True) is None:
                await self._at("ATCM000", optional=True)
            self._cache.pop("cra", None)
            self._mon_hw_filter = False

    async def _suspend_monitor(self) -> tuple[FrameCallback, int, list[tuple[int, int]] | None] | None:
        """EXCLUSIVE_MONITOR: stop ATMA (also restores diag settings after a monitor that ended by itself)
        and return the spec to resume afterwards."""
        spec = self._mon_spec
        if self._mon_task is not None:
            await self._monitor_halt()
        return spec

    async def _monitor_resume(self, spec: tuple[FrameCallback, int, list[tuple[int, int]] | None] | None) -> None:
        if spec is None or self._mon_spec is not spec or not self.connected:
            return              # nothing to resume, stopped meanwhile, or link gone
        try:
            await self._monitor_begin(spec)
        except AdapterError as e:
            log.warning("meelezen hervatten mislukt: %s", e)
            self.monitor_error = f"Meelezen hervatten mislukt: {e}"
            self._mon_spec = None

    # =========================================================================================
    # raw send, bus configuration, battery
    # =========================================================================================
    async def send_frame(self, frame: CanFrame) -> None:
        self._require(Capability.SEND)
        if frame.fd:
            raise Unsupported(_t("CAN FD kan niet via een ELM327-adapter."))
        if not 1 <= len(frame.data) <= 8:
            raise Unsupported(_t("Een ELM327 kan alleen berichten van 1 tot 8 bytes zenden."))
        self._check_tx_allowed(frame.bus)
        async with self._lock:
            resume = await self._suspend_monitor()
            try:
                await wait_for(self._send_locked(frame), 10.0, "bericht zenden")
            finally:
                await self._monitor_resume(resume)

    def _check_tx_allowed(self, bus: int) -> None:
        """Same semantics and message as RawCanAdapter._check_tx_allowed: raw frames never go out on a passive bus."""
        if self._listen_only.get(bus, True):
            name = next((b.name for b in (self.info.buses if self.info else []) if b.index == bus), f"{bus}")
            raise Blocked(_t("Bus '{name}' staat in luistermodus: zenden is uitgeschakeld.", name=name))

    async def _send_locked(self, frame: CanFrame) -> None:
        await self._select_bus(frame.bus, raw=True, ext=frame.extended)
        if not self._is_can():
            raise Unsupported(_t("Zenden kan alleen op een CAN-bus."))
        if frame.extended != self._proto_ext():
            await self._switch_id_width(frame.extended)
        await self._set_address_byte(None, None)
        try:
            await self._at("ATCAF0")
            self._cache["caf"] = False
            await self._at("ATV1", optional=True)
            await self._at("ATR0")
            if frame.extended:
                await self._at(f"ATCP{(frame.arb_id >> 24) & 0x1F:02X}")
                await self._at(f"ATSH{frame.arb_id & 0xFFFFFF:06X}")
                self._cache["cp"] = (frame.arb_id >> 24) & 0x1F
                self._cache["hdr"] = ("x", frame.arb_id & 0xFFFFFF)
            else:
                await self._at(f"ATSH{frame.arb_id & 0x7FF:03X}")
                self._cache["hdr"] = ("s", frame.arb_id & 0x7FF)
            lines = await self._exchange(frame.data.hex().upper(), idle=2.0)
            for ln in lines:
                err = _match_error(ln.strip().upper())
                if err is not None and err[0] is not NoData:
                    raise err[0](err[1])
        finally:
            if self.connected:
                await self._at_retry("ATR1", optional=True)
                await self._at_retry("ATV0", optional=True)
                await self._at_retry("ATCAF1", optional=True)
                self._cache["caf"] = True

    async def configure_bus(self, bus: int, bitrate: int | None = None, listen_only: bool | None = None,
                            fd: bool | None = None, data_bitrate: int | None = None) -> None:
        if not self.connected or self.info is None:
            raise NotConnected(_t("Geen adapter verbonden."))
        if fd:
            raise Unsupported(_t("CAN FD kan niet via een ELM327-adapter."))
        if bus != 0 and bus not in self._aux:
            raise Unsupported(_t("Bus {bus} bestaat niet op deze adapter.", bus=bus))
        if bitrate is not None and Capability.SET_BITRATE not in self.info.capabilities:
            raise Unsupported(_t("Deze adapter laat geen andere bussnelheid toe."))
        async with self._lock:
            resume = await self._suspend_monitor()
            try:
                if listen_only is not None:
                    self._listen_only[bus] = bool(listen_only)
                if bus:
                    if bitrate is not None:
                        self._aux_bitrate[bus] = int(bitrate)
                        if self._active_bus == bus:
                            await self._apply_stn()
                elif bitrate is None:
                    pass
                else:
                    await self._select_bus(0, raw=False, ext=None)
                    ext = self._native_ext if self._native_ext is not None else self._proto_ext()
                    self._native_ext = None
                    if bitrate in (500000, 250000):
                        num = {(500000, False): 6, (500000, True): 7, (250000, False): 8, (250000, True): 9}[
                            (bitrate, ext)]
                        await self._at(f"ATTP{num}")
                        self._proto, self._proto_cmd = num, f"ATTP{num}"
                        self._proto_text = PROTOCOL_NAMES[num]
                    else:
                        await self._configure_user_b(int(bitrate), ext)
                    self._cache.clear()
                self._refresh_info()
            finally:
                await self._monitor_resume(resume)

    async def _configure_user_b(self, bitrate: int, ext: bool) -> None:
        """User protocol B: AT PB <PP2C> <PP2D>; bitrate = 500 kbit/s / divisor (optionally x 8/7)."""
        div = 500000 / bitrate
        mult = False
        if abs(div - round(div)) > 0.02 * div:
            div = 500000 * 8 / 7 / bitrate
            mult = True
            if abs(div - round(div)) > 0.02 * div:
                raise Unsupported(_t("Bussnelheid {bitrate} bit/s kan niet op een ELM327 (500k/n of 500k/n x 8/7).", bitrate=bitrate))
        d = int(round(div))
        if not 1 <= d <= 64:
            raise Unsupported(_t("Bussnelheid {bitrate} bit/s valt buiten het bereik van de ELM327.", bitrate=bitrate))
        # b7: 1 = 11-bit tx; b5: receive 11 and 29 bit; b4: x8/7; b2..0 = 001 ISO 15765-4 (fixed 8-byte DLC)
        opts = (0x00 if ext else 0x80) | 0x20 | (0x10 if mult else 0) | 0x01
        await self._at(f"ATPB{opts:02X}{d:02X}")
        await self._at("ATTPB")
        self._proto, self._proto_cmd = 11, "ATTPB"
        self._user_b_ext = ext
        self._user_b_bitrate = int(round(500000 / d * (8 / 7 if mult else 1)))
        self._proto_text = (f"CAN {'29' if ext else '11'} bit ID, {self._user_b_bitrate // 1000} kbit/s "
                            "(gebruikersprotocol B)")
        self._cache.clear()

    async def battery_voltage(self) -> float | None:
        if not self.connected:
            raise NotConnected(_t("Geen adapter verbonden."))
        async with self._lock:
            resume = await self._suspend_monitor()
            try:
                return await wait_for(self._read_battery(), 5.0, "accu lezen")
            finally:
                await self._monitor_resume(resume)
