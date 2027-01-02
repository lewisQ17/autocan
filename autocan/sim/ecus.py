"""Simulated ECUs of the virtual Giulia: ISO-TP endpoint + OBD-II (SAE J1979) + UDS (ISO 14229-1) services.

Every ECU owns one asyncio worker that handles its frames in order (requests, flow control), so it behaves like a
single-threaded ECU: it answers with a small, ECU-specific latency, sends multi-frame answers paced by the
tester's flow control (BS/STmin) and sends its own flow control (with its own BS/STmin) for multi-frame requests.

Byte formats:
- OBD-II modes 01-0A: SAE J1979 / ISO 15031-5; PID formulas as on en.wikipedia.org/wiki/OBD-II_PIDs.
  On CAN, mode 03/07/0A answers carry a DTC count byte (ISO 15765-4); mode 09 answers carry a "number of data
  items" byte; mode 06 uses MID/TID/UASID records (UASID table: python-OBD obd/UnitsAndScaling.py).
- UDS: ISO 14229-1 (0x10 -> 50 xx P2(2) P2*(2), 0x19 02/0A -> 59 xx availMask [DTC(3) status]*, 0x19 14 -> 59 14 [DTC(3) counter]*, 0x19 04 snapshot
  -> 59 04 DTC(3) status [rec nIds (DID data)*]*, 0x22 -> 62 (DID data)*, NRC 0x78 responsePending).
- Functional requests never get NRC 0x11/0x12/0x31/0x7E/0x7F (ISO 14229-1 §7.5).
"""
from __future__ import annotations

import asyncio
import logging
import random
import zlib
from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Callable

from ..core.model import CanFrame
from . import isotp
from .registry import make_vin, vin_check_digit  # noqa: F401 - re-exported
from .drive import GEAR_RATIOS, REVERSE_RATIO

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar
    from .drive import DriveState

log = logging.getLogger("autocan.sim.ecus")

# ---- timing (seconds) ---------------------------------------------------------------------------
N_BS = 1.0          # wait for a flow control after FF / block (ISO 15765-2 N_Bs)
N_CR = 1.0          # wait for the next consecutive frame (N_Cr)
MAX_FC_WAIT = 10    # max FC.WAIT frames accepted (N_WFTmax)
S3_SERVER = 5.0     # non-default session falls back after this without requests
P2_MS = 50
P2_STAR_10MS = 500  # 5000 ms

# ---- UDS negative response codes ---------------------------------------------------------------
NRC_SERVICE_NOT_SUPPORTED = 0x11
NRC_SUBFUNCTION_NOT_SUPPORTED = 0x12
NRC_INCORRECT_LENGTH = 0x13
NRC_CONDITIONS_NOT_CORRECT = 0x22
NRC_REQUEST_OUT_OF_RANGE = 0x31
NRC_SECURITY_ACCESS_DENIED = 0x33
NRC_INVALID_KEY = 0x35
NRC_EXCEEDED_ATTEMPTS = 0x36
NRC_RESPONSE_PENDING = 0x78
NRC_SERVICE_NOT_IN_SESSION = 0x7F
SUPPRESSED_ON_FUNCTIONAL = {0x11, 0x12, 0x31, 0x7E, 0x7F}
WRITE_SERVICES = {0x11, 0x27, 0x28, 0x2E, 0x2F, 0x31, 0x34, 0x35, 0x36, 0x37, 0x3D, 0x85}
OBD_SERVICES = set(range(0x01, 0x0B))
# What a simulated FCA Security Gateway refuses without authentication: everything that changes something.
# Reading (OBD 01/02/03/06/07/09/0A, UDS 0x22/0x19/0x3E/0x10 01|03) passes. Sources: reports that unauthenticated
# scan tools can read codes, VIN and live data but cannot clear codes or run active tests / coding
# (https://www.youcanic.com/fca-security-gateway-module-explained-obd2-sgm-sgw/). Whether OBD mode 04 is blocked on
# a real car is not confirmed; the simulation blocks it as the reports describe clearing as blocked.
SGW_BLOCKED_UDS = {0x11, 0x14, 0x27, 0x28, 0x2E, 0x2F, 0x31, 0x34, 0x35, 0x36, 0x37, 0x3D, 0x85}
SGW_BLOCKED_OBD = {0x04, 0x08}


def sgw_refuses(payload: bytes) -> bool:
    sid = payload[0]
    if sid in OBD_SERVICES:
        return sid in SGW_BLOCKED_OBD
    if sid == 0x10:
        return len(payload) == 2 and payload[1] & 0x7F == 0x02       # programming session
    return sid in SGW_BLOCKED_UDS


# ---- VIN ----------------------------------------------------------------------------------------
# vin_check_digit / make_vin live in registry.py (no heavy imports) and are re-exported here
# WMI ZAR = Alfa Romeo (Italy); 10th char R = model year 2024; 11th 7 = plant (Cassino); serial 952024
VIN = make_vin("ZARPAEBN?R7952024")


# ---- DTCs ---------------------------------------------------------------------------------------
@dataclass(slots=True)
class Dtc:
    code: str                 # "P0420"
    ftb: int = 0x00           # UDS failure type byte
    status: int = 0x00        # UDS DTC status byte (ISO 14229-1 D.2)
    permanent: bool = False   # OBD mode 0A
    emission: bool = True     # counted for OBD (modes 03/07, PID 01)
    snapshot: dict[int, bytes] = field(default_factory=dict)   # DID -> data (record 01)

    def obd_bytes(self) -> bytes:
        return dtc_obd_bytes(self.code)

    def uds_bytes(self) -> bytes:
        return dtc_obd_bytes(self.code) + bytes([self.ftb])


def dtc_obd_bytes(code: str) -> bytes:
    """"P0420" -> b"\\x04\\x20" (SAE J2012: 2 bits letter, 2 bits digit 1, 3 hex digits)."""
    letter = "PCBU".index(code[0].upper())
    b0 = (letter << 6) | (int(code[1], 16) << 4) | int(code[2], 16)
    return bytes([b0, int(code[3:5], 16)])


ST_TF, ST_TFTOC, ST_PENDING, ST_CONFIRMED = 0x01, 0x02, 0x04, 0x08
ST_TNCSLC, ST_TFSLC, ST_TNCTOC, ST_WIR = 0x10, 0x20, 0x40, 0x80
STATUS_AFTER_CLEAR = ST_TNCSLC | ST_TNCTOC
AVAILABILITY_MASK = 0xFF


# ---- helpers --------------------------------------------------------------------------------------
def u8(v: float) -> bytes:
    return bytes([max(0, min(255, int(round(v))))])


def u16(v: float) -> bytes:
    return max(0, min(0xFFFF, int(round(v)))).to_bytes(2, "big")


def u32(v: float) -> bytes:
    return max(0, min(0xFFFFFFFF, int(round(v)))).to_bytes(4, "big")


def pct(v: float) -> bytes:
    return u8(v * 255.0 / 100.0)


def trim(v: float) -> bytes:
    return u8(v * 128.0 / 100.0 + 128.0)


def ascii_bytes(s: str, n: int | None = None) -> bytes:
    b = s.encode("ascii")
    return b if n is None else b[:n].ljust(n, b"\x00")


def bitmap(supported: set[int], base: int) -> bytes:
    """J1979 'supported PIDs/MIDs/INFOTYPEs [base+1 .. base+0x20]' bitmap; lowest bit = next range has entries."""
    v = 0
    for i in range(1, 32):
        if base + i in supported:
            v |= 1 << (32 - i)
    if any(p > base + 0x20 for p in supported) or base + 0x20 in supported:
        v |= 1
    return v.to_bytes(4, "big")


