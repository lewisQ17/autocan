"""J1939 (heavy vehicles): read what is on the bus, and ask/clear fault codes through the normal sending guard.

Sources: identifier layout, PGN 59904 request and the transport protocol (BAM, RTS/CTS) as summarised on
https://www.csselectronics.com/pages/j1939-explained-simple-intro-tutorial (SAE J1939-21); the DM1 layout (lamp byte, then
SPN 19 bits + FMI 5 bits + conversion bit + occurrence count, SAE J1939-73) on
https://www.csselectronics.com/pages/j1939-dm1-diagnostic-trouble-codes . The SPN/PGN table below is the public J1939-71
subset used in those tutorials and common open DBC demos. A value of all ones ("not available") or 0xFE.. ("error") is
left out. An SPN outside the table is shown as its number.
"""
from __future__ import annotations

import time
from typing import Any, Callable

PGN_REQUEST = 0xEA00
PGN_TP_CM = 0xEC00
PGN_TP_DT = 0xEB00
PGN_CLAIM = 0xEE00
PGN_DM1, PGN_DM2, PGN_DM3, PGN_DM11 = 0xFECA, 0xFECB, 0xFECC, 0xFED3
PGN_VIN = 0xFEEC
CM_RTS, CM_CTS, CM_EOM, CM_BAM, CM_ABORT = 16, 17, 19, 32, 255
TOOL_ADDRESS = 0xF9            # off-board diagnostic tool #1
GLOBAL = 0xFF

# spn: (pgn, first byte (0-based), length, factor, offset, unit, label_nl)
SPNS: dict[int, tuple[int, int, int, float, float, str, str]] = {
    190: (0xF004, 3, 2, 0.125, 0, "rpm", "Toerental"),
    513: (0xF004, 2, 1, 1, -125, "%", "Werkelijk motorkoppel"),
    91: (0xF003, 1, 1, 0.4, 0, "%", "Stand gaspedaal"),
    84: (0xFEF1, 1, 2, 1 / 256, 0, "km/h", "Snelheid (wielen)"),
    110: (0xFEEE, 0, 1, 1, -40, "°C", "Koelvloeistoftemperatuur"),
    175: (0xFEEE, 2, 2, 0.03125, -273, "°C", "Olietemperatuur"),
    100: (0xFEEF, 3, 1, 4, 0, "kPa", "Oliedruk"),
    183: (0xFEF2, 0, 2, 0.05, 0, "L/h", "Brandstofverbruik"),
    96: (0xFEFC, 1, 1, 0.4, 0, "%", "Brandstofniveau"),
    247: (0xFEE5, 0, 4, 0.05, 0, "h", "Draaiuren motor"),
    168: (0xFEF7, 4, 2, 0.05, 0, "V", "Accuspanning"),
    171: (0xFEF5, 3, 2, 0.03125, -273, "°C", "Buitentemperatuur"),
    917: (0xFEC1, 0, 4, 0.005, 0, "km", "Kilometerstand"),
}
_BY_PGN: dict[int, list[int]] = {}
for _spn, _d in SPNS.items():
    _BY_PGN.setdefault(_d[0], []).append(_spn)
LAMPS = (("mil", 6, "Motorstoringslampje"), ("stop", 4, "Rood stoplampje"), ("warning", 2, "Oranje waarschuwingslampje"),
         ("protect", 0, "Motorbeveiligingslampje"))


def split_id(can_id: int) -> tuple[int, int, int, int]:
    """(priority, PGN, source, destination). PF < 240 = addressed: the PS byte is the destination."""
    prio, dp = (can_id >> 26) & 7, (can_id >> 24) & 3
    pf, ps, sa = (can_id >> 16) & 0xFF, (can_id >> 8) & 0xFF, can_id & 0xFF
    if pf < 240:
        return prio, (dp << 16) | (pf << 8), sa, ps
    return prio, (dp << 16) | (pf << 8) | ps, sa, GLOBAL


def make_id(pgn: int, sa: int, da: int = GLOBAL, prio: int = 6) -> int:
    if (pgn >> 8) & 0xFF < 240:
        pgn = (pgn & ~0xFF) | da
    return (prio << 26) | (pgn << 8) | sa


def decode_spns(pgn: int, data: bytes) -> list[dict]:
    out = []
    for spn in _BY_PGN.get(pgn, ()):
        _, at, n, k, off, unit, label = SPNS[spn]
        raw = data[at:at + n]
        if len(raw) < n or raw[-1] >= 0xFE:
            continue
        out.append({"spn": spn, "label_nl": label, "value": round(int.from_bytes(raw, "little") * k + off, 3), "unit": unit})
    return out


