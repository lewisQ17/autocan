"""HTTP for "Schrijven met een extern toestel" (docs/research/tune-extwrite.md). H = human only (this process's UI token); an agent
that calls an H route is refused, fail closed (who() / is_human like the first test).

GET  /api/tune/pro/extwrite/status                         notes, what is unknown, vendor claims, advice after writing, jobs
GET  /api/tune/pro/extwrite/jobs · GET /jobs/{id}           jobs / one job (an agent gets progress + redacted comparison only)
POST /api/tune/pro/extwrite/jobs {image, def?, vehicle_id?, reason?}
                                                            H: make the package (policy-checked export, manifest). An agent
                                                            instead files the existing request kind "export" (nothing is made)
GET  /api/tune/pro/extwrite/jobs/{id}/files/{bin|manifest.json|manifest.txt}   H
POST /api/tune/pro/extwrite/jobs/{id}/checklist H           {power_ok, battery_v?, serial, backup_kept, tool, mode, notes?}
POST /api/tune/pro/extwrite/jobs/{id}/snapshot/{before|after}   read-only check (agents may; no DTC clearing, no writes)
POST /api/tune/pro/extwrite/jobs/{id}/finish H              ends the job, records the round trip in the workshop history
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from .extwrite import ExtWrite
from .workshop_routes import WORKSHOP_KEY

EXTWRITE_KEY = web.AppKey("tune_pro_extwrite", ExtWrite)
_CT = {"bin": "application/octet-stream", "manifest.json": "application/json", "manifest.txt": "text/plain"}


def add_routes(app: web.Application, session: Any, mgr: Any) -> ExtWrite:
    from ...server.app import body_json, ok, ui_token_ok

    xw = ExtWrite(session, mgr, workshop=lambda: app.get(WORKSHOP_KEY))
    app[EXTWRITE_KEY] = xw

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def who(r: web.Request) -> str:
        return "mens" if is_human(r) else "agent"

    async def h_status(r):
        return ok(xw.status(human=is_human(r)))

    async def h_jobs(r):
        return ok({"items": xw.list_jobs(human=is_human(r))})

    async def h_job(r):
        return ok(xw.get_job(r.match_info["id"], human=is_human(r)))

    async def h_new(r):
        # Only the human makes a package (create_job refuses everyone else); an agent asks via POST .../request.
        return ok(xw.create_job(await body_json(r), human=is_human(r), author="mens"))

    async def h_request(r):
        # Never makes anything: files a v4.2 request (kind export) that the human approves in the app.
        from ..routes import loopback_agent_name
        name = "mens" if is_human(r) else f"agent:{loopback_agent_name(r) or 'onbekend'}"
        return ok(xw.request_package(await body_json(r), author=name))

    async def h_file(r):
        which = r.match_info["which"]
        data = xw.package_file(r.match_info["id"], which, human=is_human(r))
        return web.Response(body=data, content_type=_CT.get(which, "application/octet-stream"),
                            headers={"Content-Disposition": f'attachment; filename="{r.match_info["id"]}-{which.replace("/", "_")}"'})

    async def h_check(r):
        return ok(xw.set_checklist(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_snap(r):
        return ok(await xw.take_snapshot(r.match_info["id"], r.match_info["phase"], author=who(r)))

    async def h_finish(r):
        return ok(xw.finish(r.match_info["id"], human=is_human(r)))

    p = "/api/tune/pro/extwrite"
    a = app.router
    a.add_get(f"{p}/status", h_status)
    a.add_get(f"{p}/jobs", h_jobs)
    a.add_post(f"{p}/jobs", h_new)
    a.add_post(f"{p}/request", h_request)
    a.add_get(f"{p}/jobs/{{id}}", h_job)
    a.add_get(f"{p}/jobs/{{id}}/files/{{which}}", h_file)
    a.add_post(f"{p}/jobs/{{id}}/checklist", h_check)
    a.add_post(f"{p}/jobs/{{id}}/snapshot/{{phase}}", h_snap)
    a.add_post(f"{p}/jobs/{{id}}/finish", h_finish)
    return xw
