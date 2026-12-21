"""HTTP for the eigen leesmethode (docs/V5.md v5.2). H = human only (this process's UI token + Origin; the server fence
_UI_ONLY_PRO_WRITE refuses agents first, and every H handler checks is_human itself as well).

GET    /api/tune/pro/ownread/status                  forms (no key-file contents), key files + approved, job, notes
GET    /api/tune/pro/ownread/job                     the read job (state, phase, progress, message, image)
POST   /api/tune/pro/ownread/configs              H  save a form (with "id": replace); strict validation
DELETE /api/tune/pro/ownread/configs/{id}         H
POST   /api/tune/pro/ownread/configs/{id}/probe   H  gateway probe: session + requestSeed only, never a key
POST   /api/tune/pro/ownread/configs/{id}/read    H  start the read-only job; the image lands in the image store
POST   /api/tune/pro/ownread/job/cancel           H
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from .ownread import OwnRead

OWNREAD_KEY = web.AppKey("tune_pro_ownread", OwnRead)


def add_routes(app: web.Application, session: Any, mgr: Any) -> OwnRead:
    from ...server.app import body_json, ok, ui_token_ok

    svc = OwnRead(session, mgr)
    mgr.ownread = svc          # manager.on_the_bus() also counts a running own-method read
    app[OWNREAD_KEY] = svc

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    async def h_status(r):
        return ok(svc.status())

    async def h_job(r):
        return ok(svc.job_status())

    async def h_save(r):
        return ok(svc.save_config(await body_json(r), human=is_human(r)))

    async def h_delete(r):
        return ok(svc.delete_config(r.match_info["id"], human=is_human(r)))

    async def h_probe(r):
        return ok(await svc.probe_config(r.match_info["id"], human=is_human(r)))

    async def h_read(r):
        return ok(await svc.start_read(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_cancel(r):
        return ok(svc.cancel(human=is_human(r)))

    p = "/api/tune/pro/ownread"
    a = app.router
    a.add_get(f"{p}/status", h_status)
    a.add_get(f"{p}/job", h_job)
    a.add_post(f"{p}/configs", h_save)
    a.add_delete(f"{p}/configs/{{id}}", h_delete)
    a.add_post(f"{p}/configs/{{id}}/probe", h_probe)
    a.add_post(f"{p}/configs/{{id}}/read", h_read)
    a.add_post(f"{p}/job/cancel", h_cancel)
    return svc