def bitmap_available(supported: set[int], base: int) -> bool:
    return base == 0 or any(p > base for p in supported)


# ---- ECU description ----------------------------------------------------------------------------
DidValue = bytes | Callable[["SimEcu"], bytes]


@dataclass
class EcuSpec:
    key: str                          # "ECM"
    name: str                         # Dutch, says "simulatie"
    address: int                      # 29-bit target address (0x10 -> 0x18DA10F1)
    obd: bool = False                 # answers OBD-II (emission related)
    tx11: int | None = None           # 11-bit physical request id (0x7E0) when OBD on 11-bit
    latency: float = 0.006            # response time, seconds
    fc_bs: int = 0                    # flow control we send for multi-frame requests
    fc_stmin: int = 0
    slow: bool = False                # sometimes answers 0x22 with responsePending first
    dids: dict[int, DidValue] = field(default_factory=dict)
    extended_only_dids: set[int] = field(default_factory=set)
    settings: dict[int, bytearray] = field(default_factory=dict)        # settings blocks that 0x2E may change at standstill, e.g. {0x0600: ...}
    dtcs: list[Dtc] = field(default_factory=list)
    # OBD data (ECM / TCM)
    mode01: set[int] = field(default_factory=set)
    mode09: dict[int, Callable[["SimEcu"], bytes]] = field(default_factory=dict)
    mode06: list[tuple[int, int, int, int, int, int]] = field(default_factory=list)  # MID TID UASID val min max
    ecu_name: str = ""                # mode 09 0A
    # other cars (cars.py): own response id, fixed addressing mode, no UDS at all, only some OBD modes
    rx11: int | None = None           # 11-bit response id when it is not tx11 + 8 (VW, Ford, Toyota use their own)
    ext: bool | None = None           # True/False = this module always uses 29/11-bit; None = the car's choice (obd) / 29-bit
    uds: bool = True                  # False: a 2006-style engine computer that only knows OBD (UDS requests get NRC 0x11)
    obd_modes: frozenset[int] | None = None   # None = all of 01-0A


