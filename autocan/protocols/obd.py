"""OBD-II services (SAE J1979 / ISO 15031-5), adapter-agnostic: only uses `adapter.request(DiagRequest)`.

Byte formats used here (SAE J1979, summarised on https://en.wikipedia.org/wiki/OBD-II_PIDs):
- Mode 01/02 response: 41 PID data.. / 42 PID FRAME data..; several PIDs per request on CAN (max 6, ISO 15765-4),
  the response repeats "PID data" (mode 02: "PID FRAME data") in the requested order for supported PIDs only.
- Supported-PID bitmaps: PID 0x00, 0x20, .. 0xC0 return 4 bytes; bit 7 of byte A = PID base+1.
- Mode 03/07/0A on CAN: 43 COUNT (DTC_hi DTC_lo)*COUNT. Non-CAN (K-line/J1850 via ELM327): 43 + 3 DTCs (6 bytes,
  0000 padded), no count byte. DTC: bits 15-14 = P/C/B/U, 13-12 = 2nd digit, then 3 hex digits.
- Mode 09 on CAN: 49 INFOTYPE NODI data.. (VIN: 49 02 01 + 17 ASCII). Some ECUs leave out NODI. Non-CAN:
  one message per 4 bytes: 49 02 SEQ b1 b2 b3 b4.
- Mode 06 on CAN: 46 (MID TID UASID VALUE(2) MIN(2) MAX(2))*n; MID 00/20/40.. return a 4-byte support bitmap.

J1979-2 (OBDonUDS, SAE J1979-2 on ISO 14229-1), used when mode 01 stays silent and 22 F400 answers:
- mode 01 PID xx -> 22 F4xx, mode 06 MID -> 22 F6xx, mode 09 infotype -> 22 F8xx (public summaries, e.g.
  https://www.csselectronics.com/pages/obd2-explained-simple-intro section OBDonUDS). The F6xx record layout is taken to be
  mode 06 without the MID byte; a length that does not fit is not interpreted.
- fault codes: 19 42 33 <status> <severity> (reportWWHOBDDTCByMaskRecord, functional group 0x33 = emissions, ISO 14229-1) ->
  59 42 33 statusAvail severityAvail format (severity DTC[3] status)*; permanent: 19 55 33 -> 59 55 33 statusAvail format
  (DTC[3] status)*; clear: 14 FF FF 33 -> 54.
"""
from __future__ import annotations

import logging
from typing import Iterable

from ..core.adapter import Adapter
from ..core.model import AdapterError, DiagRequest, DiagResponse, NoData

log = logging.getLogger("autocan.obd")

MAX_PIDS_PER_REQUEST = 6
BITMAP_BASES = tuple(range(0x00, 0xE0, 0x20))   # 0x00 .. 0xC0

