"""The conversations of trucks (J1939), boats (NMEA 2000) and machines (CANopen), for the same list as the diagnosis of a car
(analyse/talks.py). Listening only. Every kind stays silent until the traffic itself proves it: a complete transfer, a known message of
the right length, or a CANopen heartbeat. What repeats is shown once until it changes (boats: at most once a second).
"""
from __future__ import annotations

from typing import Any

from ...i18n import t as _t
from ...obdx import j1939
from . import canopen, described, n2k

ANSWER = 5.0
MAX_KEPT = 4096
_SINGLE = {j1939.PGN_REQUEST, j1939.PGN_ACK, j1939.PGN_CLAIM, j1939.PGN_DM1, j1939.PGN_DM2, j1939.PGN_DM3, j1939.PGN_DM11, j1939.PGN_DM4,
           j1939.PGN_DM5, j1939.PGN_COMPONENT, j1939.PGN_SOFTWARE, j1939.PGN_ECU}
_BYTE2 = {pgn >> 8 for pgn in _SINGLE} | {j1939.PGN_TP_CM >> 8, j1939.PGN_TP_DT >> 8}
MARINE = 4                                                          # industry group in the 64-bit name of a node


def wanted(arb_id: int, extended: bool) -> bool:
    """O(1): can this id be part of such a conversation?"""
    if not extended:
        return canopen.Watch.wanted(arb_id)
    return (not arb_id >> 24 & 3 and arb_id >> 16 & 0xFF in _BYTE2) or n2k.maybe(arb_id, True)


class BusTalks:
    def __init__(self) -> None:
        self.tp: dict[int, j1939.Reassembler] = {}
        self.fast = n2k.FastPackets()
        self.open: dict[int, canopen.Watch] = {}
        self.boats: dict[int, set[int]] = {}                        # bus -> the known boat messages seen on it
        self.last: dict[tuple, tuple[bytes, float]] = {}
        self.asked: dict[tuple, tuple[int, float]] = {}             # what was asked -> (number of the message, when)

    def feed(self, bus: int, arb_id: int, extended: bool, data: bytes, ts: float) -> dict | None:
        """An event for the list, or None. `consumed(...)` tells whether the frame can still be a car diagnosis."""
        if not extended:
            watch = self.open.get(bus) or self.open.setdefault(bus, canopen.Watch())
            got = watch.feed(arb_id, data)
            if got is None:
                return None
            what, node, body, direction = got
            return self._event("canopen", what, node, body, direction, ts, ("sdo", bus, node))
        if n2k.maybe(arb_id, True):
            return self._boat(bus, arb_id, data, ts)
        _, pgn, sa, da = j1939.split_id(arb_id)
        if pgn in (j1939.PGN_TP_CM, j1939.PGN_TP_DT):
            done = (self.tp.get(bus) or self.tp.setdefault(bus, j1939.Reassembler())).feed(pgn, sa, da, data)
            return self._truck(bus, done[0], sa, da, done[1], ts) if done else None
        if pgn in _SINGLE and (len(data) == 8 or pgn == j1939.PGN_REQUEST and len(data) in (3, 8)):
            return self._truck(bus, pgn, sa, da, data, ts)
        return None

    def consumed(self, bus: int, arb_id: int, extended: bool) -> bool:
        if extended:
            return wanted(arb_id, True)
        watch = self.open.get(bus)
        return bool(watch and watch.sure and canopen.Watch.wanted(arb_id))

    def _event(self, proto: str, what: Any, node: int, data: bytes, direction: str, ts: float, key: tuple, to: int | None = None) -> dict:
        reply = ms = None
        if direction in ("res", "neg") and key in self.asked:
            asked, when = self.asked.pop(key)
            if 0 <= ts - when <= ANSWER:
                reply, ms = asked, round((ts - when) * 1000, 1)
        return {"proto": proto, "what": what, "addr": node, "to": to, "dir": direction, "data": bytes(data), "t": ts, "reply_to": reply, "ms": ms,
                "key": key if direction == "req" else None}

    def sent(self, event: dict, seq: int) -> None:
        """The list gave this question a number: an answer can point back at it."""
        if len(self.asked) > 256:
            self.asked.clear()
        self.asked[event["key"]] = (seq, event["t"])

    def _fresh(self, key: tuple, data: bytes, ts: float, every: float | None = None) -> bool:
        old = self.last.get(key)
        if old and (old[0] == data or (every is not None and 0 <= ts - old[1] < every)):
            return False
        if len(self.last) >= MAX_KEPT:
            self.last.clear()
        self.last[key] = (data, ts)
        return True

    def _truck(self, bus: int, pgn: int, sa: int, da: int, data: bytes, ts: float) -> dict | None:
        if pgn == j1939.PGN_CLAIM and len(data) == 8 and data[7] >> 4 & 7 == MARINE:
            self.boats.setdefault(bus, set()).update((-1, -2, -3))
        if pgn == j1939.PGN_REQUEST:
            return self._event("j1939", pgn, sa, data[:3], "req", ts, ("pgn", bus, int.from_bytes(data[:3], "little")), da)
        asked = ("pgn", bus, int.from_bytes(data[5:8], "little") if pgn == j1939.PGN_ACK else pgn)
        if asked not in self.asked and not self._fresh((bus, sa, da, pgn), data, ts):
            return None
        direction = ("neg" if data[0] in (1, 2, 3) else "res") if pgn == j1939.PGN_ACK else "res" if asked in self.asked else "msg"
        return self._event("j1939", pgn, sa, data, direction, ts, asked, da)

    def _boat(self, bus: int, arb_id: int, data: bytes, ts: float) -> dict | None:
        pgn, known = n2k.pgn_of(arb_id), self.boats.setdefault(bus, set())
        p = n2k.entry(pgn)
        if p is None:
            return None
        whole = self.fast.feed((bus, arb_id), data, ts) if p["fast"] else data if len(data) == 8 else None
        if whole is None:
            return None
        if len(known) < 3:
            known.add(pgn)
        sa = arb_id & 0xFF
        if not p["fast"] or len(known) < 3 or not self._fresh((bus, sa, pgn), whole, ts, 1.0):
            return None                                             # single frames are values, they are in the table
        return self._event("n2k", pgn, sa, whole, "msg", ts, ("pgn", bus, pgn), j1939.GLOBAL)

    def is_boat(self, bus: int | None = None) -> bool:
        return any(len(v) >= 3 for k, v in self.boats.items() if bus is None or k == bus)