class SimEcu:
    """One simulated ECU on bus 0."""

    def __init__(self, car: "VirtualCar", spec: EcuSpec, extended: bool):
        self.car = car
        self.spec = spec
        self.key = spec.key
        self.name = spec.name
        self.extended = extended
        if extended:
            self.rx_id = 0x18DA00F1 | (spec.address << 8)
            self.tx_id = 0x18DAF100 | spec.address
        else:
            if spec.tx11 is None:
                raise ValueError(f"{spec.key}: geen 11-bit adres")
            self.rx_id = spec.tx11
            self.tx_id = spec.rx11 if spec.rx11 is not None else spec.tx11 + 8
        self.dtcs: list[Dtc] = [replace(d, snapshot=dict(d.snapshot)) for d in spec.dtcs]
        self.permanent: list[str] = [d.code for d in self.dtcs if d.permanent]
        self.session = 1
        self._last_request = 0.0
        self._rng = random.Random((car.seed << 8) ^ zlib.crc32(spec.key.encode()))
        self._queue: asyncio.Queue | None = None
        self._deferred: deque[tuple[CanFrame, bool]] = deque()
        self._task: asyncio.Task | None = None
        self._dropped = 0
        # OBD state (ECM): freeze frame, readiness
        self.freeze: dict[int, bytes] | None = None
        self.freeze_dtc: str | None = None
        self.cleared_at: float | None = None       # drive time of the last clear (None = never in this sim)
        self.cleared_odometer = 0.0
        self.warmups_since_clear = 87
        self.distance_since_clear_km = 1843.0
        self.minutes_since_clear = 6120.0
        self.mil_distance_km = 312.0
        self.mil_minutes = 287.0
        self._p0420_rearmed = False
        self._key_fails = 0

    # ---- lifecycle ------------------------------------------------------------------------------
    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._queue = asyncio.Queue(maxsize=512)
        self._deferred.clear()
        self._task = asyncio.get_running_loop().create_task(self._run(), name=f"sim-ecu-{self.key}")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=2.0)
        except asyncio.CancelledError:
            pass
        except asyncio.TimeoutError:
            log.error("ECU %s stopt niet binnen 2 s", self.key)
        except Exception:  # noqa: BLE001 - worker already logged; never block stop()
            log.exception("ECU %s: fout bij stoppen", self.key)
        self._queue = None
        self._deferred.clear()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def feed(self, frame: CanFrame, functional: bool) -> None:
        """Called by the car for a frame addressed to this ECU (physical rx id or functional id)."""
        q = self._queue
        if q is None:
            return
        try:
            q.put_nowait((frame, functional))
        except asyncio.QueueFull:
            self._dropped += 1
            if self._dropped in (1, 100) or self._dropped % 1000 == 0:
                log.warning("ECU %s: wachtrij vol, %d frames weggegooid", self.key, self._dropped)

    # ---- frame plumbing -------------------------------------------------------------------------
    def _tx(self, data: bytes) -> None:
        self.car.transmit(CanFrame(arb_id=self.tx_id, data=data, bus=0, extended=self.extended))

    async def _next(self, timeout: float | None) -> tuple[CanFrame, bool] | None:
        if self._deferred:
            return self._deferred.popleft()
        assert self._queue is not None
        if timeout is None:
            return await self._queue.get()
        try:
            return await asyncio.wait_for(self._queue.get(), timeout)
        except asyncio.TimeoutError:
            return None

    async def _run(self) -> None:
        while True:
            item = await self._next(None)
            try:
                await self._on_frame(*item)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - a bug in one request must not kill the ECU
                log.exception("ECU %s: fout bij verwerken van %s", self.key, item[0].data.hex())

    async def _on_frame(self, frame: CanFrame, functional: bool) -> None:
        kind = isotp.frame_type(frame.data)
        if kind == 0:
            payload = isotp.parse_single(frame.data)
            if payload is not None:
                await self._serve(payload, functional)
        elif kind == 1:
            if functional:      # ISO 15765-4: functional requests are single frames only
                return
            ff = isotp.parse_first(frame.data)
            if ff is not None:
                payload = await self._receive_multi(*ff)
                if payload is not None:
                    await self._serve(payload, False)
        # stray CF / FC: ignored (nothing in progress)

    async def _receive_multi(self, total: int, first: bytes) -> bytes | None:
        buf = bytearray(first)
        sn = 1
        bs = self.spec.fc_bs
        self._tx(isotp.flow_control(isotp.FC_CTS, bs, self.spec.fc_stmin))
        in_block = 0
        while len(buf) < total:
            item = await self._next(N_CR)
            if item is None:
                log.info("ECU %s: N_Cr time-out, verzoek van %d bytes afgebroken", self.key, total)
                return None
            frame, functional = item
            kind = isotp.frame_type(frame.data)
            if functional or kind in (0, 1):
                # a new request aborts the reception in progress (ISO 15765-2 §9.8.3)
                self._deferred.appendleft(item)
                return None
            if kind != 2:
                continue
            if frame.data[0] & 0x0F != sn:
                log.info("ECU %s: verkeerd volgnummer %d (verwacht %d)", self.key, frame.data[0] & 0x0F, sn)
                return None
            buf += frame.data[1:1 + min(7, total - len(buf))]
            sn = (sn + 1) & 0x0F
            in_block += 1
            if bs and in_block >= bs and len(buf) < total:
                in_block = 0
                self._tx(isotp.flow_control(isotp.FC_CTS, bs, self.spec.fc_stmin))
        return bytes(buf)

    async def _send_payload(self, payload: bytes) -> bool:
        if len(payload) <= 7:
            self._tx(isotp.single_frame(payload))
            return True
        if len(payload) > isotp.MAX_LEN:
            log.error("ECU %s: antwoord te lang (%d bytes)", self.key, len(payload))
            return False
        self._tx(isotp.first_frame(payload))
        cfs = isotp.consecutive_frames(payload)
        i = 0
        while i < len(cfs):
            fc = await self._wait_flow_control()
            if fc is None:
                return False
            bs, stmin = fc
            delay = isotp.stmin_seconds(stmin)
            n = len(cfs) - i if bs == 0 else min(bs, len(cfs) - i)
            for k in range(n):
                if k or i:
                    await asyncio.sleep(max(delay, 0.0005))
                self._tx(cfs[i])
                i += 1
        return True

    async def _wait_flow_control(self) -> tuple[int, int] | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + N_BS
        waits = 0
        stash: list[tuple[CanFrame, bool]] = []
        try:
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    log.info("ECU %s: geen flow control binnen %.1f s", self.key, N_BS)
                    return None
                item = await self._next(remaining)
                if item is None:
                    continue
                frame, functional = item
                fc = isotp.parse_flow_control(frame.data) if not functional else None
                if fc is None:
                    stash.append(item)       # handle after this transfer
                    continue
                status, bs, stmin = fc
                if status == isotp.FC_CTS:
                    return bs, stmin
                if status == isotp.FC_WAIT:
                    waits += 1
                    if waits > MAX_FC_WAIT:
                        return None
                    deadline = loop.time() + N_BS
                    continue
                log.info("ECU %s: flow control %d (overflow/ongeldig), antwoord afgebroken", self.key, status)
                return None
        finally:
            self._deferred.extend(stash)

    # ---- request dispatch -----------------------------------------------------------------------
    def _latency(self) -> float:
        return self.spec.latency * (0.8 + 0.5 * self._rng.random())

    async def _serve(self, payload: bytes, functional: bool) -> None:
        if not payload:
            return
        await asyncio.sleep(self._latency())
        loop = asyncio.get_running_loop()
        if self.session != 1 and loop.time() - self._last_request > S3_SERVER:
            self.session = 1
            if getattr(self.car, "service_enabled", False):
                self.car.service.on_session(self.key, 1)      # IO control goes back to the ECU
        self._last_request = loop.time()
        sid = payload[0]
        if self.car.sgw == "present" and sgw_refuses(payload):
            # the gateway answers for the whole car: one NRC (from the engine ECU) even to a functional request
            if self.car.sgw_block == "nrc" and (not functional or self.key == "ECM"):
                await self._send_payload(neg(sid, NRC_SECURITY_ACCESS_DENIED))
            return
        if getattr(self.car, "j1979_2", False) and self.spec.obd:
            from . import j1979_2
            handled, resp = await j1979_2.handle(self, payload)
            if handled:
                if resp is not None and not (functional and resp[0] == 0x7F and resp[2] in SUPPRESSED_ON_FUNCTIONAL):
                    await self._send_payload(resp)
                return
        if sid in OBD_SERVICES:
            modes = self.spec.obd_modes
            if self.spec.obd and (modes is None or sid in modes):
                resp = await self.handle_obd(payload, functional)
            else:
                resp = neg(sid, NRC_SERVICE_NOT_SUPPORTED)
        elif not self.spec.uds:
            resp = neg(sid, NRC_SERVICE_NOT_SUPPORTED)
        else:
            resp = await self.handle_uds(payload, functional)
        if resp is None:
            return
        if functional and resp[0] == 0x7F and len(resp) >= 3 and resp[2] in SUPPRESSED_ON_FUNCTIONAL:
            return
        await self._send_payload(resp)

    async def _pending(self, sid: int, wait: float) -> None:
        """Send 7F sid 78 (responsePending), then work for `wait` seconds."""
        self._tx(isotp.single_frame(neg(sid, NRC_RESPONSE_PENDING)))
        await asyncio.sleep(wait)

    @property
    def st(self) -> "DriveState":
        return self.car.state

    # ---- OBD-II ---------------------------------------------------------------------------------
    async def handle_obd(self, p: bytes, functional: bool) -> bytes | None:
        sid = p[0]
        if sid == 0x01:
            return self._mode01(p)
        if sid == 0x02:
            return self._mode02(p)
        if sid in (0x03, 0x07, 0x0A):
            if len(p) != 1:
                return neg(sid, NRC_SUBFUNCTION_NOT_SUPPORTED)
            if sid == 0x03:
                codes = [d.code for d in self.dtcs if d.emission and d.status & ST_CONFIRMED]
            elif sid == 0x07:
                codes = [d.code for d in self.dtcs if d.emission and d.status & ST_PENDING]
            else:
                codes = list(self.permanent)
            return bytes([sid + 0x40, len(codes)]) + b"".join(dtc_obd_bytes(c) for c in codes)
        if sid == 0x04:
            if len(p) != 1:
                return neg(sid, NRC_SUBFUNCTION_NOT_SUPPORTED)
            if self.key == "ECM":
                await self._pending(sid, 0.25)
            self.clear_dtcs()
            return b"\x44"
        if sid == 0x06:
            return self._mode06(p)
        if sid == 0x09:
            return self._mode09(p)
        if sid == 0x08 and self.key == "ECM" and p[1:2] == b"\x01":
            return b"\x48\x01\x00\x00\x00\x00\x00"       # evaporative system leak test accepted (simulated)
        return neg(sid, NRC_SERVICE_NOT_SUPPORTED)   # 05 (not on CAN)

    def _mode01(self, p: bytes) -> bytes | None:
        pids = list(p[1:])
        if not 1 <= len(pids) <= 6:
            return neg(0x01, NRC_SUBFUNCTION_NOT_SUPPORTED)
        out = bytearray(b"\x41")
        for pid in pids:
            data = self.pid_data(pid)
            if data is not None:
                out += bytes([pid]) + data
        if len(out) == 1:
            return neg(0x01, NRC_REQUEST_OUT_OF_RANGE)
        return bytes(out)

    def pid_data(self, pid: int) -> bytes | None:
        sup = self.spec.mode01
        if pid % 0x20 == 0:
            return bitmap(sup, pid) if bitmap_available(sup, pid) else None
        if pid not in sup:
            return None
        return mode01_value(pid, self)

    def _mode02(self, p: bytes) -> bytes | None:
        args = p[1:]
        if not args or len(args) % 2 or len(args) > 6:
            return neg(0x02, NRC_SUBFUNCTION_NOT_SUPPORTED)
        out = bytearray(b"\x42")
        ff = self.freeze or {}
        supported = set(ff) | {0x02}
        for i in range(0, len(args), 2):
            pid, frame_no = args[i], args[i + 1]
            if frame_no != 0:
                continue
            if pid % 0x20 == 0:
                if bitmap_available(supported, pid):
                    out += bytes([pid, 0]) + bitmap(supported, pid)
            elif pid == 0x02:
                code = dtc_obd_bytes(self.freeze_dtc) if self.freeze_dtc else b"\x00\x00"
                out += bytes([pid, 0]) + code
            elif pid in ff:
                out += bytes([pid, 0]) + ff[pid]
        if len(out) == 1:
            return neg(0x02, NRC_REQUEST_OUT_OF_RANGE)
        return bytes(out)

    def _mode06(self, p: bytes) -> bytes | None:
        mids = list(p[1:])
        if not mids:
            return neg(0x06, NRC_SUBFUNCTION_NOT_SUPPORTED)
        supported = {t[0] for t in self.spec.mode06}
        if all(m % 0x20 == 0 for m in mids):
            out = bytearray(b"\x46")
            for m in mids:
                if bitmap_available(supported, m):
                    out += bytes([m]) + bitmap(supported, m)
            return bytes(out) if len(out) > 1 else neg(0x06, NRC_REQUEST_OUT_OF_RANGE)
        if len(mids) != 1:
            return neg(0x06, NRC_SUBFUNCTION_NOT_SUPPORTED)
        recs = [t for t in self.spec.mode06 if t[0] == mids[0]]
        if not recs:
            return neg(0x06, NRC_REQUEST_OUT_OF_RANGE)
        out = bytearray(b"\x46")
        for mid, tid, uas, val, lo, hi in recs:
            if self.cleared_at is not None and not self._monitor_complete("catalyst") and mid == 0x21:
                val = 0
            out += bytes([mid, tid, uas]) + u16(val) + u16(lo) + u16(hi)
        return bytes(out)

    def _mode09(self, p: bytes) -> bytes | None:
        infos = list(p[1:])
        if not infos:
            return neg(0x09, NRC_SUBFUNCTION_NOT_SUPPORTED)
        supported = set(self.spec.mode09)
        if all(i % 0x20 == 0 for i in infos):
            out = bytearray(b"\x49")
            for i in infos:
                if bitmap_available(supported, i):
                    out += bytes([i]) + bitmap(supported, i)
            return bytes(out) if len(out) > 1 else neg(0x09, NRC_REQUEST_OUT_OF_RANGE)
        if len(infos) != 1:
            return neg(0x09, NRC_SUBFUNCTION_NOT_SUPPORTED)
        fn = self.spec.mode09.get(infos[0])
        if fn is None:
            return neg(0x09, NRC_REQUEST_OUT_OF_RANGE)
        return bytes([0x49, infos[0]]) + fn(self)

    # readiness ---------------------------------------------------------------------------------
    # completion time (s of engine running after a clear) per monitor; None = does not complete in the sim
    MONITOR_TIMES = {"misfire": 25.0, "fuel": 45.0, "components": 15.0, "catalyst": 240.0,
                     "evap": None, "o2": 90.0, "o2_heater": 40.0}
    # PID 01 byte B (bits 0-2) and byte C/D bit per monitor (SAE J1979 PID 01)
    MONITOR_BITS = {"misfire": ("B", 0x01), "fuel": ("B", 0x02), "components": ("B", 0x04),
                    "catalyst": ("C", 0x01), "evap": ("C", 0x04), "o2": ("C", 0x20), "o2_heater": ("C", 0x40)}
    # compression ignition (diesel), SAE J1979 PID 01 byte C/D: NMHC catalyst 0x01, NOx/SCR 0x02, boost pressure 0x08,
    # exhaust gas sensor 0x20, PM filter 0x40, EGR/VVT 0x80; byte B bit 3 says "compression ignition"
    DIESEL_TIMES = {"misfire": 25.0, "fuel": 45.0, "components": 15.0, "nmhc": 200.0, "nox": 150.0, "boost": 30.0,
                    "egs": 90.0, "pm": 240.0, "egr": 60.0}
    DIESEL_BITS = {"misfire": ("B", 0x01), "fuel": ("B", 0x02), "components": ("B", 0x04),
                   "nmhc": ("C", 0x01), "nox": ("C", 0x02), "boost": ("C", 0x08), "egs": ("C", 0x20),
                   "pm": ("C", 0x40), "egr": ("C", 0x80)}

    def _readiness(self) -> str:
        return self.car.profile.readiness

    def _monitors(self) -> tuple[dict, dict]:
        """(bits, times) of the monitors of this car: spark ignition (default), compression ignition, or none (electric)."""
        kind = self._readiness()
        if kind == "compression":
            return self.DIESEL_BITS, self.DIESEL_TIMES
        if kind == "none":
            return {}, {}
        return self.MONITOR_BITS, self.MONITOR_TIMES

    def _monitor_complete(self, name: str) -> bool:
        times = self._monitors()[1]
        if name not in times:
            return True
        if self.cleared_at is None:
            return name != "evap"
        need = times[name]
        return need is not None and self.st.t - self.cleared_at >= need

    def monitor_bytes(self) -> tuple[int, int, int]:
        """(B, C, D) of PID 01 for this ECU."""
        kind = self._readiness()
        if kind == "none":
            return 0x00, 0x00, 0x00           # an electric car has no emission monitors
        if self.key != "ECM":
            return 0x04, 0x00, 0x00   # comprehensive components only, complete
        bits = self._monitors()[0]
        b, c, d = (0x08 if kind == "compression" else 0x00), 0x00, 0x00
        for name, (byte, bit) in bits.items():
            done = self._monitor_complete(name)
            if byte == "B":
                b |= bit
                if not done:
                    b |= bit << 4
            else:
                c |= bit
                if not done:
                    d |= bit
        return b, c, d

    def mil_on(self) -> bool:
        return any(d.status & ST_WIR for d in self.dtcs)

    def tick(self) -> None:
        """Called by the car about once per second: delayed effects after a clear."""
        if getattr(self.car, "service_enabled", False):
            self.car.service.tick(self.key)
        if self.key == "ECM" and self.cleared_at is not None and not self._p0420_rearmed \
                and self._monitor_complete("catalyst"):
            # the worn catalyst fails its monitor again: P0420 comes back as pending
            for d in self.dtcs:
                if d.code == "P0420":
                    d.status = ST_TF | ST_TFTOC | ST_PENDING | ST_TFSLC
            self._p0420_rearmed = True
            log.info("simulatie: katalysatortest opnieuw mislukt, P0420 terug als 'pending'")

    def clear_dtcs(self) -> None:
        """OBD mode 04 / UDS 0x14: clears stored + pending + freeze frame; permanent codes stay."""
        for d in self.dtcs:
            d.status = STATUS_AFTER_CLEAR
            d.snapshot = {}
        self.freeze = None
        self.freeze_dtc = None
        self.cleared_at = self.st.t
        self.cleared_odometer = self.st.odometer_km
        self.warmups_since_clear = 0
        self.distance_since_clear_km = 0.0
        self.minutes_since_clear = 0.0
        self.mil_distance_km = 0.0
        self.mil_minutes = 0.0
        self._p0420_rearmed = False
        log.info("simulatie: foutcodes van %s gewist", self.key)

    # ---- UDS ------------------------------------------------------------------------------------
    async def handle_uds(self, p: bytes, functional: bool) -> bytes | None:
        sid = p[0]
        if sid == 0x10:
            return self._uds_session(p)
        if sid == 0x3E:
            if len(p) != 2:
                return neg(sid, NRC_INCORRECT_LENGTH)
            if p[1] & 0x7F != 0:
                return neg(sid, NRC_SUBFUNCTION_NOT_SUPPORTED)
            return None if p[1] & 0x80 else b"\x7e\x00"
        svc = self.car.service if getattr(self.car, "service_enabled", False) else None
        if svc is not None and svc.handles(self, p):
            return await svc.handle(self, p)       # v6: 0x2F / 0x31 / service 0x2E / 0x27 / 0x19 06 (sim/service_sim.py)
        if sid == 0x22:
            return await self._uds_read_did(p)
        if sid == 0x19:
            return await self._uds_read_dtc(p)
        if sid == 0x14:
            if len(p) != 4:
                return neg(sid, NRC_INCORRECT_LENGTH)
            group = int.from_bytes(p[1:4], "big")
            if group not in (0xFFFFFF, 0xFFFF33):
                return neg(sid, NRC_REQUEST_OUT_OF_RANGE)
            await self._pending(sid, 0.35)
            self.clear_dtcs()
            return b"\x54"
        if sid == 0x2E and self.car.proxi_enabled and (self.key == "BCM" or self.key in self.car.proxi_copies):
            return await self._uds_write_proxi(p)
        if sid == 0x2E and int.from_bytes(p[1:3], "big") in self.spec.settings:
            block = self.spec.settings[int.from_bytes(p[1:3], "big")]
            if self.session != 3:
                return neg(sid, NRC_SERVICE_NOT_IN_SESSION)
            if len(p) - 3 != len(block):
                return neg(sid, NRC_INCORRECT_LENGTH)
            if self.st.speed_kmh > 0.5:
                return neg(sid, NRC_CONDITIONS_NOT_CORRECT)
            block[:] = p[3:]
            return b"\x6e" + p[1:3]
        if sid == 0x27 and self.key == "BCM" and self.car.bcm_lock:
            return self._uds_security(p)
        if sid in WRITE_SERVICES:
            # the simulation is read-only: refused like a real ECU without the right session/conditions
            return neg(sid, NRC_SERVICE_NOT_IN_SESSION if self.session == 1 else NRC_CONDITIONS_NOT_CORRECT)
        return neg(sid, NRC_SERVICE_NOT_SUPPORTED)

    async def _uds_write_proxi(self, p: bytes) -> bytes:
        """0x2E on the Proxi block of the BCM, or on the copy another module keeps (only with proxi=True and no gateway in the way).
        The EPS refuses lane assistance on 3 (byte 166, bits 4-5) and then explains itself under DID 102A, as the owner of a real
        2024 Giulia saw (giuliaforums.com 67657). The NRC it used there is not public: 0x31 is this simulation's choice.
        Order of the checks follows ISO 14229-1: length, session, DID, security, conditions, data length."""
        car = self.car
        if len(p) < 4:
            return neg(0x2E, NRC_INCORRECT_LENGTH)
        if self.session != 3:
            return neg(0x2E, NRC_SERVICE_NOT_IN_SESSION)
        did = int.from_bytes(p[1:3], "big")
        if did != car.proxi_did:
            return neg(0x2E, NRC_REQUEST_OUT_OF_RANGE)
        if car.bcm_lock:
            return neg(0x2E, NRC_SECURITY_ACCESS_DENIED)
        if self.st.speed_kmh > 0.5:
            return neg(0x2E, NRC_CONDITIONS_NOT_CORRECT)       # coding only at standstill
        data = bytes(p[3:])
        if len(data) != car.proxi_len:
            return neg(0x2E, NRC_INCORRECT_LENGTH)
        if self.key == "EPS" and ((data[166] >> 4) & 3 == 3 or (getattr(self, "refuse_proxi", False) and data != self.car.proxi_original)):
            self.proxi_reason = bytes([0xA6, data[166], 0x87])
            return neg(0x2E, NRC_REQUEST_OUT_OF_RANGE)
        await self._pending(0x2E, 0.3)                          # flashing the block takes a moment
        if self.key != "BCM":
            car.proxi_copies[self.key][:] = data
            return b"\x6e" + p[1:3]
        car.proxi[:] = data
        car.proxi_writes.append((self.st.t, data))
        log.info("simulatie: Proxi-blok van %s geschreven (%d bytes)", self.key, len(data))
        return b"\x6e" + p[1:3]

    def _uds_security(self, p: bytes) -> bytes:
        """SecurityAccess on a locked BCM: hands out a seed but never accepts a key (no algorithm exists here)."""
        if len(p) < 2:
            return neg(0x27, NRC_INCORRECT_LENGTH)
        if self.session != 3:
            return neg(0x27, NRC_SERVICE_NOT_IN_SESSION)
        sub = p[1]
        if sub == 0x01:
            return b"\x67\x01" + bytes(self._rng.randrange(1, 256) for _ in range(4))
        if sub == 0x02:
            self._key_fails = self._key_fails + 1
            return neg(0x27, NRC_INVALID_KEY if self._key_fails < 3 else NRC_EXCEEDED_ATTEMPTS)
        return neg(0x27, NRC_SUBFUNCTION_NOT_SUPPORTED)

    def _uds_session(self, p: bytes) -> bytes | None:
        if len(p) != 2:
            return neg(0x10, NRC_INCORRECT_LENGTH)
        sub = p[1] & 0x7F
        if sub in (0x01, 0x03):
            self.session = sub
            if getattr(self.car, "service_enabled", False):
                self.car.service.on_session(self.key, sub)
            if p[1] & 0x80:
                return None
            return bytes([0x50, sub]) + P2_MS.to_bytes(2, "big") + P2_STAR_10MS.to_bytes(2, "big")
        if sub == 0x02:
            return neg(0x10, NRC_CONDITIONS_NOT_CORRECT)   # programming: never in the simulation
        return neg(0x10, NRC_SUBFUNCTION_NOT_SUPPORTED)

    async def _uds_read_did(self, p: bytes) -> bytes:
        if len(p) < 3 or (len(p) - 1) % 2:
            return neg(0x22, NRC_INCORRECT_LENGTH)
        if self.spec.slow and self._rng.random() < 0.3:
            await self._pending(0x22, 0.15)
        out = bytearray(b"\x62")
        for i in range(1, len(p), 2):
            did = int.from_bytes(p[i:i + 2], "big")
            data = self.read_did(did)
            if data is not None:
                out += p[i:i + 2] + data
        if len(out) == 1:
            return neg(0x22, NRC_REQUEST_OUT_OF_RANGE)
        return bytes(out)

    def read_did(self, did: int) -> bytes | None:
        if did in self.spec.extended_only_dids and self.session == 1:
            return None
        v = self.spec.dids.get(did)
        if v is None:
            v = COMMON_DIDS.get(did)
        if v is None:
            return None
        return v(self) if callable(v) else v

    async def _uds_read_dtc(self, p: bytes) -> bytes:
        if len(p) < 2:
            return neg(0x19, NRC_INCORRECT_LENGTH)
        sub = p[1]
        if sub in (0x01, 0x02):
            if len(p) != 3:
                return neg(0x19, NRC_INCORRECT_LENGTH)
            mask = p[2]
            hits = [d for d in self.dtcs if d.status & mask]
            if sub == 0x01:
                return bytes([0x59, 0x01, AVAILABILITY_MASK, 0x01]) + u16(len(hits))
            return bytes([0x59, 0x02, AVAILABILITY_MASK]) + b"".join(d.uds_bytes() + bytes([d.status]) for d in hits)
        if sub == 0x0A:
            if len(p) != 2:
                return neg(0x19, NRC_INCORRECT_LENGTH)
            await self._pending(0x19, 0.2)
            return bytes([0x59, 0x0A, AVAILABILITY_MASK]) + b"".join(
                d.uds_bytes() + bytes([d.status]) for d in self.dtcs)
        if sub == 0x14:            # fault detection counters: a fault that is building up, no code yet
            building = [("P0301", 0x00, 85), ("P0455", 0x00, 0xF0)] if self.key == "ECM" else []
            return b"\x59\x14" + b"".join(dtc_obd_bytes(c) + bytes([ftb, n]) for c, ftb, n in building)
        if sub == 0x04:
            if len(p) != 6:
                return neg(0x19, NRC_INCORRECT_LENGTH)
            want, rec = bytes(p[2:5]), p[5]
            for d in self.dtcs:
                if d.uds_bytes() == want:
                    out = bytearray(b"\x59\x04" + want + bytes([d.status]))
                    if d.snapshot and rec in (0x01, 0xFF):
                        out += bytes([0x01, len(d.snapshot)])
                        for did, data in d.snapshot.items():
                            out += did.to_bytes(2, "big") + data
                    elif rec not in (0x01, 0xFF):
                        return neg(0x19, NRC_REQUEST_OUT_OF_RANGE)
                    return bytes(out)
            return neg(0x19, NRC_REQUEST_OUT_OF_RANGE)
        return neg(0x19, NRC_SUBFUNCTION_NOT_SUPPORTED)


