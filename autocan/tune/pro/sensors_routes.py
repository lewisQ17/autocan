"""HTTP routes of the external-sensor area (wideband lambda, EGT). H = human only (UI token + own Origin for non-GET).

GET  /api/tune/pro/sensors                 status: channels with live counters, supported protocols (honest list), keys on the bus
GET  /api/tune/pro/sensors/protocols       the protocol registry (what is built in, what is unknown)
GET  /api/tune/pro/sensors/log_columns?lambda=1&egt=2   extra columns for the datalogger (name -> SignalBus key)
PUT  /api/tune/pro/sensors H               {channels:[...]} validate + save + apply the channel list
POST /api/tune/pro/sensors/start H         start serial readers and the CAN monitor for the configured channels
POST /api/tune/pro/sensors/stop H
The integrator calls add_routes(app, session, mgr) before the /api/{tail} catch-all and may add `tune/pro/sensors` to _UI_ONLY.
"""
from __future__ import annotations

from ...i18n import t as _t
import logging
from pathlib import Path
from typing import Any

from aiohttp import web

from ...extras.common import JsonStore
from ...session.errors import BadRequest
from .sensors import PROTOCOLS, SensorError, SensorHub, log_columns

log = logging.getLogger("autocan.tune.pro.sensors")
SENSORS_KEY = web.AppKey("tune_pro_sensors", SensorHub)
_P = "/api/tune/pro/sensors"


def add_routes(app: web.Application, session: Any, mgr: Any) -> SensorHub:
    from ...server.app import body_json, ok, ui_token_ok

    hub = SensorHub(session.bus)
    home = Path(getattr(mgr, "home", None) or getattr(session, "home"))
    store = JsonStore(home / "tune" / "pro" / "sensors.json", lambda: {"version": 1, "channels": []})
    try:
        hub.set_channels(store.data.get("channels", []) if isinstance(store.data, dict) else [])
    except SensorError:
        log.warning("opgeslagen sensorconfiguratie ongeldig; genegeerd")
    app[SENSORS_KEY] = hub

    def human(r: web.Request) -> bool:
        return ui_token_ok(r) and (r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None)

    def need_human(r: web.Request) -> None:
        if not human(r):
            raise web.HTTPForbidden(text="Dit kan alleen een mens vanuit de AutoCAN-app zelf doen.")

    async def h_status(_r):
        return ok(hub.status())

    async def h_protocols(_r):
        return ok({"items": PROTOCOLS})

    async def h_cols(r):
        def n(k: str) -> int:
            try:
                return max(0, min(8, int(r.query.get(k, "0"))))
            except ValueError:
                raise BadRequest(_t("{k} moet een geheel getal zijn.", k=k)) from None
        extra, units = log_columns(n("lambda"), n("egt"))
        return ok({"extra": extra, "units": units})

    async def h_put(r):
        need_human(r)
        body = await body_json(r)
        chans = hub.set_channels(body.get("channels", []))
        store.data = {"version": 1, "channels": [c.to_json() for c in chans]}
        store.save()
        return ok(hub.status())

    async def h_start(r):
        need_human(r)
        hub.start_all()
        started_can = False
        adapter = None
        try:
            adapter = session.conn.connected_adapter()
        except Exception:  # noqa: BLE001
            adapter = None
        if adapter is not None:
            try:
                await hub.start_can(adapter)
                started_can = True
            except Exception as e:  # noqa: BLE001 - adapter may not support monitoring
                log.info("CAN-monitor niet gestart: %s", e)
        return ok({**hub.status(), "can_monitor": started_can})

    async def h_stop(r):
        need_human(r)
        hub.stop_all()
        return ok(hub.status())

    app.router.add_get(_P, h_status)
    app.router.add_get(_P + "/protocols", h_protocols)
    app.router.add_get(_P + "/log_columns", h_cols)
    app.router.add_put(_P, h_put)
    app.router.add_post(_P + "/start", h_start)
    app.router.add_post(_P + "/stop", h_stop)
    return hub
