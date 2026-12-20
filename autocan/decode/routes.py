"""HTTP routes of automatic decoding. `add_routes(app, session)` before the /api catch-all; expects `session.decode`."""
from __future__ import annotations

from typing import Any

from aiohttp import web

from ..session.errors import BadRequest


def add_routes(app: web.Application, session: Any, *, ok: Any = None, body_json: Any = None) -> None:
    """`ok` and `body_json` default to server.app's (which enforce the JSON content type); tests may pass their own."""
    if ok is None or body_json is None:
        from ..server import app as server_app      # lazy: server.app imports the session layer

        ok, body_json = ok or server_app.ok, body_json or server_app.body_json

    def mgr():
        return session.decode

    async def h_status(_r: web.Request) -> web.Response:
        return ok(mgr().status())

    async def h_start(r: web.Request) -> web.Response:
        body = await body_json(r)
        if body.get("reset") is True:
            mgr().reset()
        # Decoding reads what the monitor sees: "start met meekijken" must not leave a beginner with a silent dead end
        # (docs/V3.md: runs while the monitor is on). The monitor only listens; an adapter that cannot says so in Dutch.
        start_monitor = getattr(session, "monitor_start", None)
        if callable(start_monitor) and getattr(session, "monitor_running", True) is False:
            await start_monitor({})
        return ok(await mgr().start())

    async def h_stop(_r: web.Request) -> web.Response:
        return ok(await mgr().stop())

    async def h_messages(_r: web.Request) -> web.Response:
        return ok(mgr().messages())

    async def h_summary(_r: web.Request) -> web.Response:
        return ok(mgr().summary())

    async def h_changed(r: web.Request) -> web.Response:
        since: float | None = None
        if "since" in r.query:
            try:
                since = float(r.query["since"])
            except ValueError:
                raise BadRequest("'since' moet een getal zijn.") from None
        return ok(mgr().changed(since))

    async def h_bitflips(r: web.Request) -> web.Response:
        q = r.query
        try:
            bus, arb_id = int(q.get("bus", "0")), int(q["id"])
        except (KeyError, ValueError):
            raise BadRequest("Geef 'bus' en 'id' als getallen (id decimaal).") from None
        x = {"1": True, "true": True, "0": False, "false": False}.get(q.get("x", ""))
        return ok(mgr().bitflips(bus, arb_id, x))

    async def h_label(r: web.Request) -> web.Response:
        return ok(mgr().label(await body_json(r)))

    async def h_action(r: web.Request) -> web.Response:
        return ok(await mgr().action(await body_json(r)))

    async def h_dbc(_r: web.Request) -> web.Response:
        return web.Response(text=mgr().export_dbc(), content_type="text/plain",
                            headers={"Content-Disposition": 'attachment; filename="autocan_ontcijferd.dbc"'})

    async def h_json(_r: web.Request) -> web.Response:
        resp = ok(mgr().export_json())
        resp.headers["Content-Disposition"] = 'attachment; filename="autocan_ontcijferd.json"'
        return resp

    app.router.add_get("/api/decode/status", h_status)
    app.router.add_post("/api/decode/start", h_start)
    app.router.add_post("/api/decode/stop", h_stop)
    app.router.add_get("/api/decode/messages", h_messages)
    app.router.add_get("/api/decode/summary", h_summary)
    app.router.add_get("/api/decode/changed", h_changed)
    app.router.add_get("/api/decode/bitflips", h_bitflips)
    app.router.add_post("/api/decode/label", h_label)
    app.router.add_post("/api/decode/action", h_action)
    app.router.add_get("/api/decode/export.dbc", h_dbc)
    app.router.add_get("/api/decode/export.json", h_json)
