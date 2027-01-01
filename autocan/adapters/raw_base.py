"""RawCanAdapter: shared base for adapters that see raw CAN frames (GVRET, python-can, simulator).

Subclasses implement `_open() -> AdapterInfo`, `_close()`, `_send(frame)` and call `self._dispatch(frame)` on the
event loop for every received frame. This base provides connect/close, diagnostics over ISO-TP (11- and 29-bit
normal addressing, an address byte in front of each frame (extended/mixed addressing), functional multi-ECU collection, flow control, 0x78 responsePending), the raw monitor with
bus selection and (id, mask) filters, and send_frame with the listen-only guard.

Addressing (ISO 15765-4): functional 0x7DF -> responders 0x7E8-0x7EF (physical request id = rx - 8);
29-bit functional 0x18DB33F1 -> responders 0x18DAF1xx (physical request id 0x18DAxxF1).
Timing: P2CAN max 50 ms, P2*CAN 5000 ms after 0x78 (ISO 15765-4 / ISO 14229-2).
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import AsyncIterator, Callable

from ..core.adapter import Adapter, FrameCallback
from ..core.model import (OBD_FUNCTIONAL_11, OBD_FUNCTIONAL_29, AdapterError, AdapterInfo, AdapterTimeout,
                          Blocked, BusError, BusInfo, Busy, CanFrame, Capability, DiagRequest, DiagResponse,
                          NoData, NotConnected, StillPending, ext_reply_byte, physical_response_id)
from ..protocols import isotp

log = logging.getLogger("autocan.adapters.raw")

P2_STAR = 5.0                 # responsePending extension (rule 2 of the Adapter contract)
FUNCTIONAL_SETTLE = 0.10      # after the first functional answer, wait this long for other ECUs (2 x P2CAN)
TX_TIMEOUT = 2.0
CLOSE_TIMEOUT = 5.0
GATE_TIMEOUT = 15.0
FULL_WINDOW_EVERY = 20        # a repeated functional request still waits the full window every Nth time
QUEUE_MAX = 4096
ACTIVITY_MAX_AGE = 5.0        # a passive bus may only go active after valid frames were heard this recently
ACTIVITY_WAIT = 2.0           # how long the first request/send waits for such traffic before it is refused

_RESP_11 = (0x7E8, 0x7EF)
_RESP_29 = (0x18DAF100, 0x18DAF1FF)


def peer_tx_id(rx_id: int, extended: bool) -> int:
    """Physical request id belonging to a responder id (0x7E8 -> 0x7E0, 0x18DAF110 -> 0x18DA10F1)."""
    if extended:
        return physical_response_id(rx_id, True)   # swapping target/source bytes is symmetric
    return rx_id - 8


def _opt_int(v, default: int | None) -> int | None:
    if v is None:
        return default
    if isinstance(v, str):
        v = v.strip().lower()
        if v in ("", "none", "off"):
            return None
        return int(v, 16) if v.startswith("0x") else int(v)
    return int(v)


class _Listener:
    __slots__ = ("bus", "extended", "ids", "lo", "hi", "queue", "dropped", "address")

    def __init__(self, bus: int, extended: bool, ids: set[int] | None = None,
                 rng: tuple[int, int] | None = None, address: int | None = None):
        self.address = address       # only frames that start with this byte; it is taken off
        self.bus = bus
        self.extended = extended
        self.ids = ids or set()
        self.lo, self.hi = rng if rng else (1, 0)
        self.queue: asyncio.Queue[CanFrame | None] = asyncio.Queue(QUEUE_MAX)
        self.dropped = 0

    def wants(self, f: CanFrame) -> bool:
        return (f.bus == self.bus and f.extended == self.extended
                and (f.arb_id in self.ids or self.lo <= f.arb_id <= self.hi)
                and (self.address is None or (len(f.data) > 1 and f.data[0] == self.address)))

    def push(self, item: CanFrame | None) -> None:
        if item is not None and self.address is not None:
            item = replace(item, data=item.data[1:])
        try:
            self.queue.put_nowait(item)
        except asyncio.QueueFull:
            self.dropped += 1
            if self.dropped in (1, 100, 10000):
                log.warning("diagnose-wachtrij vol, %d frames verworpen", self.dropped)


class _BusGate:
    """Functional requests run alone on a bus; physical ones may run in parallel (one per tx id).

    Release is synchronous so cancellation can never leak the gate.
    """

    def __init__(self) -> None:
        self.phys = 0
        self.func = False
        self.func_waiting = 0
        self._waiters: list[asyncio.Future] = []

    def _wake(self) -> None:
        for fut in self._waiters:
            if not fut.done():
                fut.set_result(None)
        self._waiters.clear()

    async def _wait(self, pred) -> None:
        loop = asyncio.get_running_loop()
        while not pred():
            fut = loop.create_future()
            self._waiters.append(fut)
            try:
                await fut
            finally:
                if fut in self._waiters:
                    self._waiters.remove(fut)

    async def acquire_func(self) -> None:
        self.func_waiting += 1
        try:
            await self._wait(lambda: not self.func and self.phys == 0)
        finally:
            self.func_waiting -= 1
            self._wake()
        self.func = True

    def release_func(self) -> None:
        self.func = False
        self._wake()

    async def acquire_phys(self) -> None:
        await self._wait(lambda: not self.func and self.func_waiting == 0)
        self.phys += 1

    def release_phys(self) -> None:
        self.phys -= 1
        self._wake()


class Conversation:
    """See RawCanAdapter.conversation."""

    def __init__(self, adapter: "RawCanAdapter", lst: _Listener):
        self._ad, self._lst = adapter, lst

    def listen(self, *ids: int) -> None:
        self._lst.ids = set(ids)

    async def send(self, arb_id: int, data: bytes) -> None:
        await self._ad._tx(self._ad._mk(arb_id, data, self._lst.bus, self._lst.extended))

    async def recv(self, timeout: float) -> CanFrame | None:
        """The next frame from one of the ids, or None when `timeout` passes."""
        try:
            async with asyncio.timeout(timeout):
                frame = await self._lst.queue.get()
        except TimeoutError:
            return None
        if frame is None:
            raise NotConnected(_t("Verbinding met de adapter verbroken."))
        return frame


class RawCanAdapter(Adapter):
    """Base for raw-frame adapters. See module docstring."""

    kind = "raw"
    connect_timeout: float = 20.0

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        o = self.options
        self.padding: int | None = _opt_int(o.get("padding", isotp.PAD_DEFAULT), None)
        self.isotp_fd: bool = bool(o.get("isotp_fd", False))
        self.isotp_brs: bool = bool(o.get("isotp_brs", True))
        self.tx_dl: int = 64 if self.isotp_fd else 8
        self.fc_block_size: int = int(o.get("isotp_bs", 0))
        self.fc_stmin: int = int(o.get("isotp_stmin", 0))
        self.functional_settle: float = float(o.get("functional_settle", FUNCTIONAL_SETTLE))
        self.n_cr: float = float(o.get("n_cr", isotp.N_CR_DEFAULT))
        self.n_bs: float = float(o.get("n_bs", isotp.N_BS_DEFAULT))
        ext = o.get("extended")
        self._ext_default: bool | None = None if ext in (None, "auto") else bool(ext)
        self._ext_learned: dict[int, bool] = {}
        self._connected = False
        self._closing = False
        self._listeners: set[_Listener] = set()
        self._gates: dict[int, _BusGate] = {}
        self._tx_locks: dict[tuple[int, int, int | None], asyncio.Lock] = {}
        self._monitor_cb: FrameCallback | None = None
        self._monitor_bus: int | None = None
        self._monitor_filters: list[tuple[int, int]] | None = None
        self._monitor_errors = 0
        self._last_rx: dict[int, float] = {}
        # buses we put in listen-only ourselves at connect: switched to active on the first request/send there
        self._auto_passive: set[int] = set()
        self.activity_wait: float = float(o.get("activity_wait", ACTIVITY_WAIT))
        # functional request -> ECUs that answered last time (lets repeated live polls finish early)
        self._func_known: dict[tuple[int, bool, bytes], tuple[frozenset, int]] = {}
        # (bus, id) -> "this frame is a value the module sends by itself" (protocols/periodic.py): not an answer to a question
        self.unasked: dict[tuple[int, int], Callable[[bytes], bool]] = {}
        self.rx_count = self.tx_count = self.error_count = self.fd_count = 0

    # ---- subclass hooks ------------------------------------------------------------------------
    async def _open(self) -> AdapterInfo:
        raise NotImplementedError

    async def _close(self) -> None:
        raise NotImplementedError

    async def _send(self, frame: CanFrame) -> None:
        raise NotImplementedError

    # ---- lifecycle -----------------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._connected and not self._lost_reported

    async def connect(self) -> AdapterInfo:
        if self._connected and not self._lost_reported and self.info:
            return self.info
        if self._connected:
            await self.close()
        self._reset_lost()
        self._closing = False
        try:
            async with asyncio.timeout(self.connect_timeout):
                info = await self._open()
        except TimeoutError as e:
            await self._safe_close()
            raise AdapterTimeout(_t("De adapter reageert niet bij het verbinden (time-out).")) from e
        except AdapterError:
            await self._safe_close()
            raise
        except asyncio.CancelledError:
            await self._safe_close()
            raise
        except Exception as e:
            log.exception("verbinden mislukt")
            await self._safe_close()
            raise AdapterError(_t("Verbinden mislukt: {e}", e=e)) from e
        info.capabilities |= {Capability.DIAG, Capability.SNIFF, Capability.SEND}
        if len(info.buses) > 1:
            info.capabilities.add(Capability.MULTI_BUS)
        if not info.buses:
            info.buses = [BusInfo(0, "CAN0", 500_000, listen_only=True)]   # fail closed: never start active
        self.info = info
        self._connected = True
        log.info("verbonden: %s (%s)", info.name, info.address)
        return info

    async def close(self) -> None:
        self._closing = True
        self._connected = False
        self._monitor_cb = None
        self._wake_listeners()
        await self._safe_close()

    async def _safe_close(self) -> None:
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await self._close()
        except TimeoutError:
            log.warning("adapter sluiten duurde te lang; verder zonder")
        except AdapterError as e:
            log.warning("fout bij sluiten: %s", e)
        except Exception:
            log.exception("onverwachte fout bij sluiten")

    def _lost(self, reason: str) -> None:
        if self._lost_reported or self._closing or not self._connected:
            return            # during connect() the failure is raised by connect() itself
        self._wake_listeners()
        super()._lost(reason)

    def _wake_listeners(self) -> None:
        for lst in list(self._listeners):
            lst.push(None)

    # ---- buses ---------------------------------------------------------------------------------
    def _bus_info(self, bus: int) -> BusInfo:
        if not self.info:
            raise NotConnected(_t("Geen adapter verbonden."))
        for b in self.info.buses:
            if b.index == bus:
                return b
        raise AdapterError(_t("Bus {bus} bestaat niet op deze adapter.", bus=bus))

    async def _ensure_tx(self, bus: int) -> None:
        """Passive-by-default buses become active (ACK + transmit) only when something is really sent on them,
        and only after valid frames were heard on that bus at its configured bitrate (a controller at the wrong
        bitrate ACKs/sends error frames on a live bus)."""
        b = self._bus_info(bus)
        if b.listen_only and bus in self._auto_passive:
            await self._require_traffic(b)
            log.info("Bus '%s' gaat van meeluisteren naar actief (eerste verzoek/bericht)", b.name)
            await self.configure_bus(bus, listen_only=False)
            self._auto_passive.discard(bus)
        self._check_tx_allowed(bus)

    def _heard_recently(self, bus: int) -> bool:
        t = self.bus_activity(bus)
        return t is not None and 0 <= time.time() - t <= ACTIVITY_MAX_AGE

    async def _require_traffic(self, b: BusInfo) -> None:
        """Raise Blocked unless valid frames were received on this bus in the last ACTIVITY_MAX_AGE seconds.

        Waits up to `activity_wait` seconds (right after connecting nothing may have arrived yet).
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, self.activity_wait)
        while not self._heard_recently(b.index):
            if loop.time() >= deadline:
                speed = f"{b.bitrate / 1000:g} kbit/s" if b.bitrate else "een onbekende snelheid"
                raise Blocked(_t("Bus '{name}': AutoCAN moet eerst verkeer op deze bus horen op {speed} (geldige frames in de laatste {ACTIVITY_MAX_AGE} s) voordat er mag worden gezonden. Zet het contact aan en controleer de bitrate.", name=b.name, speed=speed, ACTIVITY_MAX_AGE=format(ACTIVITY_MAX_AGE, "g")))
            await asyncio.sleep(0.05)

    def _forget_activity(self, bus: int) -> None:
        """Heard traffic only proves the bitrate that was set at the time: forget it when the bitrate changes."""
        self._last_rx.pop(bus, None)

    def _check_tx_allowed(self, bus: int) -> None:
        b = self._bus_info(bus)
        if b.listen_only:
            raise Blocked(_t("Bus '{name}' staat in luistermodus: zenden is uitgeschakeld.", name=b.name))

    def bus_activity(self, bus: int) -> float | None:
        """Host time of the last valid frame received on this bus (None = nothing seen yet; error frames and
        our own echoes do not count: they prove nothing about the bitrate)."""
        return self._last_rx.get(bus)

    # ---- frame path ----------------------------------------------------------------------------
    def _dispatch(self, frame: CanFrame) -> None:
        """Subclasses call this on the event loop for EVERY received frame."""
        if self._closing:
            return
        self.rx_count += 1
        self.error_count += frame.error
        self.fd_count += frame.fd
        if frame.rx and not frame.error:
            self._last_rx[frame.bus] = time.time()
        if frame.rx and not frame.error:
            for lst in self._listeners:
                if lst.wants(frame):
                    lst.push(frame)
        self._to_monitor(frame)

    def _to_monitor(self, frame: CanFrame) -> None:
        cb = self._monitor_cb
        if cb is None:
            return
        if self._monitor_bus is not None and frame.bus != self._monitor_bus:
            return
        flt = self._monitor_filters
        if flt and not any((frame.arb_id & m) == (i & m) for i, m in flt):
            return
        try:
            cb(frame)
        except Exception:
            self._monitor_errors += 1
            if self._monitor_errors <= 3 or self._monitor_errors % 1000 == 0:
                log.exception("fout in monitor-callback (%d keer)", self._monitor_errors)

    async def _tx(self, frame: CanFrame) -> None:
        if not self.connected:
            raise NotConnected(_t("Geen adapter verbonden."))
        try:
            async with asyncio.timeout(TX_TIMEOUT):
                await self._send(frame)
        except TimeoutError as e:
            raise BusError(_t("Zenden lukt niet: adapter of CAN-bus reageert niet.")) from e
        except AdapterError:
            raise
        except Exception as e:
            log.exception("zenden mislukt")
            raise BusError(_t("Zenden mislukt: {e}", e=e)) from e
        self.tx_count += 1
        self._to_monitor(replace(frame, rx=False, ts=time.time()))

    def _mk(self, arb_id: int, data: bytes, bus: int, extended: bool) -> CanFrame:
        fd = len(data) > 8
        return CanFrame(arb_id=arb_id, data=data, bus=bus, extended=extended, fd=fd,
                        brs=fd and self.isotp_brs)

    # ---- monitor -------------------------------------------------------------------------------
    async def start_monitor(self, on_frame: FrameCallback, bus: int | None = None,
                            filters: list[tuple[int, int]] | None = None) -> None:
        self._require(Capability.SNIFF)
        if bus is not None:
            self._bus_info(bus)
        self._monitor_filters = [(int(i), int(m)) for i, m in filters] if filters else None
        self._monitor_bus = bus
        self._monitor_errors = 0
        self._monitor_cb = on_frame

    async def stop_monitor(self) -> None:
        self._monitor_cb = None

    @property
    def monitoring(self) -> bool:
        return self._monitor_cb is not None

    async def send_frame(self, frame: CanFrame) -> None:
        self._require(Capability.SEND)
        await self._ensure_tx(frame.bus)
        if frame.fd and Capability.FD not in self.info.capabilities:
            raise AdapterError(_t("Deze adapter kan geen CAN FD-frames zenden."))
        maxlen = 64 if frame.fd else 8
        if len(frame.data) > maxlen:
            raise AdapterError(_t("Te veel databytes ({v}, max {maxlen}).", v=len(frame.data), maxlen=maxlen))
        if frame.arb_id > (0x1FFFFFFF if frame.extended else 0x7FF) or frame.arb_id < 0:
            raise AdapterError(_t("Ongeldig CAN-id."))
        await self._tx(replace(frame, rx=True))

    # ---- diagnostics ---------------------------------------------------------------------------
    def _addr_order(self, bus: int) -> list[bool]:
        if bus in self._ext_learned:
            return [self._ext_learned[bus]]
        if self._ext_default is not None:
            return [self._ext_default]
        return [False, True]

    def addressing(self, bus: int = 0) -> bool | None:
        """What auto-detection found for this bus (True = 29-bit), None = not yet known."""
        return self._ext_learned.get(bus)

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        self._require(Capability.DIAG)
        if not req.payload:
            raise AdapterError(_t("Lege diagnose-aanvraag."))
        req = self._addressed(req)
        bus = req.bus
        await self._ensure_tx(bus)
        if req.tx_id is None:
            order = [req.extended] if req.extended is not None else self._addr_order(bus)
            last: AdapterError | None = None
            for ext in order:
                try:
                    res = await self._functional(req, bus, ext)
                except NoData as e:
                    last = e
                    continue
                if req.extended is None and bus not in self._ext_learned:
                    self._ext_learned[bus] = ext   # only auto-detection teaches; explicit probes do not
                    self._note_protocol(bus, ext)
                return res
            raise last or NoData(_t("Geen antwoord van de auto."))
        ext = req.extended if req.extended is not None else req.tx_id > 0x7FF
        return await self._physical(req, bus, ext)

    def _note_protocol(self, bus: int, ext: bool) -> None:
        if not self.info:
            return
        try:
            rate = self._bus_info(bus).bitrate
        except AdapterError:
            rate = None
        kb = f", {rate // 1000} kbaud" if rate else ""
        self.info.protocol = f"ISO 15765-4 CAN ({29 if ext else 11} bit ID{kb})"

    def _gate(self, bus: int) -> _BusGate:
        return self._gates.setdefault(bus, _BusGate())

    async def _functional(self, req: DiagRequest, bus: int, ext: bool) -> list[DiagResponse]:
        tx_id = OBD_FUNCTIONAL_29 if ext else OBD_FUNCTIONAL_11
        if len(req.payload) > isotp.max_single(self.tx_dl):
            raise AdapterError(_t("Functionele aanvraag te lang (max. 7 bytes)."))
        gate = self._gate(bus)
        try:
            async with asyncio.timeout(GATE_TIMEOUT):
                await gate.acquire_func()
        except TimeoutError as e:
            raise Busy(_t("De adapter is bezig met een andere aanvraag.")) from e
        try:
            lst = _Listener(bus, ext, rng=_RESP_29 if ext else _RESP_11)
            self._listeners.add(lst)
            try:
                await self._tx(self._mk(tx_id, isotp.encode_single(req.payload, self.tx_dl, self.padding),
                                        bus, ext))
                key = (bus, ext, bytes(req.payload))
                known, uses = self._func_known.get(key, (None, 0))
                full = known is None or uses % FULL_WINDOW_EVERY == FULL_WINDOW_EVERY - 1
                res = await self._collect(lst, req, ext, None, functional=True, known=None if full else known)
                if len(self._func_known) > 1024:
                    self._func_known.clear()
                seen = frozenset(r.rx_id for r in res)
                self._func_known[key] = (seen if full or not known or not seen >= known else known, uses + 1)
                return res
            finally:
                self._listeners.discard(lst)
        finally:
            gate.release_func()

    async def _physical(self, req: DiagRequest, bus: int, ext: bool) -> list[DiagResponse]:
        tx_id = req.tx_id
        assert tx_id is not None
        rx_id = req.rx_id if req.rx_id is not None else physical_response_id(tx_id, ext)
        gate = self._gate(bus)
        address = req.address_ext
        lock = self._tx_locks.setdefault((bus, tx_id, address), asyncio.Lock())
        try:
            async with asyncio.timeout(GATE_TIMEOUT):
                await gate.acquire_phys()
        except TimeoutError as e:
            raise Busy(_t("De adapter is bezig met een andere aanvraag.")) from e
        try:
            try:
                async with asyncio.timeout(GATE_TIMEOUT):
                    await lock.acquire()
            except TimeoutError as e:
                raise Busy(_t("ECU {tx_id} is nog bezig met een vorige aanvraag.", tx_id=format(tx_id, "X"))) from e
            try:
                lst = _Listener(bus, ext, ids={rx_id}, address=None if address is None else ext_reply_byte(tx_id, address))
                self._listeners.add(lst)
                try:
                    await isotp.send_payload(
                        req.payload,
                        send=lambda d: self._tx(self._mk(tx_id, d, bus, ext)),
                        recv=lambda t: self._next_data(lst, t),
                        tx_dl=self.tx_dl, padding=self.padding, n_bs=self.n_bs, address=address)
                    return await self._collect(lst, req, ext, tx_id, functional=False)
                finally:
                    self._listeners.discard(lst)
            finally:
                lock.release()
        finally:
            gate.release_phys()

    @asynccontextmanager
    async def conversation(self, bus: int, ids: set[int], extended: bool = False) -> AsyncIterator["Conversation"]:
        """Loose frames to and from a few ids, for a transport that is not ISO-TP (VW TP2.0, GMLAN's one-frame messages).
        Requests to other modules go on meanwhile; the same "heard traffic first" rule holds."""
        self._require(Capability.DIAG)
        await self._ensure_tx(bus)
        lst = _Listener(bus, extended, ids=set(ids))
        self._listeners.add(lst)
        try:
            yield Conversation(self, lst)
        finally:
            self._listeners.discard(lst)

    async def _next_data(self, lst: _Listener, timeout: float) -> bytes | None:
        try:
            async with asyncio.timeout(timeout):
                item = await lst.queue.get()
        except TimeoutError:
            return None
        if item is None:
            raise NotConnected(_t("Verbinding met de adapter verbroken."))
        return item.data

    async def _collect(self, lst: _Listener, req: DiagRequest, ext: bool, tx_id: int | None,
                       functional: bool, known: frozenset | None = None) -> list[DiagResponse]:
        loop = asyncio.get_running_loop()
        sid = req.payload[0]
        first_deadline = loop.time() + req.timeout
        settle_until: float | None = None
        reasm: dict[int, isotp.Reassembler] = {}
        last_act: dict[int, float] = {}
        pending: dict[int, float] = {}
        results: list[DiagResponse] = []
        while True:
            now = loop.time()
            deadline = settle_until if settle_until is not None else first_deadline
            for rx, r in reasm.items():
                if r.active:
                    deadline = max(deadline, last_act[rx] + self.n_cr)
            for until in pending.values():
                deadline = max(deadline, until)
            if now >= deadline:
                break
            try:
                async with asyncio.timeout(deadline - now):
                    frame = await lst.queue.get()
            except TimeoutError:
                continue
            if frame is None:
                raise NotConnected(_t("Verbinding met de adapter verbroken."))
            rx = frame.arb_id
            own = self.unasked.get((frame.bus, rx))
            if own is not None and own(frame.data):
                continue
            r = reasm.get(rx)
            if r is None:
                r = reasm[rx] = isotp.Reassembler(self.fc_block_size, self.fc_stmin, self.padding,
                                                  addressed=req.address_ext is not None)
            res = r.feed(frame.data)
            last_act[rx] = loop.time()
            if res.send is not None:
                fc_id = tx_id if tx_id is not None else peer_tx_id(rx, ext)
                fc = res.send if req.address_ext is None else isotp.with_address(req.address_ext, res.send, self.padding)
                await self._tx(self._mk(fc_id, fc, frame.bus, ext))
            if res.error:
                log.debug("ISO-TP %X: %s", rx, res.error)
            p = res.payload
            if p is None:
                continue
            if len(p) >= 3 and p[0] == 0x7F and p[1] == sid and p[2] == 0x78:
                pending[rx] = loop.time() + P2_STAR
                log.debug("ECU %X: responsePending (0x78)", rx)
                continue
            if not (p[0] == (sid + 0x40) & 0xFF or (p[0] == 0x7F and len(p) >= 2 and p[1] == sid)):
                log.debug("ECU %X: antwoord past niet bij SID %02X: %s", rx, sid, p.hex())
                continue
            pending.pop(rx, None)
            results.append(DiagResponse(rx, p, frame.ts))
            if not functional or not req.expect_multiple:
                break
            settle_until = loop.time() + self.functional_settle
            if known and not pending and not any(x.active for x in reasm.values()) \
                    and known <= {x.rx_id for x in results}:
                break          # every ECU that answered this exact request last time has answered again
        for rx, r in reasm.items():
            if r.active:
                log.warning("ECU %X: onvolledig ISO-TP-bericht (%d bytes ontbreken)", rx, r.missing)
        if results:
            results.sort(key=lambda x: (x.rx_id is None, x.rx_id or 0))
            return results
        if pending:
            ids = ", ".join(f"{i:X}" for i in pending)
            raise StillPending(_t("ECU {ids} vroeg om geduld (0x78) maar antwoordde niet binnen {P2_STAR} s.", ids=ids, P2_STAR=format(P2_STAR, ".0f")))
        if functional:
            raise NoData(_t("Geen antwoord van de auto op deze OBD-aanvraag."))
        raise NoData(_t("Geen antwoord van ECU {tx_id}.", tx_id=format(tx_id, "X")))
