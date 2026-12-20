"""Tiny stand-in backend for UI tests of the *real* (non-mock) client path.

Serves autocan/web statically plus a handful of /api endpoints from docs/API.md, a WebSocket that can be
dropped on command (/__drop_ws, /__allow_ws) and counters (/__stats). Not part of the product.
usage: python fake_server.py <port>
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

from aiohttp import WSMsgType, web

WEB = Path(__file__).resolve().parents[2] / "autocan" / "web"
log = logging.getLogger("autocan.tests.fake_server")

STATE = {
    "conn": {"state": "disconnected", "detail": None, "adapter": None, "since": time.time()},
    "vehicle": None, "jobs": [],
    "live": {"running": False, "pids": [], "interval_ms": 250},
    "monitor": {"running": False, "bus": None, "fps": 0.0, "dropped": 0},
    "recording": {"running": False, "name": None, "frames": 0, "bytes": 0},
    "scripts": {"running": False, "enabled": [], "estop": False, "warnings": []},
    "settings": {"auto_reconnect": True, "live_interval_ms": 250, "allow_send": False, "allow_write": False,
                 "units": "metric", "default_bus_bitrate": 500000, "theme": "dark"},
    "version": "test",
}


def make_app() -> web.Application:
    app = web.Application()
    app["allow_ws"] = True
    app["sockets"] = set()
    app["stats"] = {"state_gets": 0, "ws_opens": 0, "ui_header": 0}

    async def sgw(req):
        if req.headers.get("X-AutoCAN-UI") == "1":
            req.app["stats"]["ui_header"] += 1
        return web.json_response({"setting": "auto", "detected": {"state": "onbekend", "evidence": []},
                                  "effective": "onbekend", "effects": []})

    async def index(_req):
        return web.FileResponse(WEB / "index.html")

    async def state(req):
        req.app["stats"]["state_gets"] += 1
        if req.headers.get("X-AutoCAN-UI") == "1":
            req.app["stats"]["ui_header"] += 1
        return web.json_response(STATE)

    async def discover(_req):
        # Simulates an unhandled server error: the UI must not show this text.
        return web.json_response({"error": 'Traceback (most recent call last):\n  File "x.py", line 1\nKeyError: boom',
                                  "code": "internal"}, status=500)

    async def dtc(_req):
        return web.json_response({"dtcs": [], "read_at": None})

    async def logs(_req):
        return web.json_response({"lines": [{"t": time.time(), "level": "INFO", "msg": "fake server"}]})

    async def pids(_req):
        return web.json_response({"pids": []})

    async def ws(req):
        if not req.app["allow_ws"]:
            return web.Response(status=503, text="no")
        sock = web.WebSocketResponse(heartbeat=None)
        await sock.prepare(req)
        req.app["stats"]["ws_opens"] += 1
        req.app["sockets"].add(sock)
        try:
            await sock.send_json({"type": "state", "data": STATE})
            async for msg in sock:
                if msg.type == WSMsgType.TEXT and '"ping"' in msg.data:
                    await sock.send_json({"type": "pong"})
        finally:
            req.app["sockets"].discard(sock)
        return sock

    async def drop(req):
        req.app["allow_ws"] = False
        for s in list(req.app["sockets"]):
            await s.close()
        return web.json_response({"ok": True})

    async def allow(req):
        req.app["allow_ws"] = True
        return web.json_response({"ok": True})

    async def stats(req):
        return web.json_response(req.app["stats"])

    app.router.add_get("/", index)
    app.router.add_get("/api/state", state)
    app.router.add_get("/api/discover", discover)
    app.router.add_get("/api/dtc", dtc)
    app.router.add_get("/api/log", logs)
    app.router.add_get("/api/pids", pids)
    app.router.add_get("/api/sgw", sgw)
    app.router.add_get("/api/ws", ws)
    app.router.add_get("/__drop_ws", drop)
    app.router.add_get("/__allow_ws", allow)
    app.router.add_get("/__stats", stats)
    app.router.add_static("/", WEB, show_index=False)
    return app


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    port = int(sys.argv[1])
    web.run_app(make_app(), host="127.0.0.1", port=port, print=None)


if __name__ == "__main__":
    main()
