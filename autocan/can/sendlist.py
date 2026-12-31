"""The send list: several messages, each sent once, every N ms, N times, or as an answer to another message.

A row: {id, label, bus, can_id, extended, data (hex), mode, every_ms, count, delay_ms, on: {bus, id, extended}, mods, dbc}.
mode: once | every | count | on. mods are applied in order for every message, counters before checksums:
  {kind: "counter", byte, low, bits, step}                     a number that goes up in (part of) one byte and wraps
  {kind: "checksum", byte, algo, from, to, init, xorout}       xor | sum | crc8_j1850 | crc8_autosar over bytes from..to, never itself
dbc: {db, message, signals: {name: value}}: the data then comes from cantools (dbcsend.encode), again at every start.
"""
from __future__ import annotations

import asyncio
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..core.adapter import Adapter
from ..core.model import CanFrame
from ..i18n import t as _t
from ..session.errors import BadRequest, NotFound
from .sending import CAR_GAP_S, Pace, Run, Sender
from .store import JsonFile

MODES = ("once", "every", "count", "on")
MIN_EVERY_MS, MAX_EVERY_MS = 10, 600_000
MAX_COUNT = 100_000
MAX_ROWS = 64
MAX_ACTIVE = 32
MAX_LISTS = 100
MAX_RUN_S = 3600.0             # a forgotten repeat stops by itself
MIN_ANSWER_GAP_S = 0.01        # an answer to a fast message: never more than 100 a second
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


# ---- checksums ------------------------------------------------------------------------------------
def _crc_table(poly: int) -> list[int]:
    out = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ poly) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        out.append(c)
    return out


_J1850, _AUTOSAR = _crc_table(0x1D), _crc_table(0x2F)


def _crc8(table: list[int], data: bytes, init: int, xorout: int) -> int:
    c = init
    for b in data:
        c = table[c ^ b]
    return c ^ xorout


def _xor(data: bytes, init: int, xorout: int) -> int:
    for b in data:
        init ^= b
    return init ^ xorout


# algo -> (function(data, init, xorout), init, xorout)
CHECKSUMS = {
    "xor": (_xor, 0x00, 0x00),
    "sum": (lambda d, i, x: ((i + sum(d)) & 0xFF) ^ x, 0x00, 0x00),
    "crc8_j1850": (lambda d, i, x: _crc8(_J1850, d, i, x), 0xFF, 0xFF),        # CRC-8/SAE-J1850
    "crc8_autosar": (lambda d, i, x: _crc8(_AUTOSAR, d, i, x), 0xFF, 0xFF),    # CRC-8/AUTOSAR (poly 0x2F)
}


