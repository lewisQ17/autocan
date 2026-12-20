"""HTTP for the v7 read-only checks (kilometer-controle and TPMS). Everything here reads; agents may read too.

GET  /api/v7/odocheck/sources | odocheck/last
POST /api/v7/odocheck/run                 read the km values of the modules (read services only) + verdict
GET  /api/v7/tpms/sources | tpms/relearn | tpms/last
POST /api/v7/tpms/read                    read the sensor values (read services only)
"""
from __future__ import annotations

from typing import Any

from aiohttp import web


def add_routes(app: web.Application, session: Any) -> None:
    from ..server.app import ok
    from .odocheck import OdoCheck
    from .tpms import TpmsReader, relearn_recipe

    odo, tpms = OdoCheck(session), TpmsReader(session)
    session.v7_odo, session.v7_tpms = odo, tpms

    async def h_odo_sources(r):
        return ok(odo.sources())

    async def h_odo_last(r):
        return ok(odo.last or {"ok": True, "readings": [], "verdict": None, "read_only": True})

    async def h_odo_run(r):
        return ok(await odo.run())

    async def h_tpms_sources(r):
        return ok(tpms.sources())

    async def h_tpms_relearn(r):
        return ok(relearn_recipe())

    async def h_tpms_last(r):
        return ok(tpms.last or {"ok": True, "sensors": [], "read_only": True})

    async def h_tpms_read(r):
        return ok(await tpms.read())

    p = "/api/v7"
    a = app.router
    a.add_get(f"{p}/odocheck/sources", h_odo_sources)
    a.add_get(f"{p}/odocheck/last", h_odo_last)
    a.add_post(f"{p}/odocheck/run", h_odo_run)
    a.add_get(f"{p}/tpms/sources", h_tpms_sources)
    a.add_get(f"{p}/tpms/relearn", h_tpms_relearn)
    a.add_get(f"{p}/tpms/last", h_tpms_last)
    a.add_post(f"{p}/tpms/read", h_tpms_read)
