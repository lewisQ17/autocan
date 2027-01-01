"""Passive reading of diagnostic conversations: ISO-TP (ISO 15765-2) reassembly and UDS / OBD names. Nothing is sent.

Addressing, taken per frame: normal (11-bit 0x600-0x7FF, 29-bit 0x..DA.. / 0x..DB..), extended (first data byte is the target
address: id 0x6F1 and answers to it, or ids the user marks), mixed (29-bit 0x..CE.. / 0x..CD.., first data byte is the address
extension). On ids outside the standard diagnosis ranges only messages with a known service id are shown.
Trucks (J1939), boats (NMEA 2000) and machines (CANopen) have their own conversations: v9/buses/talks.py recognises them and they land in
the same list, with `proto` set.
"""
from __future__ import annotations

from collections import deque

from ..core.model import CanFrame, physical_response_id
from ..i18n import get_lang, t as _t
from ..kb import uds_info
from ..v9.buses import talks as others

MAX_PAYLOAD = 65536
MAX_OPEN = 256
GAP = 2.0               # s between two parts of one message
ANSWER = 5.0            # s an answer may take
SHOWN_BYTES = 4096
KWP = {0x1A, 0x20, 0x21, 0x30, 0x3B}


def obd_name(mode: int) -> str:
    return {1: _t("Actuele waarden (OBD)"), 2: _t("Momentopname bij een fout (OBD)"), 3: _t("Opgeslagen foutcodes (OBD)"),
            4: _t("Foutcodes wissen (OBD)"), 5: _t("Lambdasondetest (OBD)"), 6: _t("Testresultaten (OBD)"),
            7: _t("Voorlopige foutcodes (OBD)"), 8: _t("Test aansturen (OBD)"), 9: _t("Voertuiginfo (OBD)"),
            10: _t("Permanente foutcodes (OBD)")}[mode]


def is_diag(arb_id: int, extended: bool) -> bool:
    """Can this id be part of a conversation, of a car or of another kind of bus?"""
    return _car(arb_id, extended) or others.wanted(arb_id, extended)


def _car(arb_id: int, extended: bool) -> bool:
    if extended:
        return (arb_id >> 16) & 0xFF in (0xDA, 0xDB, 0xCE, 0xCD)
    return 0x600 <= arb_id <= 0x7FF


def _standard(arb_id: int, extended: bool) -> bool:
    return _car(arb_id, extended) if extended else 0x7DF <= arb_id <= 0x7EF


def _known(sid: int) -> bool:
    base = sid - 0x40 if 0x40 <= sid <= 0x7E or sid >= 0xC0 else sid
    return sid == 0x7F or base in uds_info.SERVICES or 1 <= base <= 10 or base in KWP


def describe(data: bytes) -> tuple[str, str, int, str]:
    """(direction, service name, service id asked about, detail) of a diagnostic message."""
    sid = data[0]
    if sid == 0x7F and len(data) >= 3:
        asked = data[1]
        reason = uds_info.nrc_name(data[2]) if get_lang() != "nl" else uds_info.nrc_text(data[2])
        return "neg", _service(asked), asked, f"{reason} (0x{data[2]:02X})"
    response = 0x40 <= sid <= 0x7F or sid >= 0xC0
    asked = sid - 0x40 if response else sid
    rest = data[1:]
    detail = ""
    if asked == 0x22 and len(rest) >= 2:
        did = int.from_bytes(rest[:2], "big")
        known = uds_info.did(did)
        name = known.name_en if known and get_lang() != "nl" else uds_info.did_name(did)
        detail = f"0x{did:04X} {name}"
    elif asked == 0x10 and rest:
        detail = uds_info.session_name(rest[0] & 0x7F)
    elif asked in (1, 2, 9) and rest:
        detail = f"PID 0x{rest[0]:02X}"
    elif asked in (0x2E, 0x2F) and len(rest) >= 2:
        detail = f"0x{int.from_bytes(rest[:2], 'big'):04X}"
    elif asked in (0x11, 0x19, 0x27, 0x28, 0x31, 0x3E, 0x85) and rest:
        detail = _t("subfunctie 0x{v}", v=f"{rest[0]:02X}")
    return "res" if response else "req", _service(asked), asked, detail


def _service(sid: int) -> str:
    if 1 <= sid <= 10:
        return obd_name(sid)
    if get_lang() != "nl" and sid in uds_info.SERVICES:
        return uds_info.SERVICES[sid][1]                   # the ISO 14229 name
    return uds_info.service_name(sid)


def localized(msg: dict) -> dict:
    """A stored message with its names in the language of the person asking."""
    data = bytes.fromhex(msg["data"])
    if msg.get("proto"):
        service, detail = others.describe(msg, data)
        return {**msg, "service": service, "detail": detail}
    _direction, service, _sid, detail = describe(data)
    return {**msg, "service": service, "detail": detail}


