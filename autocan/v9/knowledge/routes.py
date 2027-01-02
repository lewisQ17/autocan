"""HTTP routes of the V9 area knowledge: everything under /api/v9/knowledge/ (docs/V9.md)."""
from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from ...kb import dtc as kb_dtc, dtc_packs, symptoms, vin as kb_vin
from ...server.app import body_json, ok
from ...server.human import need_human
from . import carbook, flows, inspection, recalls

BASE = "/api/v9/knowledge"


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    garage = session.extras.garage
    book = carbook.CarBook(session.home)
    found = recalls.Recalls(session.home)
    keuring = inspection.Inspection(session, session.home)
    runner = flows.Runner(session, session.home, lambda: (garage.active() or {}).get("id"))
    session.faultfinding, session.carbook = runner, book          # for the workshop report (service/report.py) and the job sheet
    R = app.router

    def get(path: str, fn) -> None:
        async def handler(r: web.Request):
            out = fn(r)
            return ok(await out if asyncio.iscoroutine(out) else out)
        R.add_get(BASE + path, handler)

    def change(path: str, fn, method: str = "POST") -> None:
        async def handler(r: web.Request):
            need_human(r)
            out = fn(r, await body_json(r))
            return ok(await out if asyncio.iscoroutine(out) else out)
        R.add_route(method, BASE + path, handler)

    def car(r: web.Request) -> dict:
        """What we know about one car of the garage: what the person typed, else what its chassis number says (decoded here, never sent)."""
        c = garage.get(r.match_info["id"])
        d = kb_vin.decode(c["vin"]) if c.get("vin") else {}
        return {"id": c["id"], "make": c.get("make") or d.get("manufacturer"), "model": c.get("model") or d.get("model"),
                "year": c.get("year") or d.get("model_year"), "fuel": c.get("fuel_type")}

    # ---- search by complaint, guided fault finding
    async def symptom(r: web.Request) -> dict:
        q, have = (r.query.get("q") or "")[:100], sorted(runner.codes())
        out = await asyncio.to_thread(symptoms.search, q, have)
        ids = [c["id"] for c in out["concepts"]]
        return {**out, "flows": flows.suggest(concepts=ids)[:4] if ids else []}
    get("/symptom", symptom)

    def flow_list(r: web.Request) -> dict:
        """All flows, or those for some codes; for one code also what the driver may notice (the scan itself does not carry that)."""
        codes = [c for c in (r.query.get("codes") or "").split(",") if c][:50]
        pack = dtc_packs.lookup(kb_dtc.normalize(codes[0]), make_now()) if len(codes) == 1 else None
        return {"items": flows.suggest(codes=codes), "notice": (pack or {}).get("symptoms", [])}
    get("/flows", flow_list)
    get("/results", lambda r: {"items": runner.results()[-20:][::-1]})
    change("/flow", lambda r, b: runner.start(b.get("flow")))
    change("/flow/{run}", lambda r, b: runner.next(r.match_info["run"], b))

    # ---- recalls
    def year_of(v: Any) -> int | None:
        return int(v) if str(v or "").isdigit() else None
    get("/recalls", lambda r: found.view(r.query.get("make"), r.query.get("model"), year_of(r.query.get("year"))))
    change("/recalls", lambda r, b: found.lookup(b.get("make"), b.get("model"), b.get("year")))

    async def recall_file(r: web.Request) -> web.Response:
        need_human(r)
        return ok(await found.load_file(await r.read()))
    R.add_post(BASE + "/recalls/file", recall_file)

    # ---- one car: own values, scheme of the maker, own model files
    def car_view(r: web.Request) -> dict:
        c = car(r)
        return {"car": c, "fields": [{"id": i, "label_nl": n, "example": e} for i, n, e in carbook.FIELDS], "notes": book.notes(c["id"]),
                **book.scheme(c["make"], c["model"], c["year"], c["fuel"])}
    get("/car/{id}", car_view)

    def car_notes(r: web.Request, b: dict) -> dict:
        cid = garage.get(r.match_info["id"])["id"]
        known = garage.list()
        if not known["load_error"]:              # an empty garage after a damaged file says nothing about which cars there are
            book.forget({c["id"] for c in known["cars"]})
        return {"notes": book.set_notes(cid, b)}
    change("/car/{id}/notes", car_notes, "PUT")
    change("/models", lambda r, b: book.add_model(b))
    change("/car/{id}/facts", lambda r, b: book.add_fact(car(r), b))

    def fact_delete(r: web.Request, b: dict) -> dict:
        book.drop_fact(r.match_info["fact"])
        return {"ok": True}
    change("/car/{id}/facts/{fact}", fact_delete, "DELETE")

    def model_delete(r: web.Request, b: dict) -> dict:
        book.delete_model(r.match_info["name"])
        return {"ok": True}
    change("/models/{name}", model_delete, "DELETE")

    # ---- work without a tool, calibration list
    def make_now() -> str | None:
        seen = ((session.vehicle or {}).get("vin_info") or {}).get("manufacturer")
        c = garage.active() or {}
        return seen or c.get("make") or (kb_vin.decode(c["vin"]).get("manufacturer") if c.get("vin") else None)
    get("/procedures", lambda r: {"make": make_now(), "items": book.procedures(make_now())})

    def active_id() -> str | None:
        return (garage.active() or {}).get("id")
    get("/adas", lambda r: {**carbook.adas(), "done": book.ticks(active_id()), "car": (garage.active() or {}).get("name")})
    change("/adas", lambda r, b: {"done": book.set_ticks(active_id(), b.get("done"))}, "PUT")

    # ---- inspection
    get("/inspection", lambda r: asyncio.to_thread(keuring.view))
    change("/inspection", lambda r, b: keuring.set_country(b.get("country")), "PUT")
    get("/inspection/monitors", lambda r: keuring.monitors())
    get("/inspection/counters", lambda r: keuring.counters())
