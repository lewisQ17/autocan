"""HTTP for the first-test wizard (docs/V4.md pro area "firsttest"). Strictly read-only towards the car; everything that leaves the process is
redacted (VIN partially masked, serials and adapter addresses hidden, no location unless the human opted in).

GET  /api/tune/pro/firsttest/status                      steps, limits, honesty notes, runs, saved reports
POST /api/tune/pro/firsttest/runs {label?, include_gps?}  new run (in memory); include_gps only counts when the human sets it (H)
GET  /api/tune/pro/firsttest/runs · GET /runs/{id}        runs / one run with per-step status + evidence (redacted)
POST /api/tune/pro/firsttest/runs/{id}/steps/{step} {...}  start one step (read-only; one at a time): adapter, buses {window_s?, autobaud?},
                                                          sgw, ecus, obd_pids, mfr_dids {dids[], ecu?}, idle_log {seconds?}, drive_log {seconds?}, health
POST /api/tune/pro/firsttest/runs/{id}/cancel
GET  /api/tune/pro/firsttest/runs/{id}/report?format=json|markdown|both&gps=0|1   redacted report; gps=1 only honoured for the human (H)
POST /api/tune/pro/firsttest/runs/{id}/save H            write the redacted report to <home>/tune/firsttest/
GET  /api/tune/pro/firsttest/reports · GET /reports/{id}  saved reports
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from .firsttest import FirstTest

FIRSTTEST_KEY = web.AppKey("tune_pro_firsttest", FirstTest)


def add_routes(app: web.Application, session: Any, mgr: Any) -> FirstTest:
    from ...server.app import body_json, ok, ui_token_ok

    ft = FirstTest(session, mgr)
    app[FIRSTTEST_KEY] = ft

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def who(r: web.Request) -> str:
        # Fail closed: only a positively verified human (UI token, see is_human) counts as "mens"; everything else,
        # including a local caller without an Authorization header, is treated as an agent.
        return "mens" if is_human(r) else "agent"

    async def h_status(r):
        return ok(ft.status())

    async def h_new(r):
        body = await body_json(r)
        if body.get("include_gps") and not is_human(r):
            body = {**body, "include_gps": False}        # an agent can never switch location on
        return ok(ft.new_run(body, author=who(r)))

    async def h_runs(r):
        return ok(ft.list_runs())

    async def h_run(r):
        return ok(ft.get_run(r.match_info["id"]))

    async def h_step(r):
        body = await body_json(r)
        if not is_human(r) and isinstance(body, dict):
            body = {**body, "autobaud": False}           # trying other bitrates on the car's bus is the human's choice
        return ok(ft.start_step(r.match_info["id"], r.match_info["step"], body, author=who(r)))

    async def h_cancel(r):
        return ok(ft.cancel(r.match_info["id"]))

    async def h_report(r):
        gps = r.query.get("gps") in ("1", "true") and is_human(r)
        rep = ft.report(r.match_info["id"], gps=gps)
        fmt = r.query.get("format", "both")
        if fmt == "json":
            return ok(rep["json"])
        if fmt == "markdown":
            return web.Response(text=rep["markdown"], content_type="text/markdown", charset="utf-8")
        return ok(rep)

    async def h_save(r):
        body = await body_json(r)
        return ok(ft.save(r.match_info["id"], human=is_human(r), gps=bool(body.get("gps")) and is_human(r)))

    async def h_saved(r):
        return ok({"items": ft.list_saved()})

    async def h_saved_one(r):
        return ok(ft.get_saved(r.match_info["id"]))

    p = "/api/tune/pro/firsttest"
    a = app.router
    a.add_get(f"{p}/status", h_status)
    a.add_post(f"{p}/runs", h_new)
    a.add_get(f"{p}/runs", h_runs)
    a.add_get(f"{p}/runs/{{id}}", h_run)
    a.add_post(f"{p}/runs/{{id}}/steps/{{step}}", h_step)
    a.add_post(f"{p}/runs/{{id}}/cancel", h_cancel)
    a.add_get(f"{p}/runs/{{id}}/report", h_report)
    a.add_post(f"{p}/runs/{{id}}/save", h_save)
    a.add_get(f"{p}/reports", h_saved)
    a.add_get(f"{p}/reports/{{id}}", h_saved_one)
    return ft
