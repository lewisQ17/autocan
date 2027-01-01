"""HTTP routes of the V9 area garage: everything under /api/v9/garage/ (docs/V9.md). Every method is the human's: guard_mw refuses others for
the whole prefix, and each changing handler asks a second time.

work, work/company, work/customers[/{id}[/export]], work/cars[/{id}], work/jobs[/{id}[/pdf]], work/issue, work/documents[/{no}[/pdf|/xml|/pay]], work/ledger.csv, work/calendar.ics
fleet, due, calendar.ics, cars/import                          all cars, what is due, calendar, cars from a spreadsheet
costs, costs/factor, costs.csv, trips, trips/{id}, trips.csv   expenses, charging, business or private trips
tyres, tyres/{id}[/event], tyres/read                          tyre sets, pressures through the signal lists of the make
battery, battery/judge, battery/load, battery/ripple           battery type, load step, ripple, history
drag/arm, drag/slip.pdf                                        reaction light, time slip
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from aiohttp import web

from ...core.model import Busy
from ...i18n import t as _t
from ...service.report import mask_vin
from ...session.errors import BadRequest
from ..networks import known
from ..program import backup
from . import battery, documents, drag, fleet, tyres
from .books import Work
from .costs import Costs

BASE = "/api/v9/garage"


def _file(data: bytes | str, name: str, mime: str) -> web.Response:
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", name)
    return web.Response(body=data.encode() if isinstance(data, str) else data, content_type=mime, charset="utf-8" if isinstance(data, str) else None,
                        headers={"Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "no-store"})


def _year(r: web.Request) -> int | None:
    y = r.query.get("year")
    if not y:
        return None
    if not re.match(r"^\d{4}$", y):
        raise BadRequest(_t("Dat is geen jaartal."))
    return int(y)


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...server.app import body_json, ok
    from ...server.human import need_human

    ex = session.extras
    work, tests = Work(session.home), battery.Tests(session.home)
    costs = Costs(session.home, ex.garage.list, lambda: session.trips.list())
    sets = tyres.TyreSets(session.home, ex._car_km)
    session.garage_work = work
    session.perf.context = drag.context_from(ex)
    ex.garage.on_delete += [costs.drop_car, sets.drop_car, tests.drop_car]

    def car_of(r: web.Request, body: dict | None = None) -> dict:
        """The car asked for, or the active one. A garage without cars still has one nameless car: the one the plug is in."""
        cid = (body or {}).get("car") or r.query.get("car")
        return ex.garage.get(cid) if cid else ex.garage.active() or {"id": "", "name": _t("Deze auto"), "fuel_type": None}

    def change(fn):
        async def handler(r: web.Request) -> web.Response:
            need_human(r)
            out = fn(r, await body_json(r) if r.can_read_body else {})
            return ok(await out if asyncio.iscoroutine(out) else out)
        return handler

    def read(fn):
        async def handler(r: web.Request) -> web.Response:
            out = fn(r)
            return out if isinstance(out, web.Response) else ok(out)
        return handler

    # ---- work for customers ------------------------------------------------------------------------------------
    def workshop_customers() -> list[dict]:
        from ...tune.pro.workshop_routes import WORKSHOP_KEY
        store = app.get(WORKSHOP_KEY)
        return store.customers() if store is not None else []

    def w_overview(r: web.Request) -> dict:
        out = work.overview()
        if out["enabled"]:
            out["connected"] = work.owner_of((session.vehicle or {}).get("vin"))
            out["at_tuning"] = len(workshop_customers()) if not out["customers"] else 0
        return out

    def linked(job: dict) -> dict:
        """What the references of a job point to now. A scan or report that was removed is shown as gone, not as an old copy."""
        hist = {v["vin"]: {round(float(s["t"]), 3): s for s in v["scans"]} for v in session.insights.history()["vins"] if v.get("vin")}
        reports = {x["id"]: x for x in session.v6.report.list()} if getattr(getattr(session, "v6", None), "report", None) else {}
        scans = []
        for s in job["links"]["scans"]:
            hit = hist.get(s["vin"], {}).get(round(s["t"], 3))
            scans.append({**s, "gone": hit is None, "codes": (hit or {}).get("alle_codes")})
        reps = [{"id": i, "gone": i not in reports, "label": (reports.get(i) or {}).get("label"), "finished": (reports.get(i) or {}).get("finished")}
                for i in job["links"]["reports"]]
        vin = (job.get("car_info") or {}).get("vin")
        return {"scans": scans, "reports": reps,
                "can_scans": [{"vin": vin, "t": t, "codes": s["alle_codes"]} for t, s in sorted(hist.get(vin, {}).items(), reverse=True)][:10] if vin else [],
                "can_reports": [{"id": x["id"], "label": x["label"], "started": x["started"]} for x in reports.values()
                                if not vin or x["vin_masked"] == mask_vin(vin)][:10]}

    def job_view(job: dict) -> dict:
        return {**job, "linked": linked(job), "known": work.known_lines()}

    def linked_text(job: dict) -> list[str]:
        ln = linked(job)
        out = []
        for s in ln["scans"]:
            when = time.strftime("%d-%m-%Y %H:%M", time.localtime(s["t"]))
            out.append(_t("Scan van {d}: niet meer bewaard.", d=when) if s["gone"] else
                       _t("Scan van {d}: {codes}", d=when, codes=", ".join(s["codes"]) or _t("geen foutcodes")))
        return out + [_t("Rapport: niet meer bewaard.") if x["gone"] else _t("Rapport: {label}", label=x["label"]) for x in ln["reports"]]

    def w_take_over(_r, _b) -> dict:
        return {"added": work.take_over(workshop_customers())}

    def vins_of(cid: str) -> set[str]:
        """The chassis numbers of this customer; a car that is also in the own garage is left alone."""
        return {x["vin"] for x in work.customer(cid)["cars"] if x["vin"]} - {c.get("vin") for c in ex.garage.list()["cars"]}

    def measured_of(cid: str) -> dict[str, dict]:
        """What other parts of AutoCAN keep under those chassis numbers."""
        out = {}
        for vin in sorted(vins_of(cid)):
            got = {"health": session.health_book.car(vin), "module_addresses": known.recall(vin), "first_visit": session.giulia_visits.last(vin)}
            if got := {k: v for k, v in got.items() if v}:
                out[vin] = got
        return out

    def scans_of(cid: str) -> dict[str, list[dict]]:
        vins = vins_of(cid)
        return {v["vin"]: v["scans"] for v in session.insights.history()["vins"] if v.get("vin") in vins}

    def w_export(r: web.Request) -> dict:
        return {**work.customer_export(r.match_info["id"]), "scans": scans_of(r.match_info["id"]), "measured": measured_of(r.match_info["id"])}

    def w_erase(r: web.Request, _b: dict) -> dict:
        cid = r.match_info["id"]
        name, scans, vins = work.customer(cid)["name"], scans_of(cid), vins_of(cid)
        out = work.customer_erase(cid)
        for vin in scans:
            session.insights._hist_path(vin).unlink(missing_ok=True)
        for store in (session.health_book, known, session.giulia_visits):
            store.forget(vins)
        same = any(str(c.get("name") or "").lower() == name.lower() for c in workshop_customers())
        return {**out, "scans": len(scans), "also_at_tuning": same, "backups": len(backup.listing(session.home))}

    def doc_file(r: web.Request) -> web.Response:
        d = work.ledger.get(r.match_info["no"])
        if r.match_info["ext"] == "xml":
            return _file(documents.ubl(d), f"{d['no']}.xml", "application/xml")
        return _file(documents.document_pdf(d), f"{d['no']}.pdf", "application/pdf")

    def job_file(r: web.Request) -> web.Response:
        j = work.job(r.match_info["id"])
        return _file(documents.job_pdf(j, work.company(), linked_text(j), r.query.get("prices") != "0"), f"{j['no']}.pdf", "application/pdf")

    def ledger_file(r: web.Request) -> web.Response:
        y = _year(r)
        docs = [d for d in work.ledger.all().values() if d["kind"] != "offerte" and (y is None or d["date"].startswith(f"{y}-"))]
        return _file(documents.ledger_csv(docs), f"facturen-{y or 'alles'}.csv", "text/csv")

    def connected_car(_r) -> dict:
        """What the connected car says about itself, to fill in a new customer car."""
        v = session.vehicle or {}
        info = v.get("vin_info") or {}
        km = next((x.get("value") for x in v.get("values") or [] if isinstance(x, dict) and x.get("key") == "odometer"), None)
        return {"vin": v.get("vin"), "name": " ".join(str(x) for x in (info.get("manufacturer"), info.get("model")) if x), "year": info.get("model_year"),
                "km": round(km) if isinstance(km, (int, float)) and not isinstance(km, bool) else None}

    R, G = app.router, BASE
    R.add_get(f"{G}/work", read(w_overview))
    R.add_put(f"{G}/work", change(lambda r, b: work.enable(b.get("enabled") is True)))
    R.add_put(f"{G}/work/company", change(lambda r, b: work.company(b)))
    R.add_get(f"{G}/work/customers", read(lambda r: {"customers": work.customers(r.query.get("q", "")[:80])}))
    R.add_post(f"{G}/work/customers", change(lambda r, b: work.customer_save(b)))
    R.add_post(f"{G}/work/customers/take-over", change(w_take_over))
    R.add_get(f"{G}/work/customers/{{id}}", read(lambda r: work.customer(r.match_info["id"])))
    R.add_get(f"{G}/work/customers/{{id}}/export", read(w_export))
    R.add_put(f"{G}/work/customers/{{id}}", change(lambda r, b: work.customer_save(b, r.match_info["id"])))
    R.add_delete(f"{G}/work/customers/{{id}}", change(w_erase))
    R.add_get(f"{G}/work/connected", read(connected_car))
    R.add_post(f"{G}/work/cars", change(lambda r, b: work.car_save(b)))
    R.add_put(f"{G}/work/cars/{{id}}", change(lambda r, b: work.car_save(b, r.match_info["id"])))
    R.add_delete(f"{G}/work/cars/{{id}}", change(lambda r, b: work.car_delete(r.match_info["id"])))
    R.add_post(f"{G}/work/jobs", change(lambda r, b: job_view(work.job_save(b))))
    R.add_get(f"{G}/work/jobs/{{id}}", read(lambda r: job_view(work.job(r.match_info["id"]))))
    R.add_put(f"{G}/work/jobs/{{id}}", change(lambda r, b: job_view(work.job_save(b, r.match_info["id"]))))
    R.add_delete(f"{G}/work/jobs/{{id}}", change(lambda r, b: work.job_delete(r.match_info["id"])))
    R.add_get(f"{G}/work/jobs/{{id}}/pdf", read(job_file))
    R.add_post(f"{G}/work/issue", change(lambda r, b: work.issue(b.get("kind"), b)))
    R.add_get(f"{G}/work/documents", read(lambda r: {"documents": work.documents(r.query.get("kind") or None, _year(r)), "problems": work.ledger.check()}))
    R.add_get(f"{G}/work/documents/{{no}}", read(lambda r: work.document(r.match_info["no"])))
    R.add_get(f"{G}/work/documents/{{no}}/{{ext:pdf|xml}}", read(doc_file))
    R.add_post(f"{G}/work/documents/{{no}}/pay", change(lambda r, b: work.pay(r.match_info["no"], b)))
    R.add_delete(f"{G}/work/documents/{{no}}/pay/{{pid}}", change(lambda r, b: work.unpay(r.match_info["no"], r.match_info["pid"])))
    R.add_get(f"{G}/work/ledger.csv", read(ledger_file))
    R.add_get(f"{G}/work/calendar.ics", read(lambda r: _file(fleet.ics(fleet.work_events(work)), "autocan-werk.ics", "text/calendar")))

    # ---- all cars ----------------------------------------------------------------------------------------------
    def calendar(_r) -> web.Response:
        events, skipped = fleet.own_events(session)
        if not events:
            raise BadRequest(_t("Geen enkele herinnering heeft een datum. Alleen kilometers kunnen niet in een agenda.") if skipped else
                             _t("Er staan nog geen herinneringen in je garage."))
        res = _file(fleet.ics(events), "autocan-onderhoud.ics", "text/calendar")
        res.headers["X-AutoCAN-Skipped"] = str(skipped)
        return res

    R.add_get(f"{G}/fleet", read(lambda r: fleet.overview(session, costs, tests)))
    R.add_get(f"{G}/due", read(lambda r: fleet.due(session, work)))
    R.add_get(f"{G}/calendar.ics", read(calendar))
    R.add_post(f"{G}/cars/import", change(lambda r, b: fleet.import_cars(ex, b.get("text")) if b.get("save") is True else fleet.read_cars(b.get("text"))))

    # ---- costs and trips ---------------------------------------------------------------------------------------
    def cost_add(r, b) -> dict:
        car = car_of(r, b)
        costs.add(car["id"], b)
        return costs.view(car)

    def cost_delete(r, _b) -> dict:
        costs.delete(r.match_info["id"])
        return costs.view(car_of(r))

    def factor(r, b) -> dict:
        costs.set_factor(b.get("g_kwh"))
        return costs.view(car_of(r))

    R.add_get(f"{G}/costs", read(lambda r: costs.view(car_of(r))))
    R.add_post(f"{G}/costs", change(cost_add))
    R.add_put(f"{G}/costs/factor", change(factor))
    R.add_delete(f"{G}/costs/{{id}}", change(cost_delete))
    R.add_get(f"{G}/costs.csv", read(lambda r: _file(costs.csv(_year(r)), "autocan-kosten.csv", "text/csv")))
    R.add_get(f"{G}/trips", read(lambda r: {"tags": costs.trip_tags()}))
    R.add_put(f"{G}/trips/{{id}}", change(lambda r, b: costs.tag_trip(r.match_info["id"], b)))
    R.add_get(f"{G}/trips.csv", read(lambda r: _file(costs.trips_csv(_year(r) or work.today().year), "autocan-ritten.csv", "text/csv")))

    # ---- tyres -------------------------------------------------------------------------------------------------
    async def pressures(_r, _b) -> dict:
        if session.jobs.running():
            raise Busy(_t("Er loopt al een meting. Wacht tot die klaar is."))
        return await tyres.read_pressures(session)

    def sets_view(r) -> dict:
        car = car_of(r)
        return {"car": car["id"], "car_name": car["name"], "sets": sets.view(car["id"]), "can_read": len(tyres.commands(session.vehicles.profile())) if session.vehicles else 0}

    def set_delete(r, _b) -> dict:
        sets.delete(r.match_info["id"])
        return {"ok": True}

    R.add_get(f"{G}/tyres", read(sets_view))
    R.add_post(f"{G}/tyres", change(lambda r, b: sets.save_set(car_of(r, b)["id"], b)))
    R.add_post(f"{G}/tyres/read", change(pressures))
    R.add_put(f"{G}/tyres/{{id}}", change(lambda r, b: sets.save_set("", b, r.match_info["id"])))
    R.add_delete(f"{G}/tyres/{{id}}", change(set_delete))
    R.add_post(f"{G}/tyres/{{id}}/event", change(lambda r, b: sets.event(r.match_info["id"], b)))

    # ---- battery -----------------------------------------------------------------------------------------------
    def load_start(_r, _b) -> dict:
        from ...session.core import PollGroup
        session._diag()

        async def run(job: Any) -> None:
            pids = list(session.insights.BATTERY_PIDS)
            session._polls["battery"] = PollGroup(pids, pids, 200)
            try:
                await session._poll_sync()
                job.result = await battery.load_step(session, job)
                tests.keep("load", job.result)
            finally:
                session._polls.pop("battery", None)
                session._request_poll_sync()
        return session.jobs.start("battery_load", run).to_json()

    async def scope(_r, b) -> dict:
        def work_it() -> dict:
            return battery.ripple(*battery.read_scope(b.get("text")))
        res = await asyncio.to_thread(work_it)
        tests.keep("ripple", res)
        return res

    R.add_get(f"{G}/battery", read(lambda r: tests.view(car_of(r)["id"])))
    R.add_post(f"{G}/battery/judge", change(lambda r, b: tests.judge(car_of(r, b)["id"], b, session.insights.last_battery(), session._is_simulation())))
    R.add_post(f"{G}/battery/load", change(load_start))
    R.add_post(f"{G}/battery/ripple", change(scope))

    # ---- acceleration ------------------------------------------------------------------------------------------
    async def arm(_r, b) -> dict:
        kind = b.get("kind", "0-100")
        await session.perf_arm({"kind": kind})
        out = session.perf_json()
        if b.get("reaction") is True:
            wait = drag.green_in()
            session.perf.set_reaction(kind, time.time() + wait)
            out = {**session.perf_json(), "green_in_s": round(wait, 3)}
        return out

    def slip(r) -> web.Response:
        run = drag.find_run(session.perf, r.query.get("t"))
        return _file(drag.slip_pdf(run, ex.garage.active(), session.perf.status()["warning_nl"]), "autocan-tijdbriefje.pdf", "application/pdf")

    R.add_post(f"{G}/drag/arm", change(arm))
    R.add_get(f"{G}/drag/slip.pdf", read(slip))
