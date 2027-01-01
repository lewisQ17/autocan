"""Measuring inside a control unit over XCP or CCP on CAN: reading only.

Commands that can leave are the ones in XCP_ALLOWED and CCP_ALLOWED: connect, status, upload and the set-up of a measuring list (DAQ).
No download, no programming, no calibration page, no seed and key: a control unit that reports its measuring as locked is refused.
Command numbers and layouts: ASAM XCP/CCP as implemented in scapy and pyxcp (read as references, no code taken).

Two ways to read: a measuring list (the unit sends by itself, in its own rhythm) or asking value by value.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ...core.model import AdapterError, Blocked, NoData, Unsupported
from ...i18n import t as _t
from ...session.errors import BadRequest
from .a2lmeas import A2l, Measurement
from .link import Link

log = logging.getLogger("autocan.buses.measure")

XCP_ALLOWED = frozenset({0xFF, 0xFE, 0xFD, 0xF4, 0xE3, 0xE2, 0xE1, 0xE0, 0xDE, 0xDD, 0xDA, 0xD9, 0xD6, 0xD5, 0xD4, 0xD3})
CCP_ALLOWED = frozenset({0x01, 0x07, 0x0D, 0x0F, 0x14, 0x15, 0x16, 0x17, 0x06})
MAX_ITEMS = 40
DAQ, CAL = 0x04, 0x01                      # bits of XCP; CCP has CAL 1 and DAQ 2
LOCKED = {0x24, 0x25}


def _error(code: int) -> str:
    return {0x10: _t("de module is bezig"), 0x20: _t("dit verzoek kent de module niet"), 0x21: _t("verkeerde opbouw"),
            0x22: _t("waarde buiten bereik"), 0x24: _t("geen toegang"), 0x25: _t("vergrendeld"), 0x30: _t("te weinig geheugen voor deze lijst")}.get(
        code, _t("foutcode {n}", n=f"{code:02X}"))


def _locked() -> Blocked:
    return Blocked(_t("Deze module heeft het meten vergrendeld met een sleutel. AutoCAN berekent of omzeilt die niet, dus hier stopt het."))


class Xcp:
    """One connected unit. `layout` afterwards: [(first byte, measurement)] per list number."""

    def __init__(self, link: Link, station: int = 0):
        self.link = link
        self.big = False
        self.info: dict = {}
        self.layout: dict[int, list[tuple[int, Measurement]]] = {}

    async def _ask(self, *data: int, timeout: float = 1.0) -> bytes:
        if data[0] not in XCP_ALLOWED:
            raise Blocked(_t("AutoCAN leest hier alleen."))
        got = await self.link.ask(bytes(data), lambda d: len(d) > 0 and d[0] >= 0xFE, timeout)
        if got[0] == 0xFE:
            code = got[1] if len(got) > 1 else 0
            raise _locked() if code in LOCKED else Unsupported(_t("De module weigert: {why}.", why=_error(code)))
        return got

    def _word(self, v: int, n: int = 2) -> bytes:
        return v.to_bytes(n, "big" if self.big else "little")

    def _num(self, raw: bytes) -> int:
        return int.from_bytes(raw, "big" if self.big else "little")

    async def connect(self) -> dict:
        d = await self._ask(0xFF, 0x00)
        if len(d) < 8:
            raise Unsupported(_t("Het antwoord van de module is onvolledig."))
        self.big = bool(d[2] & 1)
        if d[2] >> 1 & 3:
            raise Unsupported(_t("Deze module rekent met adressen van meer dan een byte. Dat leest AutoCAN niet."))
        status = await self._ask(0xFD)
        self.info = {"daq": bool(d[1] & DAQ), "locked": bool(status[2] & DAQ), "version": f"{d[6]}", "max_dto": self._num(d[4:6])}
        return self.info

    async def read(self, m: Measurement) -> bytes:
        d = await self._ask(0xF4, m.size, 0, m.extension, *self._word(m.address, 4))
        if len(d) < 1 + m.size:
            raise NoData(_t("Het antwoord van de module is onvolledig."))
        return d[1:1 + m.size]

    async def start(self, items: list[Measurement], event: int) -> None:
        if not self.info["daq"]:
            raise Unsupported(_t("Deze module kent geen meetlijsten. Kies waarde per waarde."))
        if self.info["locked"]:
            raise _locked()
        p = await self._ask(0xDA)
        r = await self._ask(0xD9)
        free, ident, stamp = bool(p[1] & 1), (1, 2, 3, 4)[p[7] >> 6], r[5] & 7 if r[5] & 8 else 0      # a fixed time stamp is always there
        biggest = min(r[2] or 7, 7)
        daq = 0 if free else p[6]
        lists: list[list[Measurement]] = [[]]
        room = 8 - ident - stamp
        for m in items:
            if m.size > biggest:
                raise Unsupported(_t("{name} past niet in een meetlijst. Kies waarde per waarde.", name=m.name))
            if m.size > room:
                lists.append([])
                room = 8 - ident
            lists[-1].append(m)
            room -= m.size
        w = self._word(daq)
        if free:
            await self._ask(0xD6)
            await self._ask(0xD5, 0, *self._word(1))
            await self._ask(0xD4, 0, *w, len(lists))
            for n, odt in enumerate(lists):
                await self._ask(0xD3, 0, *w, n, len(odt))
        else:
            await self._ask(0xE3, 0, *w)
        layout = {}
        for n, odt in enumerate(lists):
            await self._ask(0xE2, 0, *w, n, 0)
            at, layout[n] = ident + (stamp if n == 0 else 0), []
            for m in odt:
                await self._ask(0xE1, 0xFF, m.size, m.extension, *self._word(m.address, 4))
                layout[n].append((at, m))
                at += m.size
        await self._ask(0xE0, 0, *w, *self._word(event), 1, 0)
        first = (await self._ask(0xDE, 2, *w))[1] if ident == 1 else 0         # with absolute numbers the unit says where they start
        self.layout = {first + n: row for n, row in layout.items()}
        await self._ask(0xDD, 1)

    async def stop(self) -> None:
        if self.layout:
            await self._ask(0xDD, 0)
        await self._ask(0xFE)


class Ccp:
    def __init__(self, link: Link, station: int = 0):
        self.link, self.station, self.count = link, station, 0
        self.big = True                     # the numbers in a CCP command are always high byte first
        self.info: dict = {}
        self.layout: dict[int, list[tuple[int, Measurement]]] = {}

    async def _ask(self, cmd: int, *data: int) -> bytes:
        if cmd not in CCP_ALLOWED:
            raise Blocked(_t("AutoCAN leest hier alleen."))
        self.count = ctr = (self.count + 1) & 0xFF
        got = await self.link.ask(bytes([cmd, ctr, *data]).ljust(8, b"\0"), lambda d: len(d) >= 3 and d[0] == 0xFF and d[2] == ctr)
        if got[1]:
            if got[1] in (0x33, 0x35):
                raise _locked()
            raise Unsupported(_t("De module weigert: {why}.", why={0x30: _t("onbekend verzoek"), 0x31: _t("verkeerde opbouw"),
                                                                         0x32: _t("waarde buiten bereik"), 0x10: _t("de module is bezig")}.get(
                got[1], _t("foutcode {n}", n=f"{got[1]:02X}"))))
        return got

    async def connect(self) -> dict:
        await self._ask(0x01, *self.station.to_bytes(2, "little"))
        d = await self._ask(0x17)
        self.info = {"daq": bool(d[5] & 2), "locked": bool(d[6] & 2), "version": "CCP", "max_dto": 8}
        return self.info

    async def read(self, m: Measurement) -> bytes:
        return (await self._ask(0x0F, m.size, m.extension, *m.address.to_bytes(4, "big")))[3:3 + m.size]

    async def start(self, items: list[Measurement], event: int) -> None:
        if not self.info["daq"]:
            raise Unsupported(_t("Deze module kent geen meetlijsten. Kies waarde per waarde."))
        if self.info["locked"]:
            raise _locked()
        d = await self._ask(0x14, 0, 0, *self.link.rx.to_bytes(4, "big"))
        size, first = d[3], d[4]
        lists: list[list[Measurement]] = [[]]
        room = 7
        for m in items:
            if m.size > room:
                lists.append([])
                room = 7
            lists[-1].append(m)
            room -= m.size
        if len(lists) > size:
            raise BadRequest(_t("Zoveel waarden passen niet in de meetlijst. Kies er minder."))
        layout = {}
        for n, odt in enumerate(lists):
            at, layout[first + n] = 1, []
            for e, m in enumerate(odt):
                await self._ask(0x15, 0, n, e)
                await self._ask(0x16, m.size, m.extension, *m.address.to_bytes(4, "big"))
                layout[first + n].append((at, m))
                at += m.size
        await self._ask(0x06, 1, 0, len(lists) - 1, event & 0xFF, 0, 1)
        self.layout = layout

    async def stop(self) -> None:
        if self.layout:
            await self._ask(0x06, 0, 0, 0, 0, 0, 1)
        await self._ask(0x07, 1, 0, *self.station.to_bytes(2, "little"))


class Measuring:
    """What the screen sees: the loaded file, one running measurement, the last values. Values also go to the signal bus as
    `xcp.<name>`, so graphs, tiles, alerts, scripts and the value recorder know them without extra work."""

    def __init__(self, session: Any):
        self.session = session
        self.file: A2l | None = None
        self.file_name = ""
        self.state, self.error = "off", None
        self.values: dict[str, dict] = {}
        self.unit: Xcp | Ccp | None = None
        self.link: Link | None = None
        self.task: asyncio.Task | None = None
        self.mode = ""
        self.frames = 0

    def set_file(self, name: str, parsed: A2l) -> dict:
        if self.state == "on":
            raise BadRequest(_t("Stop eerst de meting."))
        self.file, self.file_name, self.values, self.error = parsed, name, {}, None
        return self.status()

    def status(self) -> dict:
        f = self.file
        return {"state": self.state, "error": self.error, "mode": self.mode, "frames": self.frames, "values": list(self.values.values()),
                "info": self.unit.info if self.unit else None,
                "file": None if f is None else {"name": self.file_name, "count": len(f.items), "protocol": f.protocol, "tx": f.tx, "rx": f.rx,
                                                "extended": f.extended, "station": f.station, "events": f.events[:64], "warnings": f.warnings}}

    def search(self, q: str, limit: int = 60) -> dict:
        q, hits, total = q.strip().lower(), [], 0
        for m in (self.file.items.values() if self.file else ()):
            if q in m.name.lower() or q in m.text.lower():
                total += 1
                if len(hits) < limit:
                    hits.append({"name": m.name, "text": m.text, "unit": m.unit})
        return {"items": hits, "total": total}

    async def start(self, body: dict) -> dict:
        if self.state != "off":
            raise BadRequest(_t("Er loopt al een meting."))
        if self.file is None:
            raise BadRequest(_t("Laad eerst een A2L-bestand."))
        names = body.get("names")
        if not isinstance(names, list) or not 1 <= len(names) <= MAX_ITEMS or any(n not in self.file.items for n in names):
            raise BadRequest(_t("Kies 1 tot {n} meetwaarden.", n=MAX_ITEMS))
        items = [self.file.items[n] for n in dict.fromkeys(names)]
        ext = body.get("extended") is True
        top = 0x1FFFFFFF if ext else 0x7FF
        nums = [body.get(k, d) for k, d in (("tx", None), ("rx", None), ("bus", 0), ("station", 0), ("event", 0))]
        if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in nums) or nums[0] > top or nums[1] > top or max(nums[3:]) > 0xFFFF:
            raise BadRequest(_t("Vul de twee CAN-adressen in (hexadecimaal)."))
        tx, rx, bus, station, event = nums
        self.state, self.error, self.values, self.frames = "starting", None, {}, 0
        self.mode = "list" if body.get("mode") != "ask" else "ask"
        self.link = Link(self.session, bus, tx, rx, ext)
        self.unit = (Ccp if body.get("protocol") == "ccp" else Xcp)(self.link, station)
        try:
            await self.link.open()
            await self.unit.connect()
            if self.mode == "list":
                self.link.on_data = self._list
                await self.unit.start(items, event)
            self.state = "on"
            self.task = asyncio.create_task(self._watch() if self.mode == "list" else self._poll(items), name="xcp-meten")
        except BaseException as e:
            self.state = "off"
            await self._leave()
            if isinstance(e, NoData):
                raise NoData(_t("De module antwoordt niet. Kijk de CAN-adressen, de bus en het contact na.")) from e
            raise
        return self.status()

    def _publish(self, m: Measurement, raw: bytes, ts: float) -> None:
        value, number = m.value(raw, self.unit.big if self.unit else False)
        self.values[m.name] = {"name": m.name, "value": value, "unit": m.unit, "t": ts}
        if number is not None:
            self.session.bus.publish(f"xcp.{m.name}", value if isinstance(value, (int, float)) else number, m.unit, "xcp", m.name, ts)

    def _list(self, d: bytes, ts: float) -> None:
        row = self.unit.layout.get(d[0]) if d and d[0] < 0xFC and self.unit else None
        if not row:
            return
        self.frames += 1
        for at, m in row:
            if len(d) >= at + m.size:
                self._publish(m, d[at:at + m.size], ts)

    async def _poll(self, items: list[Measurement]) -> None:
        try:
            while True:
                for m in items:
                    raw = await self.unit.read(m)
                    self.frames += 1
                    self._publish(m, raw, time.time())
                await asyncio.sleep(0.02)
        except AdapterError as e:
            self.error = str(e)
        except Exception:  # noqa: BLE001 - must end as a sentence on the screen
            log.exception("meting gestopt")
            self.error = _t("De meting is onverwacht gestopt. Bekijk het logboek.")
        self.state = "off"
        await self._leave()

    async def _watch(self) -> None:
        """A list runs by itself; stop here when sending is no longer allowed, or when the unit went silent."""
        seen, since = self.frames, time.monotonic()
        while True:
            await asyncio.sleep(0.25)
            why = self.link.sender.stop_reason(self.link.ad)
            if self.frames != seen:
                seen, since = self.frames, time.monotonic()
            elif why is None and time.monotonic() - since > 15:
                why = _t("De module stuurt geen waarden meer.")
            if why:
                self.error, self.state = why, "off"
                await self._leave()
                return

    async def _leave(self) -> None:
        unit, link = self.unit, self.link
        if link is None:
            return
        link.on_data = None
        try:
            if unit is not None and unit.info and link.sender.stop_reason(link.ad) is None:
                await unit.stop()
        except (AdapterError, asyncio.TimeoutError) as e:
            log.info("afmelden bij de module lukte niet: %s", e)
        finally:
            link.close()
            self.link = None
            for name in self.values:
                self.session.bus.unpublish(f"xcp.{name}")

    async def stop(self) -> dict:
        task, self.task = self.task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.state = "off"
        await self._leave()
        return self.status()
