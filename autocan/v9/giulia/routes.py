"""HTTP routes of the V9 area giulia: everything under /api/v9/giulia/ (docs/V9.md).

GET  /visit                   does this apply to the car, which computers were seen or missed and why, and the last round with its questions
POST /visit                   start the round (job kind giulia_visit; reads only)
POST /visit/answer            {id, answer}: what the owner says about one value or question
GET  /visit/export            the report without anything that points at this one car
GET  /car?car=&engine=        what the card of a car in the Garage adds: oil steps, what the chassis number says, the gateway and the law
POST /reading                 {what: "olie"|"roetfilter", engine, car?}: ask the values behind it now (reads only)
GET  /bulletins?q=&model=&year=&engine=   messages of the manufacturer to garages that match every word
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from ...kb import model_facts, vin_models
from . import gateway, readings
from .visit import Visits

BASE = "/api/v9/giulia"


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...server.app import body_json, ok
    from ...server.human import need_human
    visits = session.giulia_visits = Visits(session)

    async def h_state(_r: web.Request) -> web.Response:
        return ok(visits.state())

    async def h_start(r: web.Request) -> web.Response:
        need_human(r)
        return ok(visits.start().to_json())

    async def h_answer(r: web.Request) -> web.Response:
        need_human(r)
        return ok(visits.answer(await body_json(r)))

    async def h_export(_r: web.Request) -> web.Response:
        return ok(visits.export())

    async def h_car(r: web.Request) -> web.Response:
        engine = model_facts.engine_key(r.query.get("engine"))
        car = session.extras.garage.get(r.query["car"]) if r.query.get("car") else {}
        vin = vin_models.giorgio_details(car.get("vin"))
        engine = engine or (vin or {}).get("engine")
        return ok({"engine": engine, "oil": readings.guide(engine), "vin": vin, "gateway": gateway.TEXTS})

    async def h_reading(r: web.Request) -> web.Response:
        need_human(r)
        b = await body_json(r)
        car = session.extras.garage.get(str(b["car"])) if b.get("car") else {}
        return ok(await readings.read(session, model_facts.engine_key(str(b.get("engine") or "")), b.get("what"), car.get("vin")))

    async def h_bulletins(r: web.Request) -> web.Response:
        q = r.query
        year = q.get("year", "")
        return ok(model_facts.bulletins("Alfa Romeo", q.get("model"), int(year) if year.isdigit() else None, q.get("engine"), q.get("q", "")[:80]))

    R = app.router
    R.add_get(f"{BASE}/visit", h_state)
    R.add_post(f"{BASE}/visit", h_start)
    R.add_post(f"{BASE}/visit/answer", h_answer)
    R.add_get(f"{BASE}/visit/export", h_export)
    R.add_get(f"{BASE}/car", h_car)
    R.add_post(f"{BASE}/reading", h_reading)
    R.add_get(f"{BASE}/bulletins", h_bulletins)
