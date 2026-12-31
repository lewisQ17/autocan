"""HTTP routes of the v8 area flashtools: everything under /api/v8/flashtools/ (docs/V8.md). All of it is for the person at the
screen: every route, reading ones included, checks that (a back-up is the whole content of a computer).

GET  status                     blocks of the method, back-up job, what can be recovered
GET  backups                    list with a freshly computed integrity        GET backups/{id}   the file
POST backups                    {charger_connected} start reading one         POST backups/{id}/restore   choose it as the image
POST recover                    {action: continue|backup, serial}
POST image                      multipart file -> image for the identified computer (.bin .hex .s19 .vbf .odx .pdx)
GET  logs  ·  GET logs/{id}     transfer logs
POST memory                     {start, length, charger_connected?}
GET  configs · POST configs · GET configs/{id} · POST configs/compare {a, b}   a and b: an id or the content of a file
The write itself stays at /api/tune/flash/* (tune/routes.py).
"""
from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from ..i18n import t as _t
from ..server.human import need_human
from ..session.errors import BadRequest, NotFound
from . import modconfig
from .buslog import list_logs, log_path
from .memview import read_memory
from .service import FlashTools

MAX_UPLOAD = 64 * 1024 * 1024
BASE = "/api/v8/flashtools"


def _download(body: bytes, name: str, kind: str = "application/octet-stream") -> web.Response:
    return web.Response(body=body, content_type=kind, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                               "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


async def _file(r: web.Request) -> tuple[str, bytes]:
    if not (r.content_type or "").startswith("multipart/"):
        raise BadRequest(_t("Stuur het bestand als multipart (veld 'file')."))
    async for part in await r.multipart():
        if part.filename is None and part.name != "file":
            continue
        buf = bytearray()
        while chunk := await part.read_chunk(65536):
            buf += chunk
            if len(buf) > MAX_UPLOAD:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD, actual_size=len(buf))
        if buf:
            return part.filename or "bestand", bytes(buf)
    raise BadRequest(_t("Er is geen bestand meegestuurd."))


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    from ..server.app import body_json, ok
    svc = FlashTools(session, tune_mgr)
    home = tune_mgr.home

    async def h_status(_r):
        return ok(await asyncio.to_thread(svc.status))

    async def h_backups(_r):
        return ok(await svc.backups())

    async def h_backup_start(r):
        return ok(await tune_mgr.backup_start(await body_json(r), human=True))

    async def h_backup_file(r):
        name, data = await svc.backup_file(r.match_info["id"])
        return _download(data, name)

    async def h_restore(r):
        return ok(await svc.restore(r.match_info["id"]))

    async def h_recover(r):
        return ok(await svc.recover(await body_json(r)))

    async def h_image(r):
        name, data = await _file(r)
        return ok(await svc.image_from_file(data, name))

    async def h_logs(_r):
        return ok({"items": list_logs(home)})

    async def h_log(r):
        p = log_path(home, r.match_info["id"])
        if p is None:
            raise NotFound(_t("Dit logboek bestaat niet (meer)."))
        return _download(await asyncio.to_thread(p.read_bytes), p.name, "text/plain")

    async def h_memory(r):
        return ok(await read_memory(tune_mgr, await body_json(r)))

    async def h_configs(_r):
        return ok({"items": await asyncio.to_thread(modconfig.list_files, home)})

    async def h_config_start(_r):
        return ok(modconfig.start(session, tune_mgr))

    async def h_config_file(r):
        p = modconfig.path_of(home, r.match_info["id"])
        return _download(await asyncio.to_thread(p.read_bytes), f"autocan-{p.name}", "application/json")

    async def h_compare(r):
        body = await body_json(r)
        return ok(await asyncio.to_thread(lambda: modconfig.compare(modconfig.load(home, body.get("a")), modconfig.load(home, body.get("b")))))

    def human(fn):
        async def handler(r: web.Request) -> web.StreamResponse:
            need_human(r)
            return await fn(r)
        return handler

    a = app.router
    for method, path, fn in (
            ("GET", "status", h_status), ("GET", "backups", h_backups), ("POST", "backups", h_backup_start),
            ("GET", "backups/{id}", h_backup_file), ("POST", "backups/{id}/restore", h_restore), ("POST", "recover", h_recover),
            ("POST", "image", h_image), ("GET", "logs", h_logs), ("GET", "logs/{id}", h_log), ("POST", "memory", h_memory),
            ("GET", "configs", h_configs), ("POST", "configs", h_config_start), ("POST", "configs/compare", h_compare),
            ("GET", "configs/{id}", h_config_file)):
        a.add_route(method, f"{BASE}/{path}", human(fn))
