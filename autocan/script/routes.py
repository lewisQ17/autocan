"""HTTP routes of the script library. INTEGRATOR wires them in with:

    from ..script.routes import add_routes as add_script_library_routes
    add_script_library_routes(app, session)

and should do that BEFORE the existing `GET /api/scripts/{id}` route is registered, so `/api/scripts/library` and
`/api/scripts/export.zip` can never be read as a script id (aiohttp 3.14 already prefers plain paths over `{id}` patterns;
do not rely on that).

GET    /api/scripts/library[?category=&q=&compatible=ja|deels|nee]   the library with a compatibility verdict per script
GET    /api/scripts/library/{id}                                     one script
POST   /api/scripts/library/{id}/install                             copy it into the user's scripts (OFF)
POST   /api/scripts/check            {text}                          compatibility of any script text (never installs)
POST   /api/scripts/upload           multipart `file` (.script or .zip), or a raw body with ?filename=
GET    /api/scripts/export.zip                                        all the user's scripts as a zip
GET    /api/scripts/packs                                             one-tap packs, with what fits THIS car, before anything is loaded
GET    /api/scripts/packs/{id}                                        one pack
POST   /api/scripts/packs/{id}/install                                copy the fitting scripts of a pack into the user's scripts (OFF)
GET    /api/scripts/{id}/download                                     one of the user's scripts as a `.script` file
GET    /api/scripts/library/{id}/download                             one library script as a `.script` file

Installing and uploading only ever add scripts that are OFF. Switching a script on stays a separate human step
(`POST /api/scripts/{id}/enable`), and a script can only reach the car through learned actions and the Guard.
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from ..session.errors import BadRequest
from . import packs
from .library.manager import LibraryManager, context_from_session

LIBRARY_KEY = web.AppKey("script_library_manager", LibraryManager)


def build_manager(session: Any) -> LibraryManager:
    return LibraryManager(session.scripts, lambda: context_from_session(session))


def add_routes(app: web.Application, session: Any, manager: LibraryManager | None = None) -> LibraryManager:
    from ..server.app import body_json, ok      # lazy: server.app imports the session layer

    mgr = manager or build_manager(session)
    app[LIBRARY_KEY] = mgr

    async def read_upload(r: web.Request) -> tuple[str, bytes]:
        """(filename, bytes) of the upload; stops reading as soon as it is over the size limit."""
        limit = packs.MAX_UPLOAD_BYTES
        if r.content_length is not None and r.content_length > limit + 64 * 1024:
            raise BadRequest(f"Het bestand is te groot (maximum {limit // 1024 // 1024} MB).")
        if (r.content_type or "").startswith("multipart/"):
            reader = await r.multipart()
            async for part in reader:
                if part.filename is None and part.name != "file":
                    continue
                buf = bytearray()
                while True:
                    chunk = await part.read_chunk(64 * 1024)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > limit:
                        raise BadRequest(f"Het bestand is te groot (maximum {limit // 1024 // 1024} MB).")
                return part.filename or "script.script", bytes(buf)
            raise BadRequest("Stuur een bestand mee in het veld 'file'.")
        buf = bytearray()
        async for chunk in r.content.iter_chunked(64 * 1024):
            buf += chunk
            if len(buf) > limit:
                raise BadRequest(f"Het bestand is te groot (maximum {limit // 1024 // 1024} MB).")
        return (r.query.get("filename") or "script.script")[:120], bytes(buf)

    async def h_list(r: web.Request) -> web.Response:
        q = r.query
        compat = q.get("compatible")
        if compat is not None and compat not in ("ja", "deels", "nee"):
            raise BadRequest("'compatible' moet ja, deels of nee zijn.")
        return ok(mgr.listing(category=(q.get("category") or None), query=q.get("q"), compatible=compat))

    async def h_get(r: web.Request) -> web.Response:
        return ok(mgr.get(r.match_info["id"]))

    async def h_install(r: web.Request) -> web.Response:
        return ok(mgr.install(r.match_info["id"]))

    async def h_check(r: web.Request) -> web.Response:
        body = await body_json(r)
        return ok(mgr.check_text(body.get("text")))

    async def h_upload(r: web.Request) -> web.Response:
        filename, data = await read_upload(r)
        return ok(await mgr.upload_async(filename, data))

    async def h_export(_r: web.Request) -> web.Response:
        data = mgr.export_zip()                  # small and read-only; on the event loop so the engine's store is never read from a thread
        return web.Response(body=data, content_type="application/zip",
                            headers={"Content-Disposition": 'attachment; filename="autocan-scripts.zip"',
                                     "Cache-Control": "no-store"})

    async def h_packs(_r: web.Request) -> web.Response:
        return ok(mgr.packs_listing())

    async def h_pack(r: web.Request) -> web.Response:
        return ok(mgr.pack(r.match_info["id"]))

    async def h_pack_install(r: web.Request) -> web.Response:
        return ok(mgr.install_pack(r.match_info["id"]))

    def _file(name: str, text: str) -> web.Response:
        return web.Response(body=text.encode("utf-8"), content_type="text/plain", charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    async def h_download(r: web.Request) -> web.Response:
        return _file(*mgr.script_text(r.match_info["id"]))

    async def h_library_download(r: web.Request) -> web.Response:
        return _file(*mgr.library_text(r.match_info["id"]))

    app.router.add_get("/api/scripts/library", h_list)
    app.router.add_get("/api/scripts/library/{id}", h_get)
    app.router.add_post("/api/scripts/library/{id}/install", h_install)
    app.router.add_post("/api/scripts/check", h_check)
    app.router.add_post("/api/scripts/upload", h_upload)
    app.router.add_get("/api/scripts/export.zip", h_export)
    app.router.add_get("/api/scripts/packs", h_packs)
    app.router.add_get("/api/scripts/packs/{id}", h_pack)
    app.router.add_post("/api/scripts/packs/{id}/install", h_pack_install)
    app.router.add_get("/api/scripts/library/{id}/download", h_library_download)
    app.router.add_get("/api/scripts/{id}/download", h_download)
    return mgr
