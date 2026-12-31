"""A simulated, clearly FAKE engine computer with flash memory, for the Tunen module (docs/V4.md). Simulation only.

Family "sim". It exists so AutoCAN's generic UDS reprogramming path (autocan/tune/flash.py + the "sim" method plug-in)
can be exercised end-to-end without a car. Nothing here describes a real ECU: the memory layout, the routine ids, the
checksum regions and above all the security key function are invented for the simulator and are worthless on any
real computer (docs/V4.md T1).

Services (ISO 14229-1 message shapes; the content is the simulation's own choice):
    0x10 01/02/03       sessions; 02 (programming) only at standstill, never behind a simulated SGW ("present")
    0x27 01/02          seed / key, only in session 02; key = sim_security_key(seed) (FAKE, see below)
    0x31 01 FF00 a s    erase [a, a+s) (a = memory address, 4+4 bytes)   -> 71 01 FF00 00
    0x31 01 FF01        check the SIM_CHECKSUM_REGIONS                    -> 71 01 FF01 00 (ok) | 01 (bad)
    0x34 00 44 a s      request download into erased memory               -> 74 20 0102 (256 data bytes per 0x36)
    0x35 00 44 a s      request upload                                    -> 75 20 0102
    0x23 44 a s         read memory by address (session 02, unlocked; s <= SIM_MAX_RMBA)  -> 63 data
    0x36 seq [data]     transfer data (seq starts at 1, wraps 0xFF -> 0x00)
    0x37                transfer exit
    0x11 01             hard reset (session 01, security locked)
    0x22                identification DIDs (F187 F188 F18A F18C F190 F191 F192 F194 F195 F197); while the program is erased
                        or invalid only what the boot part knows (F18A F18C F191), as half-written computers do
    0x85 01/02          fault storage on / off, not in session 01        -> C5 01/02
    0x28 00..03 t       normal messages on / off, not in session 01      -> 68 xx
    0x2E F15A data      fingerprint (session 02, unlocked)               -> 6E F1 5A
    0x34 10 44 a s      the same download, data packed with zlib (the simulation's own stand-in for "packed by the maker")
Memory: SIM_FLASH_SIZE bytes at address SIM_FLASH_BASE; image offset 0 = address SIM_FLASH_BASE.

Checksum contract with tune/checksum.py ("sim" plug-in, CAL owner): SIM_CHECKSUM_REGIONS is a tuple of dicts
    {"start": int, "end": int, "crc_offset": int}   (image offsets; end exclusive)
and for every region `zlib.crc32(image[start:end]) & 0xFFFFFFFF` is stored big-endian (4 bytes) at
`image[crc_offset:crc_offset + 4]`. sim_checksum_ok / sim_checksum_fix below implement exactly that.
"""
from __future__ import annotations

import logging
import random
import zlib
from typing import TYPE_CHECKING

from .ecus import (NRC_CONDITIONS_NOT_CORRECT, NRC_EXCEEDED_ATTEMPTS, NRC_INCORRECT_LENGTH, NRC_INVALID_KEY,
                   NRC_REQUEST_OUT_OF_RANGE, NRC_SECURITY_ACCESS_DENIED, NRC_SERVICE_NOT_IN_SESSION,
                   NRC_SUBFUNCTION_NOT_SUPPORTED, P2_MS, P2_STAR_10MS, EcuSpec, SimEcu, ascii_bytes, neg)

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

log = logging.getLogger("autocan.sim.tune_ecu")

TUNE_ECU_KEY = "TUNE"
TUNE_ECU_ADDRESS = 0x5A                 # 29-bit 0x18DA5AF1 -> 0x18DAF15A; no other simulated ECU uses 0x5A
TUNE_ECU_TX_ID = 0x18DA00F1 | (TUNE_ECU_ADDRESS << 8)
SIM_FAMILY = "sim"

SIM_FLASH_BASE = 0x00010000
SIM_FLASH_SIZE = 0x4000                 # 16 KiB: small, so the tests stay fast
SIM_MAX_BLOCK = 0x0102                  # maxNumberOfBlockLength incl. SID + sequence counter -> 256 data bytes
SIM_ROUTINE_ERASE = 0xFF00              # routine ids chosen by the simulation (not a claim about any real ECU)
SIM_ROUTINE_CHECK = 0xFF01
SIM_ALFID = 0x44                        # addressAndLengthFormatIdentifier: 4-byte address, 4-byte size
SIM_MAX_RMBA = 0x0FFD                   # most bytes one 0x23 answer carries (ISO-TP payload cap minus the SID)

