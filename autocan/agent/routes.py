"""HTTP routes of the agent door (docs/V3.md). `add_routes(app, session)` registers them; INTEGRATOR calls it before the
`/api/{tail}` catch-all in server/app.py and wires the guard middleware lists (see the notes at the bottom).

    GET    /api/agent/status                 level, tokens, MCP command, examples             (anyone on this computer)
    GET    /api/agent/log?n=                 what agents did                                   (anyone)
    GET    /api/agent/tools                  tools with minimum level, allowed now?            (anyone)
    GET    /api/agent/guide                  the manual for an agent, markdown                 (anyone)
    GET    /api/openapi.json                 OpenAPI 3.1, generated from these routes + tool schemas
    POST   /api/agent/call {tool,args}       run a tool                                        (Bearer token)
    POST   /api/agent/tools/{name} {args}    same, one URL per tool (what the OpenAPI file lists) (Bearer token)
    PUT    /api/agent/level {level,share_vin?}                                                 (UI token only)
    POST   /api/agent/tokens {name}          secret returned once                              (UI token only)
    DELETE /api/agent/tokens/{id}                                                              (UI token only)
    GET    /api/agent/proposals                                                                (anyone)
    POST   /api/agent/proposals/{id}/approve {confirm:true} | /reject                          (UI token only)

"UI token only" is enforced here, not only by the middleware: the request must carry the per-process UI token (the page the
app serves knows it, an agent does not), the app's own Origin, and no agent credentials. An agent that holds a bearer token
cannot use it on these routes even if it somehow had the UI token too.
"""
from __future__ import annotations

from ..i18n import t as _t
import hmac
from typing import Any

from aiohttp import web

from ..core.model import Blocked
from ..session.errors import BadRequest
from .guide import build_guide
from .openapi import build_openapi
from .service import HTTP_STATUS, AgentAuthError, AgentRateLimited, AgentService

AGENT_KEY = web.AppKey("agent_service", AgentService)
UI_ONLY_MSG = "Dit kan alleen een mens vanuit de AutoCAN-app zelf doen. Een agent kan zijn eigen rechten niet wijzigen."
# (method, path) pairs that need the UI token; the OpenAPI file marks them and INTEGRATOR's guard lists must match
UI_ONLY_ROUTES = (("PUT", "/api/agent/level"), ("POST", "/api/agent/tokens"), ("DELETE", "/api/agent/tokens/{id}"),
                  ("POST", "/api/agent/proposals/{id}/approve"), ("POST", "/api/agent/proposals/{id}/reject"))


def bearer(request: web.Request) -> str | None:
    header = request.headers.get("Authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def require_ui(request: web.Request) -> None:
    from ..server.app import ui_token_ok
    if not (ui_token_ok(request) and request.headers.get("Origin") is not None):
        raise Blocked(UI_ONLY_MSG)


def _port(request: web.Request) -> int | None:
    sock = request.transport.get_extra_info("sockname") if request.transport is not None else None
    return sock[1] if sock and len(sock) > 1 else None


def add_routes(app: web.Application, session: Any, *, service: AgentService | None = None) -> AgentService:
    from ..server.app import body_json, jerr, ok
    from ..server.hub import safe_dumps

    svc = service if service is not None else AgentService(session)
    app[AGENT_KEY] = svc

    def remember(request: web.Request) -> None:
        svc.loopback.remember_port(_port(request))

    async def h_status(r: web.Request) -> web.Response:
        remember(r)
        return ok(svc.status(_port(r)))

    async def h_log(r: web.Request) -> web.Response:
        try:
            n = int(r.query.get("n", "100"))
        except ValueError:
            raise BadRequest(_t("n moet een getal zijn.")) from None
        return ok({"items": svc.activity(n)})

    async def h_tools(r: web.Request) -> web.Response:
        return ok(svc.tool_list())

    async def h_guide(r: web.Request) -> web.Response:
        remember(r)
        return web.Response(text=build_guide(svc.store.level, _port(r)), content_type="text/markdown", charset="utf-8",
                            headers={"Cache-Control": "no-store"})

    async def h_openapi(r: web.Request) -> web.Response:
        return web.json_response(build_openapi(r.app, svc.store.level), dumps=safe_dumps,
                                 headers={"Cache-Control": "no-store"})

    async def run_call(r: web.Request, tool: Any, args: Any, rationale: Any) -> web.Response:
        remember(r)
        try:
            res = await svc.call(bearer(r), tool, args, rationale=rationale)
        except AgentAuthError as e:
            resp = jerr(401, "unauthorized", str(e))
            resp.headers["WWW-Authenticate"] = 'Bearer realm="autocan-agent"'
            return resp
        except AgentRateLimited as e:
            resp = jerr(429, "busy", str(e))
            resp.headers["Retry-After"] = "5"
            return resp
        return web.json_response(res, status=HTTP_STATUS.get(res["status"], 422), dumps=safe_dumps)

    async def h_call(r: web.Request) -> web.Response:
        body = await body_json(r)
        return await run_call(r, body.get("tool"), body.get("args"), body.get("rationale"))

    async def h_tool(r: web.Request) -> web.Response:
        return await run_call(r, r.match_info["name"], await body_json(r), None)

    async def h_level(r: web.Request) -> web.Response:
        require_ui(r)
        body = await body_json(r)
        return ok(svc.set_level(body.get("level"), body.get("share_vin")))

    async def h_token_create(r: web.Request) -> web.Response:
        require_ui(r)
        body = await body_json(r)
        return ok(svc.create_token(body.get("name")))

    async def h_token_delete(r: web.Request) -> web.Response:
        require_ui(r)
        return ok(svc.delete_token(r.match_info["id"]))

    async def h_proposals(r: web.Request) -> web.Response:
        return ok({"items": svc.list_proposals()})

    async def h_approve(r: web.Request) -> web.Response:
        require_ui(r)
        return ok(await svc.approve(r.match_info["id"], await body_json(r), from_ui=True))

    async def h_reject(r: web.Request) -> web.Response:
        require_ui(r)
        return ok(svc.reject(r.match_info["id"]))

    a = app.router
    a.add_get("/api/agent/status", h_status)
    a.add_get("/api/agent/log", h_log)
    a.add_get("/api/agent/tools", h_tools)
    a.add_get("/api/agent/guide", h_guide)
    a.add_get("/api/openapi.json", h_openapi)
    a.add_post("/api/agent/call", h_call)
    a.add_post("/api/agent/tools/{name}", h_tool)
    a.add_put("/api/agent/level", h_level)
    a.add_post("/api/agent/tokens", h_token_create)
    a.add_delete("/api/agent/tokens/{id}", h_token_delete)
    a.add_get("/api/agent/proposals", h_proposals)
    a.add_post("/api/agent/proposals/{id}/approve", h_approve)
    a.add_post("/api/agent/proposals/{id}/reject", h_reject)

    async def on_cleanup(_app: web.Application) -> None:
        await svc.close()

    app.on_cleanup.append(on_cleanup)
    return svc


# Notes for INTEGRATOR (server/app.py guard_mw), also in the final report:
#   * _MCP_ALLOWED must match ^/api/agent/(call|tools)$ : the MCP bridge sends X-AutoCAN-Client and only uses those two.
#   * _UI_ONLY needs the five UI_ONLY_ROUTES above (these routes already refuse without the UI token themselves).
#   * `Authorization: Bearer` requests never need the UI header; do not let the Origin rules reject a missing Origin on
#     /api/agent/call (curl and agent frameworks send none).
