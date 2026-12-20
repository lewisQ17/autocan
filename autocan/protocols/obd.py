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
    0xA7: 4, 0xA8: 4, 0xA9: 4, 0xC0: 4, 0xC3: 2, 0xC4: 8, 0xC5: 4, 0xC6: 7, 0xC7: 2, 0xC8: 1,
}

# Mode 09 item length per data item (for NODI detection): 02 VIN 17, 04 CALID 16, 06 CVN 4, 08/0B IPT 2/item,
# 0A ECU name 20.
INFOTYPE_ITEM_LEN = {0x02: 17, 0x04: 16, 0x06: 4, 0x08: 2, 0x0A: 20, 0x0B: 2}

_DTC_LETTERS = "PCBU"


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

    async def _ask(self, payload: bytes, timeout: float | None = None) -> list[DiagResponse]:
        return await self.adapter.request(DiagRequest(payload=payload, tx_id=None, extended=self.extended,
                                                      timeout=timeout or self.timeout, expect_multiple=True))

    # ---- supported PIDs ------------------------------------------------------------------------
    async def supported_pids(self, mode: int = 1) -> dict[int | None, set[int]]:
        """Walk the 0x00/0x20/.. bitmaps per ECU. Works for modes 1, 2 (frame 0), 6 (MIDs) and 9 (infotypes)."""
        result: dict[int | None, set[int]] = {}
        alive: set[int | None] | None = None      # ECUs whose previous bitmap announced the next one
        for base in BITMAP_BASES:
            payload = bytes([mode, base, 0]) if mode == 2 else bytes([mode, base])
            try:
                resps = await self._ask(payload)
            except NoData:
                if base == 0:
                    raise
                break
            nxt: set[int | None] = set()
            for r in resps:
                p = r.payload
                if r.negative or len(p) < 2 or p[0] != 0x40 + mode or p[1] != base:
                    continue
                if alive is not None and r.rx_id not in alive:
                    continue
                bm = p[3:7] if mode == 2 else p[2:6]
                if len(bm) < 4:
                    continue
                pids = bitmap_to_pids(base, bm)
                result.setdefault(r.rx_id, set()).update(pids)
                if base + 0x20 in pids:
                    nxt.add(r.rx_id)
            if not nxt:
                break
            alive = nxt
        if not result:
            raise NoData("Geen ECU meldde ondersteunde PID's.")
        return result

    # ---- read PIDs -----------------------------------------------------------------------------
    async def read_pid(self, pid: int, mode: int = 1, frame: int = 0) -> dict[int | None, bytes]:
        """Data after the PID byte (mode 02: after the frame byte) per responding ECU."""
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

    async def _read_many(self, pids: list[int], mode: int, frame: int = 0) -> dict[int | None, dict[int, bytes]]:
        out: dict[int | None, dict[int, bytes]] = {}
        size = self.batch_size if mode == 1 else min(3, self.batch_size)   # mode 02: PID+FRAME pairs, 7-byte SF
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
                    if len(chunk) > 1 and not getattr(self.adapter, "obd_single_only", False):
                        # this PID answers alone but was skipped in the batch: batching is unreliable here
                        log.info("Deze adapter/auto beantwoordt gebundelde PID-verzoeken niet volledig; "
                                 "voortaan één PID per verzoek.")
                        self.adapter.obd_single_only = True
                except NoData:
                    continue
        return out

    async def read_pids(self, pids: list[int]) -> dict[int | None, dict[int, bytes]]:
        out = await self._read_many(pids, 1)
        if not out:
            raise NoData("Geen van de gevraagde PID's kreeg antwoord.")
        return out

    # ---- DTCs ----------------------------------------------------------------------------------
    async def read_dtcs(self, mode: int) -> dict[int | None, list[str]]:
        if mode not in (0x03, 0x07, 0x0A):
            raise AdapterError("Foutcodes lezen kan alleen met mode 03, 07 of 0A.")
        resps = await self._ask(bytes([mode]))
        out: dict[int | None, list[str]] = {}
        for r in resps:
            if r.negative or not r.payload or r.payload[0] != 0x40 + mode:
                continue
            lst = out.setdefault(r.rx_id, [])
            for code in parse_dtc_payload(r.payload):
                if code not in lst:
                    lst.append(code)
        return out

    async def clear_dtcs(self) -> dict[int | None, bool]:
        resps = await self._ask(b"\x04", timeout=max(self.timeout, 2.0))
        return {r.rx_id: (not r.negative and r.payload[:1] == b"\x44") for r in resps}

    async def freeze_frame(self, frame: int = 0) -> dict[int | None, dict[int, bytes]]:
        sup = await self.supported_pids(mode=2)
        wanted = sorted({p for s in sup.values() for p in s if p % 0x20 != 0})
        if not wanted:
            return {rx: {} for rx in sup}
        res: dict[int | None, dict[int, bytes]] = {rx: {} for rx in sup}
        res.update(await self._read_many(wanted, 2, frame))
        return res

    # ---- mode 09 -------------------------------------------------------------------------------
    async def vehicle_info(self, infotype: int) -> dict[int | None, bytes]:
        resps = await self._ask(bytes([0x09, infotype]), timeout=max(self.timeout, 1.5))
        grouped: dict[int | None, list[bytes]] = {}
        for r in resps:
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

    # ---- mode 06 -------------------------------------------------------------------------------
    async def mode6(self) -> dict[int | None, list[dict]]:
        sup = await self.supported_pids(mode=6)
        mids = sorted({m for s in sup.values() for m in s if m % 0x20 != 0})
        out: dict[int | None, list[dict]] = {}
        size = self.batch_size
        for i in range(0, len(mids), size):
            chunk = mids[i:i + size]
            try:
                resps = await self._ask(bytes([0x06, *chunk]))
            except NoData:
                resps = []
            got = False
            for r in resps:
                if r.negative or r.payload[:1] != b"\x46":
                    continue
                recs = parse_mode6(r.payload)
                if recs:
                    got = True
                    out.setdefault(r.rx_id, []).extend(recs)
            if not got and len(chunk) > 1:
                for mid in chunk:
                    try:
                        for r in await self._ask(bytes([0x06, mid])):
                            if not r.negative and r.payload[:1] == b"\x46":
                                out.setdefault(r.rx_id, []).extend(parse_mode6(r.payload))
                    except NoData:
                        continue
        return out