# Same layout as tune/checksum.py SIM_REGIONS (one CRC32 over everything except the last four bytes, stored there).
SIM_CHECKSUM_REGIONS: tuple[dict, ...] = (
    {"start": 0x0000, "end": SIM_FLASH_SIZE - 4, "crc_offset": SIM_FLASH_SIZE - 4},
)

SIM_IDENT = {
    0xF187: "SIMTUNE-0001",             # spare part number: family matching uses the SIMTUNE prefix
    0xF188: "SIMTUNE-SW-01",
    0xF18A: "AUTOCAN SIMULATIE",
    0xF18C: "SIMTUNE00042",             # serial: the typed confirmation in the tests
    0xF191: "SIMTUNE-HW-01",
    0xF192: "SIMHW-TUNE-A",
    0xF194: "SIMSW-TUNE-A",
    0xF195: "SIM 1.0",
    0xF197: "MOTORREGELING TUNE SIMULATIE",
}

NRC_REQUEST_SEQUENCE_ERROR = 0x24
NRC_UPLOAD_DOWNLOAD_NOT_ACCEPTED = 0x70
NRC_WRONG_BLOCK_SEQUENCE_COUNTER = 0x73
NRC_GENERAL_PROGRAMMING_FAILURE = 0x72
SIM_FINGERPRINT_DID = 0xF15A
SIM_FORMAT_PACKED = 0x10
SIM_BOOT_DIDS = (0xF18A, 0xF18C, 0xF191)
# Two parts of the image that may be written on their own: the tables with the checksum at the end, and everything between them.
SIM_BLOCKS: tuple[dict, ...] = (
    {"id": "kalibratie", "regions": ((0x0000, 0x1000), (0x3F00, SIM_FLASH_SIZE))},
    {"id": "programma", "regions": ((0x1000, 0x3F00),)},
)


def sim_security_key(seed: bytes) -> bytes:
    """FAKE key function of the simulated ECU only (XOR with the ASCII text 'SIM!'). It is not, and is not derived from,
    the algorithm of any real ECU; a real ECU rejects it."""
    mask = b"SIM!"
    return bytes(b ^ mask[i % 4] for i, b in enumerate(seed))