def decode_dm(data: bytes) -> dict:
    """DM1/DM2: lamps and faults. SPN conversion method bit set = old layout, the SPN is then not decoded."""
    if len(data) < 2:
        return {"lamps": [], "dtcs": []}
    lamps = [{"key": key, "label_nl": label, "state": {0: "uit", 1: "aan", 3: None}.get((data[0] >> shift) & 3)}
             for key, shift, label in LAMPS]
    dtcs = []
    for i in range(2, len(data) - 3, 4):
        b0, b1, b2, b3 = data[i:i + 4]
        spn = b0 | (b1 << 8) | ((b2 >> 5) << 16)
        fmi, cm, oc = b2 & 0x1F, b3 >> 7, b3 & 0x7F
        if (spn == 0 and fmi == 0) or (spn == 0x7FFFF and fmi == 31):
            continue
        known = SPNS.get(spn)
        dtcs.append({"spn": None if cm else spn, "fmi": fmi, "count": None if oc == 127 else oc,
                     "raw": data[i:i + 4].hex(" ").upper(), "label_nl": known[6] if known and not cm else None})
    return {"lamps": [x for x in lamps if x["state"] == "aan"], "dtcs": dtcs}


class Reassembler:
    """BAM and RTS/CTS transfers seen on the bus, per (source, destination)."""

    def __init__(self) -> None:
        self.open: dict[tuple[int, int], dict] = {}

    def feed(self, pgn: int, sa: int, da: int, data: bytes) -> tuple[int, bytes] | None:
        if len(data) != 8:
            return None
        if pgn == PGN_TP_CM:
            size, packets = data[1] | (data[2] << 8), data[3]
            if data[0] in (CM_BAM, CM_RTS) and 9 <= size <= 1785 and packets == (size + 6) // 7:
                if len(self.open) >= 64:
                    self.open.clear()
                self.open[(sa, da)] = {"pgn": int.from_bytes(data[5:8], "little"), "size": size, "buf": {}, "n": packets}
            elif data[0] == CM_ABORT:
                self.open.pop((sa, da), None)
            return None
        if pgn == PGN_TP_DT:
            s = self.open.get((sa, da))
            if s is None or not 1 <= data[0] <= s["n"]:
                return None
            s["buf"][data[0]] = data[1:]
            if len(s["buf"]) == s["n"]:
                del self.open[(sa, da)]
                return s["pgn"], b"".join(s["buf"][i] for i in range(1, s["n"] + 1))[:s["size"]]
        return None


class Listener:
    """Fed with every monitored frame (session.agg.observers). `send` is only used when we ourselves asked something: it
    answers a request-to-send addressed to us with clear-to-send and end-of-message."""

    def __init__(self, send: Callable[[int, bytes], None] | None = None, clock: Callable[[], float] = time.time):
        self.send, self.clock = send, clock
        self.reset()

    def reset(self) -> None:
        self.tp = Reassembler()
        self.values: dict[tuple[int, int], dict] = {}
        self.dm: dict[tuple[int, int], dict] = {}
        self.nodes: dict[int, dict] = {}
        self.vin: str | None = None
        self.seen = 0
        self.active_until = 0.0           # after our own request: answer RTS for us until then

    def on_frame(self, f: Any) -> None:
        if not f.extended or f.error or not f.rx:
            return
        _, pgn, sa, da = split_id(f.arb_id)
        if pgn in (PGN_TP_CM, PGN_TP_DT):
            ours = da == TOOL_ADDRESS and self.send is not None and self.clock() < self.active_until
            done = self.tp.feed(pgn, sa, da, f.data)
            if ours and len(f.data) == 8 and pgn == PGN_TP_CM and f.data[0] == CM_RTS:
                self.send(make_id(PGN_TP_CM, TOOL_ADDRESS, sa, 7),
                          bytes([CM_CTS, f.data[3], 1, 0xFF, 0xFF]) + f.data[5:8])
            if done:
                if ours:
                    size = len(done[1])
                    self.send(make_id(PGN_TP_CM, TOOL_ADDRESS, sa, 7),
                              bytes([CM_EOM, size & 0xFF, size >> 8, (size + 6) // 7, 0xFF]) + done[0].to_bytes(3, "little"))
                self.on_message(done[0], sa, done[1])
            return
        self.on_message(pgn, sa, f.data)

    def on_message(self, pgn: int, sa: int, data: bytes) -> None:
        known = pgn in _BY_PGN
        if known:
            for v in decode_spns(pgn, data):
                self.values[(sa, v["spn"])] = {**v, "sa": sa, "t": self.clock()}
        elif pgn in (PGN_DM1, PGN_DM2):
            self.dm[(sa, pgn)] = {**decode_dm(data), "sa": sa, "kind": "DM1" if pgn == PGN_DM1 else "DM2", "t": self.clock()}
        elif pgn == PGN_CLAIM and len(data) == 8:
            self.nodes[sa] = {"sa": sa, "name": data.hex().upper()}
        elif pgn == PGN_VIN:
            vin = data.split(b"*")[0].decode("ascii", "ignore").strip()
            self.vin = vin if vin.isalnum() else self.vin
        else:
            return
        self.seen += 1
        self.nodes.setdefault(sa, {"sa": sa, "name": None})

    def status(self) -> dict:
        return {"seen": self.seen, "vin": self.vin, "nodes": sorted(self.nodes.values(), key=lambda n: n["sa"]),
                "values": sorted(self.values.values(), key=lambda v: (v["sa"], v["spn"])),
                "faults": sorted(self.dm.values(), key=lambda d: (d["sa"], d["kind"])), "address": TOOL_ADDRESS}
