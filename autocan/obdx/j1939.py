"""J1939 (heavy vehicles): read what is on the bus, and ask/clear fault codes through the normal sending guard.

Sources: identifier layout, PGN 59904 request and the transport protocol (BAM, RTS/CTS) as summarised on
https://www.csselectronics.com/pages/j1939-explained-simple-intro-tutorial (SAE J1939-21); the DM1 layout (lamp byte, then
SPN 19 bits + FMI 5 bits + conversion bit + occurrence count, SAE J1939-73) on
https://www.csselectronics.com/pages/j1939-dm1-diagnostic-trouble-codes . The SPN/PGN table below is the public J1939-71
subset used in those tutorials and common open DBC demos, and the groups an engine maker prints in its own application manual (the
byte positions as listed in Trinity-Inference-Systems/engine-simulator, MIT, 70a289a529). The layout of DM4 follows CSU-RP1210 (MIT), of
DM5 the reader of the Equipment and Tool Institute (iumpr, MIT, 31d8443bd1); the failure modes in our own words after AgIsoStack (MIT).
The SAE tables themselves are not used. A value of all ones ("not available") or 0xFE.. ("error") is left out. An SPN outside the table
is shown as its number.
"""
from __future__ import annotations

import time
from typing import Any, Callable

PGN_REQUEST = 0xEA00
PGN_TP_CM = 0xEC00
PGN_TP_DT = 0xEB00
PGN_CLAIM = 0xEE00
PGN_ACK = 0xE800
PGN_DM1, PGN_DM2, PGN_DM3, PGN_DM11 = 0xFECA, 0xFECB, 0xFECC, 0xFED3
PGN_DM4, PGN_DM5 = 0xFECD, 0xFECE
PGN_VIN, PGN_COMPONENT, PGN_SOFTWARE, PGN_ECU = 0xFEEC, 0xFEEB, 0xFEDA, 0xFDC5
CM_RTS, CM_CTS, CM_EOM, CM_BAM, CM_ABORT = 16, 17, 19, 32, 255
TOOL_ADDRESS = 0xF9            # off-board diagnostic tool #1
SECOND_ADDRESS = 0xFA          # off-board diagnostic tool #2, when somebody else already is #1
NO_ADDRESS = 0xFE              # "I could not get an address"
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
    168: (0xFEF7, 4, 2, 0.05, 0, "V", "Accu"),
    171: (0xFEF5, 3, 2, 0.03125, -273, "°C", "Buitentemperatuur"),
    917: (0xFEC1, 0, 4, 0.005, 0, "km", "Kilometerstand"),
    92: (0xF003, 2, 1, 1, 0, "%", "Motorbelasting"),
    174: (0xFEEE, 1, 1, 1, -40, "°C", "Brandstoftemperatuur"),
    94: (0xFEEF, 0, 1, 4, 0, "kPa", "Brandstofdruk"),
    102: (0xFEF6, 1, 1, 2, 0, "kPa", "Turbodruk"),
    105: (0xFEF6, 2, 1, 1, -40, "°C", "Inlaatluchttemperatuur"),
    108: (0xFEF5, 0, 1, 0.5, 0, "kPa", "Luchtdruk buiten"),
    157: (0xFEDB, 2, 2, 1 / 256, 0, "MPa", "Raildruk"),
    250: (0xFEE9, 4, 4, 0.5, 0, "L", "Totaal verbruikte brandstof"),
}
# names only, for a fault list (the place in a message is not in a source we may use)
SPN_NAMES: dict[int, str] = {
    27: "Stand EGR-klep", 51: "Stand gasklep", 80: "Ruitensproeiervloeistof", 81: "Druk voor de roetfilter", 97: "Water in de brandstof",
    98: "Oliepeil", 101: "Carterdruk", 103: "Toerental turbo", 106: "Inlaatluchtdruk", 107: "Drukval luchtfilter", 109: "Koelvloeistofdruk",
    111: "Koelvloeistofpeil", 131: "Tegendruk uitlaat", 153: "Carterdruk", 172: "Inlaatluchttemperatuur", 173: "Uitlaatgastemperatuur",
}
FMI_NL = {
    0: "waarde veel te hoog", 1: "waarde veel te laag", 2: "waarde wisselt of klopt niet", 3: "spanning te hoog of kortsluiting met plus",
    4: "spanning te laag of kortsluiting met massa", 5: "stroom te laag of draad onderbroken", 6: "stroom te hoog of kortsluiting met massa",
    7: "mechanisch deel reageert niet goed", 8: "frequentie of puls klopt niet", 9: "gegevens komen niet op tijd", 10: "waarde verandert te snel",
    11: "oorzaak niet gekend", 12: "onderdeel of module defect", 13: "moet afgesteld worden", 14: "kijk in de instructies van de fabrikant",
    15: "waarde iets te hoog", 16: "waarde te hoog", 17: "waarde iets te laag", 18: "waarde te laag", 19: "fout in gegevens van een andere module",
    31: "de gemelde toestand is er",
}
PGN_NL = {
    PGN_CLAIM: "Adres opgeëist", PGN_ACK: "Bevestiging", PGN_DM1: "Actieve storingen (DM1)", PGN_DM2: "Oude storingen (DM2)",
    PGN_DM3: "Oude storingen wissen (DM3)", PGN_DM11: "Actieve storingen wissen (DM11)", PGN_DM4: "Momentopname bij een storing (DM4)",
    PGN_DM5: "Stand van de uitstoottests (DM5)", PGN_VIN: "Chassisnummer", PGN_COMPONENT: "Merk en serienummer", PGN_SOFTWARE: "Softwareversie",
    PGN_ECU: "Gegevens van de module", 0xF004: "Motor 1 (EEC1)", 0xF003: "Motor 2 (EEC2)", 0xFEF1: "Rijgegevens (CCVS)",
    0xFEEE: "Motortemperaturen", 0xFEEF: "Motordrukken en peilen", 0xFEF2: "Brandstofverbruik", 0xFEE5: "Draaiuren", 0xFEF7: "Stroomvoorziening",
    0xFEF5: "Omgeving", 0xFEF6: "Inlaat en uitlaat", 0xFEC1: "Kilometerstand", 0xFEE9: "Totaal verbruikte brandstof",
}
_BY_PGN: dict[int, list[int]] = {}
for _spn, _d in SPNS.items():
    _BY_PGN.setdefault(_d[0], []).append(_spn)
