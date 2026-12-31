"""HTTP routes of the Tunen module (docs/V4.md, section HTTP). Wired in server/app.py before the /api/{tail} catch-all.

H = human only: the request must carry this process's UI token (never an agent's Authorization or the MCP marker) and,
for anything but GET, our own Origin. TuneManager checks `human` a second time.

GET    /api/tune/status                     ident, family, plugins, limits, profiles, honesty notes, pending journal
POST   /api/tune/ident                      read-only identification (0x22) {address?}
GET    /api/tune/families
GET    /api/tune/images · POST (multipart file+label) · POST /images/{id}/stock H · DELETE /images/{id} H
GET    /api/tune/defs · POST (multipart file [+ base_address]) · PUT /defs/{id}/roles H {table, role}
GET    /api/tune/tables?image=&def= · GET /api/tune/table?image=&def=&name=
POST   /api/tune/check {image,def,edits,profile?} · POST /api/tune/apply H · GET /api/tune/diff?a=&b=&def=
POST   /api/tune/propose {profile,image,def}  (from an agent it becomes a stored proposal; never applied)
PUT    /api/tune/limits H {drivetrain_limit_nm, profile?, confirm:true} · PUT /api/tune/plugins H {enabled, confirm}
GET    /api/tune/export/{id}?def= H         zip: image + manifest.json
POST   /api/tune/logs/start {name,hz} · POST /api/tune/logs/stop · GET /api/tune/logs · GET /api/tune/logs/{id}/health?baseline=
POST   /api/tune/flash/backup H · /flash/preflight H · /flash/start H · /flash/abort H · /flash/dismiss H · GET /flash/status

v4.1 AI loop (docs/V4.md "v4.1 AI-lus"; agents read at level 1, log/propose/werkboek at level 2; never apply):
GET/POST /api/tune/logs/config               what the next log records (columns, hz, extra bus keys, read-only DIDs 0x22)
GET    /api/tune/logs/live?since=&max=&wait=  rows of the running log after a cursor (+ events); wait <= 10 s long-poll
GET    /api/tune/logs/now                     newest row of the running log
POST   /api/tune/logs/import                  multipart file (+ name, mapping, units, time_column, hz, role H, session)
                                              or JSON {csv, name?, mapping?, units?, time_column?, hz?, session?}
GET    /api/tune/logs/{id}/query?columns=&t_from=&t_to=&max_points=&where=
GET    /api/tune/logs/compare?a=&b=           per WOT window stats + per rpm bin differences
POST   /api/tune/logs/{id}/notes {t, text}
POST   /api/tune/edits/propose {image, def, edits[{table,row,col,value,reason}], session?, note?, profile?}
GET    /api/tune/proposals
GET/POST /api/tune/sessions · GET /api/tune/sessions/{id} · POST /api/tune/sessions/{id}/steps
GET    /api/tune/sessions/{id}/markdown       werkboek as markdown text

v4.2 "AI vraagt, jij keurt goed" (docs/V4.md "v4.2"): an agent requests a human-only action; only the human approves it.
POST   /api/tune/requests {kind, params, reason, session?}   kind: apply|export|mark_stock|set_limits|set_roles|flash
GET    /api/tune/requests · GET /api/tune/requests/{id}
POST   /api/tune/requests/{id}/approve H {confirm:true, + charger_connected/serial (flash), drivetrain_limit_nm (limits)}
POST   /api/tune/requests/{id}/reject H {reason?}
POST   /api/tune/checks/preflight {image, def?}  read-only T4 checklist for an agent (never the human's confirmation)
POST   /api/tune/checks/dry_run {image, def?}    dry-run without bus traffic; never counts as the human's dry-run
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
from typing import Any

from aiohttp import web

from .defs.project import MAX_PROJECT_BYTES, is_project
from .manager import TuneManager
from .requests import agent_label

TUNE_KEY = web.AppKey("tune_manager", TuneManager)
MAX_IMAGE_UPLOAD = 16 * 1024 * 1024
MAX_DEF_UPLOAD = 20 * 1024 * 1024
MAX_LOG_IMPORT = 8 * 1024 * 1024
_FIELD_LIMITS = {"label": 200, "base_address": 200, "attach_ident": 200, "name": 200, "time_column": 200, "hz": 200,
                 "role": 200, "session": 200, "mapping": 8000, "units": 8000}


async def _read_multipart(r: web.Request, limit: int) -> tuple[bytes | None, str, dict]:
    data, filename, fields = None, "", {}
    reader = await r.multipart()
    async for part in reader:
        if part.filename is not None or part.name == "file":
            buf = bytearray()
            while True:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > limit and not (is_project(buf) and len(buf) <= MAX_PROJECT_BYTES):     # a project holds many images
                    raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(buf))
            data, filename = bytes(buf), part.filename or ""
        elif part.name in _FIELD_LIMITS:
            fields[part.name] = (await part.text())[:_FIELD_LIMITS[part.name]]
    return data, filename, fields


def loopback_agent_name(r: web.Request) -> str:
    """The agent token name the loopback sent (X-Agent-Name), only with the per-process loopback secret; else "".
    Shared by the pro routes so every author reads "agent:<token name>" (docs/V5.md)."""
    import hmac
    from ..agent.loopback import LOOPBACK_SECRET
    if not hmac.compare_digest(r.headers.get("X-Agent-Loopback", ""), LOOPBACK_SECRET):
        return ""
    return agent_label(r.headers.get("X-Agent-Name", "")).removeprefix("agent:")


def add_routes(app: web.Application, session: Any, manager: TuneManager | None = None) -> TuneManager:
    from ..server.app import body_json, ok, ui_token_ok
    from ..session.errors import BadRequest

    mgr = manager or TuneManager(session)
    app[TUNE_KEY] = mgr
    session.flash_busy = mgr.on_the_bus          # nothing else may use the adapter while a flash or a full read runs
    audit = getattr(getattr(session, "agent", None), "_log", None)
    if callable(audit) and mgr.requests.on_audit is None:
        mgr.requests.on_audit = audit          # v4.2 requests also show up in the agent log (Agents screen)
    a = app.router

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def _from_loopback(r: web.Request) -> bool:
        import hmac
        from ..agent.loopback import LOOPBACK_SECRET
        return hmac.compare_digest(r.headers.get("X-Agent-Loopback", ""), LOOPBACK_SECRET)

    def agent_name(r: web.Request) -> str:
        # The agent tools reach these routes through the loopback, which names the calling token (X-Agent-Name). Only
        # trusted together with the loopback secret; a direct HTTP caller is "http".
        name = loopback_agent_name(r)
        if name:
            return name
        return "http" if "Authorization" in r.headers else "onbekend"

    async def h_status(_r):
        return ok(mgr.status())

    async def h_ident(r):
        return ok(await mgr.identify(await body_json(r)))

    async def h_families(_r):
        return ok(mgr.families())

    async def h_images(_r):
        return ok(mgr.list_images())

    async def h_image_import(r):
        if not (r.content_type or "").startswith("multipart/"):
            raise BadRequest(_t("Stuur het beeld als bestand (multipart, veld 'file')."))
        data, _name, fields = await _read_multipart(r, MAX_IMAGE_UPLOAD)
        if not data:
            raise BadRequest(_t("Er is geen bestand meegestuurd."))
        if is_project(data):
            return ok(await asyncio.to_thread(mgr.import_project, data, _name))
        return ok(mgr.import_image(data, fields.get("label", ""),
                                   attach_ident=fields.get("attach_ident") in ("1", "true") and is_human(r)))

    async def h_image_stock(r):
        return ok(mgr.mark_stock(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_image_delete(r):
        return ok(mgr.delete_image(r.match_info["id"], human=is_human(r)))

    async def h_defs(_r):
        return ok(mgr.list_defs())

    async def h_def_import(r):
        if not (r.content_type or "").startswith("multipart/"):
            raise BadRequest(_t("Stuur de definitie als bestand (multipart, veld 'file')."))
        data, name, fields = await _read_multipart(r, MAX_DEF_UPLOAD)
        if not data:
            raise BadRequest(_t("Er is geen bestand meegestuurd."))
        if is_project(data):
            return ok(await asyncio.to_thread(mgr.import_project, data, name))
        return ok(mgr.import_def(data, name, fields.get("base_address")))

    async def h_def_roles(r):
        return ok(mgr.set_role(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_tables(r):
        return ok(mgr.tables(r.query.get("image", ""), r.query.get("def", "")))

    async def h_table(r):
        return ok(mgr.table(r.query.get("image", ""), r.query.get("def", ""), r.query.get("name", "")))

    async def h_check(r):
        return ok(mgr.check(await body_json(r)))

    async def h_apply(r):
        return ok(mgr.apply(await body_json(r), human=is_human(r)))

    async def h_diff(r):
        q = r.query
        return ok(mgr.diff(q.get("a", ""), q.get("b", ""), q.get("def") or None))

    async def h_propose(r):
        return ok(mgr.propose(await body_json(r), human=is_human(r), author=agent_name(r)))

    async def h_limits(r):
        return ok(mgr.set_limits(await body_json(r), human=is_human(r)))

    async def h_plugins_get(_r):
        return ok(mgr.plugins_json())

    async def h_plugins(r):
        return ok(mgr.set_user_plugins(await body_json(r), human=is_human(r)))

    async def h_export(r):
        name, data = mgr.export(r.match_info["id"], r.query.get("def") or None, human=is_human(r))
        return web.Response(body=data, content_type="application/zip",
                            headers={"Content-Disposition": f'attachment; filename="{name}"',
                                     "Cache-Control": "no-store"})

    def who(r: web.Request) -> str:
        return "mens" if is_human(r) else f"agent:{agent_name(r)}"

    async def h_log_start(r):
        return ok(await mgr.start_log(await body_json(r), author=who(r)))

    async def h_log_stop(_r):
        return ok(await mgr.stop_log())

    async def h_log_config_get(_r):
        return ok(mgr.log_config_json())

    async def h_log_config(r):
        return ok(mgr.set_log_config(await body_json(r), author=who(r)))

    async def h_live(r):
        q = r.query
        return ok(await mgr.live(q.get("since", 0), q.get("max", 200), q.get("wait", 0)))

    async def h_now(_r):
        return ok(mgr.live_now())

    async def h_log_import(r):
        human = is_human(r)
        if (r.content_type or "").startswith("multipart/"):
            data, name, fields = await _read_multipart(r, MAX_LOG_IMPORT)
            if not data:
                raise BadRequest(_t("Er is geen bestand meegestuurd."))
            return ok(mgr.import_log(data, name, fields, human=human, author=agent_name(r)))
        body = await body_json(r)
        text = body.get("csv")
        if not isinstance(text, str) or not text.strip():
            raise BadRequest(_t("Stuur de log als bestand (multipart, veld 'file') of als tekst in 'csv'."))
        if len(text) > MAX_LOG_IMPORT:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_LOG_IMPORT, actual_size=len(text))
        fields = {k: body.get(k) for k in ("name", "mapping", "units", "time_column", "hz", "role", "session", "replace")}
        return ok(mgr.import_log(text, "tekst", fields, human=human, author=agent_name(r)))

    async def h_log_query(r):
        return ok(mgr.query(r.match_info["id"], dict(r.query)))

    async def h_log_compare(r):
        return ok(mgr.compare(r.query.get("a", ""), r.query.get("b", "")))

    async def h_log_note(r):
        return ok(mgr.annotate(r.match_info["id"], await body_json(r), author=who(r)))

    async def h_propose_edits(r):
        return ok(mgr.propose_edits(await body_json(r), human=is_human(r), author=agent_name(r)))

    async def h_proposals(_r):
        return ok(mgr.list_proposals())

    async def h_sessions(_r):
        return ok(mgr.session_list())

    async def h_session_create(r):
        return ok(mgr.session_create(await body_json(r), human=is_human(r), author=agent_name(r)))

    async def h_session(r):
        return ok(mgr.session_get(r.match_info["id"]))

    async def h_session_step(r):
        return ok(mgr.session_step(r.match_info["id"], await body_json(r), human=is_human(r), author=agent_name(r)))

    async def h_session_md(r):
        return web.Response(text=mgr.session_markdown(r.match_info["id"]), content_type="text/markdown",
                            headers={"Cache-Control": "no-store"})

    async def h_req_create(r):
        body = await body_json(r)
        human = is_human(r)
        # a name in the body counts only from the app's own agent loopback (which takes it from the agent's token)
        author = body.get("agent") if not human and isinstance(body.get("agent"), str) \
            and _from_loopback(r) else agent_name(r)
        return ok(mgr.requests.create({k: v for k, v in body.items() if k != "agent"}, human=human, author=author))

    async def h_req_list(_r):
        return ok(mgr.requests.list())

    async def h_req_get(r):
        return ok(mgr.requests.get(r.match_info["id"]))

    async def h_req_approve(r):
        return ok(await mgr.requests.approve(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_req_reject(r):
        return ok(mgr.requests.reject(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_check_preflight(r):
        return ok(await mgr.requests.agent_preflight(await body_json(r)))

    async def h_check_dry(r):
        return ok(await mgr.requests.agent_dry_run(await body_json(r)))

    async def h_logs(_r):
        return ok(mgr.logs())

    async def h_health(r):
        return ok(mgr.health(r.match_info["id"], r.query.get("baseline") or None))

    async def h_backup(r):
        return ok(await mgr.read_backup(await body_json(r), human=is_human(r)))

    async def h_preflight(r):
        return ok(await mgr.preflight(await body_json(r), human=is_human(r)))

    async def h_flash_start(r):
        return ok(await mgr.flash_start(await body_json(r), human=is_human(r)))

    async def h_flash_status(_r):
        return ok(mgr.flash_status())

    async def h_flash_abort(r):
        return ok(mgr.flash_abort(human=is_human(r)))

    async def h_flash_dismiss(r):
        return ok(mgr.dismiss_journal(human=is_human(r)))

    a.add_get("/api/tune/status", h_status)
    a.add_post("/api/tune/ident", h_ident)
    a.add_get("/api/tune/families", h_families)
    a.add_get("/api/tune/images", h_images)
    a.add_post("/api/tune/images", h_image_import)
    a.add_post("/api/tune/images/{id}/stock", h_image_stock)
    a.add_delete("/api/tune/images/{id}", h_image_delete)
    a.add_get("/api/tune/defs", h_defs)
    a.add_post("/api/tune/defs", h_def_import)
    a.add_put("/api/tune/defs/{id}/roles", h_def_roles)
    a.add_get("/api/tune/tables", h_tables)
    a.add_get("/api/tune/table", h_table)
    a.add_post("/api/tune/check", h_check)
    a.add_post("/api/tune/apply", h_apply)
    a.add_get("/api/tune/diff", h_diff)
    a.add_post("/api/tune/propose", h_propose)
    a.add_put("/api/tune/limits", h_limits)
    a.add_get("/api/tune/plugins", h_plugins_get)
    a.add_put("/api/tune/plugins", h_plugins)
    a.add_get("/api/tune/export/{id}", h_export)
    a.add_post("/api/tune/logs/start", h_log_start)
    a.add_post("/api/tune/logs/stop", h_log_stop)
    a.add_get("/api/tune/logs", h_logs)
    a.add_get("/api/tune/logs/{id}/health", h_health)
    a.add_get("/api/tune/logs/config", h_log_config_get)
    a.add_post("/api/tune/logs/config", h_log_config)
    a.add_get("/api/tune/logs/live", h_live)
    a.add_get("/api/tune/logs/now", h_now)
    a.add_post("/api/tune/logs/import", h_log_import)
    a.add_get("/api/tune/logs/compare", h_log_compare)
    a.add_get("/api/tune/logs/{id}/query", h_log_query)
    a.add_post("/api/tune/logs/{id}/notes", h_log_note)
    a.add_post("/api/tune/edits/propose", h_propose_edits)
    a.add_get("/api/tune/proposals", h_proposals)
    a.add_get("/api/tune/sessions", h_sessions)
    a.add_post("/api/tune/sessions", h_session_create)
    a.add_get("/api/tune/sessions/{id}", h_session)
    a.add_post("/api/tune/sessions/{id}/steps", h_session_step)
    a.add_get("/api/tune/sessions/{id}/markdown", h_session_md)
    a.add_post("/api/tune/requests", h_req_create)
    a.add_get("/api/tune/requests", h_req_list)
    a.add_get("/api/tune/requests/{id}", h_req_get)
    a.add_post("/api/tune/requests/{id}/approve", h_req_approve)
    a.add_post("/api/tune/requests/{id}/reject", h_req_reject)
    a.add_post("/api/tune/checks/preflight", h_check_preflight)
    a.add_post("/api/tune/checks/dry_run", h_check_dry)
    a.add_post("/api/tune/flash/backup", h_backup)
    a.add_post("/api/tune/flash/preflight", h_preflight)
    a.add_post("/api/tune/flash/start", h_flash_start)
    a.add_get("/api/tune/flash/status", h_flash_status)
    a.add_post("/api/tune/flash/abort", h_flash_abort)
    a.add_post("/api/tune/flash/dismiss", h_flash_dismiss)
    return mgr
