"""HTTP for signal discovery (docs/V4.md pro area "discover"). Read-only towards the car; the only thing that changes state on disk
that matters is confirming a signal (a custom PID + a logger entry), which is human-only (H) or an agent REQUEST the human approves.

GET  /api/tune/pro/discover/status                       limits, recording, traces, honesty notes
POST /api/tune/pro/discover/probe {ecu, dids[]|{from,to}} bounded read-only 0x22 probe (<= 64 DIDs, parked); job via /api/jobs
GET  /api/tune/pro/discover/probe/{id}                   result of a probe (found DIDs, changed between two rounds)
POST /api/tune/pro/discover/record/start {ecu, dids[<=8], per_did_hz?, refs?, name?}   candidates next to known signals
POST /api/tune/pro/discover/record/stop · GET /api/tune/pro/discover/record/status
GET  /api/tune/pro/discover/traces
POST /api/tune/pro/discover/analyse {trace, refs?, min_samples?}   proposals "DID X behaves like boost (r=0.97)" with fit + confidence
GET  /api/tune/pro/discover/proposals?status=&trace=
POST /api/tune/pro/discover/proposals/{id}/confirm H {confirm:true, name, accept_low?, reason?}   -> custom PID + logger entry
POST /api/tune/pro/discover/proposals/{id}/reject H
POST /api/tune/pro/discover/proposals/{id}/request {name, reason}   agent asks; nothing is saved
GET  /api/tune/pro/discover/requests · GET /requests/{id} · POST /requests/{id}/approve H · POST /requests/{id}/reject H
GET  /api/tune/pro/discover/confirmed                    confirmed signals + `log_dids` ready for POST /api/tune/logs/config
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from .discover import DiscoverManager

DISCOVER_KEY = web.AppKey("tune_pro_discover", DiscoverManager)


def add_routes(app: web.Application, session: Any, mgr: Any) -> DiscoverManager:
    from ...server.app import body_json, ok, ui_token_ok

    dm = DiscoverManager(session, mgr)
    app[DISCOVER_KEY] = dm

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def who(r: web.Request) -> str:
        # Fail closed: only a positively verified human (UI token, see is_human) counts as "mens"; everything else,
        # including a local caller without an Authorization header, is treated as an agent.
        return "mens" if is_human(r) else "agent"

    def name_of(r: web.Request) -> str:
        """Who, for the record: "mens" or "agent:<token name>" (the loopback names the token)."""
        from ..routes import loopback_agent_name
        return "mens" if is_human(r) else f"agent:{loopback_agent_name(r) or 'onbekend'}"

    async def h_status(r):
        return ok(dm.status())

    async def h_probe(r):
        return ok(dm.probe_start(await body_json(r), author=who(r)))

    async def h_probe_get(r):
        return ok(dm.probe_result(r.match_info["id"]))

    async def h_rec_start(r):
        return ok(await dm.record_start(await body_json(r), author=who(r), name=name_of(r)))

    async def h_rec_stop(r):
        return ok(await dm.record_stop(author=who(r), name=name_of(r)))

    async def h_rec_status(r):
        return ok(dm.record_status())

    async def h_traces(r):
        return ok({"items": dm.store.list_traces()})

    async def h_analyse(r):
        return ok(dm.analyse(await body_json(r), author=name_of(r)))

    async def h_props(r):
        return ok(dm.list_proposals(status=r.query.get("status") or None, trace=r.query.get("trace") or None))

    async def h_confirm(r):
        return ok(dm.confirm(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_reject_prop(r):
        return ok(dm.reject_proposal(r.match_info["id"], human=is_human(r)))

    async def h_request(r):
        return ok(dm.request_confirm(r.match_info["id"], await body_json(r), author=name_of(r)))

    async def h_reqs(r):
        return ok(dm.list_requests())

    async def h_req(r):
        return ok(dm.get_request(r.match_info["id"]))

    async def h_approve(r):
        return ok(dm.approve_request(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_reject(r):
        return ok(dm.reject_request(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_confirmed(r):
        return ok(dm.confirmed())

    p = "/api/tune/pro/discover"
    a = app.router
    a.add_get(f"{p}/status", h_status)
    a.add_post(f"{p}/probe", h_probe)
    a.add_get(f"{p}/probe/{{id}}", h_probe_get)
    a.add_post(f"{p}/record/start", h_rec_start)
    a.add_post(f"{p}/record/stop", h_rec_stop)
    a.add_get(f"{p}/record/status", h_rec_status)
    a.add_get(f"{p}/traces", h_traces)
    a.add_post(f"{p}/analyse", h_analyse)
    a.add_get(f"{p}/proposals", h_props)
    a.add_post(f"{p}/proposals/{{id}}/confirm", h_confirm)
    a.add_post(f"{p}/proposals/{{id}}/reject", h_reject_prop)
    a.add_post(f"{p}/proposals/{{id}}/request", h_request)
    a.add_get(f"{p}/requests", h_reqs)
    a.add_get(f"{p}/requests/{{id}}", h_req)
    a.add_post(f"{p}/requests/{{id}}/approve", h_approve)
    a.add_post(f"{p}/requests/{{id}}/reject", h_reject)
    a.add_get(f"{p}/confirmed", h_confirmed)
    return dm
