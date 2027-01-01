"""Shared data model. Every module speaks these types; do not redefine them elsewhere.

Times are float seconds since the epoch (time.time()). Hardware timestamps from an adapter are
converted to that clock by the adapter.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


@dataclass(slots=True)
class CanFrame:
    arb_id: int
    data: bytes
    ts: float = field(default_factory=time.time)
    bus: int = 0            # adapter channel index (0-based)
    extended: bool = False  # 29-bit identifier
    fd: bool = False        # CAN FD frame
    brs: bool = False       # CAN FD bit-rate switch
    rx: bool = True         # False = transmitted by us (echo)
    error: bool = False     # error frame

    def to_json(self) -> dict:
        return {"t": round(self.ts, 6), "id": self.arb_id, "x": self.extended, "b": self.bus,
                "d": self.data.hex(), "fd": self.fd, "tx": not self.rx, "err": self.error}

    @staticmethod
    def from_json(o: dict) -> "CanFrame":
        return CanFrame(arb_id=int(o["id"]), data=bytes.fromhex(o.get("d", "")), ts=float(o.get("t", time.time())),
                        bus=int(o.get("b", 0)), extended=bool(o.get("x", False)), fd=bool(o.get("fd", False)),
                        rx=not o.get("tx", False), error=bool(o.get("err", False)))


class Capability(str, Enum):
    DIAG = "diag"              # request/response diagnostics (OBD-II / UDS)
    SNIFF = "sniff"            # receive raw CAN frames (monitor)
    SEND = "send"              # transmit arbitrary raw CAN frames
    MULTI_BUS = "multi_bus"    # more than one CAN channel
    FD = "fd"                  # CAN FD
    SET_BITRATE = "set_bitrate"
    BATTERY = "battery"        # can measure battery voltage (ELM ATRV, dongle ADC)
    EXCLUSIVE_MONITOR = "exclusive_monitor"  # monitor and diag cannot run at the same time (ELM327 family)


@dataclass(slots=True)
class BusInfo:
    index: int
    name: str                      # e.g. "OBD 6/14", "CAN0"
    bitrate: int | None = None     # bit/s, None = unknown/auto
    fd: bool = False
    data_bitrate: int | None = None
    listen_only: bool = True

    def to_json(self) -> dict:
        return {"index": self.index, "name": self.name, "bitrate": self.bitrate, "fd": self.fd,
                "data_bitrate": self.data_bitrate, "listen_only": self.listen_only}


@dataclass(slots=True)
class AdapterInfo:
    kind: str                 # "elm327" | "gvret" | "pythoncan" | "simulator" | "replay"
    name: str                 # human readable, e.g. "vLinker FS — ELM327 v2.3"
    transport: str            # "serial" | "bluetooth" | "ble" | "tcp" | "python-can" | "virtual"
    address: str              # port path, BLE address, host:port, python-can channel
    firmware: str | None = None
    protocol: str | None = None     # detected vehicle protocol, e.g. "ISO 15765-4 CAN (11 bit ID, 500 kbaud)"
    capabilities: set[Capability] = field(default_factory=set)
    buses: list[BusInfo] = field(default_factory=list)
    extra: dict = field(default_factory=dict)   # adapter-specific facts (chip id, serial number, quirks)

    def to_json(self) -> dict:
        return {"kind": self.kind, "name": self.name, "transport": self.transport, "address": self.address,
                "firmware": self.firmware, "protocol": self.protocol,
                "capabilities": sorted(c.value for c in self.capabilities),
                "buses": [b.to_json() for b in self.buses], "extra": self.extra}


# Well-known diagnostic addressing (ISO 15765-4)
OBD_FUNCTIONAL_11 = 0x7DF
OBD_FUNCTIONAL_29 = 0x18DB33F1
TESTER_ID_EXT = 0x6F1              # BMW/Mini: one tester id for all modules, the module's address is the first data byte
# Services that only read. Where AutoCAN cannot tell for certain which module sits behind an address, nothing else leaves.
READ_SIDS = frozenset({0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x1A, 0x21, 0x22, 0x23, 0x3E})
READ_SESSIONS = frozenset({0x01, 0x03})      # default and extended; never the programming or a maker's session


def is_reading(payload: bytes) -> bool:
    if payload and payload[0] == 0x10:
        return len(payload) == 2 and payload[1] & 0x7F in READ_SESSIONS
    return bool(payload) and payload[0] in READ_SIDS


def physical_response_id(tx_id: int, extended: bool) -> int:
    """Default response id for a physical request id (0x7E0 -> 0x7E8, 0x18DA10F1 -> 0x18DAF110)."""
    if extended:
        return (tx_id & 0xFFFF0000) | ((tx_id & 0xFF) << 8) | ((tx_id >> 8) & 0xFF)
    return tx_id + 8


@dataclass(slots=True)
class DiagRequest:
    payload: bytes                 # service id + parameters, e.g. b"\x01\x0c" or b"\x22\xf1\x90"
    tx_id: int | None = None       # None = OBD functional broadcast (0x7DF or 0x18DB33F1)
    rx_id: int | None = None       # None = any responder (functional) / physical_response_id(tx_id)
    extended: bool | None = None   # None = adapter/protocol default (what the auto-detect found)
    bus: int = 0
    timeout: float = 1.0           # seconds to wait for the first/each response
    expect_multiple: bool = True   # functional: keep collecting from several ECUs until the window closes
    # ISO-TP extended / mixed addressing: one address byte in front of every frame (BMW 6F1, Toyota 750). None = normal.
    address_ext: int | None = None


def ext_reply_id(tx_id: int, address_ext: int) -> int:
    """Default answer id with an address byte: BMW's tester id 6F1 hears module 12 on 612, everybody else keeps +8."""
    return 0x600 | address_ext if tx_id == TESTER_ID_EXT else tx_id + 8


def ext_reply_byte(tx_id: int, address_ext: int) -> int:
    """First data byte of the answer: the tester's own address (F1) on the 6F1 network, else the module's byte comes back."""
    return tx_id & 0xFF if tx_id == TESTER_ID_EXT else address_ext


@dataclass(slots=True)
class DiagResponse:
    rx_id: int | None   # CAN id of the responder; None when the adapter cannot tell
    payload: bytes      # reassembled ISO-TP payload: positive SID (0x41, 0x62, ...) or 0x7F SID NRC
    ts: float = field(default_factory=time.time)

    @property
    def negative(self) -> bool:
        return len(self.payload) >= 3 and self.payload[0] == 0x7F

    @property
    def nrc(self) -> int | None:
        return self.payload[2] if self.negative else None


class ConnState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


# ---- errors -------------------------------------------------------------------------------
class AdapterError(Exception):
    """Base class. `str(e)` must be a short Dutch sentence the UI can show as-is."""


class NotConnected(AdapterError):
    pass


class AdapterTimeout(AdapterError):
    pass


class StillPending(AdapterTimeout):
    """A module asked for patience (0x78) and never came back; everybody else had all that time to answer and did not."""


class NoData(AdapterError):
    """The vehicle did not answer (ELM 'NO DATA', ISO-TP timeout with zero responses)."""


class BusError(AdapterError):
    """Bus problem: 'CAN ERROR', 'BUS BUSY', bus-off, wrong bitrate, no ACK."""


class Unsupported(AdapterError):
    """The adapter cannot do this (e.g. raw send on an ELM327 clone)."""


class Busy(AdapterError):
    pass


class Blocked(AdapterError):
    """Refused by AutoCAN's own safety policy (write/send disabled in settings)."""
