"""ISO 15765-2 (ISO-TP) transport layer, sans-IO, plus one asyncio helper for segmented sending.

Frame formats (ISO 15765-2:2016, normal addressing; summarised in
https://en.wikipedia.org/wiki/ISO_15765-2 "Message types" and the CAN FD additions):

  Single frame       0L dd..            L = 1..7 (CAN_DL <= 8)
  SF escape (FD)     00 LL dd..         LL = 8..62, only in frames with CAN_DL > 8
  First frame        1H LL dd..         12-bit length 8..4095
  FF escape          10 00 LLLLLLLL dd. 32-bit length > 4095
  Consecutive frame  2N dd..            N = sequence number 1..F, 0, 1, ...
  Flow control       3S BS ST           S: 0 = continue (CTS), 1 = wait, 2 = overflow

STmin: 0x00-0x7F = 0-127 ms, 0xF1-0xF9 = 100-900 us, every other value is reserved and the sender must then
use 0x7F (127 ms) (ISO 15765-2:2016 9.6.5.4). Timeouts: N_Bs (sender waits for FC) and N_Cr (receiver waits for
the next CF) are 1000 ms by default (ISO 15765-2 table 16).

Extended and mixed addressing (same source, "Extended Addressing uses the first data byte of each frame as an additional element
of the address, reducing the application payload by one byte"): every frame, flow control included, starts with that byte. BMW
frames written out in public logs agree: 6F1 `12 03 22 F1 90`, 612 `F1 10 14 62 ..`, 6F1 `12 30 00 00`.

CAN FD frame lengths (DLC 9-15 -> 12, 16, 20, 24, 32, 48, 64 bytes) come from ISO 11898-1:2015.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable

# autocan-native (Rust, native/): the faster frame helpers; re-exported here so `isotp.segment` etc. stay the public names
from autocan_native import encode_single, fd_frame_len, seconds_to_stmin, segment, stmin_to_seconds  # noqa: F401
from ..core.model import AdapterError, AdapterTimeout

log = logging.getLogger("autocan.isotp")

PAD_DEFAULT = 0xAA          # what we put in unused bytes of frames we send
PAD_CAN_FD_DEFAULT = 0xCC   # ISO 15765-2 recommended filler; used when padding is disabled but FD needs it

PCI_SF, PCI_FF, PCI_CF, PCI_FC = 0, 1, 2, 3
FS_CTS, FS_WAIT, FS_OVFLW = 0, 1, 2

N_BS_DEFAULT = 1.0
N_CR_DEFAULT = 1.0
MAX_WFT_DEFAULT = 10


class IsoTpError(AdapterError):
    pass


class IsoTpTimeout(AdapterTimeout):
    pass


class IsoTpOverflow(IsoTpError):
    pass


# ---- helpers ------------------------------------------------------------------------------
def max_single(tx_dl: int, addressed: bool = False) -> int:
    """Largest payload that fits a single frame for this TX_DL (one less behind an address byte)."""
    return (7 if tx_dl <= 8 else tx_dl - 2) - addressed


def with_address(address: int | None, frame: bytes, padding: int | None = PAD_DEFAULT) -> bytes:
    """An unpadded frame behind its address byte, padded as a whole."""
    return _finish(frame if address is None else bytes([address]) + frame, padding)


def segment_ext(payload: bytes, address: int, tx_dl: int = 8, padding: int | None = PAD_DEFAULT) -> list[bytes]:
    """`segment` with an address byte in front: each frame carries one data byte less."""
    room, n = tx_dl - 1, len(payload)
    if n == 0 or n > 0xFFFFFFFF:
        raise ValueError("invalid payload length")
    if n <= max_single(tx_dl, True):
        frames = [(bytes([n]) if n <= 6 else bytes([0, n])) + payload]
    else:
        head = bytes([0x10 | n >> 8, n & 0xFF]) if n <= 4095 else b"\x10\x00" + n.to_bytes(4, "big")
        frames = [head + payload[:room - len(head)]]
        for i, pos in enumerate(range(room - len(head), n, room - 1), 1):
            frames.append(bytes([0x20 | i & 0x0F]) + payload[pos:pos + room - 1])
    return [with_address(address, f, padding) for f in frames]


def _finish(frame: bytes, padding: int | None) -> bytes:
    """Pad a frame: classic frames to 8 bytes when padding is on; frames > 8 bytes to a valid CAN FD length."""
    n = len(frame)
    if n > 8:
        target = fd_frame_len(n)
        fill = PAD_CAN_FD_DEFAULT if padding is None else padding
        return frame + bytes([fill]) * (target - n)
    if padding is None:
        return frame
    return frame + bytes([padding]) * (8 - n)


# ---- encoding -----------------------------------------------------------------------------
def encode_fc(status: int = FS_CTS, block_size: int = 0, stmin: int = 0,
              padding: int | None = PAD_DEFAULT) -> bytes:
    return _finish(bytes([0x30 | (status & 0x0F), block_size & 0xFF, stmin & 0xFF]), padding)


@dataclass(slots=True)
class FlowControl:
    status: int
    block_size: int
    stmin: float      # seconds


def parse_fc(data: bytes) -> FlowControl | None:
    if len(data) < 3 or data[0] >> 4 != PCI_FC:
        return None
    return FlowControl(data[0] & 0x0F, data[1], stmin_to_seconds(data[2]))


def frame_type(data: bytes) -> int | None:
    return data[0] >> 4 if data else None


# ---- receiving ------------------------------------------------------------------------------
@dataclass(slots=True)
class RxResult:
    payload: bytes | None = None   # a complete message
    send: bytes | None = None      # flow-control frame the caller must transmit to the peer now
    error: str | None = None       # protocol problem (reception aborted); English, for the log


class Reassembler:
    """Reassembles one peer's ISO-TP messages. Feed it every frame from that peer's CAN id.

    `addressed`: the frames had an address byte that the caller already took off, and the caller puts one in front of the
    flow control (which therefore comes back without padding)."""

    def __init__(self, block_size: int = 0, stmin: int = 0, padding: int | None = PAD_DEFAULT,
                 max_len: int = 0xFFFF, addressed: bool = False):
        self.addressed = addressed
        self.block_size = block_size
        self.stmin = stmin
        self.padding = None if addressed else padding
        self.max_len = max_len
        self._reset()

    def _reset(self) -> None:
        self._buf = bytearray()
        self._expected = 0
        self._next_sn = 1
        self._rx_dl = 8
        self._block_left = 0
        self.active = False

    @property
    def missing(self) -> int:
        return self._expected - len(self._buf) if self.active else 0

    def feed(self, data: bytes) -> RxResult:
        if not data:
            return RxResult(error="empty frame")
        kind = data[0] >> 4
        if kind == PCI_SF:
            was_active = self.active
            self._reset()
            dl = data[0] & 0x0F
            if dl == 0:
                if len(data) <= 8 or len(data) < 3:
                    return RxResult(error="invalid single frame length 0")
                dl = data[1]
                if dl < 8 - self.addressed or dl > len(data) - 2:
                    return RxResult(error=f"invalid escaped single frame length {dl}")
                payload = bytes(data[2:2 + dl])
            else:
                if dl > 7 or dl > len(data) - 1:
                    return RxResult(error=f"invalid single frame length {dl}")
                payload = bytes(data[1:1 + dl])
            res = RxResult(payload=payload)
            if was_active:
                res.error = "single frame interrupted a segmented reception"
            return res
        if kind == PCI_FF:
            self._reset()
            if len(data) < 8 - self.addressed:
                return RxResult(error="first frame shorter than 8 bytes")
            dl = ((data[0] & 0x0F) << 8) | data[1]
            start = 2
            if dl == 0:
                if len(data) < 7:
                    return RxResult(error="escaped first frame too short")
                dl = int.from_bytes(data[2:6], "big")
                start = 6
            rx_dl = len(data)
            if dl <= max_single(rx_dl + self.addressed, self.addressed):
                return RxResult(error=f"first frame length {dl} fits a single frame")
            if dl > self.max_len:
                return RxResult(send=encode_fc(FS_OVFLW, 0, 0, self.padding),
                                error=f"message of {dl} bytes exceeds buffer {self.max_len}")
            self._expected = dl
            self._rx_dl = rx_dl
            self._buf = bytearray(data[start:start + dl])
            self._next_sn = 1
            self._block_left = self.block_size
            self.active = True
            return RxResult(send=encode_fc(FS_CTS, self.block_size, self.stmin, self.padding))
        if kind == PCI_CF:
            if not self.active:
                return RxResult(error="consecutive frame without first frame")
            sn = data[0] & 0x0F
            if sn != self._next_sn:
                exp = self._next_sn
                self._reset()
                return RxResult(error=f"wrong sequence number {sn} (expected {exp})")
            take = min(self._rx_dl - 1, self._expected - len(self._buf))
            chunk = data[1:1 + take]
            self._buf += chunk
            self._next_sn = (self._next_sn + 1) & 0x0F
            if len(self._buf) >= self._expected:
                payload = bytes(self._buf[:self._expected])
                self._reset()
                return RxResult(payload=payload)
            if len(chunk) < take:
                self._reset()
                return RxResult(error="consecutive frame too short")
            if self.block_size:
                self._block_left -= 1
                if self._block_left <= 0:
                    self._block_left = self.block_size
                    return RxResult(send=encode_fc(FS_CTS, self.block_size, self.stmin, self.padding))
            return RxResult()
        if kind == PCI_FC:
            return RxResult()     # flow control is for a sender; not ours to reassemble
        return RxResult(error=f"unknown PCI type {kind}")


# ---- asyncio sender -------------------------------------------------------------------------
SendFn = Callable[[bytes], Awaitable[None]]
RecvFn = Callable[[float], Awaitable[bytes | None]]


async def send_payload(payload: bytes, send: SendFn, recv: RecvFn, *, tx_dl: int = 8,
                       padding: int | None = PAD_DEFAULT, n_bs: float = N_BS_DEFAULT,
                       max_wft: int = MAX_WFT_DEFAULT, stmin_floor: float = 0.0, address: int | None = None) -> None:
    """Send one ISO-TP message, handling flow control.

    `send(data)` transmits a frame to the peer. `recv(timeout)` returns the next frame data from the peer's
    response id (without address byte), or None when `timeout` expires. Non-FC frames received while waiting are ignored.
    """
    if address is None and len(payload) <= max_single(tx_dl):
        await send(encode_single(payload, tx_dl, padding))
        return
    frames = segment(payload, tx_dl, padding) if address is None else segment_ext(payload, address, tx_dl, padding)
    await send(frames[0])
    loop = asyncio.get_running_loop()
    idx, wft = 1, 0
    last_cf: float | None = None      # when the previous consecutive frame left (STmin counts across blocks too)
    while idx < len(frames):
        deadline = loop.time() + n_bs
        fc: FlowControl | None = None
        while fc is None:
            left = deadline - loop.time()
            if left <= 0:
                raise IsoTpTimeout("ECU gaf geen flow control (ISO-TP N_Bs time-out).")
            data = await recv(left)
            if data is None:
                continue
            fc = parse_fc(data)
        if fc.status == FS_WAIT:
            wft += 1
            if wft > max_wft:
                raise IsoTpTimeout("ECU bleef 'wachten' vragen (ISO-TP wait-limiet).")
            continue
        if fc.status == FS_OVFLW:
            raise IsoTpOverflow("ECU weigert: bericht te lang voor zijn buffer.")
        if fc.status != FS_CTS:
            raise IsoTpError(f"Ongeldige flow control van ECU ({fc.status:#x}).")
        wft = 0
        gap = max(fc.stmin, stmin_floor)
        count = fc.block_size or (len(frames) - idx)
        for _ in range(count):
            if idx >= len(frames):
                break
            if last_cf is not None and gap > 0:
                # ISO 15765-2 9.6.5.4: STmin is the minimum time between two consecutive frames, also over a block
                # border. The flow-control round trip usually covers it; a fast adapter must not undercut it.
                wait = gap - (loop.time() - last_cf)
                if wait > 0:
                    await asyncio.sleep(wait)
            await send(frames[idx])
            last_cf = loop.time()
            idx += 1
