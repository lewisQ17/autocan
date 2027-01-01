"""HTTP routes of the V9 area networks: everything under /api/v9/networks/ (docs/V9.md).

GET  /modules/{key}/dtc-extra   codes that are building up and the codes a module can set (19 14, 19 0A; reading only)
GET  /bus-hint                  does this bus look like CAN FD while we listen as if it were not?
POST /tp20/find                 which Volkswagen modules open a TP2.0 conversation (the human's)
"""
from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from ...server.app import ok
from ...server.human import need_human

BASE = "/api/v9/networks"
MIN_ERRORS = 50
FD_DATA_RATE = 2_000_000


def bus_hint(session: Any) -> dict:
    """FD frames while we ask in classic frames, or mostly error frames: a controller without FD sees every FD frame as an error."""
    ad = session.conn.connected_adapter()
    if ad is None or ad.kind not in ("pythoncan", "gvret"):
        return {"hint": None}
    errors, fd, good = ad.error_count, ad.fd_count, ad.rx_count - ad.error_count
    hint = None
    if not ad.isotp_fd:
        hint = "fd" if fd else "errors" if errors >= MIN_ERRORS and errors > good else None
    if hint is None:
        return {"hint": None}
    p = session.conn.params or {}
    options = {**p.get("options", {}), "fd": True, "data_bitrate": FD_DATA_RATE, "isotp_fd": True}
    return {"hint": hint, "retry": {"kind": ad.kind, "transport": p.get("transport"), "address": p.get("address"), "options": options}}


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...obdx import workshop

    async def dtc_extra(r: web.Request) -> web.Response:
        return ok(await session.v6.modules.dtc_extra(r.match_info["key"]))

    async def hint(r: web.Request) -> web.Response:
        return ok(bus_hint(session))

    async def tp20_find(r: web.Request) -> web.Response:
        need_human(r)
        return ok(await workshop.find_tp20(session))

    async def quiet(_app: web.Application) -> None:
        modules = getattr(getattr(session, "v6", None), "modules", None)
        if modules is not None:
            try:
                await asyncio.wait_for(modules.stop_periodic(), 3.0)
            except TimeoutError:
                pass
    app.router.add_get(BASE + "/modules/{key}/dtc-extra", dtc_extra)
    app.router.add_get(BASE + "/bus-hint", hint)
    app.router.add_post(BASE + "/tp20/find", tp20_find)
    app.on_cleanup.append(quiet)
