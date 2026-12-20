"""HTTP route of the understanding data. INTEGRATOR wires it in before the /api/{tail} catch-all of server/app.py:

    from ..kb.routes import add_routes as add_kb_routes
    add_kb_routes(app, sess)

GET /api/kb/understanding   -> {ranges:[...], not_meaning:{code:{...}}, verdicts:{...}, contexts:{...}, constants:{...}}
    ranges        documented rules of thumb per value (kb/ranges.py), with the situation each one applies to
    not_meaning   "wat dit NIET betekent" per common fault code (kb/not_meaning.py)
    constants     the numbers the situation detection uses, so the browser evaluates exactly what Python evaluates

Everything is static data: no car needed, nothing sent to the car. The UI also works without this route: every PID in
``GET /api/pids`` carries its own ``ranges`` and every DTC its own ``not_meaning`` (additive fields).
"""
from __future__ import annotations

from typing import Any

from aiohttp import web

from . import not_meaning, ranges


def payload() -> dict:
    """The JSON body of ``GET /api/kb/understanding`` (also used by tests and by the demo backend parity check)."""
    return {
        "ranges": ranges.all_ranges(),
        "aliases": dict(ranges.ALIASES),
        "not_meaning": not_meaning.all_items(),
        "verdicts": dict(ranges.VERDICT_TEXT),
        "constants": {"engine_running_rpm": ranges.ENGINE_RUNNING_RPM, "engine_off_rpm": ranges.ENGINE_OFF_RPM, "idle_max_rpm": ranges.IDLE_MAX_RPM,
                      "idle_max_kmh": ranges.IDLE_MAX_KMH, "driving_min_kmh": ranges.DRIVING_MIN_KMH,
                      "warm_coolant_c": ranges.WARM_COOLANT_C, "warm_runtime_s": ranges.WARM_RUNTIME_S},
        "not_meaning_source_nl": not_meaning.SOURCE_NL,
    }


def add_routes(app: web.Application, session: Any = None, *, ok: Any = None) -> None:
    from ..server import app as server_app          # lazy: server.app imports the session layer

    ok = ok or server_app.ok

    async def h_understanding(_r: web.Request) -> web.Response:
        return ok(payload())

    app.router.add_get("/api/kb/understanding", h_understanding)