# Data bytes per mode 01 PID (SAE J1979 / Wikipedia "OBD-II PIDs", service 01 table). Fallback when the KB has
# no length. Variable-length PIDs are absent.
PID_LENGTHS: dict[int, int] = {
    0x00: 4, 0x01: 4, 0x02: 2, 0x03: 2, 0x04: 1, 0x05: 1, 0x06: 1, 0x07: 1, 0x08: 1, 0x09: 1, 0x0A: 1, 0x0B: 1,
    0x0C: 2, 0x0D: 1, 0x0E: 1, 0x0F: 1, 0x10: 2, 0x11: 1, 0x12: 1, 0x13: 1, 0x14: 2, 0x15: 2, 0x16: 2, 0x17: 2,
    0x18: 2, 0x19: 2, 0x1A: 2, 0x1B: 2, 0x1C: 1, 0x1D: 1, 0x1E: 1, 0x1F: 2, 0x20: 4, 0x21: 2, 0x22: 2, 0x23: 2,
    0x24: 4, 0x25: 4, 0x26: 4, 0x27: 4, 0x28: 4, 0x29: 4, 0x2A: 4, 0x2B: 4, 0x2C: 1, 0x2D: 1, 0x2E: 1, 0x2F: 1,
    0x30: 1, 0x31: 2, 0x32: 2, 0x33: 1, 0x34: 4, 0x35: 4, 0x36: 4, 0x37: 4, 0x38: 4, 0x39: 4, 0x3A: 4, 0x3B: 4,
    0x3C: 2, 0x3D: 2, 0x3E: 2, 0x3F: 2, 0x40: 4, 0x41: 4, 0x42: 2, 0x43: 2, 0x44: 2, 0x45: 1, 0x46: 1, 0x47: 1,
    0x48: 1, 0x49: 1, 0x4A: 1, 0x4B: 1, 0x4C: 1, 0x4D: 2, 0x4E: 2, 0x4F: 4, 0x50: 4, 0x51: 1, 0x52: 1, 0x53: 2,
    0x54: 2, 0x55: 2, 0x56: 2, 0x57: 2, 0x58: 2, 0x59: 2, 0x5A: 1, 0x5B: 1, 0x5C: 1, 0x5D: 2, 0x5E: 2, 0x5F: 1,
    0x60: 4, 0x61: 1, 0x62: 1, 0x63: 2, 0x64: 5, 0x65: 2, 0x66: 5, 0x67: 3, 0x68: 3, 0x69: 7, 0x6A: 5, 0x6B: 5,
    0x6C: 5, 0x6D: 11, 0x6E: 9, 0x6F: 3, 0x70: 10, 0x71: 6, 0x72: 5, 0x73: 5, 0x74: 5, 0x75: 7, 0x76: 7, 0x77: 5,
    0x78: 9, 0x79: 9, 0x7A: 7, 0x7B: 7, 0x7C: 9, 0x7D: 1, 0x7E: 1, 0x7F: 13, 0x80: 4, 0x81: 41, 0x82: 41,
    0x83: 9, 0x84: 1, 0x85: 10, 0x86: 5, 0x87: 5, 0x88: 13, 0x89: 41, 0x8A: 41, 0x8B: 7, 0x8C: 17, 0x8D: 1,
    0x8E: 1, 0x8F: 7, 0x90: 3, 0x91: 5, 0x92: 2, 0x93: 3, 0x94: 12, 0x98: 9, 0x99: 9, 0x9A: 6, 0x9B: 4,
    0x9C: 17, 0x9D: 4, 0x9E: 2, 0x9F: 9, 0xA0: 4, 0xA1: 9, 0xA2: 2, 0xA3: 9, 0xA4: 4, 0xA5: 4, 0xA6: 4,
    0xA7: 4, 0xA8: 4, 0xA9: 4, 0xB2: 1, 0xC0: 4, 0xC3: 2, 0xC4: 8, 0xC5: 4, 0xC6: 7, 0xC7: 2, 0xC8: 1,
}

# Mode 09 item length per data item (for NODI detection): 02 VIN 17, 04 CALID 16, 06 CVN 4, 08/0B IPT 2/item,
# 0A ECU name 20.
INFOTYPE_ITEM_LEN = {0x02: 17, 0x04: 16, 0x06: 4, 0x08: 2, 0x0A: 20, 0x0B: 2}

_DTC_LETTERS = "PCBU"

# Mode 09 infotypes and the in-use performance tracking counters, in reporting order: the public service 09 tables on
# https://en.wikipedia.org/wiki/OBD-II_PIDs (PID 08 spark ignition, 0B compression ignition).
INFOTYPE_NAMES = {0x02: "Chassisnummer (VIN)", 0x04: "Kalibratie-ID (CALID)", 0x06: "Kalibratie-controlenummer (CVN)",
                  0x08: "Hoe vaak de zelftests konden lopen (benzine)", 0x0A: "Naam van de module",
                  0x0B: "Hoe vaak de zelftests konden lopen (diesel)"}


def _pairs(names: str) -> list[str]:
    return [n + s for n in names.split() for s in ("COMP", "COND")]


