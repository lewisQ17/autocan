"""Routes van de gereedschappen (leren, vervangen, rapport, displays) onder /api/v6/. H = alleen een mens (UI-token + Origin);
package a zet de poort ook in server/app.py (_UI_ONLY_V6), en elke H-route controleert hier zelf nog eens.

Bewaart de objecten op session.v6: learn, replace, report, displays (+ runner).
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from aiohttp import web

from ..core.model import Blocked
from ..session.errors import BadRequest
from .displays import DisplayRunner, DisplayStore
from .owner_store import OwnerRecipeStore
from .replace import ModuleReplacement
from .report import WorkshopReport
from .taplearn import TapLearner

_HUMAN_MSG = "Dit kan alleen een mens vanuit de AutoCAN-app zelf doen."


def add_routes(app: web.Application, session: Any) -> SimpleNamespace:
    from ..server.app import body_json, ok, ui_token_ok
    from ..session.paths import home as _home

    home = _home()
    v6 = getattr(session, "v6", None)
    if v6 is None:
        v6 = session.v6 = SimpleNamespace()
    owner = getattr(v6, "owner", None) or OwnerRecipeStore(home)
    v6.owner = owner
    v6.learn = TapLearner(session, home, owner)
    v6.replace = ModuleReplacement(session, home)
    v6.report = WorkshopReport(session, home)
    store = DisplayStore(home)
    v6.displays = store
    v6.display_runner = runner = DisplayRunner(session, store)

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def human(r: web.Request) -> bool:
        if not is_human(r):
            raise Blocked(_HUMAN_MSG)
        return True

    P = "/api/v6"
    a = app.router

    def route(method: str, path: str, handler):
        a.add_route(method, f"{P}/{path}", handler)

    # ---- leren --------------------------------------------------------------------------------------------
    async def tap_start(r):
        human(r)
        b = await body_json(r)
        return ok(await v6.learn.start(b.get("bus"), b.get("tool_nl"), b.get("label_nl")))

    async def tap_mark(r):
        human(r)
        return ok(v6.learn.mark((await body_json(r)).get("label_nl")))

    async def tap_stop(r):
        human(r)
        return ok(await v6.learn.stop())

    async def tap_status(r):
        return ok(v6.learn.status())

    async def traces(r):
        return ok({"items": v6.learn.traces()})

    async def trace(r):
        return ok(v6.learn.trace(r.match_info["id"]))

    async def draft(r):
        b = await body_json(r)
        return ok(v6.learn.draft(r.match_info["id"], b.get("from_seq"), b.get("to_seq"), b.get("name_nl"), b.get("kind")))

    async def draft_confirm(r):
        return ok(v6.learn.confirm(r.match_info["id"], human=human(r)))

    async def learn_recipes(r):
        from .catalog import recipe_public
        return ok({"items": [recipe_public(x) for x in owner.list_valid()]})

    async def learn_delete(r):
        human(r)
        owner.delete(r.match_info["id"])
        return ok({"ok": True})

    route("POST", "learn/tap/start", tap_start)
    route("POST", "learn/tap/mark", tap_mark)
    route("POST", "learn/tap/stop", tap_stop)
    route("GET", "learn/tap/status", tap_status)
    route("GET", "learn/traces", traces)
    route("GET", "learn/traces/{id}", trace)
    route("POST", "learn/traces/{id}/draft", draft)
    route("POST", "learn/drafts/{id}/confirm", draft_confirm)
    route("GET", "learn/recipes", learn_recipes)
    route("DELETE", "learn/recipes/{id}", learn_delete)

    # ---- vervangen ----------------------------------------------------------------------------------------
    async def rep_candidates(r):
        return ok(v6.replace.candidates())

    async def rep_snapshot(r):
        b = await body_json(r)
        return ok(await v6.replace.snapshot(r.match_info["key"], b.get("dids")))

    async def rep_plan(r):
        b = await body_json(r)
        return ok(await v6.replace.plan(r.match_info["key"], b.get("snapshot_id"), b.get("index_base")))

    async def rep_apply(r):
        h = human(r)
        b = await body_json(r)
        return ok(await v6.replace.apply(r.match_info["id"], human=h, charger_connected=b.get("charger_connected") is True))

    async def rep_undo(r):
        h = human(r)
        b = await body_json(r)
        return ok(await v6.replace.undo(r.match_info["id"], human=h, charger_connected=b.get("charger_connected") is True))

    route("GET", "replace/candidates", rep_candidates)
    route("POST", "replace/{key}/snapshot", rep_snapshot)
    route("POST", "replace/{key}/plan", rep_plan)
    route("POST", "replace/plans/{id}/apply", rep_apply)
    route("POST", "replace/plans/{id}/undo", rep_undo)

    # ---- rapport ------------------------------------------------------------------------------------------
    async def rp_list(r):
        return ok({"items": v6.report.list()})

    async def rp_start(r):
        human(r)
        return ok(await v6.report.start((await body_json(r)).get("label")))

    async def rp_finish(r):
        human(r)
        return ok(await v6.report.finish(r.match_info["id"]))

    async def rp_get(r):
        return ok(v6.report.get(r.match_info["id"]))

    async def rp_html(r):
        return web.Response(text=v6.report.to_html(r.match_info["id"]), content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-store"})

    async def rp_pdf(r):
        from .pdf_report import render_report_pdf
        rid = r.match_info["id"]
        rep = v6.report.get(rid)
        veh = getattr(session, "vehicle", None) or {}
        # The report keeps only the masked VIN of its own car. The full VIN is printed only for the human in the app, and only
        # when the car connected now is that same car (masks match); otherwise the report's masked VIN, never another car's.
        from .report import mask_vin
        live = veh.get("vin")
        same = isinstance(live, str) and mask_vin(live) == rep.get("vin_masked")
        full = r.query.get("vin") == "full" and same and is_human(r)
        pdf = render_report_pdf(rep, vin=live if full else None, mask=not full,
                                adapter=veh.get("adapter_name") if same else None)
        return web.Response(body=pdf, content_type="application/pdf",
                            headers={"Content-Disposition": f'attachment; filename="werkplaatsrapport-{rid}.pdf"', "Cache-Control": "no-store"})

    route("GET", "reports", rp_list)
    route("GET", "report/{id}.pdf", rp_pdf)
    route("POST", "report/start", rp_start)
    route("POST", "report/{id}/finish", rp_finish)
    route("GET", "report/{id}.html", rp_html)
    route("GET", "report/{id}", rp_get)

    # ---- displays -----------------------------------------------------------------------------------------
    async def d_list(r):
        return ok({"items": store.list(), "running": runner.running()})

    async def d_put(r):
        human(r)
        return ok(store.put(r.match_info["id"], await body_json(r)))

    async def d_delete(r):
        human(r)
        await runner.stop(r.match_info["id"])
        store.delete(r.match_info["id"])
        return ok({"ok": True})

    async def d_start(r):
        return ok(await runner.start(r.match_info["id"]))

    async def d_stop(r):
        return ok(await runner.stop(r.match_info["id"]))

    async def d_rec_start(r):
        return ok(runner.record_start(r.match_info["id"]))

    async def d_rec_stop(r):
        return ok(runner.record_stop(r.match_info["id"]))

    async def d_recs(r):
        return ok({"items": store.recordings()})

    async def d_rec(r):
        return ok(store.recording(r.match_info["rid"]))

    route("GET", "displays", d_list)
    route("GET", "displays/recordings", d_recs)
    route("GET", "displays/recordings/{rid}", d_rec)
    route("PUT", "displays/{id}", d_put)
    route("DELETE", "displays/{id}", d_delete)
    route("POST", "displays/{id}/start", d_start)
    route("POST", "displays/{id}/stop", d_stop)
    route("POST", "displays/{id}/record/start", d_rec_start)
    route("POST", "displays/{id}/record/stop", d_rec_stop)
    return v6
