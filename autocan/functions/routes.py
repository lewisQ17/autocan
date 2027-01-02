"""HTTP routes of the functions module. INTEGRATOR wires them in before the /api/{tail} catch-all of server/app.py:

    from ..functions.routes import add_routes as add_function_routes
    add_function_routes(app, session)

GET    /api/functions[?make=&model=&year=]   list for this car (or for a chosen make, for browsing)
GET    /api/functions/{id}                   one item
GET    /api/functions/proxi                  read-only byte view of the loaded block
POST   /api/functions/proxi/import           {hex, index_base?} JSON, or multipart with a text file; DELETE /api/functions/proxi clears
POST   /api/functions/{id}/plan              {want?, ecu?, did?, index_base?, safety_confirm?}
GET    /api/functions/{id}/preflight?want=   the plain-Dutch checklist before writing (reads speed/rpm once, writes nothing)
POST   /api/functions/scan                   Job kind `functions_scan`: read-only search on the body computer ({from?,to?,full?} for experts)
GET    /api/functions/block                  what was found, why, and whether a human confirmed it
GET    /api/functions/learned                learned recipes (zelf geleerd + van anderen, niet geverifieerd)
POST   /api/functions/learned/diff           {before, after, index_base?} byte/bit diff of two proxi dumps (read-only)
POST   /api/functions/learned                {name, before, after, note?, indexes?, index_base?, make?, model?, year?} store (agent: concept)
GET    /api/functions/learned/export[?ids=a,b]   JSON to share; POST /api/functions/learned/import (human only); DELETE .../learned/{id} (human only)
POST   /api/functions/block/confirm          {ecu, did, confirm:true, index_base?} (UI only); DELETE /api/functions/block forgets

A caller counts as a human only with the UI's own token header (not via MCP/agent marker). Safety-relevant items refuse
everyone else inside the manager, so this holds no matter how the route is wired.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import time
from typing import Any

from aiohttp import web

from ..session import paths
from ..core.model import Blocked
from .align import HUMAN_ONLY_NL
from .finder import BlockFinder
from .learn import LearnStore
from .manager import FunctionsManager

log = logging.getLogger("autocan.functions.routes")

FUNCTIONS_KEY = web.AppKey("functions_manager", FunctionsManager)
MAX_UPLOAD = 300_000


def build_manager(session: Any) -> FunctionsManager:
    """Manager wired to a Session. Optional collaborators are looked up by name and simply absent when not (yet) wired:
    `session.vehicle_profile()` (sync, VEHICLES), `session.coding.last_block()` (else its private `_last_block`),
    `session.packs.recipes()` (VEHICLES car packs)."""

    def profile() -> dict | None:
        fn = getattr(session, "vehicle_profile", None) or getattr(getattr(session, "vehicles", None), "profile", None)
        if callable(fn):
            res = fn()
            to_json = getattr(res, "to_json", None)
            if not isinstance(res, dict) and callable(to_json):       # vehicles.Profile: the chosen model counts too
                res = to_json()
            if isinstance(res, dict):
                return res
            if hasattr(res, "close"):          # a coroutine: not usable from here
                res.close()
        v = getattr(session, "vehicle", None) or {}
        info = v.get("vin_info") or {}
        if not info.get("manufacturer"):
            return None
        return {"make": info.get("manufacturer"), "model": None, "year": info.get("model_year"), "engine": None}

    def block_source() -> dict | None:
        coding = getattr(session, "coding", None)
        fn = getattr(coding, "last_block", None)
        last = fn() if callable(fn) else getattr(coding, "_last_block", None)
        if isinstance(last, dict) and last.get("block"):
            return {"data": last["block"], "ecu": last.get("ecu"), "did": last.get("did")}
        return None

    packs = getattr(session, "packs", None)
    pack_fn = getattr(packs, "recipes", None)
    bus = getattr(session, "bus", None)
    sgw = getattr(session, "sgw", None)
    guard = getattr(session, "guard", None)
    diag = getattr(session, "_diag", None)

    async def refresh() -> None:
        """One read-only look at speed, voltage and rpm: the guard and the checklist decide on current facts."""
        fn = getattr(session, "_refresh_safety_signals", None)
        if callable(fn):
            await fn()
        await _refresh_rpm(session)

    def vin() -> str | None:
        fn = getattr(session, "_vin", None)
        return fn() if callable(fn) else None

    def ecus() -> list:
        return (getattr(session, "vehicle", None) or {}).get("ecus") or []

    battery = getattr(session, "_battery_v", None)

    return FunctionsManager(profile=profile, block_source=block_source, coding=getattr(session, "coding", None),
                            pack_items=pack_fn if callable(pack_fn) else None, vin=vin,
                            settings=getattr(session, "settings", None),
                            signals=(lambda key, age: bus.fresh(key, age)) if bus is not None else None,
                            sgw=sgw.status if sgw is not None and callable(getattr(sgw, "status", None)) else None,
                            refresh=refresh if bus is not None else None, guard=guard,
                            finder=BlockFinder(diag) if callable(diag) else None, ecus=ecus,
                            battery=battery if callable(battery) else None,
                            learn=LearnStore(getattr(session, "home", None) or paths.home(), vin=vin))


async def _refresh_rpm(session: Any) -> None:
    """Read-only (OBD mode 01 PID 0C). A failure leaves rpm unknown; unknown stays unknown."""
    from ..core.model import Capability
    from ..kb import pids as kb_pids
    from ..protocols.obd import Obd
    bus = getattr(session, "bus", None)
    conn = getattr(session, "conn", None)
    ad = conn.connected_adapter() if conn is not None and callable(getattr(conn, "connected_adapter", None)) else None
    if ad is None or bus is None or not ad.has(Capability.DIAG):
        return
    try:
        async with asyncio.timeout(3.0):
            answers = await Obd(ad).read_pids([0x0C])
    except Exception as e:  # noqa: BLE001 - unknown stays unknown
        log.info("Toerental niet gelezen: %s", e)
        return
    now = time.time()
    for rx in answers:
        data = answers[rx].get(0x0C)
        if data is None:
            continue
        for v in kb_pids.decode(0x0C, data):
            if v.ok and v.value is not None:
                bus.publish(v.key, v.value, v.unit, "obd", v.label_nl, now)
        return


def add_routes(app: web.Application, session: Any, manager: FunctionsManager | None = None) -> FunctionsManager:
    from ..server.app import body_json, ok, ui_token_ok
    from ..session.errors import BadRequest

    mgr = manager or build_manager(session)
    app[FUNCTIONS_KEY] = mgr

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def car_args(r: web.Request) -> dict:
        q = r.query
        year = q.get("year")
        if year is not None and not (year.isdigit() and 1950 <= int(year) <= 2100):
            raise BadRequest("Het jaar moet een getal zijn.")
        return {"make": (q.get("make") or "")[:60] or None, "model": (q.get("model") or "")[:60] or None,
                "year": int(year) if year else None}

    async def h_list(r: web.Request) -> web.Response:
        return ok(mgr.list_functions(human=is_human(r), **car_args(r)))

    async def h_get(r: web.Request) -> web.Response:
        return ok(mgr.get(r.match_info["id"], human=is_human(r), **car_args(r)))

    async def h_view(_r: web.Request) -> web.Response:
        return ok(mgr.proxi_view())

    async def h_clear(_r: web.Request) -> web.Response:
        return ok(mgr.clear_proxi())

    async def h_import(r: web.Request) -> web.Response:
        if (r.content_type or "").startswith("multipart/"):
            text, base = None, None
            reader = await r.multipart()
            async for part in reader:
                if part.name == "index_base":
                    raw = (await part.text()).strip()
                    base = int(raw) if raw in ("0", "1") else None
                elif part.filename is not None or part.name in ("file", "hex"):
                    buf = bytearray()
                    while True:
                        chunk = await part.read_chunk(16384)
                        if not chunk:
                            break
                        buf += chunk
                        if len(buf) > MAX_UPLOAD:
                            raise web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD, actual_size=len(buf))
                    text = bytes(buf).decode("utf-8", errors="replace")
            return ok(mgr.import_proxi(text, base))
        body = await body_json(r)
        text = body.get("hex") if body.get("hex") is not None else body.get("text")
        return ok(mgr.import_proxi(text, body.get("index_base")))

    async def h_plan(r: web.Request) -> web.Response:
        return ok(await mgr.plan(r.match_info["id"], await body_json(r), human=is_human(r)))

    async def h_preflight(r: web.Request) -> web.Response:
        return ok(await mgr.preflight(r.match_info["id"], r.query.get("want") or "aan", human=is_human(r)))

    async def h_scan(r: web.Request) -> web.Response:
        body = await body_json(r)
        if not callable(getattr(session, "_diag", None)):
            raise BadRequest("Er is geen verbinding met de auto.")
        session._diag()                        # raises a Dutch NotConnected before a job is started
        job_runner = getattr(session, "jobs", None)
        if job_runner is None:
            raise BadRequest("Taken zijn hier niet beschikbaar.")

        async def run(job: Any) -> None:
            if mgr.body_ecu() is None:
                await _deep_scan(session, job)     # one tap: the body computer is only known after a full scan
                job.progress = 0.0                 # the full scan ended at 99 %; the search itself starts from zero (progress only rises)
            await mgr.run_scan(job, body)

        return ok(job_runner.start("functions_scan", run).to_json())

    async def h_block(_r: web.Request) -> web.Response:
        return ok(mgr.block_status())

    async def h_block_confirm(r: web.Request) -> web.Response:
        return ok(await mgr.confirm_block(await body_json(r), human=is_human(r)))

    async def h_block_forget(r: web.Request) -> web.Response:
        return ok(mgr.forget_block(human=is_human(r)))

    align = mgr.aligner(lambda: getattr(session, "_wired", lambda: None)()) if hasattr(mgr, "aligner") else None

    async def h_align(_r: web.Request) -> web.Response:
        return ok(align.status())

    def align_job(kind: str, run: Any) -> web.Response:
        if not callable(getattr(session, "_diag", None)) or getattr(session, "jobs", None) is None:
            raise BadRequest("Er is geen verbinding met de auto.")
        session._diag()                        # raises a Dutch NotConnected before a job is started
        return ok(session.jobs.start(kind, run).to_json())

    async def h_align_survey(_r: web.Request) -> web.Response:
        return align_job("align_survey", align.survey)

    async def h_align_apply(r: web.Request) -> web.Response:
        if not is_human(r):
            raise Blocked(HUMAN_ONLY_NL)
        body = await body_json(r)
        session._require_wired()

        async def run(job: Any) -> None:
            # A module that is being written is never cut off: Stop (and an agent that cancels jobs) ends the run after this module.
            work = asyncio.ensure_future(align.apply(body, human=True, job=job))
            while not work.done():
                try:
                    await asyncio.shield(work)
                except asyncio.CancelledError:
                    align.ask_stop()
            job.result = work.result()

        return align_job("align_apply", run)

    def learn_store() -> LearnStore:
        if mgr.learn is None:
            raise BadRequest("Leren is hier niet beschikbaar.")
        return mgr.learn

    async def h_learned_list(_r: web.Request) -> web.Response:
        return ok(learn_store().list(mgr.car()))

    async def h_learned_diff(r: web.Request) -> web.Response:
        from .learn import diff_dumps
        body = await body_json(r)
        return ok(diff_dumps(body.get("before"), body.get("after"), body.get("index_base"), from_car=bool(body.get("where"))))

    async def h_learned_store(r: web.Request) -> web.Response:
        body = await body_json(r)
        return ok(learn_store().store(body, human=is_human(r), car=mgr.car(), where=own.where(body["where"]) if body.get("where") else None))

    from .own import Hunt, OwnSettings
    hunt, own = Hunt(session), OwnSettings(session, learn_store, mgr.car)

    def human_only(r: web.Request) -> None:
        if not is_human(r):
            raise Blocked(HUMAN_ONLY_NL)

    async def h_hunt(r: web.Request) -> web.Response:
        """{ecu, step: before|keep|after, how?}: read everything, change one thing in the car, see what became different."""
        human_only(r)
        body = await body_json(r)
        key, step = str(body.get("ecu") or ""), body.get("step")
        if step == "before":
            return ok(hunt.start_before(key, body.get("how", "snel")))
        if step == "keep":
            return ok(hunt.keep_before(key))
        if step == "after":
            return ok(hunt.after(key))
        raise BadRequest("step: before, keep of after.")

    async def h_learned_state(r: web.Request) -> web.Response:
        return ok(await own.state(r.match_info["id"]))

    async def h_learned_plan(r: web.Request) -> web.Response:
        return ok(await own.plan(r.match_info["id"], (await body_json(r)).get("want"), human=is_human(r)))

    async def h_learned_export(r: web.Request) -> web.Response:
        ids = [i for i in (r.query.get("ids") or "").split(",") if i] or None
        return ok(learn_store().export(ids))

    async def h_learned_import(r: web.Request) -> web.Response:
        if r.content_type and r.content_type.startswith("multipart/"):
            reader = await r.multipart()
            text = None
            async for part in reader:
                if part.filename is not None or part.name in ("file", "json"):
                    buf = bytearray()
                    while chunk := await part.read_chunk(16384):
                        buf += chunk
                        if len(buf) > 1_000_000:
                            raise web.HTTPRequestEntityTooLarge(max_size=1_000_000, actual_size=len(buf))
                    text = bytes(buf).decode("utf-8", errors="replace")
            return ok(learn_store().import_json(text or "", human=is_human(r)))
        return ok(learn_store().import_json(await body_json(r), human=is_human(r)))

    async def h_learned_get(r: web.Request) -> web.Response:
        return ok(learn_store().get(r.match_info["id"], mgr.car()))

    async def h_learned_delete(r: web.Request) -> web.Response:
        return ok(learn_store().delete(r.match_info["id"], human=is_human(r)))

    app.router.add_get("/api/functions/learned", h_learned_list)
    app.router.add_post("/api/functions/learned", h_learned_store)
    app.router.add_post("/api/functions/learned/diff", h_learned_diff)
    app.router.add_get("/api/functions/learned/export", h_learned_export)
    app.router.add_post("/api/functions/learned/import", h_learned_import)
    app.router.add_post("/api/functions/learned/hunt", h_hunt)
    app.router.add_get("/api/functions/learned/{id}", h_learned_get)
    app.router.add_post("/api/functions/learned/{id}/state", h_learned_state)
    app.router.add_post("/api/functions/learned/{id}/plan", h_learned_plan)
    app.router.add_delete("/api/functions/learned/{id}", h_learned_delete)
    app.router.add_get("/api/functions/proxi", h_view)
    app.router.add_delete("/api/functions/proxi", h_clear)
    app.router.add_post("/api/functions/proxi/import", h_import)
    app.router.add_post("/api/functions/scan", h_scan)
    app.router.add_get("/api/functions/block", h_block)
    app.router.add_post("/api/functions/block/confirm", h_block_confirm)
    app.router.add_delete("/api/functions/block", h_block_forget)
    app.router.add_get("/api/functions/align", h_align)
    app.router.add_post("/api/functions/align/survey", h_align_survey)
    app.router.add_post("/api/functions/align/apply", h_align_apply)
    app.router.add_get("/api/functions", h_list)
    app.router.add_get("/api/functions/{id}", h_get)
    app.router.add_get("/api/functions/{id}/preflight", h_preflight)
    app.router.add_post("/api/functions/{id}/plan", h_plan)
    return mgr


async def _deep_scan(session: Any, job: Any) -> None:
    """The same steps as Session.start_scan, inside this job (one job at a time, and a human asked for it)."""
    from ..session import scan as scan_mod
    v, frames = await scan_mod.full_scan(session._diag(), job, True, getattr(session, "vehicle", None))
    session.vehicle = v
    session.freeze = frames
    session.dtc_read_at = time.time()
    session.emit("vehicle", v)
    await session._after_scan(v, record=True)
    session.mark_state()