IPT_NAMES = {
    0x08: ["OBDCOND", "IGNCNTR", "CATCOMP1", "CATCOND1", "CATCOMP2", "CATCOND2", "O2SCOMP1", "O2SCOND1", "O2SCOMP2",
           "O2SCOND2", *_pairs("EGR AIR EVAP"), "SO2SCOMP1", "SO2SCOND1", "SO2SCOMP2", "SO2SCOND2"],
    0x0B: ["OBDCOND", "IGNCNTR", *_pairs("HCCAT NCAT NADS PM EGS EGR BP FUEL")],
}


def parse_ipt(infotype: int, data: bytes) -> list[dict]:
    names = IPT_NAMES[infotype]
    return [{"name": names[i] if i < len(names) else f"#{i + 1}", "value": int.from_bytes(data[2 * i:2 * i + 2], "big")}
            for i in range(len(data) // 2)]


def pid_length(pid: int) -> int | None:
    """Data bytes for a mode 01/02 PID: KB first (autocan.kb.pids), then the built-in table."""
    try:
        from autocan.kb import pids as kb_pids   # lazy: KB is written in parallel
        d = kb_pids.get(pid)
        n = getattr(d, "bytes", None) if d is not None else None
        if isinstance(n, int) and n > 0:
            return n
    except ImportError:
        pass
    except Exception:
        log.exception("kb.pids.get(%#x) faalde", pid)
    return PID_LENGTHS.get(pid)


def bitmap_to_pids(base: int, data: bytes) -> set[int]:
    try:
        from autocan.kb import pids as kb_pids
        fn = getattr(kb_pids, "bitmap_to_pids", None)
        if fn is not None:
            return set(fn(base, data[:4]))
    except ImportError:
        pass
    except Exception:
        log.exception("kb.pids.bitmap_to_pids faalde")
    out = set()
    for i, byte in enumerate(data[:4]):
        for bit in range(8):
            if byte & (0x80 >> bit):
                out.add(base + i * 8 + bit + 1)
    return out


def dtc_from_bytes(b: bytes) -> str:
    try:
        from autocan.kb import dtc as kb_dtc
        return kb_dtc.from_obd_bytes(b[:2])
    except ImportError:
        pass
    except Exception:
        log.exception("kb.dtc.from_obd_bytes faalde")
    v = (b[0] << 8) | b[1]
    return f"{_DTC_LETTERS[v >> 14]}{(v >> 12) & 3}{v & 0xFFF:03X}"


def parse_dtc_payload(payload: bytes) -> list[str]:
    """Mode 03/07/0A response (incl. the 0x43/0x47/0x4A byte) -> DTC strings. Handles CAN (count) and non-CAN."""
    if len(payload) < 2:
        return []
    body = payload[1:]
    n = body[0]
    if len(body) == 1 + 2 * n:          # CAN format: count byte
        body = body[1:]
    elif len(body) % 2:                 # odd: count byte that does not match; drop it, keep whole pairs
        body = body[1:]
    codes = []
    for i in range(0, len(body) - 1, 2):
        pair = body[i:i + 2]
        if pair == b"\x00\x00":
            continue
        codes.append(dtc_from_bytes(pair))
    return codes


def parse_multi_pid(payload: bytes, mode: int, requested: Iterable[int]) -> dict[int, bytes] | None:
    """Split a (multi-)PID mode 01/02 response. None when it cannot be parsed unambiguously."""
    req = list(requested)
    if not payload or payload[0] != 0x40 + mode:
        return None
    pos, out = 1, {}
    hdr = 2 if mode == 2 else 1
    while pos < len(payload):
        pid = payload[pos]
        if pid not in req or pid in out:
            if out and _only_padding(payload[pos:]):
                return out
            return None
        n = pid_length(pid)
        if n is None:
            if len(req) == 1:
                out[pid] = bytes(payload[pos + hdr:])
                return out
            return None
        end = pos + hdr + n
        if end > len(payload):
            return None
        out[pid] = bytes(payload[pos + hdr:end])
        pos = end
    return out


def _only_padding(b: bytes) -> bool:
    return all(x in (0x00, 0x55, 0xAA, 0xCC) for x in b)


def parse_snapshot(body: bytes) -> dict[int, bytes]:
    """19 04 records (recordNumber, numberOfIdentifiers, (DID data)*)* -> {PID: data}, only F4xx identifiers of known length.
    An identifier we do not know the length of ends the parse: what follows cannot be placed."""
    out: dict[int, bytes] = {}
    pos = 0
    while pos + 2 <= len(body):
        count = body[pos + 1]
        pos += 2
        for _ in range(count):
            if pos + 2 > len(body) or body[pos] != 0xF4:
                return out
            pid = body[pos + 1]
            n = pid_length(pid)
            if n is None or pos + 2 + n > len(body):
                return out
            out.setdefault(pid, bytes(body[pos + 2:pos + 2 + n]))
            pos += 2 + n
    return out


def parse_mode6(payload: bytes) -> list[dict]:
    """46 (MID TID UASID V V MIN MIN MAX MAX)*n -> records. UASID >= 0x80 means signed values."""
    out = []
    body = payload[1:] if payload and payload[0] == 0x46 else payload
    for i in range(0, len(body) - 8, 9):
        rec = body[i:i + 9]
        mid, tid, uas = rec[0], rec[1], rec[2]
        signed = uas >= 0x80
        val, lo, hi = (int.from_bytes(rec[k:k + 2], "big", signed=signed) for k in (3, 5, 7))
        out.append({"mid": mid, "tid": tid, "uasid": uas, "value": val, "min": lo, "max": hi,
                    "passed": lo <= val <= hi})
    return out


def parse_vehicle_info(infotype: int, payloads: list[bytes]) -> bytes:
    """Mode 09 response(s) from ONE ECU -> data bytes without the NODI/sequence byte."""
    rests = [p[2:] for p in payloads if len(p) >= 2 and p[0] == 0x49 and p[1] == infotype]
    if not rests:
        return b""
    if len(rests) > 1 and all(len(r) == 5 for r in rests):       # non-CAN: SEQ + 4 bytes per message
        data = b"".join(r[1:] for r in sorted(rests, key=lambda r: r[0]))
    else:
        data = rests[0]
        item = INFOTYPE_ITEM_LEN.get(infotype)
        if item and len(data) >= 1 and data[0] >= 1 and len(data) == 1 + data[0] * item:
            data = data[1:]
        elif infotype == 0x02 and len(data) == 18:
            data = data[1:]
    if infotype == 0x02:
        data = data.lstrip(b"\x00")
    return bytes(data)


J2_GROUP = 0x33          # FunctionalGroupIdentifier "emissions system" (ISO 14229-1 table D.15)
J2_SEVERITY = 0x1E       # severity mask asked for: every emissions severity class
# mode 03/07 -> UDS status mask (ISO 14229-1 D.2: 0x08 confirmed, 0x04 pending)
J2_STATUS = {0x03: 0x08, 0x07: 0x04}
J2_DID = {1: 0xF400, 6: 0xF600, 9: 0xF800}


def _decode_vin(raw: bytes) -> str | None:
    s = "".join(chr(c) for c in raw if 0x30 <= c <= 0x5A and chr(c).isalnum()).upper()
    if len(s) > 17:
        s = s[-17:]
    return s if len(s) == 17 else None


class Obd:
    def __init__(self, adapter: Adapter, extended: bool | None = None, timeout: float = 1.0):
        self.adapter = adapter
        self.extended = extended
        self.timeout = timeout

    @property
    def batch_size(self) -> int:
        if getattr(self.adapter, "obd_single_only", False):
            return 1
        proto = getattr(getattr(self.adapter, "info", None), "protocol", None) or ""
        if proto and "CAN" not in proto.upper():
            return 1
        return MAX_PIDS_PER_REQUEST

    # ---- which dialect: None = not known yet, True = J1979-2 (OBD on UDS), False = classic modes ------
    @property
    def on_uds(self) -> bool:
        return getattr(self.adapter, "obd_on_uds", None) is True

    async def _detect_uds(self) -> bool:
        """Classic OBD stayed silent: does the car answer 22 F400? Only remembered when it does."""
        if getattr(self.adapter, "obd_on_uds", None) is not None:
            return False
        try:
            found = await self._dids(0xF400)
        except NoData:
            return False
        if found:
            log.info("Deze auto antwoordt niet op mode 01 maar wel op 22 F400: J1979-2 (OBD via UDS).")
            self.adapter.obd_on_uds = True
        return bool(found)

    async def _dids(self, did: int, timeout: float | None = None) -> dict[int | None, bytes]:
        """22 did on the functional address: data after the DID per responding ECU."""
        resps = await self._ask(bytes([0x22, did >> 8, did & 0xFF]), timeout)
        head = bytes([0x62, did >> 8, did & 0xFF])
        return {r.rx_id: bytes(r.payload[3:]) for r in resps if not r.negative and r.payload[:3] == head}

    async def _ask(self, payload: bytes, timeout: float | None = None) -> list[DiagResponse]:
        return await self.adapter.request(DiagRequest(payload=payload, tx_id=None, extended=self.extended,
                                                      timeout=timeout or self.timeout, expect_multiple=True))

    # ---- supported PIDs ------------------------------------------------------------------------
    async def supported_pids(self, mode: int = 1) -> dict[int | None, set[int]]:
        """Walk the 0x00/0x20/.. bitmaps per ECU. Works for modes 1, 2 (frame 0), 6 (MIDs) and 9 (infotypes)."""
        result: dict[int | None, set[int]] = {}
        alive: set[int | None] | None = None      # ECUs whose previous bitmap announced the next one
        uds = self.on_uds
        if uds and mode not in J2_DID:
            raise NoData(f"Mode {mode:02X} bestaat niet bij deze auto (J1979-2).")
        for base in BITMAP_BASES:
            payload = bytes([mode, base, 0]) if mode == 2 else bytes([mode, base])
            try:
                if uds:
                    answers = await self._dids(J2_DID[mode] + base)
                    rows = [(rx, d[:4]) for rx, d in answers.items()]
                else:
                    rows = []
                    for r in await self._ask(payload):
                        p = r.payload
                        if not r.negative and len(p) >= 2 and p[0] == 0x40 + mode and p[1] == base:
                            rows.append((r.rx_id, p[3:7] if mode == 2 else p[2:6]))
            except NoData:
                if base == 0:
                    if mode == 1 and not uds and await self._detect_uds():
                        return await self.supported_pids(mode)
                    raise
                break
            if mode == 1 and not uds and rows:
                self.adapter.obd_on_uds = False
            nxt: set[int | None] = set()
            for rx, bm in rows:
                if alive is not None and rx not in alive:
                    continue
                if len(bm) < 4:
                    continue
                pids = bitmap_to_pids(base, bm)
                result.setdefault(rx, set()).update(pids)
                if base + 0x20 in pids:
                    nxt.add(rx)
            if not nxt:
                break
            alive = nxt
        if not result:
            raise NoData("Geen ECU meldde ondersteunde PID's.")
        return result

    # ---- read PIDs -----------------------------------------------------------------------------
    async def read_pid(self, pid: int, mode: int = 1, frame: int = 0) -> dict[int | None, bytes]:
        """Data after the PID byte (mode 02: after the frame byte) per responding ECU."""
        if self.on_uds and mode == 1:
            n = pid_length(pid)
            out = {rx: d[:n] if n else d for rx, d in (await self._dids(0xF400 + pid)).items()}
            if not out:
                raise NoData(f"Geen ECU gaf PID {pid:02X}.")
            return out
        payload = bytes([mode, pid, frame]) if mode == 2 else bytes([mode, pid])
        resps = await self._ask(payload)
        out: dict[int | None, bytes] = {}
        hdr = 3 if mode == 2 else 2
        for r in resps:
            p = r.payload
            if not r.negative and len(p) >= hdr and p[0] == 0x40 + mode and p[1] == pid:
                n = pid_length(pid)
                out[r.rx_id] = bytes(p[hdr:hdr + n] if n else p[hdr:])
        if not out:
            raise NoData(f"Geen ECU gaf PID {pid:02X}.")
        return out

    async def read_uds_pid(self, pid: int) -> dict[int | None, bytes]:
        """The same value as its standard UDS number (22 F4xx), whether or not this car is known to do OBD that way."""
        n = pid_length(pid)
        out = {rx: d for rx, d in (await self._dids(0xF400 + pid)).items() if len(d) == n}
        if not out:
            raise NoData(f"Geen ECU gaf {0xF400 + pid:04X}.")
        return out

    async def _read_many(self, pids: list[int], mode: int, frame: int = 0) -> dict[int | None, dict[int, bytes]]:
        out: dict[int | None, dict[int, bytes]] = {}
        size = 1 if self.on_uds else self.batch_size if mode == 1 else min(3, self.batch_size)   # mode 02: PID+FRAME pairs, 7-byte SF
        todo = list(dict.fromkeys(pids))
        for i in range(0, len(todo), size):
            chunk = todo[i:i + size]
            if len(chunk) == 1:
                singles = chunk
            else:
                payload = bytearray([mode])
                for pid in chunk:
                    payload += bytes([pid, frame]) if mode == 2 else bytes([pid])
                singles = []
                try:
                    resps = await self._ask(bytes(payload))
                except NoData:
                    resps = []
                    singles = chunk                  # some ECUs/clones ignore multi-PID requests entirely
                for r in resps:
                    if r.negative:
                        continue
                    parsed = parse_multi_pid(r.payload, mode, chunk)
                    if parsed is None:
                        log.debug("multi-PID antwoord niet te ontleden (%s); per PID opnieuw", r.payload.hex())
                        singles = chunk
                        break
                    out.setdefault(r.rx_id, {}).update(parsed)
                else:
                    if not singles:
                        # partial answer (e.g. only the first PID): ask the missing ones one by one
                        got = {pid for d in out.values() for pid in d}
                        singles = [pid for pid in chunk if pid not in got]
            for pid in singles:
                try:
                    for rx, data in (await self.read_pid(pid, mode, frame)).items():
                        out.setdefault(rx, {})[pid] = data
                    if mode == 1 and len(chunk) > 1 and not getattr(self.adapter, "obd_single_only", False):
                        # this PID answers alone but was skipped in the batch: batching is unreliable here
                        log.info("Deze adapter/auto beantwoordt gebundelde PID-verzoeken niet volledig; "
                                 "voortaan één PID per verzoek.")
                        self.adapter.obd_single_only = True
                except NoData:
                    continue
        return out

    async def read_pids(self, pids: list[int]) -> dict[int | None, dict[int, bytes]]:
        out = await self._read_many(pids, 1)
        if not out and not self.on_uds and await self._detect_uds():
            out = await self._read_many(pids, 1)
        if not out:
            raise NoData("Geen van de gevraagde PID's kreeg antwoord.")
        return out

    # ---- DTCs ----------------------------------------------------------------------------------
    async def read_dtcs(self, mode: int) -> dict[int | None, list[str]]:
        if mode not in (0x03, 0x07, 0x0A):
            raise AdapterError("Foutcodes lezen kan alleen met mode 03, 07 of 0A.")
        if self.on_uds:
            return {rx: list(dict.fromkeys(dtc_from_bytes(d) for d, _ in recs))
                    for rx, recs in (await self.uds_dtc_records(mode)).items()}
        try:
            resps = await self._ask(bytes([mode]))
        except NoData:
            if await self._detect_uds():
                return await self.read_dtcs(mode)
            raise
        out: dict[int | None, list[str]] = {}
        for r in resps:
            if r.negative or not r.payload or r.payload[0] != 0x40 + mode:
                continue
            lst = out.setdefault(r.rx_id, [])
            for code in parse_dtc_payload(r.payload):
                if code not in lst:
                    lst.append(code)
        return out

    async def uds_dtc_records(self, mode: int) -> dict[int | None, list[tuple[bytes, int]]]:
        """J1979-2: (DTC[3], status) per ECU for the mode 03 (confirmed), 07 (pending) or 0A (permanent) list."""
        permanent = mode == 0x0A
        payload = bytes([0x19, 0x55, J2_GROUP]) if permanent else bytes([0x19, 0x42, J2_GROUP, J2_STATUS[mode], J2_SEVERITY])
        out: dict[int | None, list[tuple[bytes, int]]] = {}
        for r in await self._ask(payload, timeout=max(self.timeout, 2.0)):
            p = r.payload
            if r.negative or p[:2] != bytes([0x59, payload[1]]):
                continue
            body, size, at = (p[5:], 4, 0) if permanent else (p[6:], 5, 1)
            out[r.rx_id] = [(bytes(body[i + at:i + at + 3]), body[i + at + 3])
                            for i in range(0, len(body) - size + 1, size)]
        return out

    async def clear_dtcs(self) -> dict[int | None, bool]:
        if self.on_uds:
            resps = await self._ask(bytes([0x14, 0xFF, 0xFF, J2_GROUP]), timeout=max(self.timeout, 5.0))
            return {r.rx_id: (not r.negative and r.payload[:1] == b"\x54") for r in resps}
        resps = await self._ask(b"\x04", timeout=max(self.timeout, 2.0))
        return {r.rx_id: (not r.negative and r.payload[:1] == b"\x44") for r in resps}

    async def freeze_frame(self, frame: int = 0) -> dict[int | None, dict[int, bytes]]:
        if self.on_uds:
            return await self._uds_freeze()
        sup = await self.supported_pids(mode=2)
        wanted = sorted({p for s in sup.values() for p in s if p % 0x20 != 0})
        if not wanted:
            return {rx: {} for rx in sup}
        res: dict[int | None, dict[int, bytes]] = {rx: {} for rx in sup}
        res.update(await self._read_many(wanted, 2, frame))
        return res

    async def _uds_freeze(self) -> dict[int | None, dict[int, bytes]]:
        """J1979-2 freeze frame: the snapshot (19 04) of the first confirmed code of each ECU."""
        out: dict[int | None, dict[int, bytes]] = {}
        for rx, recs in (await self.uds_dtc_records(0x03)).items():
            if not recs:
                continue
            dtc = recs[0][0]
            try:
                resps = await self._ask(b"\x19\x04" + dtc + b"\xff", timeout=max(self.timeout, 2.0))
            except NoData:
                continue
            for r in resps:
                if r.rx_id == rx and not r.negative and r.payload[:5] == b"\x59\x04" + dtc:
                    values = parse_snapshot(r.payload[6:])
                    if values:
                        out[rx] = {0x02: dtc[:2], **values}
        if not out:
            raise NoData("Geen ECU gaf een momentopname.")
        return out

    # ---- mode 09 -------------------------------------------------------------------------------
    async def vehicle_info(self, infotype: int) -> dict[int | None, bytes]:
        grouped: dict[int | None, list[bytes]] = {}
        if self.on_uds:
            for rx, d in (await self._dids(0xF800 + infotype, timeout=max(self.timeout, 1.5))).items():
                grouped[rx] = [bytes([0x49, infotype]) + d]
        else:
            for r in await self._ask(bytes([0x09, infotype]), timeout=max(self.timeout, 1.5)):
                if not r.negative:
                    grouped.setdefault(r.rx_id, []).append(r.payload)
        out = {rx: parse_vehicle_info(infotype, ps) for rx, ps in grouped.items()}
        out = {rx: d for rx, d in out.items() if d}
        if not out:
            raise NoData(f"Geen ECU gaf voertuiginformatie {infotype:02X}.")
        return out

    async def vin(self) -> str | None:
        try:
            info = await self.vehicle_info(0x02)
        except NoData:
            return None
        for rx in sorted(info, key=lambda x: (x is None, x or 0)):
            v = _decode_vin(info[rx])
            if v:
                return v
        return None

    async def vehicle_info_all(self) -> list[dict]:
        """Every infotype the car says it supports, per ECU. 08/0B (in-use performance tracking) get the names of the public
        table; text infotypes as text; anything else as hex."""
        out: list[dict] = []
        sup = await self.supported_pids(mode=9)
        for infotype in sorted({p for s in sup.values() for p in s if p % 0x20}):
            try:
                res = await self.vehicle_info(infotype)
            except NoData:
                continue
            for rx, data in res.items():
                item = {"rx": rx, "infotype": f"{infotype:02X}", "name_nl": INFOTYPE_NAMES.get(infotype), "text": None,
                        "counters": None, "hex": data.hex(" ").upper()}
                if infotype == 0x02:
                    item["text"] = _decode_vin(data)
                elif infotype == 0x06:
                    h = data.hex().upper()
                    item["text"] = " ".join(h[i:i + 8] for i in range(0, len(h), 8))
                elif infotype in (0x04, 0x0A):
                    item["text"] = " ".join("".join(chr(c) if 0x20 <= c < 0x7F else " " for c in data).split()) or None
                elif infotype in IPT_NAMES:
                    item["counters"] = parse_ipt(infotype, data)
                out.append(item)
        if not out:
            raise NoData("Geen ECU gaf voertuiginformatie.")
        return out

    # ---- mode 05 (not on CAN) ----------------------------------------------------------------------
    async def mode5(self) -> list[dict]:
        """05 TID O2sensor -> 45 TID O2sensor value [min max]. Only TID 01/02 (threshold voltages, 0.005 V per bit, public
        service 05 table: https://en.wikipedia.org/wiki/OBD-II_PIDs) are converted; other TIDs stay raw."""
        rows = []
        for tid in range(0x01, 0x0B):
            for sensor in range(1, 9):
                try:
                    resps = await self._ask(bytes([0x05, tid, sensor]))
                except NoData:
                    continue
                for r in resps:
                    p = r.payload
                    if r.negative or p[:3] != bytes([0x45, tid, sensor]) or len(p) < 4:
                        continue
                    k = 0.005 if tid in (1, 2) else None
                    val = [round(b * k, 3) if k else b for b in p[3:6]]
                    rows.append({"rx": r.rx_id, "tid": tid, "sensor": f"{sensor:02X}", "unit": "V" if k else None,
                                 "value": val[0], "min": val[1] if len(val) > 2 else None,
                                 "max": val[2] if len(val) > 2 else None})
        return rows

    # ---- mode 06 -------------------------------------------------------------------------------
    async def mode6(self) -> dict[int | None, list[dict]]:
        sup = await self.supported_pids(mode=6)
        mids = sorted({m for s in sup.values() for m in s if m % 0x20 != 0})
        out: dict[int | None, list[dict]] = {}
        # One monitor per request: J1979 lets a module answer only the first of several, and the rest would silently be missing.
        for mid in mids:
            if self.on_uds:
                try:
                    answers = await self._dids(0xF600 + mid)
                except NoData:
                    continue
                for rx, d in answers.items():
                    if d and len(d) % 8 == 0:
                        recs = b"".join(bytes([mid]) + d[i:i + 8] for i in range(0, len(d), 8))
                        out.setdefault(rx, []).extend(parse_mode6(b"\x46" + recs))
                continue
            try:
                resps = await self._ask(bytes([0x06, mid]))
            except NoData:
                continue
            for r in resps:
                if not r.negative and r.payload[:1] == b"\x46":
                    out.setdefault(r.rx_id, []).extend(parse_mode6(r.payload))
        return out