def neg(sid: int, nrc: int) -> bytes:
    return bytes([0x7F, sid, nrc])


# ---- OBD mode 01 values -------------------------------------------------------------------------
def mode01_value(pid: int, ecu: SimEcu) -> bytes | None:   # noqa: C901 - a plain table
    st = ecu.st
    run = st.engine_running
    if pid == 0x01:
        confirmed = [d for d in ecu.dtcs if d.emission and d.status & ST_CONFIRMED]
        a = (0x80 if ecu.mil_on() else 0) | min(0x7F, len(confirmed))
        b, c, d = ecu.monitor_bytes()
        return bytes([a, b, c, d])
    if pid == 0x03:
        if not run:
            return b"\x00\x00"
        if st.closed_loop:
            return b"\x02\x00"
        return b"\x04\x00" if st.phase == "brake" else b"\x01\x00"
    if pid == 0x04:
        return pct(st.load_pct)
    if pid == 0x05:
        return u8(st.coolant_c + 40)
    if pid in (0x06, 0x08):
        return trim(st.stft_pct)
    if pid in (0x07, 0x09):
        return trim(st.ltft_pct)
    if pid == 0x0B:
        return u8(st.map_kpa)
    if pid == 0x0C:
        return u16(st.rpm * 4)
    if pid == 0x0D:
        return u8(st.speed_kmh)
    if pid == 0x0E:
        return u8((st.timing_deg + 64) * 2)
    if pid == 0x0F:
        return u8(st.iat_c + 40)
    if pid == 0x10:
        return u16(st.maf_gs * 100)
    if pid == 0x11:
        return pct(st.throttle_pct)
    if pid == 0x13:
        return b"\x03"                     # bank 1 sensors 1 and 2
    if pid == 0x15:
        return u8(st.o2_b1s2_v * 200) + b"\xff"   # downstream sensor not used for trim
    if pid == 0x1C:
        return b"\x06"                     # EOBD (Europe)
    if pid == 0x1F:
        return u16(st.run_time_s)
    if pid == 0x21:
        return u16(ecu.mil_distance_km + (st.trip_km if ecu.mil_on() else 0))
    if pid == 0x23:
        return u16(st.fuel_rail_kpa / 10)
    if pid == 0x2E:
        return pct(18.0 if run and st.closed_loop else 0.0)
    if pid == 0x2F:
        return pct(st.fuel_level_pct)
    if pid == 0x30:
        if ecu.cleared_at is None:
            return u8(ecu.warmups_since_clear)
        return u8(1 if st.coolant_c > 70 else 0)
    if pid == 0x31:
        if ecu.cleared_at is None:
            return u16(ecu.distance_since_clear_km + st.trip_km)
        return u16(st.odometer_km - ecu.cleared_odometer)
    if pid == 0x33:
        return u8(st.baro_kpa)
    if pid == 0x34:
        current_ma = (st.lambda_meas - 1.0) * 2.5
        return u16(st.lambda_meas * 32768) + u16((current_ma + 128) * 256)
    if pid == 0x3C:
        return u16((st.cat_c + 40) * 10)
    if pid == 0x41:
        b, c, d = ecu.monitor_bytes()
        enabled = c if run else 0
        return bytes([0x00, (b & 0x07) | ((0x07 if st.run_time_s < 30 else 0x00) << 4), enabled,
                      enabled if st.run_time_s < 240 else (d & enabled)])
    if pid == 0x42:
        return u16(st.battery_v * 1000)
    if pid == 0x43:
        return u16(st.load_pct * 255 / 100)
    if pid == 0x44:
        return u16(st.lambda_cmd * 32768)
    if pid == 0x45:
        return pct(max(0.0, st.throttle_pct - 4.5))
    if pid == 0x46:
        return u8(st.ambient_c + 40)
    if pid == 0x47:
        return pct(st.throttle_pct * 0.98)
    if pid == 0x49:
        return pct(15.0 + 0.66 * st.pedal_pct)
    if pid == 0x4A:
        return pct(7.5 + 0.33 * st.pedal_pct)
    if pid == 0x4C:
        return pct(st.throttle_pct)
    if pid == 0x4D:
        return u16(ecu.mil_minutes + (st.run_time_s / 60 if ecu.mil_on() else 0))
    if pid == 0x4E:
        if ecu.cleared_at is None:
            return u16(ecu.minutes_since_clear + st.t / 60)
        return u16((st.t - ecu.cleared_at) / 60)
    if pid == 0x51:
        return bytes([ecu.car.fuel_code])     # 04 = diesel, 01 = gasoline, 08 = electric, 11 = hybrid gasoline
    if pid == 0x7C and ecu.car.diesel:
        # DPF temperatures (J1979 layout, as decoded by kb/pids.py): A = sensors present (bank 1 inlet + outlet), then four
        # 2-byte values (256 B + C) / 10 - 40 degC. INVENTED here: a smooth function of load and rpm, no regeneration.
        inlet = st.ambient_c + 0.45 * max(0.0, st.coolant_c - st.ambient_c) + 3.1 * st.load_pct + 0.03 * st.rpm if run else st.ambient_c
        outlet = max(st.ambient_c, inlet - 14.0 - 0.02 * st.load_pct) if run else st.ambient_c
        raw = lambda c: u16((c + 40.0) * 10.0)
        return bytes([0x03]) + raw(inlet) + raw(outlet) + raw(st.ambient_c) + raw(st.ambient_c)
    if pid == 0x5B:
        return pct(st.soc_pct)             # hybrid / electric battery pack remaining life (A * 100 / 255 %)
    if pid == 0xB2:
        return pct(91.0)                   # state of health of the drive battery (A * 100 / 255 %)
    if pid == 0x5C:
        return u8(st.oil_c + 40)
    if pid == 0x5E:
        return u16(st.fuel_rate_lh * 20)
    if pid == 0x61:
        return u8(st.driver_torque_pct + 125)
    if pid == 0x62:
        return u8(st.actual_torque_pct + 125)
    if pid == 0x63:
        return u16(400)                    # reference torque, Nm
    if pid == 0x64:
        # engine percent torque data (J1979-DA): idle point + 4 reference points, each A-125 %. Fixed demo values
        # of the torque curve (what the ECU would publish), not derived from the drive cycle.
        return bytes(int(v) + 125 for v in (6, 62, 88, 100, 94))
    if pid == 0x8E:
        # friction torque (A-125 %): engine drag grows with rpm and when cold
        cold = max(0.0, (70.0 - st.coolant_c) / 50.0)
        return u8((8.0 + 10.0 * min(1.0, st.rpm / 6000.0) + 8.0 * cold) + 125) if run else u8(125)
    if pid == 0xA4:
        # transmission actual gear as a ratio, (256 C + D) / 1000 (Wikipedia "OBD-II PIDs", row A4). Bytes A/B: the
        # "supported" flag per the same row; both bit 0 and bit 1 of A are set because the table is ambiguous
        # ("[A1]==Supported"). 0 = neutral/park/engine off. Reverse is the unsigned ratio 3.317, close to 2nd gear.
        if not run or st.gear == 0:
            ratio = 0.0
        elif st.gear < 0:
            ratio = REVERSE_RATIO
        else:
            ratio = GEAR_RATIOS[st.gear - 1]
        return bytes([0x03, 0x00]) + u16(ratio * 1000)
    if pid == 0xA6:
        return u32(st.odometer_km * 10)
    return None