def _addresses(sa: int, da: int | None) -> str:
    if da is None or da == j1939.GLOBAL:
        return _t("van {a} aan iedereen", a=f"{sa:02X}")
    return _t("van {a} aan {b}", a=f"{sa:02X}", b=f"{da:02X}")


def _truck_text(pgn: int, data: bytes) -> tuple[str, str]:
    names = {**{k: _t(v) for k, v in j1939.PGN_NL.items()}}
    title = names.get(pgn)
    manager = described.manager()
    found = manager.decode(pgn << 8, True, data) if manager is not None and not title else None
    title = title or (found[0] if found else _t("Bericht {n}", n=pgn))
    if pgn == j1939.PGN_ACK:
        verdict = {0: _t("aanvaard"), 1: _t("geweigerd"), 2: _t("geen toegang"), 3: _t("nu niet mogelijk")}.get(data[0], "?")
        asked = int.from_bytes(data[5:8], "little")
        return title, f"{names.get(asked) or asked}: {verdict}"
    if pgn in (j1939.PGN_DM1, j1939.PGN_DM2):
        faults = [f"SPN {d['spn']} FMI {d['fmi']}" if d["spn"] is not None else d["raw"] for d in j1939.decode_dm(data)["dtcs"]]
        return title, ", ".join(faults[:12]) + (" …" if len(faults) > 12 else "") if faults else _t("geen storingen")
    if pgn == j1939.PGN_VIN:
        return title, data.split(b"*")[0].decode("ascii", "ignore").strip()
    if pgn in (j1939.PGN_COMPONENT, j1939.PGN_SOFTWARE, j1939.PGN_ECU):
        return title, ", ".join(r["value"] for r in j1939.decode_ident(pgn, data))
    return title, _signals(found[1]) if found else ""


def _signals(rows: list[dict]) -> str:
    shown = [f"{s['name']}: {s['text']}" for s in rows if s["value"] is not None]
    return ", ".join(shown[:24]) + (" …" if len(shown) > 24 else "")


def describe(msg: dict, data: bytes) -> tuple[str, str]:
    """(name, explanation) in the language of the person asking."""
    if msg["proto"] == "canopen":
        return canopen.describe(msg["what"], msg["addr"], data, canopen.any_objects(described.manager()))
    way = _addresses(msg["addr"], msg["to"])
    if msg["proto"] == "n2k":
        name, rows = n2k.decode(msg["what"], data) or (_t("Bericht {n}", n=msg["what"]), [])
        text, unsure = _signals(rows), (n2k.entry(msg["what"]) or {}).get("unsure")
        text = f"{text} ({_t('beschrijving onvolledig')})" if unsure else text
    elif msg["what"] == j1939.PGN_REQUEST:
        pgn = int.from_bytes(data[:3], "little")
        name, text = _t(j1939.PGN_NL[pgn]) if pgn in j1939.PGN_NL else _t("Bericht {n}", n=pgn), ""
    else:
        name, text = _truck_text(msg["what"], data)
    return name, f"{way}. {text}".rstrip(". ")