class Talks:
    def __init__(self, keep: int = 1000, extra: set[int] | None = None, mode: str = "normal"):
        self.messages: deque[dict] = deque(maxlen=keep)
        self.seq = 0
        self.errors = 0
        self.extra = extra or set()             # ids the user points at
        self.mode = mode                        # addressing of those ids: "normal" or "extended"
        self._open: dict[tuple, list] = {}      # key -> [length, buffer, next number, time of the last part, start time]
        self._asked: list[tuple[dict, int]] = []
        self.others = others.BusTalks()

    def on_frame(self, f: CanFrame) -> None:
        if not f.error and (is_diag(f.arb_id, f.extended) or f.arb_id in self.extra):
            self.feed(f.bus, f.arb_id, f.extended, f.data, f.ts)

    def feed(self, bus: int, arb_id: int, extended: bool, data: bytes, ts: float) -> None:
        if not data:
            return
        if arb_id not in self.extra and others.wanted(arb_id, extended):
            event = self.others.feed(bus, arb_id, extended, data, ts)
            if event is not None:
                self._other(bus, arb_id, extended, event)
            if event is not None or self.others.consumed(bus, arb_id, extended) or not _car(arb_id, extended):
                return
        if arb_id in self.extra:
            offset = 1 if self.mode == "extended" else 0
        elif extended:
            offset = 1 if (arb_id >> 16) & 0xFF in (0xCE, 0xCD) else 0
        else:
            offset = 1 if 0x600 <= arb_id <= 0x6FF and (arb_id == 0x6F1 or data[0] == 0xF1) else 0
        part = data[offset:]
        if not part:
            return
        addr = data[0] if offset else None
        key = (bus, arb_id, extended, addr)
        kind, low = part[0] >> 4, part[0] & 0x0F
        if kind == 0:                                              # single frame
            self._open.pop(key, None)
            if low == 0 and len(data) > 8 and len(part) > 1:       # CAN FD: the length is in the next byte
                length, body = part[1], part[2:]
            else:
                length, body = low, part[1:]
            if 1 <= length <= len(body):
                self._done(key, bytes(body[:length]), ts, ts)
        elif kind == 1 and len(part) >= 2:                         # first frame
            length, body = (low << 8) | part[1], part[2:]
            if length == 0 and len(part) >= 6:
                length, body = int.from_bytes(part[2:6], "big"), part[6:]
            if len(data) >= 8 and len(body) < length <= MAX_PAYLOAD:
                if len(self._open) >= MAX_OPEN:
                    self._open.clear()
                self._open[key] = [length, bytearray(body), 1, ts, ts]
        elif kind == 2:                                            # consecutive frame
            s = self._open.get(key)
            if s is None:
                return
            if low != s[2] & 0x0F or ts - s[3] > GAP:
                del self._open[key]
                self.errors += 1
                return
            s[1] += part[1:]
            s[2] += 1
            s[3] = ts
            if len(s[1]) >= s[0]:
                del self._open[key]
                self._done(key, bytes(s[1][:s[0]]), s[4], ts)

    def _other(self, bus: int, arb_id: int, extended: bool, e: dict) -> None:
        self.seq += 1
        if e["key"] is not None:
            self.others.sent(e, self.seq)
        self.messages.append({"seq": self.seq, "t": round(e["t"], 4), "bus": bus, "id": arb_id, "x": extended, "addr": e["addr"], "to": e["to"],
                              "dir": e["dir"], "sid": None, "proto": e["proto"], "what": e["what"], "service": "", "detail": "",
                              "len": len(e["data"]), "data": e["data"][:SHOWN_BYTES].hex(), "reply_to": e["reply_to"], "ms": e["ms"]})

    def _done(self, key: tuple, payload: bytes, start: float, end: float) -> None:
        bus, arb_id, extended, addr = key
        if not _standard(arb_id, extended) and arb_id not in self.extra and not _known(payload[0]):
            return
        direction, service, sid, detail = describe(payload)
        self.seq += 1
        msg = {"seq": self.seq, "t": round(start, 4), "bus": bus, "id": arb_id, "x": extended, "addr": addr, "dir": direction,
               "sid": sid, "service": service, "detail": detail, "len": len(payload), "data": payload[:SHOWN_BYTES].hex(),
               "reply_to": None, "ms": None}
        self.messages.append(msg)
        self._asked = [(m, when) for m, when in self._asked if end - when <= ANSWER]
        if direction == "req":
            self._asked.append((msg, end))
            del self._asked[:-64]
            return
        found = next((i for i in range(len(self._asked) - 1, -1, -1)
                      if self._asked[i][0]["sid"] == sid and self._pair(self._asked[i][0], msg)), None)
        if found is None:
            return
        asked, when = self._asked[found]
        msg["reply_to"] = asked["seq"]
        msg["ms"] = round((start - when) * 1000, 1)
        waiting = direction == "neg" and len(payload) > 2 and payload[2] == 0x78
        functional = asked["id"] == 0x7DF or (asked["x"] and (asked["id"] >> 16) & 0xFF == 0xDB)
        if not waiting and not functional:
            del self._asked[found]

    def _pair(self, q: dict, a: dict) -> bool:
        if q["bus"] != a["bus"] or q["x"] != a["x"]:
            return False
        if q["addr"] is not None and a["addr"] is not None and not q["x"]:      # extended addressing: 0x600 + address
            return a["addr"] == q["id"] & 0xFF and a["id"] & 0xFF == q["addr"]
        if q["x"]:
            if (q["id"] >> 16) & 0xFF in (0xDB, 0xCD):
                return a["id"] & 0xFF != q["id"] & 0xFF and (a["id"] >> 8) & 0xFF == q["id"] & 0xFF
            return a["id"] == physical_response_id(q["id"], True)
        if q["id"] == 0x7DF:
            return 0x7E8 <= a["id"] <= 0x7EF
        if 0x7E0 <= q["id"] <= 0x7E7:
            return a["id"] == q["id"] + 8
        return a["id"] != q["id"]                                              # manufacturer pairs differ per make