# ---- UDS data identifiers -------------------------------------------------------------------------
def _session(ecu: SimEcu) -> bytes:
    return bytes([ecu.session])


COMMON_DIDS: dict[int, DidValue] = {
    0xF190: lambda e: e.car.vin.encode("ascii"),
    0xF186: _session,
    0xF18A: b"SIMULATIE",
}


def _ident(key: str, part: str, hw: str, sw: str, system: str) -> dict[int, DidValue]:
    return {
        0xF187: ascii_bytes(part),
        0xF18C: ascii_bytes(f"SIM952{key}{zlib.crc32(key.encode()) % 100000:05d}"),
        0xF191: ascii_bytes(hw),
        0xF195: ascii_bytes(sw),
        0xF197: ascii_bytes(system),
        0xF19E: ascii_bytes(f"SIM_{key}_952_MY24.odx"),
    }


def _freeze_values() -> dict[int, bytes]:
    """Freeze frame stored with P0420 (mode 02 frame 0)."""
    return {0x03: b"\x02\x00", 0x04: pct(41.2), 0x05: u8(91 + 40), 0x06: trim(1.6), 0x07: trim(3.1),
            0x0B: u8(84), 0x0C: u16(2480 * 4), 0x0D: u8(92), 0x0E: u8((24.5 + 64) * 2), 0x0F: u8(18 + 40),
            0x11: pct(22.0)}


