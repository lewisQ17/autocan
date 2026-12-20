"""Small ISO-TP (ISO 15765-2) helpers shared by the simulated ECUs and the ELM327 emulator.

Classic CAN only (8-byte frames), normal addressing, 12-bit lengths (max 4095 bytes).
Frame layouts (ISO 15765-2:2016 §9.6):
  SF  0L dd..           L = 1..7
  FF  1L LL dd dd dd dd dd dd     12-bit length >= 8
  CF  2N dd..           N = sequence number 0..15, first CF has N = 1
  FC  3S BS ST          S: 0 = continue to send, 1 = wait, 2 = overflow
STmin (§9.6.5.4): 0x00-0x7F = 0-127 ms, 0xF1-0xF9 = 100-900 us, other values reserved -> treat as 127 ms.
"""
from __future__ import annotations

PAD_BYTE = 0xAA
MAX_LEN = 4095

FC_CTS = 0
FC_WAIT = 1
FC_OVERFLOW = 2


def pad8(data: bytes, pad: int = PAD_BYTE) -> bytes:
    """Pad a CAN payload to 8 bytes (ISO 15765-4 requires DLC 8 on OBD)."""
    if len(data) > 8:
        raise ValueError("CAN frame longer than 8 bytes")
    return data + bytes([pad]) * (8 - len(data))


def stmin_seconds(st: int) -> float:
    if 0x00 <= st <= 0x7F:
        return st / 1000.0
    if 0xF1 <= st <= 0xF9:
        return (st - 0xF0) / 10000.0
    return 0.127


def single_frame(payload: bytes, pad: int = PAD_BYTE) -> bytes:
    if not 1 <= len(payload) <= 7:
        raise ValueError("single frame payload must be 1..7 bytes")
    return pad8(bytes([len(payload)]) + payload, pad)


def first_frame(payload: bytes, pad: int = PAD_BYTE) -> bytes:
    n = len(payload)
    if not 8 <= n <= MAX_LEN:
        raise ValueError("first frame needs 8..4095 bytes")
    return pad8(bytes([0x10 | (n >> 8), n & 0xFF]) + payload[:6], pad)


def consecutive_frames(payload: bytes, pad: int = PAD_BYTE) -> list[bytes]:
    """CFs that follow a first frame of `payload` (sequence numbers 1, 2, ... wrapping at 15)."""
    out = []
    rest = payload[6:]
    sn = 1
    for i in range(0, len(rest), 7):
        out.append(pad8(bytes([0x20 | sn]) + rest[i:i + 7], pad))
        sn = (sn + 1) & 0x0F
    return out


def flow_control(status: int = FC_CTS, block_size: int = 0, st_min: int = 0, pad: int = PAD_BYTE) -> bytes:
    return pad8(bytes([0x30 | (status & 0x0F), block_size & 0xFF, st_min & 0xFF]), pad)


def frame_type(data: bytes) -> int | None:
    """0 SF, 1 FF, 2 CF, 3 FC, None = not ISO-TP."""
    if not data:
        return None
    t = data[0] >> 4
    return t if t <= 3 else None


def parse_single(data: bytes) -> bytes | None:
    """Payload of a valid single frame, else None."""
    if frame_type(data) != 0:
        return None
    n = data[0] & 0x0F
    if n == 0 or n > len(data) - 1:
        return None
    return bytes(data[1:1 + n])


def parse_first(data: bytes) -> tuple[int, bytes] | None:
    """(total length, first 6 bytes) of a valid first frame, else None."""
    if frame_type(data) != 1 or len(data) < 8:
        return None
    n = ((data[0] & 0x0F) << 8) | data[1]
    if n < 8:
        return None
    return n, bytes(data[2:8])


def parse_flow_control(data: bytes) -> tuple[int, int, int] | None:
    """(status, block size, STmin byte) of a flow control frame, else None."""
    if frame_type(data) != 3 or len(data) < 3:
        return None
    return data[0] & 0x0F, data[1], data[2]
