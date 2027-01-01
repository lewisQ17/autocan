"""J1708/J1587: the serial network of trucks and buses from before about 2005. Reading only, from a log file or an RS-485 adapter.

Frame (Kvaser "Introduction to SAE J1587" and the J1708 page): at most 21 bytes, 9600 baud, first the sender (MID), then parameters (PID),
last a check byte that makes the sum zero. PID 0-127 has 1 data byte, 128-191 has 2, 192-253 starts with its length, 254 is the maker's own,
255 means "the next number is 256 higher". Scales of the values: the engine maker's own manual as listed in engine-simulator (MIT,
Trinity-Inference-Systems, 70a289a529), just like the layout of the fault list (PID 194) and of split messages (PID 192). The names are our
own words. A PID outside the table is shown as its number; the SAE tables are not used.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from typing import Any, Callable

from ...i18n import t as _t
from ...obdx.j1939 import FMI_NL, spn_name
from ...session.errors import BadRequest

log = logging.getLogger("autocan.buses.j1708")

MAX_FRAME, MAX_LINES, KEEP = 21, 500_000, 400
PSI, GAL = 6.894757, 3.785412
_F = (5 / 9, -32 * 5 / 9)                       # Fahrenheit -> Celsius
# pid: (factor, offset, signed, unit, name), already in metric units
PIDS: dict[int, tuple[float, float, bool, str, str]] = {
    84: (0.5 * 1.609344, 0, False, "km/h", "Snelheid"), 91: (0.4, 0, False, "%", "Stand gaspedaal"), 92: (0.5, 0, False, "%", "Motorbelasting"),
    100: (0.5 * PSI, 0, False, "kPa", "Oliedruk"), 102: (0.125 * PSI, 0, False, "kPa", "Turbodruk"), 105: (*_F, False, "°C", "Inlaatluchttemperatuur"),
    108: (0.0625 * PSI, 0, False, "kPa", "Luchtdruk buiten"), 110: (*_F, False, "°C", "Koelvloeistoftemperatuur"),
    168: (0.05, 0, False, "V", "Accu"), 171: (0.25 * _F[0], _F[1], True, "°C", "Buitentemperatuur"),
    172: (0.25 * _F[0], _F[1], True, "°C", "Inlaatluchttemperatuur"), 174: (0.25 * _F[0], _F[1], True, "°C", "Brandstoftemperatuur"),
    175: (0.25 * _F[0], _F[1], True, "°C", "Olietemperatuur"), 183: (GAL / 64, 0, False, "L/h", "Brandstofverbruik"),
    190: (0.25, 0, False, "rpm", "Toerental"), 247: (0.05, 0, False, "h", "Draaiuren motor"), 250: (0.125 * GAL, 0, False, "L", "Totaal verbruikte brandstof"),
}
MIDS = {128: "Motor", 130: "Versnellingsbak", 136: "Remmen (ABS)", 140: "Instrumenten", 144: "Voertuigcomputer", 146: "Klimaat cabine", 150: "Vering",
        166: "Banden", 177: "Roetfilter", 181: "Communicatie", 216: "Verlichting", 232: "Airbag", 249: "Carrosserie"}
_VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")


def valid(frame: bytes) -> bool:
    return 3 <= len(frame) and sum(frame) & 0xFF == 0


def parameters(body: bytes) -> list[tuple[int, bytes]]:
    """(PID, data) pairs of what stands between sender and check byte; ValueError when the lengths do not fit."""
    out, at, page = [], 0, 0
    while at < len(body):
        pid = body[at]
        at += 1
        if pid == 255:
            page += 256
            continue
        if pid < 128:
            n = 1
        elif pid < 192:
            n = 2
        elif pid == 254:
            n = len(body) - at
        else:
            if at >= len(body):
                raise ValueError("lengte")
            n = body[at]
            at += 1
        if at + n > len(body):
            raise ValueError("lengte")
        out.append((pid + page, body[at:at + n]))
        at += n
    return out


def split(buf: bytes, last: bool = False) -> tuple[list[bytes], bytes]:
    """Messages out of a stream without gaps: the sum must be zero AND the parameters must fit exactly. (messages, what is left);
    `last` = nothing more comes for now, so what does not fit is thrown away."""
    out, at = [], 0
    while at < len(buf):
        found = None
        if buf[at] >= 128:
            for n in range(3, min(MAX_FRAME, len(buf) - at) + 1):
                part = buf[at:at + n]
                if valid(part):
                    try:
                        parameters(part[1:-1])
                    except ValueError:
                        continue
                    found = part
                    break
        if found:
            out.append(found)
            at += len(found)
        elif len(buf) - at < MAX_FRAME and not last:
            break                                  # may still grow
        else:
            at += 1
    return out, buf[at:]


class Network:
    """Everything the modules said: last value per (sender, PID), faults, and the last raw messages."""

    def __init__(self) -> None:
        self.values: dict[tuple[int, int], dict] = {}
        self.faults: dict[int, list[dict]] = {}
        self.raw: deque[dict] = deque(maxlen=KEEP)
        self.parts: dict[tuple[int, int], dict] = {}
        self.vin: str | None = None
        self.count = self.bad = 0
        self._lock = threading.Lock()              # fed from the thread of the serial port, read by the screen

    def feed(self, frame: bytes, ts: float, checked: bool = True) -> None:
        with self._lock:
            self._feed(frame, ts, checked)

    def _feed(self, frame: bytes, ts: float, checked: bool) -> None:
        if checked and not valid(frame) or len(frame) < 2:
            self.bad += 1
            return
        mid, body = frame[0], frame[1:-1] if checked else frame[1:]
        self.count += 1
        self.raw.append({"t": ts, "mid": mid, "d": frame.hex()})
        if mid < 128:                              # older systems have their own content: only the raw bytes
            return
        try:
            for pid, data in parameters(body):
                self._parameter(mid, pid, data, ts)
        except ValueError:
            self.bad += 1

    def _parameter(self, mid: int, pid: int, data: bytes, ts: float) -> None:
        if pid == 192 and len(data) >= 3:          # one parameter in several messages: PID, number of this part / of the last, (total), data
            key, part, last = (mid, data[0]), data[1] >> 4, data[1] & 15
            if part == 0:
                self.parts[key] = {"total": data[2], "buf": data[3:], "next": 1}
            elif (p := self.parts.get(key)) and p["next"] == part:
                p["buf"] += data[2:]
                p["next"] += 1
                if part == last:
                    del self.parts[key]
                    self._parameter(mid, data[0], p["buf"][:p["total"]], ts)
            else:
                self.parts.pop(key, None)
            return
        if pid == 194:
            self.faults[mid] = decode_faults(data)
            return
        row = {"mid": mid, "pid": pid, "t": ts, "label_nl": None, "value": None, "unit": "", "text": data.hex(" ").upper()}
        if pid in PIDS:
            factor, offset, signed, unit, label = PIDS[pid]
            row |= {"label_nl": label, "value": round(int.from_bytes(data, "little", signed=signed) * factor + offset, 2), "unit": unit}
        elif len(data) > 3 and all(32 <= c < 127 for c in data):
            row["text"] = data.decode("ascii").strip()
            if _VIN.fullmatch(row["text"]):
                self.vin, row["label_nl"] = row["text"], "Chassisnummer"
        else:
            row["label_nl"] = spn_name(pid) if pid < 256 else None
        self.values[(mid, pid)] = row

    def status(self) -> dict:
        with self._lock:
            return self._status()

    def _status(self) -> dict:
        return {"count": self.count, "bad": self.bad, "vin": self.vin, "raw": list(self.raw)[-40:],
                "modules": [{"mid": mid, "name_nl": MIDS.get(mid), "values": [v for k, v in sorted(self.values.items()) if k[0] == mid],
                             "faults": self.faults.get(mid)} for mid in sorted({k[0] for k in self.values} | set(self.faults))]}


def decode_faults(data: bytes) -> list[dict]:
    """PID 194: number, then FMI (bits 0-3), 4 = a part (SID) instead of a value (PID), 5 = ordinary code, 6 = not active, 7 = a count follows."""
    out, at = [], 0
    while at + 1 < len(data):
        ident, flags = data[at], data[at + 1]
        at += 2
        count = None
        if flags & 0x80:
            count = data[at] if at < len(data) else None
            at += 1
        kind = "SID" if flags & 0x10 else "PID"
        name = None if kind == "SID" else PIDS[ident][4] if ident in PIDS else spn_name(ident)
        out.append({"id": ident if flags & 0x20 else ident + 256, "kind": kind, "fmi": flags & 15, "fmi_nl": FMI_NL.get(flags & 15),
                    "label_nl": name if flags & 0x20 else None, "active": not flags & 0x40, "count": count})
    return out


_STAMP = re.compile(r"^\s*\(?(\d+(?:\.\d+)?)\)?[\s,;]")
_HEX = re.compile(r"(?<![0-9A-Za-z_.])(?:0x)?([0-9A-Fa-f]{2})(?![0-9A-Za-z_.])")


def read_log(data: bytes) -> dict:
    """A text log: one message per line as hex bytes, with or without a time in front and a check byte at the end."""
    from .described import text_of
    frames: list[tuple[float, bytes]] = []
    for n, line in enumerate(text_of(data).splitlines()):
        if n >= MAX_LINES:
            break
        line = line.split(";")[0] if line.count(";") == 1 else line
        stamp = _STAMP.match(line) if "." in line[:24] else None
        rest = line[stamp.end():] if stamp else line
        glued = re.search(r"(?<![0-9A-Za-z_])((?:[0-9A-Fa-f]{2}){3,64})(?![0-9A-Za-z_])", rest)
        raw = bytes.fromhex(glued[1]) if glued else bytes(int(x, 16) for x in _HEX.findall(rest))
        if 2 <= len(raw) <= 64:
            frames.append((float(stamp[1]) if stamp else float(len(frames)), raw))
    if not frames:
        raise BadRequest(_t("In dit bestand staan geen berichten als hexadecimale bytes."))
    checked = sum(valid(f) for _ts, f in frames) * 2 >= len(frames)
    net = Network()
    for ts, frame in frames:
        net.feed(frame, ts, checked)
    return {**net.status(), "checked": checked}


class Reader:
    """An RS-485 adapter on a serial port, read in a thread. Nothing is ever written to the port."""

    def __init__(self, port: str, open_port: Callable[[], Any] | None = None):
        self.port, self.net, self.error = port, Network(), None
        self._open = open_port or self._serial
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="j1708", daemon=True)

    def _serial(self) -> Any:
        import serial
        return serial.Serial(port=self.port, baudrate=9600, bytesize=8, parity="N", stopbits=1, timeout=0.02)

    def start(self) -> None:
        try:
            self._dev = self._open()
        except Exception as e:  # noqa: BLE001 - pyserial raises OSError, ValueError and its own types
            log.info("J1708-poort %s: %s", self.port, e)
            raise BadRequest(_t("De poort {port} kan niet geopend worden.", port=self.port)) from e
        self._thread.start()

    def _run(self) -> None:
        buf = b""
        try:
            while not self._stop.is_set():
                got = self._dev.read(256)
                buf += got
                now = time.time()
                frames, buf = split(buf, last=not got)
                for f in frames:
                    self.net.feed(f, now)
        except Exception as e:  # noqa: BLE001 - the plug was pulled
            log.info("J1708 gestopt: %s", e)
            self.error = "De verbinding met de poort is verbroken."
        finally:
            try:
                self._dev.close()
            except Exception:  # noqa: BLE001
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(2)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()
