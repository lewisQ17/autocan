"""CANopen (machines, conversion parts): EDS/DCF files and names for what nodes say. Listening; the only question AutoCAN can send is an
SDO upload (read), and only when the human asks (reader.py).

Ids and layouts: CiA 301 as summarised on https://www.csselectronics.com/pages/canopen-tutorial-simple-intro . EDS/DCF is the plain
INI format of CiA 306. Read: object names and types, and the process data (PDO) a file describes. Not read: CompactPDO lists.
"""
from __future__ import annotations

import configparser
import re
import struct
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest
from .described import Described, message, signal

NMT, SYNC, EMCY, TIME, SDO_ANSWER, SDO_ASK, HEARTBEAT = 0x000, 0x080, 0x080, 0x100, 0x580, 0x600, 0x700
_PDO_IDS = (0x180, 0x280, 0x380, 0x480)
# data type: (bits, signed, float)
TYPES = {1: (1, False, False), 2: (8, True, False), 3: (16, True, False), 4: (32, True, False), 5: (8, False, False), 6: (16, False, False),
         7: (32, False, False), 8: (32, False, True), 0x10: (24, True, False), 0x11: (64, False, True), 0x15: (64, True, False),
         0x16: (24, False, False), 0x1B: (64, False, False)}
TEXT_TYPES = (9, 0x0B)
_SECTION = re.compile(r"^([0-9A-F]{4})(?:sub([0-9A-F]{1,2}))?$", re.I)
_NODE = re.compile(r"\$NODEID", re.I)


def _int(text: str, node: int = 0) -> int:
    """A number, also "$NODEID+0x180"."""
    total = 0
    for part in text.replace(" ", "").split("+"):
        total += node if _NODE.fullmatch(part) else int(part, 16 if part.lower().startswith("0x") else 10)
    return total


def parse_eds(text: str, node: int | None = None) -> Described:
    cp = configparser.ConfigParser(interpolation=None, strict=False, comment_prefixes=(";", "#"), delimiters=("=",), allow_no_value=True)
    try:
        cp.read_string(text)
    except configparser.Error as e:
        raise BadRequest(_t("Dit EDS-bestand is beschadigd.")) from e
    sections = {s.lower(): cp[s] for s in cp.sections()}
    if "deviceinfo" not in sections and "1000" not in sections:
        raise BadRequest(_t("Dit is geen EDS- of DCF-bestand."))
    if node is None:
        try:                                                              # a DCF is the file of one configured node
            node = int(sections["devicecomissioning"]["nodeid"], 0)
        except (KeyError, ValueError, TypeError):
            node = None
    out = Described("canopen", [])
    values: dict[tuple[int, int], str] = {}
    names: dict[int, str] = {}
    for key, sec in sections.items():
        m = _SECTION.match(key)
        if m is None:
            continue
        index, sub = int(m[1], 16), int(m[2], 16) if m[2] else 0
        name = (sec.get("parametername") or "").strip()
        if not m[2]:
            names[index] = name
        value = sec.get("parametervalue") or sec.get("defaultvalue") or ""
        try:
            kind = int(sec.get("datatype") or "0", 0)
        except ValueError:
            kind = 0
        if m[2] or kind:
            values[(index, sub)] = value.strip()
            out.objects[(index, sub)] = (name, kind)
    for (index, sub), (name, kind) in list(out.objects.items()):
        parent = names.get(index, "")
        if sub and parent and parent != name:
            out.objects[(index, sub)] = (f"{parent}: {name}", kind)
    for comm, mapping, label, first in ((0x1800, 0x1A00, "TPDO", 0x180), (0x1400, 0x1600, "RPDO", 0x200)):
        for n in range(512):
            if (comm + n, 1) in values or (mapping + n, 0) in values:
                _pdo(out, values, comm + n, mapping + n, f"{label} {n + 1}", first + 0x100 * n if n < 4 else None, node)
    return out


