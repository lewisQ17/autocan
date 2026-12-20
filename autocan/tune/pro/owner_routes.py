"""HTTP routes of "Eigen methode en sleutel" (docs/V7.md §3-§4; screen web/js/screens/v7/owner.js). Logic: tune/owner.py.

GET    /api/v7/owner                         H  {methods, key_files, checksum_defs: [{id, name, file, sha256, approved, state}],
                                                 enabled, dir, warning_nl}; lists files and pins, never imports anything
POST   /api/v7/owner/{methods|key_files}     H  {name, path | content_b64, sha256, confirm: true} -> row (copied into <home>,
                                                 sha256 checked and pinned; the code runs only later, via tune/plugins.py)
POST   /api/v7/owner/{kind}/{id}/approve     H  {sha256, confirm: true} -> row (re-pin a file in <home> after it changed)
DELETE /api/v7/owner/{kind}/{id}             H  -> {ok: true} (file and pin removed)
H = human only: UI token (and Origin for changes). Fenced twice: server/app.py _UI_ONLY_V7 and here. Agents/MCP/scripts never.
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from .. import owner


def add_routes(app: web.Application, session: Any, mgr: Any) -> None:
    from ...core.model import Blocked
    from ...server.app import body_json, ok, ui_token_ok

    def human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def need_human(r: web.Request) -> None:
        if not human(r):
            raise Blocked(owner.HUMAN_NL)

    async def h_list(r):
        need_human(r)
        return ok(owner.listing(mgr))

    async def h_add(r):
        need_human(r)
        return ok(owner.register(mgr, r.match_info["kind"], await body_json(r), human=human(r)))

    async def h_approve(r):
        need_human(r)
        return ok(owner.approve(mgr, r.match_info["kind"], r.match_info["id"], await body_json(r), human=human(r)))

    async def h_delete(r):
        need_human(r)
        return ok(owner.remove(mgr, r.match_info["kind"], r.match_info["id"], human=human(r)))

    a = app.router
    a.add_get("/api/v7/owner", h_list)
    a.add_post("/api/v7/owner/{kind}", h_add)
    a.add_post("/api/v7/owner/{kind}/{id}/approve", h_approve)
    a.add_delete("/api/v7/owner/{kind}/{id}", h_delete)
