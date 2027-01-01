"""The first visit to a real Giulia or Stelvio: one read-only round that finds out what this car answers, and keeps it per chassis number.

Everything AutoCAN knows about these cars comes from lists of others. This round checks those lists against one car: which computers answer on
which bus, where the settings block is, which values answer, which messages are on the bus, and which codes are stored. What only eyes can see
(the dashboard, a fuse, the sticker in the door) is asked afterwards. Nothing is written, ever: only the services 01 to 0A, 19 and 22.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from ...core.model import AdapterError, AdapterTimeout, Capability, DiagRequest, NoData, NotConnected, Unsupported
from ...decode.fingerprint import BroadcastVin
from ...extras.common import JsonStore
from ...functions import proxi as px
from ...functions.manager import FunctionsManager
from ...i18n import t as _t
from ...kb import pids as kb_pids
from ...protocols.uds import Uds
from ...session import scan
from ...session.errors import BadRequest
from ...sim.broadcast import giorgio_checksum
from ...vehicles.probe import ask_command
from ...vehicles.profile import giorgio_engine
from . import modules

log = logging.getLogger("autocan.v9.giulia.visit")
MODELS = ("Giulia", "Stelvio")
BLOCK_DID = 0x2023                       # where owners found the settings block; every module that holds a copy answers the same number
CHECKED_IDS = (0x0DE, 0x0EE, 0x0FC, 0x0FE, 0x101)     # drive messages that end in the checksum of these cars
MAX_IDS = 400
# our value -> (the standard OBD number that should say the same, factor to our unit, how far apart they may be)
SAME_AS = {"alfa_koelvloeistof_temperatuur": (0x05, 1, 4), "alfa_buitentemperatuur_motorcomputer": (0x46, 1, 3),
           "alfa_accuspanning_volgens_de_motorcomputer": (0x42, 1, 0.5), "alfa_accuspanning_carrosseriecomputer": (0x42, 1, 0.5),
           "alfa_luchtdruk_buiten": (0x33, 10, 20)}
# what the dashboard shows as well, so a person can compare
ON_DASHBOARD = re.compile(r"_band_.*_druk$|achterband_.*_druk$|dagen_tot|afstand_tot|buitentemperatuur|^alfa_kilometerstand_(fijn|volgens)")
ANSWERS = ("klopt", "klopt_niet", "weet_niet")
QUESTIONS = {                            # asked after the round; free text, short
    "banden": "Welke bandenmaat staat op de zijkant van je voorbanden?",
    "sticker": "Welke bandenspanning staat op de sticker in de deur, voor en achter?",
    "zekering": "Werkte de diagnosestekker meteen, of moest er eerst een zekering vervangen worden? Welke?",
    "gateway": "Zit er een kabel of toestel tussen de stekker en de auto? Welk?",
}


class _Part:
    """A slice of the progress bar for a step that reports 0 to 1 itself."""
    def __init__(self, job: Any, lo: float, hi: float):
        self.job, self.lo, self.hi = job, lo, hi

    def update(self, progress: float | None = None, step: str | None = None, logline: str | None = None) -> None:
        self.job.update(None if progress is None else self.lo + (self.hi - self.lo) * max(0.0, min(1.0, progress)), step, logline)

    def note(self, line: str) -> None:
        self.job.note(line)


class Visits:
    listen_s = 60.0

    def __init__(self, session: Any):
        self.s = session
        self._store: JsonStore | None = None

    @property
    def store(self) -> JsonStore:
        if self._store is None:
            self._store = JsonStore(self.s.home / "giulia_visits.json", dict)
        return self._store

    def car(self) -> dict | None:
        """{model, year, engine, vin} of a Giulia or Stelvio, else None."""
        f = self.s.vehicles.facts() if self.s.vehicles is not None else None
        if f is None or not f.model or f.model.split(" ")[0] not in MODELS or not (f.make or "").lower().startswith("alfa"):
            return None
        return {"model": f.model.split(" ")[0], "year": f.year, "engine": giorgio_engine(f), "fuel": f.fuel, "vin": f.vin}

    def expected(self) -> dict | None:
        car, v = self.car(), self.s.vehicle or {}
        if car is None:
            return None
        ad = self.s.conn.adapter
        buses = [b.to_json() for b in ad.info.buses] if ad is not None and ad.info else []
        return modules.overview(v.get("ecus") or [], buses, model=car["model"], year=car["year"], engine=car["engine"], petrol=car["fuel"] == "benzine", scanned=bool(v.get("scanned_at")))

    def forget(self, vins: set[str]) -> None:
        if vins & set(self.store.data):
            self.store.data = {k: v for k, v in self.store.data.items() if k not in vins}
            self.store.save()

    def last(self, vin: str | None) -> dict | None:
        return self.store.data.get(vin or "onbekend")

    def state(self) -> dict:
        car = self.car()
        if car is None:
            return {"applies": False}
        return {"applies": True, "model": car["model"], "modules": self.expected(), "visit": _shown(self.last(car["vin"])),
                "questions": [{"id": k, "question": q} for k, q in QUESTIONS.items()]}

    # ---- the round ----------------------------------------------------------------------------------------------------------
    def start(self) -> Any:
        self.s._refuse_while_writing()
        ad = self.s._diag()
        if self.car() is None:
            raise BadRequest(_t("Dit is er enkel voor een Giulia of een Stelvio. Kies eerst je model."))
        return self.s.jobs.start("giulia_visit", lambda job: self._run(ad, job))

    async def _run(self, ad: Any, job: Any) -> None:
        s = self.s
        r: dict = {"at": time.time(), "adapter": ad.info.name if ad.info else ad.kind, "problems": []}
        buses = [b.index for b in ad.info.buses] if ad.info else [0]
        v, frames = await scan.full_scan(ad, _Part(job, 0.0, 0.3), True, s.vehicle)
        if len(buses) > 1:
            v = await scan.ecu_scan(ad, _Part(job, 0.3, 0.45), v, buses[1:], True, frames)         # the scan above did the first bus
        s.vehicle, s.freeze = v, frames
        s.emit("vehicle", v)
        await s._after_scan(v)
        car = self.car() or {"model": None, "year": None, "engine": None, "fuel": None, "vin": v.get("vin")}
        r["car"] = {k: car[k] for k in ("model", "year", "engine")}
        r["battery_v"] = v.get("battery_v")
        r["modules"] = [{"address": e.get("address") or f"{e['tx_id']:X}", "name": e["name"], "bus": e["bus"], "kind": None} for e in v["ecus"] if e.get("tx_id") is not None]
        r["codes"] = {k: [d["code"] for e in v["ecus"] for d in (e.get("dtcs") or {}).get(k) or []] for k in ("stored", "pending", "permanent", "uds")}
        await self._step(r, "modules", self._type_codes(ad, job, v["ecus"], r))
        r["block"] = await self._step(r, "block", self._block(ad, job, v["ecus"]))
        values = await self._step(r, "values", s.vehicles.probe_own(_Part(job, 0.55, 0.85))) or []
        r["values"] = [{k: x[k] for k in ("id", "name", "unit", "header", "command", "state", "value", "ok")} for x in values]
        r["checks"] = await self._step(r, "checks", self._checks(ad, {x["id"] for x in values if x["ok"]})) or []
        r["bus"] = await self._step(r, "bus", self._listen(ad, job, car["vin"]))
        r["sgw"] = ((s.sgw.status() or {}).get("detected") or {}).get("state")
        old = self.last(car["vin"]) or {}
        r["answers"] = old.get("answers") or {}
        r["told"] = old.get("told") or {}
        r["seconds"] = round(time.time() - r["at"])
        self.store.data[car["vin"] or "onbekend"] = r
        await asyncio.to_thread(self.store.save)
        job.result = {"kind": "giulia_visit"}
        s.mark_state()

    async def _step(self, r: dict, name: str, work: Any) -> Any:
        """One part of the round. When it fails the others still count; the report says so."""
        try:
            return await work
        except NotConnected:
            raise
        except AdapterError as e:
            log.info("eerste bezoek, deel %s: %s", name, e)
            r["problems"].append(str(e))
            return None

    async def _type_codes(self, ad: Any, job: Any, ecus: list[dict], r: dict) -> None:
        job.update(0.45, _t("Typecodes van de computers lezen…"))
        for e, row in zip([e for e in ecus if e.get("tx_id") is not None], r["modules"]):
            iso = ""
            if e.get("extended"):
                try:
                    iso = (await _uds(ad, e).read_did(modules.ISO_DID)).hex().upper()
                except NotConnected:
                    raise
                except AdapterError:
                    pass                                  # it does not have this number: normal for most
            known = modules.recognise(e, iso)
            row["iso"], row["kind"] = iso or None, known["name_nl"] if known else None

    async def _block(self, ad: Any, job: Any, ecus: list[dict]) -> dict:
        job.update(0.48, _t("De instellingen van de auto zoeken…"))
        order = sorted((e for e in ecus if e.get("extended") and e.get("tx_id") is not None), key=lambda e: e["tx_id"] != 0x18DA40F1)      # the body computer first
        first: bytes | None = None
        out: dict = {"found": False, "copies": []}
        for n, e in enumerate(order):
            job.update(0.48 + 0.07 * n / max(1, len(order)))
            try:
                data = await _uds(ad, e).read_did(BLOCK_DID, timeout=3.0)
            except NotConnected:
                raise
            except AdapterError:
                continue
            if first is None:
                if len(data) < 32:                         # a short answer under this number is something else
                    continue
                first = data
                base = px.resolve_index_base(data)["base"]
                out.update(found=True, name=e["name"], length=len(data), base=base, hex=data.hex(), meanings=_meanings(data, base))
            else:
                out["copies"].append({"name": e["name"], "same": data == first})
        return out

    async def _checks(self, ad: Any, answered: set[str]) -> list[dict]:
        """Our own value and the standard OBD value that should say the same, asked right after each other because both move."""
        out = []
        for c in self.s.vehicles.profile().commands:
            sig = next((s for s in c.signals if s.id in SAME_AS and s.id in answered), None)
            if sig is None or c.layer != "ingebouwd":
                continue
            pid, factor, margin = SAME_AS[sig.id]
            try:
                resps = await ad.request(DiagRequest(payload=bytes([0x01, pid]), timeout=1.0))
            except (NoData, AdapterTimeout):
                continue                                  # this car does not have the standard value
            std = next((x.value for a in resps if not a.negative for x in kb_pids.decode(pid, bytes(a.payload[2:])) if x.ok and isinstance(x.value, (int, float))), None)
            _state, payload, _nrc = await ask_command(ad, c)
            data = c.response_data(payload) if payload else None
            ours = sig.decode(data, payload) if data is not None else None
            if std is not None and ours is not None and ours.ok:
                out.append({"id": sig.id, "name": sig.label_nl or sig.name, "unit": ours.unit or "", "value": round(ours.value, 2), "standard": round(std * factor, 2),
                            "same": abs(ours.value - std * factor) <= margin})
        return out

    async def _listen(self, ad: Any, job: Any, vin: str | None) -> dict:
        if not ad.has(Capability.SNIFF):
            raise Unsupported(_t("Deze adapter kan geen CAN-verkeer meelezen."))
        job.update(0.85, _t("Meeluisteren op de bus…"))
        seen: dict[tuple[int, int, bool], int] = {}
        sums = {"ok": 0, "wrong": 0}
        whole = BroadcastVin()

        def on_frame(f: Any) -> None:
            k = (f.bus, f.arb_id, f.extended)
            if k in seen or len(seen) < MAX_IDS:
                seen[k] = len(f.data)
            if not f.extended:
                whole.feed(f.arb_id, f.data)
                if f.arb_id in CHECKED_IDS and len(f.data) > 2:
                    sums["ok" if giorgio_checksum(f.arb_id, bytes(f.data)) == f.data[-1] else "wrong"] += 1

        was = self.s.monitor_running
        self.s.agg.observers.append(on_frame)
        try:
            if not was:
                await self.s.monitor_start({})
            end = time.monotonic() + self.listen_s
            while (left := end - time.monotonic()) > 0:
                job.update(0.85 + 0.14 * (1 - left / self.listen_s), _t("Meeluisteren op de bus, nog {s} seconden…", s=round(left)))
                await asyncio.sleep(min(1.0, left))
        finally:
            self.s.agg.observers.remove(on_frame)
            if not was:
                await self.s.monitor_stop()
        ids = [i for _b, i, ext in seen if not ext or (i >> 16) not in (0x18DA, 0x18DB)]           # not our own questions and their answers
        ids = [i for i in ids if not 0x700 <= i <= 0x7FF]
        return {"seconds": round(self.listen_s), "ids": sorted(f"{i:X}" for i in set(ids)), "filtered": not ids, "checksum": sums if sum(sums.values()) else None,
                "vin_same": None if whole.vin is None or not vin else whole.vin == vin}

    # ---- what a person adds -------------------------------------------------------------------------------------------------
    def answer(self, body: dict) -> dict:
        car = self.car()
        r = self.last(car["vin"]) if car else None
        if r is None:
            raise BadRequest(_t("Doe eerst een ronde langs je auto."))
        key, value = body.get("id"), body.get("answer")
        if key in QUESTIONS and isinstance(value, str) and len(value) <= 200:
            r["told"][key] = value.strip()
        elif value in ANSWERS and any(x["id"] == key for x in r["values"]):
            r["answers"][key] = value
        else:
            raise BadRequest(_t("Dat antwoord kent AutoCAN niet."))
        self.store.save()
        return self.state()

    def export(self) -> dict:
        """The report without anything that points at this one car: no chassis number, serial numbers, distances, or settings block."""
        car = self.car()
        r = self.last(car["vin"]) if car else None
        if r is None:
            raise BadRequest(_t("Doe eerst een ronde langs je auto."))
        block = r.get("block") or {}
        return {"format": "autocan-giulia-visit", "version": 1, "date": time.strftime("%Y-%m", time.localtime(r["at"])), "car": r["car"], "gateway": r.get("sgw"),
                "modules": [{k: m.get(k) for k in ("address", "bus", "kind", "iso")} for m in r["modules"]],
                "block": {k: block.get(k) for k in ("found", "length", "base")} | {"copies": len(block.get("copies") or [])},
                "values": [{"header": x["header"], "command": x["command"], "state": x["state"], "ok": x["ok"], "owner": r["answers"].get(x["id"])} for x in r["values"]],
                "checks": [{k: c[k] for k in ("id", "same")} for c in r["checks"]], "bus": {k: v for k, v in (r.get("bus") or {}).items() if k != "vin_same"},
                "codes": sorted({c for l in r["codes"].values() for c in l}), "told": {k: v for k, v in r["told"].items() if k in ("banden", "sticker")}}


def _uds(ad: Any, e: dict) -> Uds:
    return Uds(ad, e["tx_id"], e.get("rx_id"), bool(e.get("extended")), e.get("bus") or 0)


def _meanings(data: bytes, base: int | None) -> list[dict]:
    """What the sources say about the bytes of this block, from the same reader as the Functions screen."""
    if base is None:
        return []
    m = FunctionsManager()
    view = m.import_proxi(data.hex(), base)
    return [{"byte": row["byte"], "name_nl": x["name_nl"], "reading_nl": x["reading_nl"] or {"aan": "Aan", "uit": "Uit"}.get(x["state"]), "confidence": x["confidence"]}
            for row in view["rows"] for x in row["meanings"] if x["reading_nl"] or x["state"] in ("aan", "uit")]


def _shown(r: dict | None) -> dict | None:
    if r is None:
        return None
    ok = [x for x in r["values"] if x["state"] == "antwoordt"]
    return {**{k: r.get(k) for k in ("at", "seconds", "adapter", "car", "battery_v", "modules", "codes", "checks", "bus", "sgw", "answers", "told", "problems")},
            "block": {k: v for k, v in (r.get("block") or {"found": False, "copies": []}).items() if k != "hex"},
            "values": {"asked": len(r["values"]), "answered": len(ok), "silent": [x["name"] for x in r["values"] if x["state"] != "antwoordt"],
                       "odd": [x["name"] for x in ok if not x["ok"]],
                       "compare": [{k: x[k] for k in ("id", "name", "unit", "value")} for x in ok if x["ok"] and ON_DASHBOARD.search(x["id"])]}}