def _pdo(out: Described, values: dict, comm: int, mapping: int, label: str, default: int | None, node: int | None) -> None:
    try:
        cob = values.get((comm, 1), "")
        relative = bool(_NODE.search(cob)) or (not cob and default is not None)
        raw = _int(cob, node or 0) if cob else (default or 0) + (node or 0)
        count = _int(values.get((mapping, 0)) or "0")
        if raw & 0x80000000 or not raw & 0x1FFFFFFF or not 0 < count <= 64:                  # bit 31: this PDO is switched off
            return
        signals, at, used = [], 0, set()
        for sub in range(1, count + 1):
            entry = _int(values[(mapping, sub)], node or 0)
            index, osub, bits = entry >> 16, entry >> 8 & 0xFF, entry & 0xFF
            if not 1 <= bits or at + bits > 512:
                raise ValueError("lengte")
            if index >= 0x1000 and bits <= 64:                                             # below: a filler, not a value
                name, kind = out.objects.get((index, osub)) or (f"{index:04X}.{osub}", 0)
                name = name if name and name not in used else f"{name} {index:04X}.{osub}".strip()
                used.add(name)
                size, signed, floating = TYPES.get(kind, (bits, False, False))
                signals.append(signal(name, at, bits, signed=signed, floating=floating and size == bits))
            at += bits
        m = message(raw & 0x1FFFFFFF, label, (at + 7) // 8, signals, extended=bool(raw & 0x20000000))
        out.messages.append(m)
        if relative and node is None:
            out.any_node = True
            out.slots.setdefault(raw & 0x7FF, []).append((0, 1, m))                          # fits node 1 to 127 from this id on
    except (ValueError, KeyError, struct.error):
        out.left_out.append(label)


# ---- what nodes say to each other ----------------------------------------------------------------------------------------------------
def objects_nl() -> dict[int, str]:
    return {0x1000: _t("Soort toestel"), 0x1001: _t("Foutregister"), 0x1003: _t("Foutgeschiedenis"), 0x1008: _t("Naam van het toestel"),
            0x1009: _t("Hardwareversie"), 0x100A: _t("Softwareversie"), 0x1017: _t("Tijd tussen levenstekens"), 0x1018: _t("Identiteit")}


def state_text(state: int) -> str:
    return {0: _t("start op"), 4: _t("gestopt"), 5: _t("werkt"), 0x7F: _t("wacht op start")}.get(state, _t("onbekende stand {n}", n=state))


def command_text(cmd: int) -> str:
    return {1: _t("starten"), 2: _t("stoppen"), 0x80: _t("klaarzetten"), 0x81: _t("opnieuw opstarten"), 0x82: _t("verbinding opnieuw opstarten")}.get(
        cmd, _t("onbekende opdracht {n}", n=cmd))


def emergency_text(code: int) -> str:
    exact = {0x8110: _t("berichten verloren"), 0x8120: _t("bus in foutstand"), 0x8130: _t("geen levensteken"), 0x8140: _t("hersteld van bus uit")}
    groups = {0x21: _t("stroom aan de ingang"), 0x22: _t("stroom in het toestel"), 0x23: _t("stroom aan de uitgang"), 0x31: _t("voedingsspanning"),
              0x32: _t("spanning in het toestel"), 0x33: _t("uitgangsspanning"), 0x41: _t("omgevingstemperatuur"), 0x42: _t("temperatuur van het toestel"),
              0x61: _t("interne software"), 0x62: _t("gebruikerssoftware"), 0x63: _t("gegevens"), 0x81: _t("communicatie"), 0x82: _t("protocol")}
    classes = {0: _t("geen fout meer"), 1: _t("algemene fout"), 2: _t("stroom"), 3: _t("spanning"), 4: _t("temperatuur"), 5: _t("hardware"),
               6: _t("software"), 7: _t("extra module"), 8: _t("bewaking"), 9: _t("fout van buiten"), 0xF: _t("eigen fout van de fabrikant")}
    return exact.get(code) or groups.get(code >> 8) or classes.get(code >> 12) or _t("onbekende fout")


def abort_text(code: int) -> str:
    return {0x05040000: _t("het antwoord kwam te laat"), 0x06010000: _t("toegang niet ondersteund"), 0x06010001: _t("dit kan alleen geschreven worden"),
            0x06010002: _t("dit kan alleen gelezen worden"), 0x06020000: _t("dit gegeven bestaat niet"), 0x06090011: _t("dit onderdeel bestaat niet"),
            0x08000000: _t("algemene fout"), 0x08000022: _t("kan niet in deze stand van het toestel")}.get(code, _t("onbekende reden"))


def object_name(index: int, sub: int, objects: dict | None = None) -> str:
    known = (objects or {}).get((index, sub))
    name = known[0] if known and known[0] else objects_nl().get(index, "")
    return f"{index:04X}.{sub:02X} {name}".strip()


def value_text(raw: bytes, kind: int = 0) -> str:
    """A value read from a node. Without a known type: text when it is text, else the whole number and its bytes."""
    if kind in TYPES and len(raw) >= TYPES[kind][0] // 8 and kind != 1:
        bits, signed, floating = TYPES[kind]
        part = raw[:bits // 8]
        return f"{struct.unpack('<f' if bits == 32 else '<d', part)[0]:.6g}" if floating else str(int.from_bytes(part, "little", signed=signed))
    text = raw.rstrip(b"\0")
    if kind == 9 or (len(text) >= 2 and all(32 <= c < 127 for c in text)):
        return text.decode("ascii", errors="replace")
    shown = raw.hex(" ").upper()
    return f"{int.from_bytes(raw, 'little')} (0x{int.from_bytes(raw, 'little'):X})" if 0 < len(raw) <= 8 else shown


def describe(what: str, node: int, data: bytes, objects: dict | None = None) -> tuple[str, str]:
    """(name, explanation) of a message of BusTalks."""
    who = _t("alle toestellen") if node == 0 else _t("toestel {n}", n=node)
    if what == "nmt":
        return _t("Opdracht aan het netwerk"), f"{who}: {command_text(data[0])}"
    if what == "state":
        return _t("Levensteken"), f"{who}: {state_text(data[0] & 0x7F)}"
    if what == "emcy":
        code = int.from_bytes(data[:2], "little")
        return _t("Noodbericht"), f"{who}: {emergency_text(code)} (0x{code:04X})"
    index, sub = int.from_bytes(data[:2], "little"), data[2]
    rest, name = data[3:], object_name(index, sub, objects)
    kind = ((objects or {}).get((index, sub)) or ("", 0))[1]
    if what == "abort":
        code = int.from_bytes(rest[:4], "little")
        return _t("Gegeven lezen of schrijven"), f"{who}, {name}: {abort_text(code)} (0x{code:08X})"
    title = _t("Gegeven schrijven") if what in ("write", "written") else _t("Gegeven lezen")
    return title, f"{who}, {name}" + (f" = {value_text(rest, kind)}" if rest else "")


class Watch:
    """Turns the frames of one CAN bus into events (what, node, data, key, answer?). Quiet until it is sure that this is CANopen:
    a one-byte heartbeat on 701 to 77F does not exist in cars, where those ids carry 8-byte diagnosis."""

    def __init__(self) -> None:
        self.sure = False
        self.states: dict[int, int] = {}
        self.emergencies: dict[int, bytes] = {}
        self.sdo: dict[int, dict] = {}

    @staticmethod
    def wanted(arb_id: int) -> bool:
        return arb_id == NMT or 0x081 <= arb_id <= 0x0FF or 0x580 < arb_id <= 0x67F or 0x700 < arb_id <= 0x77F

    def feed(self, arb_id: int, data: bytes) -> tuple[str, int, bytes, str] | None:
        """(what, node, data, direction) or None. For an SDO the data starts with index (2) and sub (1)."""
        node, n = arb_id & 0x7F, len(data)
        if 0x700 < arb_id <= 0x77F and n == 1 and data[0] & 0x7F in (0, 4, 5, 0x7F):
            self.sure = True
            state = data[0] & 0x7F
            if self.states.get(node) == state:
                return None
            self.states[node] = state
            return "state", node, data, "msg"
        if not self.sure:
            return None
        if arb_id == NMT and n == 2 and data[1] <= 0x7F:
            return "nmt", data[1], data, "msg"
        if 0x081 <= arb_id <= 0x0FF and n == 8 and node in self.states and self.emergencies.get(node) != data:   # cars use these ids too
            self.emergencies[node] = data
            return "emcy", node, data, "msg"
        if n == 8 and SDO_ASK < arb_id <= SDO_ASK + 0x7F:
            return self._ask(node, data)
        if n == 8 and SDO_ANSWER < arb_id <= SDO_ANSWER + 0x7F:
            return self._answer(node, data)
        return None

    def _ask(self, node: int, d: bytes) -> tuple[str, int, bytes, str] | None:
        cmd = d[0] >> 5
        if cmd == 2:
            self.sdo[node] = {"at": d[1:4], "buf": bytearray()}
            return "read", node, d[1:4], "req"
        if cmd == 1:
            short = d[0] & 2
            self.sdo[node] = {"at": d[1:4], "write": True}
            return "write", node, d[1:4] + (d[4:8 - (d[0] >> 2 & 3)] if short and d[0] & 1 else d[4:8] if short else b""), "req"
        if cmd == 4:
            self.sdo.pop(node, None)
            return "abort", node, d[1:8], "neg"
        return None

    def _answer(self, node: int, d: bytes) -> tuple[str, int, bytes, str] | None:
        cmd, s = d[0] >> 5, self.sdo.get(node)
        if cmd == 4:
            self.sdo.pop(node, None)
            return "abort", node, d[1:8], "neg"
        if cmd == 3:
            return "written", node, d[1:4], "res"
        if cmd == 2:
            if d[0] & 2:                                                  # the value fits in this message
                return "value", node, d[1:4] + d[4:8 - (d[0] >> 2 & 3) if d[0] & 1 else 8], "res"
            self.sdo[node] = {"at": d[1:4], "buf": bytearray()}
            return None
        if cmd == 0 and s and "buf" in s:                                 # a part of a longer value
            s["buf"] += d[1:8 - (d[0] >> 1 & 7)]
            if len(s["buf"]) > 65536:
                del self.sdo[node]
            elif d[0] & 1:
                del self.sdo[node]
                return "value", node, s["at"] + bytes(s["buf"]), "res"
        return None


def any_objects(manager: Any) -> dict:
    """The object names of every loaded EDS or DCF."""
    out: dict = {}
    for item in getattr(manager, "others", lambda: [])():
        out.update(item.db.objects)
    return out