def _snapshot(rpm: float, kmh: float, coolant: float) -> dict[int, bytes]:
    # ISO 14229-1 / ISO 27145 OBD-mapped DIDs F4xx = mode 01 PID xx
    return {0xF40C: u16(rpm * 4), 0xF40D: u8(kmh), 0xF405: u8(coolant + 40)}


def _ipt(ecu: SimEcu) -> bytes:
    counters = (312, 1043, 198, 287, 0, 0, 205, 287, 0, 0, 0, 0, 0, 0, 41, 287, 201, 287, 0, 0)
    return bytes([len(counters)]) + b"".join(u16(c) for c in counters)


def _ecu_name(text: str) -> Callable[[SimEcu], bytes]:
    return lambda e: b"\x01" + ascii_bytes(text, 20)


def build_specs(car: "VirtualCar | None" = None) -> list[EcuSpec]:
    """The ECU descriptions. `car` (optional) switches on the option-dependent PIDs and DIDs. Another car than the
    Giulia (`car.profile`, see cars.py) brings its own list."""
    if car is not None and car.profile.name != "giulia":
        from .cars import build_profile_specs
        return build_profile_specs(car)
    gear_pid = bool(car and car.gear_pid_enabled)
    torque_pids = bool(car and car.torque_pids_enabled)
    proxi_did = car.proxi_did if car is not None and car.proxi_enabled else None
    ecm_mode01 = {0x01, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x13,
                  0x15, 0x1C, 0x1F, 0x21, 0x23, 0x2E, 0x2F, 0x30, 0x31, 0x33, 0x34, 0x3C, 0x41, 0x42, 0x43, 0x44,
                  0x45, 0x46, 0x47, 0x49, 0x4A, 0x4C, 0x4D, 0x4E, 0x51, 0x5C, 0x5E, 0x61, 0x62, 0x63, 0xA6}
    if torque_pids:
        ecm_mode01 = ecm_mode01 | {0x64, 0x8E}
    ecm = EcuSpec(
        key="ECM", name="Motorregeling 2.2 diesel (simulatie)" if car is not None and car.diesel else "Motorregeling 2.0 turbo (simulatie)", address=0x10, obd=True, tx11=0x7E0, latency=0.004,
        dids={**_ident("ECM", "50557591AB", "SIMHW-ECM-01", "SIM 24.11.2", "MOTORREGELING SIMULATIE"),
              0xF40C: lambda e: u16(e.st.rpm * 4),
              0xF40D: lambda e: u8(e.st.speed_kmh),
              0xF405: lambda e: u8(e.st.coolant_c + 40),
              0x1940: lambda e: u16(e.st.battery_v * 1000),
              0x1E10: bytes.fromhex("0312F6000A1C")},
        extended_only_dids={0x1E10},
        dtcs=[Dtc("P0420", 0x00, ST_CONFIRMED | ST_TFSLC | ST_WIR, permanent=True,
                  snapshot=_snapshot(2480, 92, 91)),
              Dtc("P0300", 0x00, ST_PENDING | ST_TFSLC, snapshot=_snapshot(1850, 64, 88)),
              Dtc("P0171", 0x00, 0x00),
              Dtc("P0128", 0x00, 0x00)],
        mode01=ecm_mode01 | ({0x7C} if car is not None and car.diesel else set()),
        mode09={0x02: lambda e: b"\x01" + e.car.vin.encode("ascii"),
                0x04: lambda e: b"\x02" + ascii_bytes("SIMECM952R24A101", 16) + ascii_bytes("SIMEOBD952R24F02", 16),
                0x06: lambda e: b"\x02" + bytes.fromhex("1A7C3E91") + bytes.fromhex("00005B2E"),
                0x08: _ipt,
                0x0A: _ecu_name("ECM\x00-Simulatie motor")},
        mode06=[(0x01, 0x05, 0x10, 62, 0, 120), (0x01, 0x06, 0x10, 71, 0, 120),
                (0x02, 0x07, 0x0A, 820, 0, 3279), (0x02, 0x08, 0x0A, 6967, 4918, 0xFFFF),
                (0x21, 0x80, 0x01, 180, 0, 160),          # catalyst ratio above the limit -> P0420
                (0xA1, 0x0B, 0x24, 12, 0, 0xFFFF), (0xA1, 0x0C, 0x24, 4, 0, 0xFFFF),
                (0xA2, 0x0B, 0x24, 1, 0, 0xFFFF), (0xA2, 0x0C, 0x24, 0, 0, 0xFFFF),
                (0xA3, 0x0B, 0x24, 9, 0, 0xFFFF), (0xA3, 0x0C, 0x24, 3, 0, 0xFFFF),
                (0xA4, 0x0B, 0x24, 1, 0, 0xFFFF), (0xA4, 0x0C, 0x24, 1, 0, 0xFFFF),
                (0xA5, 0x0B, 0x24, 1, 0, 0xFFFF), (0xA5, 0x0C, 0x24, 0, 0, 0xFFFF)],
    )
    tcm = EcuSpec(
        key="TCM", name="Automaatbak ZF 8HP (simulatie)", address=0x18, obd=True, tx11=0x7E1, latency=0.009,
        dids={**_ident("TCM", "50550867AC", "SIMHW-TCM-8HP", "SIM 8HP 7.3", "AUTOMAATBAK SIMULATIE"),
              0x2001: lambda e: u8(0xFF if e.st.gear < 0 else e.st.gear),     # 0xFF = R
              0x2002: lambda e: u8(e.st.atf_c + 40)},
        dtcs=[Dtc("P1750", 0x00, ST_CONFIRMED | ST_TFSLC, snapshot=_snapshot(2100, 48, 85)),
              Dtc("P0700", 0x00, 0x00)],
        mode01={0x01, 0x0D, 0x1C} | ({0xA4} if gear_pid else set()),
        mode09={0x04: lambda e: b"\x01" + ascii_bytes("SIMTCM8HP50R24C3", 16),
                0x06: lambda e: b"\x01" + bytes.fromhex("C4128807"),
                0x0A: _ecu_name("TCM\x00-Simulatie bak")},
    )
    abs_ = EcuSpec(
        key="ABS", name="ABS/ESC (simulatie)", address=0x28, latency=0.007, fc_bs=8, fc_stmin=5,
        dids={**_ident("ABS", "50551234AA", "SIMHW-ESC-9", "SIM ESC 3.1", "ABS ESC SIMULATIE"),
              0x2B01: lambda e: b"".join(u16(e.st.speed_kmh * 100) for _ in range(4)),
              0x2B02: lambda e: u16(e.st.brake_bar * 10)},
        dtcs=[Dtc("C0035", 0x29, ST_CONFIRMED | ST_TFSLC, emission=False, snapshot=_snapshot(900, 7, 60))],
    )
    eps = EcuSpec(
        key="EPS", name="Elektrische stuurbekrachtiging (simulatie)", address=0x30, latency=0.006,
        dids={**_ident("EPS", "50552210AB", "SIMHW-EPS-2", "SIM EPS 5.0", "STUURBEKRACHTIGING SIMULATIE"),
              0x3001: lambda e: int(round(e.st.steering_deg * 10)).to_bytes(2, "big", signed=True),
              0x3002: lambda e: u8(e.st.driver_torque_pct)},
    )
    bcm = EcuSpec(
        key="BCM", name="Bodycomputer (simulatie)", address=0x40, latency=0.012, fc_bs=4, fc_stmin=10,
        dids={**_ident("BCM", "50553321AD", "SIMHW-BCM-4", "SIM BCM 12.2", "BODYCOMPUTER SIMULATIE"),
              0x4001: lambda e: bytes([0x40 | sum(1 << i for i, k in enumerate(e.car.body.doors) if e.car.body.doors[k])]),
              # bit 6 = locked; low bits = FL FR RL RR TRUNK HOOD open (0x40: all closed, locked)
              0x4002: lambda e: bytes([0x01 | (0x10 if e.st.turn_left else 0)]),
              0x4003: lambda e: u8(e.st.ambient_c + 40),
              **({proxi_did: lambda e: bytes(e.car.proxi)} if proxi_did is not None else {})},
    )
    ipc = EcuSpec(
        key="IPC", name="Instrumentenpaneel (simulatie)", address=0x60, latency=0.010,
        dids={**_ident("IPC", "50554400AA", "SIMHW-IPC-7", "SIM IPC 9.4", "INSTRUMENTENPANEEL SIMULATIE"),
              0x6001: lambda e: int(e.st.odometer_km).to_bytes(3, "big"),
              0x6002: lambda e: u8(e.st.fuel_level_pct),
              0x6003: lambda e: u16(8750)},
        dtcs=[Dtc("U0100", 0x87, ST_CONFIRMED | ST_TFSLC, emission=False, snapshot=_snapshot(0, 0, 21))],
    )
    radar = EcuSpec(
        key="RADAR", name="ACC-radar voorzijde (simulatie)", address=0xA5, latency=0.015, slow=True,
        dids={**_ident("RADAR", "50555500AB", "SIMHW-RDR-77", "SIM RDR 2.8", "ACC RADAR SIMULATIE"),
              0xA501: lambda e: (-12).to_bytes(2, "big", signed=True),     # alignment -0.12 deg
              0xA502: lambda e: bytes([0x02 if e.st.cruise_active else 0x00])},
    )
    camera = EcuSpec(
        key="CAMERA", name="Voorruitcamera (simulatie)", address=0xA6, latency=0.011,
        dids={**_ident("CAMERA", "50556600AA", "SIMHW-CAM-3", "SIM CAM 4.1", "CAMERA SIMULATIE"),
              0xA601: lambda e: b"\x03",      # both lane lines detected
              0xA602: lambda e: b"\x00"},     # calibrated
    )
    specs = [ecm, tcm, abs_, eps, bcm, ipc, radar, camera]
    if proxi_did is not None:
        for spec in specs:
            if spec.key in car.proxi_copies:
                spec.dids[proxi_did] = lambda e: bytes(e.car.proxi_copies[e.key])
        eps.dids[0x102A] = lambda e: getattr(e, "proxi_reason", b"\0\0\0")
    if car is not None and car.obdb_enabled:
        from . import giorgio_petrol
        specs += _obdb_specs(car, ecm, tcm, eps, bcm)
        ipc.dids.update(giorgio_petrol.CLUSTER)
        if car.diesel:
            ecm.dids.update(giorgio_petrol.DIESEL)
    if car is not None and getattr(car, "service_enabled", False):
        car.service.extend_specs(specs)      # v6: EPB, RF hub, service DIDs, extra DTCs (sim/service_sim.py)
        from . import odo_tpms_sim
        odo_tpms_sim.extend_specs(specs, car)      # v7: sim km DIDs + tyre sensors (sim/odo_tpms_sim.py)
    return specs


