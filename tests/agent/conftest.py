"""Fixtures for the agent tests. Works before and after INTEGRATOR rewired server/app.py and session/core.py: while those
still import the removed autocan.ai package, small stand-ins are installed so the real middleware can be imported."""
from __future__ import annotations

import sys
import types

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer


def _install_stand_ins() -> None:
    try:
        import autocan.server.app  # noqa: F401
        return
    except ModuleNotFoundError as e:
        if "autocan.ai" not in str(e):
            raise
    sys.modules.pop("autocan.server.app", None)
    pkg = types.ModuleType("autocan.ai")
    pkg.__path__ = []  # type: ignore[attr-defined]
    routes = types.ModuleType("autocan.ai.routes")
    routes.add_tool_routes = lambda app, ai: None  # type: ignore[attr-defined]

    class _Ai:
        def __init__(self, session, *a, **k):
            pass

        async def close(self):
            return None

        def status(self):
            return {}

    service = types.ModuleType("autocan.ai.service")
    service.AiService = _Ai  # type: ignore[attr-defined]
    sys.modules.update({"autocan.ai": pkg, "autocan.ai.routes": routes, "autocan.ai.service": service})


_install_stand_ins()

from autocan.agent.routes import add_routes  # noqa: E402
from autocan.agent.service import AgentService  # noqa: E402
from autocan.server.app import UI_TOKEN_KEY, error_mw, guard_mw  # noqa: E402

from .fakes import FakeSession  # noqa: E402

UI_TOKEN = "ui-test-token"


@pytest.fixture
def session(tmp_path):
    return FakeSession(tmp_path)


@pytest.fixture
def svc(session, tmp_path):
    return AgentService(session, home=tmp_path)


@pytest.fixture
def token(svc):
    """A valid agent token (made the way the UI does)."""
    return svc.create_token("Test-agent")["token"]


class Door:
    """HTTP client for the agent routes: `.agent(...)` carries the bearer token, `.ui(...)` the UI token and Origin."""

    def __init__(self, client: TestClient, svc: AgentService, token: str):
        self.c, self.svc, self.token = client, svc, token

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.c.server.port}"

    async def agent(self, method: str, path: str, token: str | None = None, **kw):
        headers = {"Authorization": f"Bearer {token or self.token}", **kw.pop("headers", {})}
        return await self.c.request(method, path, headers=headers, **kw)

    async def ui(self, method: str, path: str, **kw):
        headers = {"X-AutoCAN-UI": UI_TOKEN, "Origin": self.origin, **kw.pop("headers", {})}
        return await self.c.request(method, path, headers=headers, **kw)

    async def call(self, tool: str, args: dict | None = None, **kw):
        r = await self.agent("POST", "/api/agent/call", json={"tool": tool, "args": args or {}}, **kw)
        return r.status, await r.json()


@pytest.fixture
async def door(svc, session, token):
    app = web.Application(middlewares=[guard_mw, error_mw])
    app[UI_TOKEN_KEY] = UI_TOKEN
    add_routes(app, session, service=svc)

    # module endpoints the loopback tools talk to (what VEHICLES/DECODE/FUNCTIONS/EXTRAS will serve)
    async def functions(_r):
        return web.json_response({"car": "x", "items": [
            {"id": "spiegels_inklappen", "name_nl": "Spiegels inklappen bij op slot", "category": "comfort",
             "safety_relevant": False, "can_apply": "via_tool"},
            {"id": "gordelalarm_uit", "name_nl": "Gordelalarm uit", "category": "veiligheid", "safety_relevant": True},
            {"id": "onbekend_ding", "name_nl": "Iets", "category": "comfort"}]})

    async def plan(r):
        return web.json_response({"plan_id": "p-" + r.match_info["id"], "steps_nl": ["doe dit"]})

    async def profile(_r):
        return web.json_response({"make": "Alfa Romeo", "model": "Giulia", "year": 2019, "source_chain": []})

    async def advice(r):
        return web.json_response({"drive": "voorzichtig", "why": r.match_info["code"]})

    async def export_dbc(_r):
        return web.Response(text="VERSION \"\"\n" + "BO_ 1 X: 8 Y\n" * 10, content_type="text/plain")

    async def ui_only_apply(_r):
        return web.json_response({"ok": True})

    async def custom_pids(r):
        if r.method == "POST":
            return web.json_response({"got": await r.json()})
        return web.json_response({"items": []})

    app.router.add_get("/api/functions", functions)
    app.router.add_post("/api/functions/{id}/plan", plan)
    app.router.add_get("/api/vehicle/profile", profile)
    app.router.add_get("/api/dtc/{code}/advice", advice)
    app.router.add_get("/api/decode/export.dbc", export_dbc)
    app.router.add_post("/api/coding/apply", ui_only_apply)
    app.router.add_route("*", "/api/custom-pids", custom_pids)
    server = TestServer(app, host="127.0.0.1")
    client = TestClient(server)
    await client.start_server()
    svc.loopback.remember_port(server.port)
    yield Door(client, svc, token)
    await client.close()
