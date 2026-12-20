"""Transcript fixtures, written from published documents. NONE of this was captured on a real adapter.

Where each shape comes from:
  ELM327DS   Elm Electronics, ELM327 datasheet (www.elmelectronics.com/wp-content/uploads/2017/01/ELM327DS.pdf):
             "Error Messages and Alerts" (p.88-90), "Bus Initiation", "Altering Flow Control Messages",
             the "01 00 -> SEARCHING... -> 41 00 BE 1F B8 10" example in "Talking to the Vehicle".
  J1979      SAE J1979 / ISO 15031-5 message layout (Wikipedia "OBD-II PIDs" summarises service 01/03/09).
  15765-2    ISO 15765-2 single / first / consecutive / flow control frames (Wikipedia "ISO 15765-2").
  15765-4    ISO 15765-4: functional 0x7DF, responses 0x7E8-0x7EF, 29-bit 0x18DB33F1 / 0x18DAF1xx.
  9141-2     ISO 9141-2 / ISO 14230-4 response header: format, target 0x6B(tester), source = ECU address,
             sum-of-bytes checksum. J1850: 3 header bytes + CRC-8 (poly 0x1D, init 0xFF, final xor 0xFF).
The *contents* (VIN, values) are made up; the VIN is a plainly fake "TE5T" serial.
"""
from __future__ import annotations

VIN = b"WVWTE5T0000000001"      # fake: real WMI + obviously invented serial
VIN_HEX = VIN.hex().upper()


def hx(data: bytes, spaces: bool = False) -> str:
    return (" " if spaces else "").join(f"{b:02X}" for b in data)


def can_line(can_id: int, data: bytes, ext: bool = False, spaces: bool = False) -> str:
    ident = f"{can_id:08X}" if ext else f"{can_id:03X}"
    if spaces:
        ident = " ".join(ident[i:i + 2] for i in range(0, len(ident), 2)) if ext else ident
        return f"{ident} {hx(data, True)}"
    return ident + hx(data)


def sf(payload: bytes) -> bytes:
    return bytes([len(payload)]) + payload + bytes(7 - len(payload))


def mf(payload: bytes) -> list[bytes]:
    """ISO 15765-2 first + consecutive frames, padded with 00 (ELM327DS example frames are padded)."""
    n = len(payload)
    frames = [bytes([0x10 | (n >> 8), n & 0xFF]) + payload[:6]]
    pos, sn = 6, 1
    while pos < n:
        chunk = payload[pos:pos + 7]
        frames.append(bytes([0x20 | sn]) + chunk + bytes(7 - len(chunk)))
        pos += 7
        sn = (sn + 1) & 0xF
    return frames


def checksum8(b: bytes) -> int:
    return sum(b) & 0xFF


def crc8_j1850(b: bytes) -> int:
    crc = 0xFF
    for x in b:
        crc ^= x
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1D) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc ^ 0xFF


def k_line(src: int, data: bytes, fmt: int = 0x48) -> str:
    """ISO 9141-2 reply with headers on: 48 6B <src> <data> <checksum>."""
    body = bytes([fmt, 0x6B, src]) + data
    return hx(body + bytes([checksum8(body)]))


def kwp_line(src: int, data: bytes) -> str:
    """ISO 14230-4 reply with headers on: 8N F1 <src> <data> <checksum> (length in the format byte)."""
    body = bytes([0x80 | len(data), 0xF1, src]) + data
    return hx(body + bytes([checksum8(body)]))


def j1850_line(src: int, data: bytes, fmt: int = 0x41) -> str:
    body = bytes([fmt, 0x6B, src]) + data
    return hx(body + bytes([crc8_j1850(body)]))


def can_car(spaces: bool = False, ext: bool = False, vin: bytes = VIN) -> dict[str, object]:
    """Replies of a 2-ECU CAN car, as an ELM327 prints them with ATH1 (ELM327DS 'H1'), searching on first use."""
    state = {"searched": False}
    ecu1 = (0x18DAF110 if ext else 0x7E8)
    ecu2 = (0x18DAF118 if ext else 0x7E9)

    def L(i, d):
        return can_line(i, d, ext, spaces)

    def r0100(chip, cmd):
        out = [] if state["searched"] else ["SEARCHING..."]
        state["searched"] = True
        out += [L(ecu1, sf(bytes.fromhex("4100BE3EA813"))), L(ecu2, sf(bytes.fromhex("410098188001")))]
        return chip.emit(chip.frame(cmd, out))

    return {
        "0100": r0100,
        "ATDPN": "A7" if ext else "A6",
        "ATDP": "AUTO, ISO 15765-4 (CAN 29/500)" if ext else "AUTO, ISO 15765-4 (CAN 11/500)",
        "ATRV": "12.6V",
        "010C": L(ecu1, sf(bytes.fromhex("410C1AF8"))),
        "0902": "\n".join(L(ecu1, f) for f in mf(b"\x49\x02\x01" + vin)),
        "03": L(ecu1, sf(bytes.fromhex("430201330300"))) + "\n" + L(ecu2, sf(bytes.fromhex("4300"))),
    }