def _num(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise BadRequest(_t("{what} moet een getal van {lo} tot {hi} zijn.", what=what, lo=lo, hi=hi))
    return v


@dataclass(slots=True)
class Row:
    id: str
    label: str
    bus: int
    arb: int
    ext: bool
    data: bytes
    mode: str = "once"
    every_ms: int = 100
    count: int = 1
    delay_ms: int = 0
    on: tuple[int, int, bool] | None = None
    mods: list[dict] = field(default_factory=list)
    dbc: dict | None = None

    def payload(self, n: int) -> bytes:
        """The data of message number n (0 = the first): counters continue from the value in the data, checksums come last."""
        d = bytearray(self.data)
        for m in self.mods:
            if m["kind"] == "counter":
                low, mask = m["low"], (1 << m["bits"]) - 1
                old = d[m["byte"]]
                val = (((old >> low) & mask) + n * m["step"]) & mask
                d[m["byte"]] = old & ~(mask << low) & 0xFF | val << low
        for m in self.mods:
            if m["kind"] == "checksum":
                fn = CHECKSUMS[m["algo"]][0]
                span = bytes(b for i, b in enumerate(d) if m["from"] <= i <= m["to"] and i != m["byte"])
                d[m["byte"]] = fn(span, m["init"], m["xorout"])
        return bytes(d)

    def to_json(self) -> dict:
        return {"id": self.id, "label": self.label, "bus": self.bus, "can_id": self.arb, "extended": self.ext, "data": self.data.hex(),
                "mode": self.mode, "every_ms": self.every_ms, "count": self.count, "delay_ms": self.delay_ms,
                "on": {"bus": self.on[0], "id": self.on[1], "extended": self.on[2]} if self.on else None,
                "mods": self.mods, "dbc": self.dbc}


def _mods(raw: Any, size: int) -> list[dict]:
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > 8:
        raise BadRequest(_t("Hoogstens 8 tellers en checksums per bericht."))
    last = max(0, size - 1)
    out = []
    for m in raw:
        kind = m.get("kind") if isinstance(m, dict) else None
        if size == 0:
            raise BadRequest(_t("Een teller of checksum heeft minstens één byte data nodig."))
        if kind == "counter":
            low = _num(m.get("low", 0), _t("Laagste bit"), 0, 7)
            out.append({"kind": kind, "byte": _num(m.get("byte"), _t("Byte van de teller"), 0, last), "low": low,
                        "bits": _num(m.get("bits", 8 - low), _t("Aantal bits"), 1, 8 - low), "step": _num(m.get("step", 1), _t("Stap"), 1, 255)})
        elif kind == "checksum":
            algo = m.get("algo")
            if algo not in CHECKSUMS:
                raise BadRequest(_t("Kies een van de bekende checksums."))
            _fn, init, xorout = CHECKSUMS[algo]
            lo = _num(m.get("from", 0), _t("Eerste byte van de checksum"), 0, last)
            hi = _num(m.get("to", last), _t("Laatste byte van de checksum"), lo, last)
            out.append({"kind": kind, "byte": _num(m.get("byte"), _t("Byte van de checksum"), 0, last), "algo": algo, "from": lo, "to": hi,
                        "init": _num(m.get("init", init), _t("Beginwaarde"), 0, 255), "xorout": _num(m.get("xorout", xorout), _t("Eind-XOR"), 0, 255)})
        else:
            raise BadRequest(_t("Onbekende bewerking op een byte."))
    return out


def parse_row(raw: Any, encode: Any = None) -> Row:
    """`encode(dbc) -> (arb, ext, data)` fills in the data of a row made from a DBC; None (saving a list) keeps the stored hex."""
    if not isinstance(raw, dict):
        raise BadRequest(_t("Verwacht een bericht."))
    ident = raw.get("id")
    if not isinstance(ident, str) or not _ID.match(ident):
        raise BadRequest(_t("Een bericht in de lijst heeft een geldig nummer nodig."))
    label = raw.get("label") or ""
    if not isinstance(label, str) or len(label) > 80:
        raise BadRequest(_t("De naam van een bericht is hoogstens 80 tekens."))
    ext = raw.get("extended", False)
    if not isinstance(ext, bool):
        raise BadRequest(_t("extended moet true of false zijn."))
    top = 0x1FFFFFFF if ext else 0x7FF
    arb = raw.get("can_id")
    if isinstance(arb, bool) or not isinstance(arb, int) or not 0 <= arb <= top:
        raise BadRequest(_t("Het ID moet tussen 0 en {top} liggen (hex).", top=format(top, "X")))
    text = raw.get("data") or ""
    if not isinstance(text, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){0,64}", text):
        raise BadRequest(_t("Data moet hex zijn, bv. 02 10 03 of 021003."))
    data = bytes.fromhex(text)
    dbc = raw.get("dbc")
    if dbc is not None:
        if not isinstance(dbc, dict) or not isinstance(dbc.get("db"), str) or not isinstance(dbc.get("message"), str) \
                or not isinstance(dbc.get("signals"), dict) or len(dbc["signals"]) > 600:
            raise BadRequest(_t("Het bericht uit het DBC-bestand is onvolledig."))
        dbc = {k: dbc[k] for k in ("db", "message", "signals")}
        if encode is not None:
            arb, ext, data = encode(dbc)
    if len(data) > 8 and len(data) not in (12, 16, 20, 24, 32, 48, 64):
        raise BadRequest(_t("Een CAN FD-bericht heeft 12, 16, 20, 24, 32, 48 of 64 bytes."))
    mode = raw.get("mode", "once")
    if mode not in MODES:
        raise BadRequest(_t("Kies hoe vaak het bericht verstuurd wordt."))
    on = None
    if mode == "on":
        o = raw.get("on")
        if not isinstance(o, dict):
            raise BadRequest(_t("Kies op welk bericht dit het antwoord is."))
        oext = o.get("extended") is True
        on = (_num(o.get("bus", 0), _t("Bus"), 0, 15), _num(o.get("id"), _t("ID van het bericht waarop je wacht"), 0, 0x1FFFFFFF if oext else 0x7FF), oext)
    return Row(id=ident, label=label.strip(), bus=_num(raw.get("bus", 0), _t("Bus"), 0, 15), arb=arb, ext=ext, data=data, mode=mode,
               every_ms=_num(raw.get("every_ms", 100), _t("Tijd tussen twee berichten (ms)"), MIN_EVERY_MS, MAX_EVERY_MS),
               count=_num(raw.get("count", 1), _t("Aantal keer"), 1, MAX_COUNT),
               delay_ms=_num(raw.get("delay_ms", 0), _t("Wachttijd (ms)"), 0, 10_000), on=on, mods=_mods(raw.get("mods"), len(data)), dbc=dbc)


class SendLists:
    """Saved lists on disk: <home>/can/sendlists.json."""

    def __init__(self, path):
        self._file = JsonFile(path, "sendlists")

    def list(self) -> list[dict]:
        return [x for x in self._file.items() if isinstance(x.get("name"), str) and isinstance(x.get("rows"), list)]

    def save(self, body: dict) -> list[dict]:
        name, rows = body.get("name"), body.get("rows")
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            raise BadRequest(_t("Geef de lijst een naam (hoogstens 60 tekens)."))
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise BadRequest(_t("Een lijst heeft 1 tot {n} berichten.", n=MAX_ROWS))
        clean = [parse_row(r).to_json() for r in rows]
        name = name.strip()
        rest = [x for x in self.list() if x["name"] != name]
        if len(rest) >= MAX_LISTS:
            raise BadRequest(_t("Er zijn al {n} bewaarde lijsten. Verwijder er eerst een.", n=MAX_LISTS))
        self._file.write(sorted([*rest, {"name": name, "saved": round(time.time()), "rows": clean}], key=lambda x: x["name"].lower()))
        return self.list()

    def delete(self, name: str) -> list[dict]:
        rest = [x for x in self.list() if x["name"] != name]
        if len(rest) == len(self.list()):
            raise NotFound(_t("Deze lijst bestaat niet."))
        self._file.write(rest)
        return rest


class RowRuns:
    """The rows of the send list that run now (and how the finished ones ended)."""

    def __init__(self, sender: Sender, observers: list):
        self.sender = sender
        self._observers = observers           # of the monitor: a row that answers a message listens there
        self.runs: dict[str, Run] = {}
        self._wait: dict[tuple[int, int, bool], list[asyncio.Event]] = {}

    def active(self) -> list[Run]:
        return [r for r in self.runs.values() if r.active]

    def start(self, row: Row) -> Run:
        ad = self.sender.ready()
        old = self.runs.get(row.id)
        if old is not None and old.active:
            raise BadRequest(_t("Dit bericht loopt al. Stop het eerst."))
        if len(self.active()) >= MAX_ACTIVE:
            raise BadRequest(_t("Er lopen al {n} berichten. Stop er eerst een.", n=MAX_ACTIVE))
        if row.mode == "on" and not self.sender.session.monitor_running:
            raise BadRequest(_t("Start eerst de monitor: AutoCAN moet meelezen om op een bericht te kunnen antwoorden."))
        slowest = math.ceil(CAR_GAP_S * 1000)
        if row.mode in ("every", "count") and row.every_ms < slowest and not self.sender.simulation() \
                and not (row.mode == "count" and row.count == 1):
            raise BadRequest(_t("Op een echte auto gaan er hoogstens 2 losse berichten per seconde weg: kies minstens {ms} ms.", ms=slowest))
        run = Run(row.id, "bericht", {"once": 1, "count": row.count}.get(row.mode))
        if len(self.runs) > 4 * MAX_ROWS:
            self.runs = {k: r for k, r in self.runs.items() if r.active}
        self.runs[row.id] = run
        run.launch(ad, lambda r: self._answer(r, row, ad) if row.mode == "on" else self._repeat(r, row, ad))
        return run

    async def _one(self, run: Run, row: Row, ad: Adapter) -> None:
        data = row.payload(run.sent)
        await self.sender.send(ad, row.arb, row.ext, row.bus, data)
        run.note(data)

    def _check_age(self, run: Run) -> bool:
        if time.time() - run.started < MAX_RUN_S:
            return True
        run.finish("stopped", _t("Na een uur stopt een herhaald bericht vanzelf. Start het opnieuw als je het nog nodig hebt."))
        return False

    async def _repeat(self, run: Run, row: Row, ad: Adapter) -> None:
        pace = Pace()
        while run.active:
            await self._one(run, row, ad)
            if run.total is not None and run.sent >= run.total:
                return
            if not self._check_age(run):
                return
            await pace.wait(row.every_ms / 1000, strict=not self.sender.simulation())

    async def _answer(self, run: Run, row: Row, ad: Adapter) -> None:
        seen: asyncio.Event = asyncio.Event()
        key = row.on
        assert key is not None
        listeners = self._wait.setdefault(key, [])
        listeners.append(seen)
        if len(self._wait) == 1 and self.on_frame not in self._observers:
            self._observers.append(self.on_frame)
        try:
            while run.active and self._check_age(run):
                try:
                    await asyncio.wait_for(seen.wait(), 5.0)
                except asyncio.TimeoutError:
                    continue
                seen.clear()                   # messages that come while we wait or send count as one
                await asyncio.sleep(row.delay_ms / 1000)
                await self._one(run, row, ad)
                await asyncio.sleep(MIN_ANSWER_GAP_S if self.sender.simulation() else CAR_GAP_S)
        finally:
            listeners.remove(seen)
            if not listeners:
                self._wait.pop(key, None)
            if not self._wait and self.on_frame in self._observers:
                self._observers.remove(self.on_frame)

    def on_frame(self, f: CanFrame) -> None:
        """Monitor observer, only there while a row waits for a message. Our own frames never trigger an answer."""
        if f.rx and not f.error:
            for seen in self._wait.get((f.bus, f.arb_id, f.extended), ()):
                seen.set()

    async def stop(self, ident: str) -> Run:
        run = self.runs.get(ident)
        if run is None:
            raise NotFound(_t("Dit bericht loopt niet."))
        await run.stop()
        return run

    async def stop_all(self, why: str | None = None) -> None:
        await asyncio.gather(*(r.stop(why) for r in self.active()))