def _obdb_specs(car: "VirtualCar", ecm: EcuSpec, tcm: EcuSpec, eps: EcuSpec, bcm: EcuSpec) -> list[EcuSpec]:
    """Answers in the shape of a subset of OBDb's Alfa-Romeo signal set (see obdb_alfa.py). The TCM and EPS get extra
    DIDs; a 29-bit alias of the TCM (OBDb header DA18) exists when OBD itself runs on 11-bit ids; the RF hub (DAC7) is new."""
    from . import giorgio_petrol, obdb_alfa
    d = obdb_alfa.dids_for(car)
    d["TCM29"].update(giorgio_petrol.GEARBOX)
    d["RFHUB"].update(giorgio_petrol.TYRES)
    bcm.dids.update(giorgio_petrol.BODY)
    tcm.dids.update(d["TCM"])
    eps.dids.update(d["EPS"])
    extra: list[EcuSpec] = []
    if not car.diesel:                        # the values of the 2.0 petrol, on the address the real engine computer uses for them
        if car.extended:
            ecm.dids.update(giorgio_petrol.ENGINE)
        else:
            extra.append(EcuSpec(key="ECM29", name="Motorcomputer op 29-bit adres (simulatie)", address=0x10, latency=0.009,
                                 dids={**_ident("ECM", "50557591AB", "SIMHW-ECM-01", "SIM 24.11.2", "MOTORREGELING SIMULATIE"), **giorgio_petrol.ENGINE}))
    if car.extended:
        tcm.dids.update(d["TCM29"])           # the TCM already is 0x18DA18F1
    else:
        extra.append(EcuSpec(
            key="TCM29", name="Automaatbak op 29-bit adres (simulatie)", address=0x18, latency=0.009,
            dids={**_ident("TCM", "50550867AC", "SIMHW-TCM-8HP", "SIM 8HP 7.3", "AUTOMAATBAK SIMULATIE"), **d["TCM29"]}))
    extra.append(EcuSpec(
        key="RFHUB", name="RF-hub: banden en deuren (simulatie)", address=0xC7, latency=0.010,
        dids={**_ident("RFHUB", "50557700AA", "SIMHW-RFH-5", "SIM RFH 1.9", "RF-HUB BANDEN DEUREN SIMULATIE"),
              **d["RFHUB"]}))
    return extra


def build_ecus(car: "VirtualCar", extended: bool) -> list[SimEcu]:
    """ECM/TCM use the car's OBD addressing (11- or 29-bit); the other ECUs of the Giulia are 29-bit only (Giorgio
    style). Other cars say per module what they use (EcuSpec.ext)."""
    ecus = []
    for spec in build_specs(car):
        ext = spec.ext if spec.ext is not None else (extended if spec.obd else True)
        ecu = SimEcu(car, spec, extended=ext)
        if spec.key == "ECM":
            if car.profile.name == "giulia":
                ecu.freeze = _freeze_values()
                ecu.freeze_dtc = "P0420"
            else:
                from .cars import freeze_frame
                ecu.freeze, ecu.freeze_dtc = freeze_frame(spec)
        ecus.append(ecu)
    if getattr(car, "tune_ecu_enabled", False) and car.profile.name == "giulia":
        from .tune_ecu import build_tune_ecu      # docs/V4.md: fake flashable engine computer (family "sim")
        ecus.append(build_tune_ecu(car))
    return ecus