def _crc(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def sim_checksum_ok(image: bytes) -> bool:
    if len(image) != SIM_FLASH_SIZE:
        return False
    return all(_crc(image[r["start"]:r["end"]]) == int.from_bytes(image[r["crc_offset"]:r["crc_offset"] + 4], "big")
               for r in SIM_CHECKSUM_REGIONS)


def sim_checksum_fix(image: bytes) -> bytes:
    out = bytearray(image)
    for r in SIM_CHECKSUM_REGIONS:
        out[r["crc_offset"]:r["crc_offset"] + 4] = _crc(bytes(out[r["start"]:r["end"]])).to_bytes(4, "big")
    return bytes(out)


def sim_stock_image(seed: int = 1) -> bytes:
    """The factory content of the simulated ECU: a header, deterministic filler and valid checksums."""
    rng = random.Random(0x7E5E ^ int(seed))
    img = bytearray(rng.randrange(256) for _ in range(SIM_FLASH_SIZE))
    header = b"AUTOCAN-SIM-TUNE NIET ECHT"
    img[0:len(header)] = header
    return sim_checksum_fix(bytes(img))


def tune_ecu_spec() -> EcuSpec:
    return EcuSpec(key=TUNE_ECU_KEY, name="Motorregeling tune-simulatie (nep, familie sim)", address=TUNE_ECU_ADDRESS,
                   ext=True, latency=0.002,
                   dids={did: ascii_bytes(text) for did, text in SIM_IDENT.items()})


class TuneSimEcu(SimEcu):
    """A SimEcu with flash memory and the reprogramming services (29-bit only)."""

    def __init__(self, car: "VirtualCar", spec: EcuSpec | None = None):
        super().__init__(car, spec or tune_ecu_spec(), extended=True)
        self.flash = bytearray(sim_stock_image(car.seed))
        self.unlocked = False
        self._seed: bytes | None = None
        self._sec_fails = 0
        self._transfer: dict | None = None
        self.erased: list[tuple[int, int]] = []       # image offsets [start, end) erased and not yet fully written
        self.app_valid = True
        self.resets = 0
        self.downloads = 0
        self.stall_after_blocks: int | None = None   # test hook: stop answering 0x36 after this many accepted blocks
        self._blocks = 0
        self.faults_off = False                      # 85 02 / 28 01..03 received and not undone
        self.messages_off = False
        self.quiet_seen: list[str] = []              # test hook: every 28 and 85 in order
        self.tester_present = 0
        self.fingerprints: dict[int, bytes] = {}
        self.need_fingerprint = False                # test hook: refuse to erase before a fingerprint is written
        self.check_params: bytes | None = None       # test hook: the check routine wants exactly these bytes

    # ---- helpers ---------------------------------------------------------------------------------
    def _drop_security(self) -> None:
        self.unlocked = False
        self._seed = None
        self._transfer = None

    def _range(self, p: bytes, at: int) -> tuple[int, int] | None:
        """Image offsets [start, end) from 4-byte address + 4-byte size at p[at:], or None when outside the flash."""
        if len(p) != at + 8:
            return None
        addr = int.from_bytes(p[at:at + 4], "big")
        size = int.from_bytes(p[at + 4:at + 8], "big")
        start = addr - SIM_FLASH_BASE
        if size <= 0 or start < 0 or start + size > SIM_FLASH_SIZE:
            return None
        return start, start + size

    def _standing(self) -> bool:
        return self.st.speed_kmh <= 0.5

    # ---- dispatch --------------------------------------------------------------------------------
    async def handle_uds(self, p: bytes, functional: bool) -> bytes | None:
        if self.session != 2 and (self.unlocked or self._transfer is not None):
            self._drop_security()                     # S3 time-out or session change: everything locks again
        if self.session == 1:
            self.faults_off = self.messages_off = False
        sid = p[0]
        if sid == 0x10:
            return self._session_ctl(p)
        if sid == 0x3E:
            self.tester_present += 1
        if sid in (0x28, 0x85, 0x2E):
            return None if functional else getattr(self, f"_sid_{sid:02x}")(p)
        if sid == 0x22 and not self.app_valid and (len(p) != 3 or int.from_bytes(p[1:3], "big") not in SIM_BOOT_DIDS):
            return None if functional else neg(0x22, NRC_REQUEST_OUT_OF_RANGE)
        if sid in (0x23, 0x27, 0x31, 0x34, 0x35, 0x36, 0x37, 0x11):
            if functional:
                return None
            return await getattr(self, f"_sid_{sid:02x}")(p)
        return await super().handle_uds(p, functional)

    def _session_ctl(self, p: bytes) -> bytes | None:
        if len(p) != 2:
            return neg(0x10, NRC_INCORRECT_LENGTH)
        sub = p[1] & 0x7F
        if sub not in (0x01, 0x02, 0x03):
            return neg(0x10, NRC_SUBFUNCTION_NOT_SUPPORTED)
        if sub == 0x02 and not self._standing():
            return neg(0x10, NRC_CONDITIONS_NOT_CORRECT)
        self._drop_security()                         # (re)entering any session restarts security and transfers
        self.session = sub
        if sub == 0x01:
            self.faults_off = self.messages_off = False
        if p[1] & 0x80:
            return None
        return bytes([0x50, sub]) + P2_MS.to_bytes(2, "big") + P2_STAR_10MS.to_bytes(2, "big")

    def _sid_85(self, p: bytes) -> bytes:
        if len(p) != 2:
            return neg(0x85, NRC_INCORRECT_LENGTH)
        if self.session == 1:
            return neg(0x85, NRC_SERVICE_NOT_IN_SESSION)
        if p[1] not in (0x01, 0x02):
            return neg(0x85, NRC_SUBFUNCTION_NOT_SUPPORTED)
        self.faults_off = p[1] == 0x02
        self.quiet_seen.append(p.hex())
        return bytes([0xC5, p[1]])

    def _sid_28(self, p: bytes) -> bytes:
        if len(p) != 3:
            return neg(0x28, NRC_INCORRECT_LENGTH)
        if self.session == 1:
            return neg(0x28, NRC_SERVICE_NOT_IN_SESSION)
        if p[1] > 0x03:
            return neg(0x28, NRC_SUBFUNCTION_NOT_SUPPORTED)
        self.messages_off = p[1] != 0x00
        self.quiet_seen.append(p.hex())
        return bytes([0x68, p[1]])

    def _sid_2e(self, p: bytes) -> bytes:
        if len(p) < 4:
            return neg(0x2E, NRC_INCORRECT_LENGTH)
        bad = self._gate(0x2E)
        if bad:
            return bad
        did = int.from_bytes(p[1:3], "big")
        if did != SIM_FINGERPRINT_DID:
            return neg(0x2E, NRC_REQUEST_OUT_OF_RANGE)
        self.fingerprints[did] = bytes(p[3:])
        return b"\x6e" + p[1:3]

    async def _sid_27(self, p: bytes) -> bytes:
        if len(p) < 2:
            return neg(0x27, NRC_INCORRECT_LENGTH)
        if self.session != 2:
            return neg(0x27, NRC_SERVICE_NOT_IN_SESSION)
        sub = p[1]
        if sub == 0x01:
            if len(p) != 2:
                return neg(0x27, NRC_INCORRECT_LENGTH)
            if self.unlocked:
                return b"\x67\x01\x00\x00\x00\x00"
            if self._sec_fails >= 3:
                return neg(0x27, NRC_EXCEEDED_ATTEMPTS)
            self._seed = bytes(self._rng.randrange(1, 256) for _ in range(4))
            return b"\x67\x01" + self._seed
        if sub == 0x02:
            if len(p) != 6:
                return neg(0x27, NRC_INCORRECT_LENGTH)
            if self._seed is None:
                return neg(0x27, NRC_REQUEST_SEQUENCE_ERROR)
            seed, self._seed = self._seed, None
            if bytes(p[2:]) != sim_security_key(seed):
                self._sec_fails += 1
                return neg(0x27, NRC_INVALID_KEY if self._sec_fails < 3 else NRC_EXCEEDED_ATTEMPTS)
            self._sec_fails = 0
            self.unlocked = True
            return b"\x67\x02"
        return neg(0x27, NRC_SUBFUNCTION_NOT_SUPPORTED)

    def _gate(self, sid: int) -> bytes | None:
        if self.session != 2:
            return neg(sid, NRC_SERVICE_NOT_IN_SESSION)
        if not self.unlocked:
            return neg(sid, NRC_SECURITY_ACCESS_DENIED)
        return None

    async def _sid_23(self, p: bytes) -> bytes:
        """ReadMemoryByAddress: read-only, same gate as an upload (programming session + unlocked)."""
        if len(p) < 2:
            return neg(0x23, NRC_INCORRECT_LENGTH)
        bad = self._gate(0x23)
        if bad:
            return bad
        if p[1] != SIM_ALFID:
            return neg(0x23, NRC_REQUEST_OUT_OF_RANGE)
        rng = self._range(p, 2)
        if rng is None or rng[1] - rng[0] > SIM_MAX_RMBA:
            return neg(0x23, NRC_REQUEST_OUT_OF_RANGE)
        return b"\x63" + bytes(self.flash[rng[0]:rng[1]])

    async def _sid_31(self, p: bytes) -> bytes:
        if len(p) < 4:
            return neg(0x31, NRC_INCORRECT_LENGTH)
        if p[1] != 0x01:
            return neg(0x31, NRC_SUBFUNCTION_NOT_SUPPORTED)
        bad = self._gate(0x31)
        if bad:
            return bad
        rid = int.from_bytes(p[2:4], "big")
        if rid == SIM_ROUTINE_ERASE:
            rng = self._range(p, 4)
            if rng is None:
                return neg(0x31, NRC_REQUEST_OUT_OF_RANGE)
            if not self._standing() or (self.need_fingerprint and not self.fingerprints):
                return neg(0x31, NRC_CONDITIONS_NOT_CORRECT)
            await self._pending(0x31, 0.05)
            self.flash[rng[0]:rng[1]] = b"\xff" * (rng[1] - rng[0])
            self.erased.append(rng)
            self.app_valid = False
            log.info("simulatie: tune-ECU wist %X..%X", rng[0], rng[1])
            return b"\x71\x01" + p[2:4] + b"\x00"
        if rid == SIM_ROUTINE_CHECK:
            if bytes(p[4:]) != (self.check_params or b""):
                return neg(0x31, NRC_INCORRECT_LENGTH if self.check_params is None else NRC_REQUEST_OUT_OF_RANGE)
            ok = sim_checksum_ok(bytes(self.flash))
            self.app_valid = ok
            return b"\x71\x01" + p[2:4] + (b"\x00" if ok else b"\x01")
        return neg(0x31, NRC_REQUEST_OUT_OF_RANGE)

    def _erased(self, start: int, end: int) -> bool:
        return all(b == 0xFF for b in self.flash[start:end])

    async def _sid_34(self, p: bytes) -> bytes:
        return self._request_transfer(p, "down")

    async def _sid_35(self, p: bytes) -> bytes:
        return self._request_transfer(p, "up")

    def _request_transfer(self, p: bytes, direction: str) -> bytes:
        sid = 0x34 if direction == "down" else 0x35
        if len(p) < 3:
            return neg(sid, NRC_INCORRECT_LENGTH)
        bad = self._gate(sid)
        if bad:
            return bad
        packed = direction == "down" and p[1] == SIM_FORMAT_PACKED
        if not (p[1] == 0x00 or packed) or p[2] != SIM_ALFID:
            return neg(sid, NRC_REQUEST_OUT_OF_RANGE)
        rng = self._range(p, 3)
        if rng is None:
            return neg(sid, NRC_REQUEST_OUT_OF_RANGE)
        if self._transfer is not None:
            return neg(sid, NRC_CONDITIONS_NOT_CORRECT)
        if direction == "down" and not self._erased(*rng):
            return neg(sid, NRC_UPLOAD_DOWNLOAD_NOT_ACCEPTED)
        self._transfer = {"dir": direction, "start": rng[0], "end": rng[1], "pos": rng[0], "seq": 1,
                          "packed": bytearray() if packed else None}
        if direction == "down":
            self.downloads += 1
        return bytes([sid + 0x40, 0x20]) + SIM_MAX_BLOCK.to_bytes(2, "big")

    async def _sid_36(self, p: bytes) -> bytes | None:
        if len(p) < 2:
            return neg(0x36, NRC_INCORRECT_LENGTH)
        bad = self._gate(0x36)
        if bad:
            return bad
        t = self._transfer
        if t is None:
            return neg(0x36, NRC_REQUEST_SEQUENCE_ERROR)
        if p[1] != t["seq"]:
            return neg(0x36, NRC_WRONG_BLOCK_SEQUENCE_COUNTER)
        chunk = SIM_MAX_BLOCK - 2
        if t["dir"] == "down":
            data = bytes(p[2:])
            if not data or len(data) > chunk or (t["packed"] is None and t["pos"] + len(data) > t["end"]):
                return neg(0x36, NRC_REQUEST_OUT_OF_RANGE)
            if t["packed"] is not None and len(t["packed"]) + len(data) > 2 * SIM_FLASH_SIZE:
                return neg(0x36, NRC_REQUEST_OUT_OF_RANGE)
            if self.stall_after_blocks is not None and self._blocks >= self.stall_after_blocks:
                return None                          # the simulated ECU "hangs": no answer at all
            if t["packed"] is not None:
                t["packed"] += data
            else:
                self.flash[t["pos"]:t["pos"] + len(data)] = data
                t["pos"] += len(data)
            self._blocks += 1
            t["seq"] = (t["seq"] + 1) & 0xFF
            return bytes([0x76, p[1]])
        if len(p) != 2:
            return neg(0x36, NRC_INCORRECT_LENGTH)
        if t["pos"] >= t["end"]:
            return neg(0x36, NRC_REQUEST_SEQUENCE_ERROR)
        data = bytes(self.flash[t["pos"]:min(t["end"], t["pos"] + chunk)])
        t["pos"] += len(data)
        t["seq"] = (t["seq"] + 1) & 0xFF
        return bytes([0x76, p[1]]) + data

    async def _sid_37(self, p: bytes) -> bytes:
        bad = self._gate(0x37)
        if bad:
            return bad
        t = self._transfer
        if t is not None and t["packed"] is not None:
            size = t["end"] - t["start"]
            try:
                plain = zlib.decompressobj().decompress(bytes(t["packed"]), size + 1)
            except zlib.error:
                plain = b""
            if len(plain) != size:
                self._transfer = None
                return neg(0x37, NRC_GENERAL_PROGRAMMING_FAILURE)
            self.flash[t["start"]:t["end"]] = plain
            t["pos"] = t["end"]
        if t is None or t["pos"] != t["end"]:
            return neg(0x37, NRC_REQUEST_SEQUENCE_ERROR)
        self._transfer = None
        if t["dir"] == "down":
            self.erased = [r for r in self.erased if not (t["start"] <= r[0] and r[1] <= t["end"])]
        return b"\x77"

    async def _sid_11(self, p: bytes) -> bytes | None:
        if len(p) != 2:
            return neg(0x11, NRC_INCORRECT_LENGTH)
        if p[1] & 0x7F != 0x01:
            return neg(0x11, NRC_SUBFUNCTION_NOT_SUPPORTED)
        self.session = 1
        self.faults_off = self.messages_off = False
        self._drop_security()
        self.resets += 1
        self.app_valid = sim_checksum_ok(bytes(self.flash))
        return None if p[1] & 0x80 else b"\x51\x01"


def build_tune_ecu(car: "VirtualCar") -> TuneSimEcu:
    return TuneSimEcu(car)