LAMPS = (("mil", 6, "Motorlampje"), ("stop", 4, "Rood stoplampje"), ("warning", 2, "Oranje waarschuwingslampje"),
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
        dtcs.append({"spn": None if cm else spn, "fmi": fmi, "fmi_nl": FMI_NL.get(fmi), "count": None if oc == 127 else oc,
                     "raw": data[i:i + 4].hex(" ").upper(), "label_nl": spn_name(spn) if not cm else None})
    return {"lamps": [x for x in lamps if x["state"] == "aan"], "dtcs": dtcs}


def spn_name(spn: int) -> str | None:
    return SPNS[spn][6] if spn in SPNS else SPN_NAMES.get(spn)


# the fixed part of a DM4 record, after the fault itself: spn, first byte, length, factor, offset
_FROZEN = ((102, 5, 1, 2, 0), (190, 6, 2, 0.125, 0), (92, 8, 1, 1, 0), (110, 9, 1, 1, -40), (84, 10, 2, 1 / 256, 0))


def decode_dm4(data: bytes) -> list[dict]:
    """Freeze frames: per fault what the engine measured when it was stored. Bytes the maker added are kept as they are."""
    out, at = [], 0
    while at < len(data) and data[at] not in (0, 0xFF):
        body = data[at + 1:at + 1 + data[at]]
        at += 1 + data[at]
        fault = decode_dm(b"\0\0" + body[:4])["dtcs"]
        if len(body) < 5 or not fault:
            break
        values = []
        for spn, start, n, factor, offset in _FROZEN:
            raw = body[start:start + n]
            if len(raw) == n and raw[-1] < 0xFE:
                values.append({"spn": spn, "label_nl": spn_name(spn), "value": round(int.from_bytes(raw, "little") * factor + offset, 3),
                               "unit": SPNS[spn][5]})
        out.append({"dtc": fault[0], "values": values, "rest": body[12:].hex(" ").upper()})
    return out


# DM5: (byte, mask, name). The first three tests run all the time: "supported" is the mask, "not finished" the same bit four higher.
_TESTS = ((3, 0x01, "Overslagen"), (3, 0x02, "Brandstofsysteem"), (3, 0x04, "Onderdelen"), (4, 0x01, "Katalysator"), (4, 0x02, "Verwarmde katalysator"),
          (4, 0x04, "Brandstofdampen"), (4, 0x08, "Secundaire lucht"), (4, 0x10, "Koudemiddel airco"), (4, 0x20, "Uitlaatgassensor"),
          (4, 0x40, "Verwarming uitlaatgassensor"), (4, 0x80, "EGR en kleptiming"), (5, 0x01, "Koudestarthulp"), (5, 0x02, "Turbodruk"),
          (5, 0x04, "Roetfilter"), (5, 0x08, "NOx-katalysator"), (5, 0x10, "NMHC-katalysator"))


def decode_dm5(data: bytes) -> dict | None:
    if len(data) < 8:
        return None
    count = lambda b: None if b >= 0xFE else b                                # noqa: E731
    obd = data[2] not in (0x00, 0x05, 0xFF) and data[2] < 0xFB                # 5 = "not meant to have on-board tests"
    tests = [{"label_nl": name, "done": not (data[at] >> 4 if at == 3 else data[at + 2]) & mask}
             for at, mask, name in _TESTS if obd and data[at] & mask]
    return {"active": count(data[0]), "previous": count(data[1]), "obd": obd, "tests": tests}


def _fields(data: bytes) -> list[str]:
    """Text parts that end with a star; filling bytes are not text."""
    parts = data.rstrip(b"\xff\0").split(b"*")
    return ["".join(chr(c) for c in p if 32 <= c < 127).strip() for p in parts]


def decode_ident(pgn: int, data: bytes) -> list[dict]:
    """The answer to an identification question as [{label_nl, value}]; an empty part is left out."""
    if pgn == PGN_SOFTWARE:
        rows = [("Software", x) for x in _fields(data[1:])]                    # first byte = how many parts follow
    elif pgn == PGN_COMPONENT:
        rows = list(zip(("Merk", "Model", "Serienummer", "Toestelnummer"), _fields(data)))
    else:
        rows = list(zip(("Onderdeelnummer", "Serienummer van de module", "Plaats", "Soort", "Fabrikant"), _fields(data)))
    return [{"label_nl": label, "value": v} for label, v in rows if v]


def tool_name(identity: int) -> bytes:
    """Our 64-bit NAME: function 129 (off-board diagnostic tool), no maker number because AutoCAN has none, no automatic other address."""
    return ((identity & 0x1FFFFF) | 129 << 40).to_bytes(8, "little")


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
        self.name = tool_name(int(clock() * 1000))
        self.address = TOOL_ADDRESS
        self.taken = False                # somebody with more right than us claimed our address
        self.reset()

    def reset(self) -> None:
        self.tp = Reassembler()
        self.values: dict[tuple[int, int], dict] = {}
        self.dm: dict[tuple[int, int], dict] = {}
        self.nodes: dict[int, dict] = {}
        self.ident: dict[tuple[int, int], list[dict]] = {}
        self.frozen: dict[int, list[dict]] = {}
        self.tests: dict[int, dict] = {}
        self.vin: str | None = None
        self.seen = 0
        self.active_until = 0.0           # after our own request: answer RTS for us until then

    def on_frame(self, f: Any) -> None:
        if not f.extended or f.error or not f.rx:
            return
        _, pgn, sa, da = split_id(f.arb_id)
        if pgn in (PGN_TP_CM, PGN_TP_DT):
            ours = da == self.address and self._asking()
            done = self.tp.feed(pgn, sa, da, f.data)
            if ours and len(f.data) == 8 and pgn == PGN_TP_CM and f.data[0] == CM_RTS:
                self.send(make_id(PGN_TP_CM, self.address, sa, 7),
                          bytes([CM_CTS, f.data[3], 1, 0xFF, 0xFF]) + f.data[5:8])
            if done:
                if ours:
                    size = len(done[1])
                    self.send(make_id(PGN_TP_CM, self.address, sa, 7),
                              bytes([CM_EOM, size & 0xFF, size >> 8, (size + 6) // 7, 0xFF]) + done[0].to_bytes(3, "little"))
                self.on_message(done[0], sa, done[1])
            return
        if pgn == PGN_REQUEST and f.data[:3] == PGN_CLAIM.to_bytes(3, "little") and da in (self.address, GLOBAL) and self._asking():
            self.claim()
        self.on_message(pgn, sa, f.data)

    def _asking(self) -> bool:
        return self.send is not None and self.clock() < self.active_until

    def claim(self) -> None:
        self.send(make_id(PGN_CLAIM, self.address), self.name)

    def _claimed(self, sa: int, data: bytes) -> None:
        """Two with the same address: the lowest NAME keeps it, the other one leaves."""
        if sa != self.address or data == self.name or not self._asking():
            return
        if int.from_bytes(data, "little") < int.from_bytes(self.name, "little"):
            self.taken = True
        elif not self.taken:
            self.claim()

    def on_message(self, pgn: int, sa: int, data: bytes) -> None:
        known = pgn in _BY_PGN
        if known:
            for v in decode_spns(pgn, data):
                self.values[(sa, v["spn"])] = {**v, "sa": sa, "t": self.clock()}
        elif pgn in (PGN_DM1, PGN_DM2):
            self.dm[(sa, pgn)] = {**decode_dm(data), "sa": sa, "kind": "DM1" if pgn == PGN_DM1 else "DM2", "t": self.clock()}
        elif pgn == PGN_CLAIM and len(data) == 8:
            self._claimed(sa, data)
            if data == self.name:
                return
            self.nodes[sa] = {"sa": sa, "name": data.hex().upper()}
        elif pgn == PGN_VIN:
            vin = data.split(b"*")[0].decode("ascii", "ignore").strip()
            self.vin = vin if vin.isalnum() else self.vin
        elif pgn in (PGN_COMPONENT, PGN_SOFTWARE, PGN_ECU):
            self.ident[(sa, pgn)] = decode_ident(pgn, data)
        elif pgn == PGN_DM4:
            self.frozen[sa] = decode_dm4(data)
        elif pgn == PGN_DM5:
            self.tests[sa] = decode_dm5(data)
        else:
            return
        self.seen += 1
        self.nodes.setdefault(sa, {"sa": sa, "name": None})

    def status(self) -> dict:
        return {"seen": self.seen, "vin": self.vin, "nodes": sorted(self.nodes.values(), key=lambda n: n["sa"]),
                "values": sorted(self.values.values(), key=lambda v: (v["sa"], v["spn"])),
                "faults": sorted(self.dm.values(), key=lambda d: (d["sa"], d["kind"])),
                "ident": [{"sa": sa, "rows": sum((self.ident[k] for k in sorted(self.ident) if k[0] == sa), [])}
                          for sa in sorted({k[0] for k in self.ident})],
                "frozen": [{"sa": sa, "records": rows} for sa, rows in sorted(self.frozen.items())],
                "tests": [{"sa": sa, **t} for sa, t in sorted(self.tests.items()) if t], "address": self.address}
