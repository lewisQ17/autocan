"""UDS (ISO 14229-1) client and ECU discovery, adapter-agnostic: only uses `adapter.request(DiagRequest)`.

Byte formats (ISO 14229-1): positive response SID = request SID + 0x40; negative = 7F SID NRC.
0x22 ReadDataByIdentifier -> 62 DID_hi DID_lo data; 0x19 02 mask -> 59 02 availMask (DTC[3] status)*n;
0x19 04 DTC[3] record -> 59 04 DTC[3] status records..; 0x10 kind -> 50 kind P2(2) P2*(2); 0x3E 00 -> 7E 00.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Callable

from ..core.adapter import Adapter
from ..core.model import (TESTER_ID_EXT, AdapterError, DiagRequest, NoData, NotConnected, ext_reply_id,
                          physical_response_id)

log = logging.getLogger("autocan.uds")

PROBE_TIMEOUT = 0.08
PROBE_CONCURRENCY = 16
ID_DIDS = (0xF190, 0xF187, 0xF18C, 0xF191, 0xF197)   # VIN, part no., serial, HW no., system name


def _nrc_text(nrc: int) -> str:
    try:
        from autocan.kb import uds_info
        return uds_info.nrc_text(nrc)
    except ImportError:
        pass
    except Exception:
        log.exception("kb.uds_info.nrc_text faalde")
    return f"negatief antwoord 0x{nrc:02X}"


class UdsNegative(AdapterError):
    def __init__(self, sid: int, nrc: int, rx_id: int | None = None):
        self.sid = sid
        self.nrc = nrc
        self.rx_id = rx_id
        super().__init__(f"ECU weigert dienst {sid:02X}: {_nrc_text(nrc)} (NRC {nrc:02X}).")


class Uds:
    def __init__(self, adapter: Adapter, tx_id: int, rx_id: int | None = None, extended: bool = False,
                 bus: int = 0, address_ext: int | None = None):
        self.address_ext = address_ext
        self.adapter = adapter
        self.tx_id = tx_id
        self.extended = extended
        self.rx_id = (rx_id if rx_id is not None else physical_response_id(tx_id, extended) if address_ext is None
                      else ext_reply_id(tx_id, address_ext))
        self.bus = bus

    async def request(self, payload: bytes, timeout: float = 1.0) -> bytes:
        if not payload:
            raise AdapterError("Lege UDS-aanvraag.")
        resps = await self.adapter.request(DiagRequest(payload=bytes(payload), tx_id=self.tx_id, rx_id=self.rx_id,
                                                       extended=self.extended, bus=self.bus, timeout=timeout,
                                                       expect_multiple=False, address_ext=self.address_ext))
        if not resps:
            raise NoData(f"Geen antwoord van ECU {self.tx_id:X}.")
        r = resps[0]
        p = r.payload
        if r.negative:
            raise UdsNegative(p[1], p[2], r.rx_id)
        if not p or p[0] != (payload[0] + 0x40) & 0xFF:
            raise AdapterError(f"Onverwacht antwoord van ECU {self.tx_id:X}: {p.hex()}")
        return p

    async def session(self, kind: int) -> bytes:
        p = await self.request(bytes([0x10, kind]))
        return p[2:]

    async def tester_present(self) -> None:
        await self.request(b"\x3e\x00", timeout=0.5)

    async def read_did(self, did: int, timeout: float = 1.0) -> bytes:
        p = await self.request(bytes([0x22, did >> 8, did & 0xFF]), timeout)
        if len(p) < 3 or (p[1] << 8 | p[2]) != did:
            raise AdapterError(f"ECU {self.tx_id:X} gaf een ander DID terug dan gevraagd ({did:04X}).")
        return p[3:]

    async def read_dids(self, dids: list[int]) -> dict[int, bytes | Exception]:
        out: dict[int, bytes | Exception] = {}
        for did in dids:
            try:
                out[did] = await self.read_did(did)
            except NotConnected:
                raise
            except AdapterError as e:
                out[did] = e
        return out

    async def read_dtcs(self, status_mask: int = 0xFF) -> list[tuple[bytes, int]]:
        p = await self.request(bytes([0x19, 0x02, status_mask]), timeout=2.0)
        body = p[3:]           # 59 02 availabilityMask
        return [(bytes(body[i:i + 3]), body[i + 3]) for i in range(0, len(body) - 3, 4)]

    async def read_dtc_snapshot(self, dtc: bytes, record: int = 0xFF) -> bytes:
        p = await self.request(bytes([0x19, 0x04, *dtc[:3], record]), timeout=2.0)
        return p[2:]


ProgressFn = Callable[[float, str], object]


async def _report(progress: ProgressFn | None, value: float, text: str) -> None:
    if progress is None:
        return
    try:
        res = progress(max(0.0, min(1.0, value)), text)
        if inspect.isawaitable(res):
            await res
    except Exception:
        log.exception("progress-callback faalde")


def _tx_ids_11() -> list[int]:
    # 0x7E0-0x7E7 first (OBD engine/gearbox ...), then the rest of 0x700-0x7F7. 0x7DF (functional) and
    # 0x7E8-0x7EF (OBD response ids) are skipped: sending on them would imitate real ECU traffic.
    first = list(range(0x7E0, 0x7E8))
    rest = [i for i in range(0x700, 0x7F8) if i not in first and i != 0x7DF and not 0x7E8 <= i <= 0x7EF]
    return first + rest


def _tx_ids_29() -> list[int]:
    return [0x18DA00F1 | (ta << 8) for ta in range(0x100) if ta != 0xF1]


def address_byte_tx(make: str | None) -> int | None:
    """Request id on which this make puts the module's address in the first data byte. BMW/Mini: tester id 6F1 (answers on 6xx).
    Toyota/Lexus: gateway 750 (answers on 758). Only asked on these makes: on another car the id could be an ordinary message."""
    m = (make or "").upper()
    if any(w in m for w in ("BMW", "MINI", "ROLLS")):
        return TESTER_ID_EXT
    return 0x750 if any(w in m for w in ("TOYOTA", "LEXUS", "DAIHATSU", "SCION")) else None


# Where the modules of a make answer, when that is not request id + 8: (makes, [(first request id, last, offset)]).
# +6A and +20, -20: opendbc (MIT), car/volkswagen, car/nissan and car/psa values.py (VOLKSWAGEN_RX_OFFSET, NISSAN_RX_OFFSET, rx_offset=-0x20). +20 for
# Renault: 56 of the 101 eleven-bit pairs in the address table of ddt4all. -100 and -20 for Peugeot and Citroën: 81 and 58 pairs in the ECU list
# of arduino-psa-diag. Facts only, nothing of these programs is in here.
_REPLY = (
    (("VOLKSWAGEN", "AUDI", "SKODA", "ŠKODA", "SEAT", "CUPRA", "PORSCHE", "LAMBORGHINI", "BENTLEY"), ((0x700, 0x795, 0x6A),)),
    (("RENAULT", "DACIA", "ALPINE", "NISSAN", "INFINITI"), ((0x700, 0x7DE, 0x20),)),
    (("PEUGEOT", "CITRO", "DS AUTO"), ((0x740, 0x77F, -0x100), (0x730, 0x73F, -0x20), (0x6A0, 0x6BF, -0x20))),
    (("OPEL", "VAUXHALL"), ((0x740, 0x77F, -0x100), (0x730, 0x73F, -0x20))),          # since 2017 on the same base; 6A0-6BF is ordinary traffic on older ones
)


def reply_rules(make: str | None) -> tuple[tuple[int, int, int], ...]:
    """(first, last, offset) of request ids whose answer is not at +8 on this make. An unknown make gets the rules inside the range that is asked anyway."""
    m = (make or "").upper()
    if not m:
        return ((0x700, 0x795, 0x6A), (0x700, 0x7DE, 0x20), (0x740, 0x77F, -0x100))
    return next((rules for makes, rules in _REPLY if any(w in m for w in makes)), ())


async def _discover_logical(adapter: Adapter, progress: ProgressFn | None) -> list[dict]:
    """DoIP: no CAN ids but logical addresses. First everybody at once, then one by one what the adapter thinks is likely; an
    unknown address is normally refused at once, and then a much wider range costs little."""
    found: dict[int, dict] = {}

    def hit(address: int) -> None:
        found.setdefault(address, {"tx_id": address, "rx_id": address, "extended": False, "bus": 0, "dids": {}})

    try:
        for r in await adapter.request(DiagRequest(b"\x3e\x00", timeout=0.5)):
            if r.rx_id is not None:
                hit(r.rx_id)
    except NotConnected:
        raise
    except AdapterError as e:
        log.debug("functionele rondvraag: %s", e)
    asked: set[int] = set()
    for wide in (False, True):
        plan = [a for a in adapter.probe_addresses(wide) if a not in asked]
        for i, address in enumerate(plan):
            asked.add(address)
            if address not in found:
                try:
                    await adapter.request(DiagRequest(b"\x3e\x00", tx_id=address, timeout=0.3, expect_multiple=False))
                    hit(address)
                except NotConnected:
                    raise
                except AdapterError:
                    pass
            if i % 16 == 0:
                await _report(progress, (0.4 if wide else 0.0) + 0.4 * i / len(plan),
                              f"Modules zoeken: {i}/{len(plan)} adressen, {len(found)} gevonden")
    return [found[a] for a in sorted(found)]


async def _identify(adapter: Adapter, ecus: list[dict], progress: ProgressFn | None) -> list[dict]:
    for i, ecu in enumerate(ecus):
        await _report(progress, 0.8 + 0.2 * i / max(1, len(ecus)),
                      f"ECU {ecu['tx_id']:X} identificeren ({i + 1}/{len(ecus)})")
        u = Uds(adapter, ecu["tx_id"], ecu["rx_id"], ecu["extended"], ecu["bus"], ecu.get("address_ext"))
        for did in ID_DIDS:
            try:
                ecu["dids"][did] = await u.read_did(did, timeout=0.5)
            except NotConnected:
                raise
            except AdapterError as e:
                log.debug("ECU %X DID %04X: %s", ecu["tx_id"], did, e)
    await _report(progress, 1.0, f"Klaar: {len(ecus)} modules gevonden")
    return ecus


async def discover_ecus(adapter: Adapter, buses=(0,), include_29bit: bool = True,
                        progress: ProgressFn | None = None, probe_timeout: float = PROBE_TIMEOUT,
                        concurrency: int = PROBE_CONCURRENCY, make: str | None = None) -> list[dict]:
    """Find ECUs with TesterPresent (3E 00), then read identification DIDs from each hit.

    Returns [{"tx_id", "rx_id", "extended", "bus", "dids": {did: bytes}[, "address_ext"]}]. Fast: a functional pre-check first,
    then physical probes in parallel (the adapter serialises per tx id itself). `make` adds the modules behind an address byte.
    """
    if hasattr(adapter, "probe_addresses"):
        return await _identify(adapter, await _discover_logical(adapter, progress), progress)
    found: dict[tuple[int, int, bool, int | None], dict] = {}
    plan: list[tuple[int, int, bool, int | None]] = []
    shared, rules = address_byte_tx(make), reply_rules(make)
    elsewhere = [(t, t + off) for lo, hi, off in rules for t in range(lo, hi + 1) if t != shared and not 0x7DF <= t <= 0x7EF]
    for bus in buses:
        plan += [(bus, t, False, None, rx) for t, rx in elsewhere]
        plan += [(bus, t, False, None) for t in _tx_ids_11() if t != shared]
        if shared is not None:
            plan += [(bus, shared, False, a) for a in range(0x100) if a != shared & 0xFF]
        if include_29bit:
            plan += [(bus, t, True, None) for t in _tx_ids_29()]
    total = len(plan) + 1
    done = 0

    def hit(bus: int, tx: int, rx: int | None, ext: bool, address: int | None = None) -> None:
        key = (bus, tx, ext, address)
        if key not in found:
            found[key] = {"tx_id": tx, "rx_id": rx if rx is not None else physical_response_id(tx, ext),
                          "extended": ext, "bus": bus, "dids": {}}
            if address is not None:
                found[key]["address_ext"] = address
                adapter.learn_address(bus, tx, found[key]["rx_id"], address)

    # functional pre-check: OBD-relevant ECUs answer 3E 00 on 0x7DF / 0x18DB33F1 in one go
    await _report(progress, 0.0, "Modules zoeken: snelle rondvraag")
    for bus in buses:
        for ext in ([False, True] if include_29bit else [False]):
            try:
                for r in await adapter.request(DiagRequest(b"\x3e\x00", None, None, ext, bus, 0.15, True)):
                    if r.rx_id is None or (rules and not ext and not 0x7E8 <= r.rx_id <= 0x7EF):
                        continue                             # which request id belongs to it is not sure on this make: the questions one by one find it
                    tx = (r.rx_id - 8) if not ext else physical_response_id(r.rx_id, True)
                    hit(bus, tx, r.rx_id, ext)
            except NotConnected:
                raise
            except AdapterError as e:
                log.debug("functionele rondvraag bus %d %s: %s", bus, "29" if ext else "11", e)
    done += 1

    sem = asyncio.Semaphore(max(1, concurrency))
    # 0x70E + 6A and 0x770 + 8 wait for the same answer: one at a time, and an answer id that already belongs to a module is not asked for again
    waits: dict[tuple[int, int], asyncio.Lock] = {}
    taken = {(e["bus"], e["rx_id"]) for e in found.values() if not e["extended"]}

    async def probe(bus: int, tx: int, ext: bool, address: int | None, rx: int | None = None) -> None:
        if not rules or ext or address is not None:
            return await ask(bus, tx, ext, address, rx)
        answer = (bus, rx if rx is not None else tx + 8)
        async with waits.setdefault(answer, asyncio.Lock()):
            before = len(found)
            await ask(bus, tx, ext, address, rx, skip=answer in taken)
            if len(found) != before and (bus, tx, ext, address) in found:
                taken.add((bus, found[bus, tx, ext, address]["rx_id"]))

    # A busy computer can run out a question of 80 ms before it even looked at the answer. `stalls` counts the moments the program itself stood still.
    stalls = 0

    async def watch() -> None:
        nonlocal stalls
        loop = asyncio.get_running_loop()
        while True:
            t = loop.time()
            await asyncio.sleep(0.01)
            if loop.time() - t > 0.01 + probe_timeout / 3:
                stalls += 1

    async def ask(bus: int, tx: int, ext: bool, address: int | None, rx: int | None = None, skip: bool = False) -> None:
        nonlocal done
        async with sem:
            if not skip and (bus, tx, ext, address) not in found:
                for last in (False, True):
                    stood = stalls
                    try:
                        resps = await adapter.request(DiagRequest(b"\x3e\x00", tx, rx, ext, bus, probe_timeout, False, address))
                        if resps:
                            hit(bus, tx, resps[0].rx_id if resps[0].rx_id is not None else rx, ext, address)
                        break
                    except NotConnected:
                        raise
                    except AdapterError:
                        await asyncio.sleep(0)                   # let watch() notice
                        if last or stalls == stood:
                            break
            done += 1
            if done % 16 == 0:
                await _report(progress, 0.8 * done / total,
                              f"Modules zoeken: {done}/{total} adressen, {len(found)} gevonden")

    watcher = asyncio.ensure_future(watch())
    await asyncio.sleep(0)                                       # it has to run before the first question goes out
    tasks = [asyncio.ensure_future(probe(*p)) for p in plan]
    try:
        await asyncio.gather(*tasks)
    finally:
        tasks.append(watcher)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    ecus = sorted(found.values(), key=lambda e: (e["bus"], e["extended"], e["tx_id"], e.get("address_ext", -1)))
    return await _identify(adapter, ecus, progress)
