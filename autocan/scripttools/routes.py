"""HTTP routes of the v8 area scripttools: everything under /api/v8/scripttools/ (docs/V8.md).

GET    scripts/{id}/values            kept values and, while it runs, all variables
POST   scripts/{id}/values/reset      kept values back to their start
POST   scripts/{id}/pause   {on}      hold a running script still, or let it go on
POST   scripts/{id}/approve {hash}    the human allows `stuur`/`antwoord` of exactly this text
DELETE scripts/{id}/approve
GET    scripts/{id}/files             its CSV files; GET .../files/{name} downloads, DELETE .../files wipes them
POST   scripts/{id}/test    {name}    run one test block; GET scripts/{id}/test is the report
GET    controls                       buttons, switches and sliders of enabled scripts; POST {id, kind, name, value}
POST   key                  {key}     a key pressed in the app
POST   console              {line}    one calculation against the live values
POST   debug                {id, recording?, breakpoints}   dry run that stops; POST debug/step {action, breakpoints}

Changing requests are the human's (guard_mw and need_human).
"""
from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from ..i18n import t as _t
from ..script.console import evaluate
from ..script.dryrun import DryRun
from ..server.app import body_json, ok
from ..server.human import need_human
from ..session.errors import BadRequest, NotFound

BASE = "/api/v8/scripttools"


def _lines(value: Any) -> list[int]:
    if not isinstance(value, list) or len(value) > 200 or any(type(v) is not int for v in value):
        raise BadRequest(_t("breakpoints moet een lijst regelnummers zijn."))
    return value


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    engine = session.scripts
    debug: dict[str, DryRun] = {}       # at most one

    def sid(request: web.Request) -> str:
        return request.match_info["id"]

    async def changing(request: web.Request) -> dict:
        need_human(request)
        return await body_json(request)

    async def values(request):
        return ok(engine.values_of(sid(request)))

    async def reset(request):
        await changing(request)
        return ok(engine.reset_values(sid(request)))

    async def pause(request):
        body = await changing(request)
        if not isinstance(body.get("on"), bool):
            raise BadRequest(_t("on moet true of false zijn."))
        return ok(engine.pause(sid(request), body["on"]))

    async def approve(request):
        body = await changing(request)
        return ok(engine.approve(sid(request), str(body.get("hash") or "")))

    async def revoke(request):
        need_human(request)
        return ok(engine.revoke(sid(request)))

    async def files(request):
        engine.store.get(sid(request))
        return ok({"items": engine.outputs.files(sid(request))})

    async def download(request):
        name = request.match_info["name"]
        text = engine.outputs.read(sid(request), name)
        return web.Response(text=text, content_type="text/csv",
                            headers={"Content-Disposition": f'attachment; filename="{sid(request)}-{name}"'})

    async def wipe(request):
        need_human(request)
        engine.store.get(sid(request))
        engine.outputs.clear(sid(request))
        return ok({"items": []})

    async def test_run(request):
        body = await changing(request)
        report = engine.run_test(sid(request), str(body.get("name") or ""))
        await session._script_feeds()
        return ok(report)

    async def test_report(request):
        return ok(engine.test_report(sid(request)))

    async def controls(request):
        return ok({"items": engine.controls()})

    async def control(request):
        body = await changing(request)
        out = engine.control(str(body.get("id") or ""), str(body.get("kind") or ""), str(body.get("name") or ""),
                             body.get("value"))
        session.mark_state()
        return ok(out)

    async def key(request):
        body = await changing(request)
        k = body.get("key")
        if not isinstance(k, str) or len(k) != 1:
            raise BadRequest(_t("Stuur één toets."))
        return ok({"scripts": engine.key(k)})

    async def console(request):
        body = await changing(request)
        line = body.get("line")
        if not isinstance(line, str) or not line.strip() or len(line) > 500:
            raise BadRequest(_t("Typ één regel."))
        return ok(evaluate(engine, line))

    def debug_answer(run: DryRun, line: int | None) -> dict:
        report = run.report()
        out = {"line": line, "done": run.done, "variables": run.rt.debug_state(), "entries": report["entries"][-80:],
               "offset_s": round(max(run.t - run.t0, 0.0), 1), "warnings": report["warnings"], "fault": report.get("fault")}
        if run.done:
            debug.clear()
        return out

    async def debug_start(request):
        body = await changing(request)
        target = str(body.get("id") or "")
        script = engine._parse(engine.store.get(target).text)
        source = body.get("recording")
        timeline = await session.script_timeline(target, source)
        if timeline is None:
            timeline = engine.recent_timeline()
        if not timeline:
            raise NotFound(_t("Er zijn geen waarden om af te spelen. Verbind met de auto of kies een opname."))
        lookup = engine.actions.lookup if engine.actions is not None else None
        run = DryRun(script, timeline, lookup, script_id=target, breakpoints=_lines(body.get("breakpoints", [])),
                     values=engine.values.values(target))
        debug.clear()
        debug["run"] = run
        # without breakpoints it stops before the first statement, ready to step
        line = await asyncio.to_thread(run.go, not run.rt.breakpoints)
        return ok(debug_answer(run, line))

    async def debug_step(request):
        body = await changing(request)
        action = body.get("action")
        run = debug.get("run")
        if action == "stop":
            debug.clear()
            return ok({"done": True, "line": None})
        if run is None or action not in ("step", "continue"):
            raise BadRequest(_t("Start eerst het stap voor stap nakijken."))
        if "breakpoints" in body:
            run.rt.breakpoints = set(_lines(body["breakpoints"]))
        debug.pop("run")                      # one step at a time: a second request finds nothing to run
        line = await asyncio.to_thread(run.go, action == "step")
        debug["run"] = run
        return ok(debug_answer(run, line))

    r = app.router
    for method, path, handler in (
            ("GET", "/scripts/{id}/values", values), ("POST", "/scripts/{id}/values/reset", reset),
            ("POST", "/scripts/{id}/pause", pause), ("POST", "/scripts/{id}/approve", approve),
            ("DELETE", "/scripts/{id}/approve", revoke), ("GET", "/scripts/{id}/files", files),
            ("GET", "/scripts/{id}/files/{name}", download), ("DELETE", "/scripts/{id}/files", wipe),
            ("POST", "/scripts/{id}/test", test_run), ("GET", "/scripts/{id}/test", test_report),
            ("GET", "/controls", controls), ("POST", "/controls", control), ("POST", "/key", key),
            ("POST", "/console", console), ("POST", "/debug", debug_start), ("POST", "/debug/step", debug_step)):
        r.add_route(method, BASE + path, handler)


__all__ = ["add_routes", "BASE"]
