"""HTTP routes of the V9 area health: everything under /api/v9/health/ (docs/V9.md). Measuring only reads from the car; every POST is the human's.

GET  /                          what applies to this car, the last verdicts and the history
POST /ev {phase: rest|load}     job: cells and the whole drive battery
POST /dpf                       job: particulate filter and AdBlue;  /dpf/watch {on}: keep an eye on it while driving
POST /cyl                       job: misfires and corrections per cylinder;  /cyl/idle {name, signal?}: idling evenly, from a recording
POST /crank                     multipart file (csv or wav) with kind, cylinders, order;  /crank/recording {name, cylinders, signal?}
DELETE /{part}/{t}              forget one measurement
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from aiohttp import web

from ...i18n import t as _t
from ...session import carinfo, recorder
from ...session.errors import BadRequest, NotFound
from . import crank, cyl, dpf, ev, read
from .book import PARTS, Book

BASE = "/api/v9/health"
RPM_NAME = re.compile(r"(?:^|_)(?:rpm|n_?mot\w*|eng(?:ine)?_?(?:speed|spd|rpm|revs)|motordrehzahl|drehzahl|toeren\w*)", re.I)
NOT_RPM = re.compile(r"target|request|limit|idle_?set|max|turbine|motor_?gen|\bmg\d|fan|pump", re.I)
MAX_FRAMES = 3_000_000
MAX_POINTS = 300_000


def rpm_of(session: Any, name: str, signal: str | None = None) -> tuple[list[float], list[float], str]:
    """(seconds, turns per minute, name of the signal) from a recording, with the loaded DBCs. The fastest engine speed signal is taken."""
    path = recorder.resolve(name)
    per: dict[tuple, tuple[list[float], list[float]]] = {}
    known: dict[tuple, list[str]] = {}
    for i, f in enumerate(recorder.iter_frames(path)):
        if i >= MAX_FRAMES:
            break
        k = (f.bus, f.arb_id, f.extended)
        if k not in known:
            m = session.dbc.message(f.arb_id, f.extended)
            known[k] = [s.name for s in m.signals if (s.name == signal if signal else RPM_NAME.search(s.name) and not NOT_RPM.search(s.name))] if m is not None else []
        if not known[k]:
            continue
        got = session.dbc.decode(f.arb_id, f.extended, bytes(f.data))
        for s in (got[1] if isinstance(got, tuple) else (got or {}).get("signals")) or []:
            v = s.get("value")
            if s["name"] in known[k] and isinstance(v, (int, float)) and not isinstance(v, bool):
                t, r = per.setdefault((*k, s["name"]), ([], []))
                if len(t) < MAX_POINTS and (not t or f.ts > t[-1]):
                    t.append(f.ts)
                    r.append(float(v))
    if not per:
        raise BadRequest(_t("In deze opname staat geen toerental dat AutoCAN kan lezen. Laad eerst het DBC-bestand van je auto bij Ontdekken."))
    best = max(per, key=lambda k: (max(per[k][1]) > 50, len(per[k][0])))
    return *per[best], best[-1]


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...server.app import body_json, ok
    from ...server.human import need_human

    book = Book(session.home)
    session.health_book = book
    session.extras.garage.on_delete.append(book.drop_garage_car)

    def key() -> str:
        return (session.vehicle or {}).get("vin") or (session.extras.garage.active() or {}).get("vin") or ""

    def garage_id() -> str | None:
        car = session.extras.garage.active() or {}
        return car.get("id") if key() and car.get("vin") == key() else None

    watch = dpf.Watch(session, lambda state: book.put(watch.key, "watch", state))
    watch.key = ""

    def fuel() -> str | None:
        """ "ev" | "hybrid" | "diesel" | "petrol" | None, from what the car says, else from the garage."""
        t = carinfo.traits(session.vehicle)
        if t["powertrain"] in ("ev", "hybrid") or t["likely_ev"]:
            return "hybrid" if t["powertrain"] == "hybrid" else "ev"
        word = f"{t['fuel'] or ''} {session.vehicles.profile().facts.fuel or ''} {(session.extras.garage.active() or {}).get('fuel_type') or ''}".lower()
        return next((k for w, k in (("hybri", "hybrid"), ("elek", "ev"), ("electr", "ev"), ("diesel", "diesel"), ("benzine", "petrol"), ("petrol", "petrol"), ("lpg", "petrol"), ("cng", "petrol")) if w in word), None)

    def view() -> dict:
        k, f = key(), fuel()
        gas = f in ("petrol", "hybrid")
        rows = book.rows(k, "dpf")
        return {"fuel": f, "simulated": session._is_simulation(), "known": bool(k),
                "applies": {"ev": f in ("ev", "hybrid", None), "dpf": f in ("diesel", None) or bool(rows) or gas and len(read.wanted(session.vehicles.profile(), "dpf", True)) > 2, "cyl": f != "ev"},
                "gas": gas, "ev": book.ev(k), "dpf": {**book.dpf(k), "watching": watch.running, "can_watch": bool(answered.get(k))}, "cyl": book.cyl(k, f), "crank": book.crank(k)}

    answered: dict[str, tuple[list, bool]] = {}              # what this car answered about its filter: the watch asks only that again
    cells_known: dict[str, list] = {}

    def start(kind: str, work: Any) -> dict:
        session._refuse_while_writing()
        session._diag()
        k = key()

        async def run(job: Any) -> None:
            await work(job, k)
            job.result = {"part": kind}
        return session.jobs.start(f"health-{kind}", run).to_json()

    async def h_view(_r: web.Request) -> web.Response:
        return ok(view())

    async def h_ev(r: web.Request) -> web.Response:
        need_human(r)
        phase = (await body_json(r)).get("phase")
        if phase not in ("rest", "load"):
            raise BadRequest(_t("Kies een meting in rust of onder belasting."))

        async def work(job: Any, k: str) -> None:
            res = await ev.measure(session, job, phase, cells_known.get(k))
            cells_known[k] = res.pop("answered")
            if not cells_known[k] and res["soh"] is None and res["volt"] is None and res["soc"] is None:
                raise BadRequest(_t("De auto gaf niets over de grote accu. Kies je model bij Ontdekken, of AutoCAN kent deze waarden voor jouw model nog niet."))
            book.add(k, "ev", {**res, "phase": phase, "simulated": session._is_simulation()}, garage_id())
            attach(session.vehicle)
        return ok(start("ev", work))

    async def h_dpf(r: web.Request) -> web.Response:
        need_human(r)

        async def work(job: Any, k: str) -> None:
            res = await dpf.measure(session, job, fuel() in ("petrol", "hybrid"))
            todo = res.pop("answered")
            if not {x for x in res["values"] if x != "warmups"}:
                raise BadRequest(_t("De auto gaf niets over het roetfilter. Kies je model bij Ontdekken, of AutoCAN kent deze waarden voor jouw model nog niet."))
            answered[k] = (todo, "active" in res["values"])
            book.add(k, "dpf", {**res, "simulated": session._is_simulation()}, garage_id())
        return ok(start("dpf", work))

    async def h_watch(r: web.Request) -> web.Response:
        need_human(r)
        on = (await body_json(r)).get("on")
        if not isinstance(on, bool):
            raise BadRequest(_t("Zet het meekijken aan of uit."))
        if on:
            if key() not in answered:
                raise BadRequest(_t("Meet eerst het roetfilter. Dan weet AutoCAN welke waarden deze auto geeft."))
            session._diag()
            watch.key = key()
            watch.start(*answered[watch.key], book.car(watch.key).get("watch") or {})
        else:
            await watch.stop()
        return ok(view())

    async def h_cyl(r: web.Request) -> web.Response:
        need_human(r)

        async def work(job: Any, k: str) -> None:
            res = await cyl.measure(session, job)
            if not res["misfires"] and not res["lists"]:
                raise BadRequest(_t("De auto gaf geen waarden per cilinder. Het stationair draaien en de startmeting hieronder werken wel bij elke auto."))
            book.add(k, "cyl", {**res, "simulated": session._is_simulation()}, garage_id())
        return ok(start("cyl", work))

    def from_recording(body: dict) -> tuple[list[float], list[float], str]:
        name = body.get("name")
        if not isinstance(name, str) or not name:
            raise BadRequest(_t("Kies een opname."))
        return rpm_of(session, name, str(body["signal"]) if body.get("signal") else None)

    def keep(part: str, res: dict) -> web.Response:
        book.add(key(), part, {**res, "t": time.time()}, garage_id())
        return ok(view())

    async def h_idle(r: web.Request) -> web.Response:
        need_human(r)
        body = await body_json(r)

        def work() -> dict:
            t, v, sig = from_recording(body)
            return {**cyl.idle(t, v), "signal": sig}
        return keep("idle", await asyncio.to_thread(work))

    def cylinders(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise BadRequest(_t("Dit werkt voor 3, 4, 5, 6 of 8 cilinders.")) from None

    async def h_crank(r: web.Request) -> web.Response:
        need_human(r)
        if not r.content_type.startswith("multipart/"):
            raise BadRequest(_t("Kies een bestand."))
        data, name, form = bytearray(), "", {}
        async for part in await r.multipart():
            if part.name == "file":
                name = part.filename or ""
                while chunk := await part.read_chunk(256 * 1024):
                    data += chunk
                    if len(data) > crank.MAX_BYTES:
                        raise BadRequest(_t("Het bestand is te groot. Knip er de startpoging uit, tien seconden is genoeg."))
            elif part.name in ("kind", "cylinders", "order"):
                form[part.name] = (await part.read_chunk(200)).decode("utf-8", "replace")
        n = cylinders(form.get("cylinders"))

        def work() -> dict:
            t, v, mark = crank.read_file(name, bytes(data))
            return crank.analyse(t, v, form.get("kind") or "", n, mark, form.get("order") or None)
        return keep("crank", await asyncio.to_thread(work))

    async def h_crank_rec(r: web.Request) -> web.Response:
        need_human(r)
        body = await body_json(r)
        n = cylinders(body.get("cylinders"))

        def work() -> dict:
            t, v, _sig = from_recording(body)
            return crank.analyse(t, v, "toerental", n)
        return keep("crank", await asyncio.to_thread(work))

    async def h_delete(r: web.Request) -> web.Response:
        need_human(r)
        part = r.match_info["part"]
        try:
            t = float(r.match_info["t"])
        except ValueError:
            raise BadRequest(_t("Deze meting bestaat niet.")) from None
        if part not in PARTS or not book.remove(key(), part, t):
            raise NotFound(_t("Deze meting bestaat niet."))
        return ok(view())

    def attach(v: dict | None) -> None:
        """Gives the purchase check what was measured of the cells (extras/purchase.py reads vehicle["traction_battery"])."""
        cells = book.for_purchase((v or {}).get("vin") or "") if v else None
        if cells is None:
            return
        if not isinstance(v.get("traction_battery"), dict):
            v["traction_battery"] = {"soh": cells["soh"], "values": [cells["soh"]] if cells["soh"] is not None else [], "basis": "merk" if cells["soh"] is not None else None, "at": cells["t"]}
        v["traction_battery"]["cells"] = {k: cells[k] for k in ("verdict", "text", "t")}

    def listen(typ: str, data: Any) -> None:
        if typ == "vehicle" and isinstance(data, dict):
            attach(data)

    async def up(_app: web.Application) -> None:
        session.add_listener(listen)

    async def down(_app: web.Application) -> None:
        session.remove_listener(listen)
        await watch.stop()

    app.on_startup.append(up)
    app.on_cleanup.append(down)
    R = app.router
    R.add_get(BASE, h_view)
    for path, fn in (("ev", h_ev), ("dpf", h_dpf), ("dpf/watch", h_watch), ("cyl", h_cyl), ("cyl/idle", h_idle), ("crank", h_crank), ("crank/recording", h_crank_rec)):
        R.add_post(f"{BASE}/{path}", fn)
    R.add_delete(BASE + "/{part}/{t}", h_delete)
