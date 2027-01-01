"""HTTP routes of the vehicles module. INTEGRATOR: call `add_routes(app, session)` BEFORE the `/api/{tail}` catch-all.

    from ..vehicles.routes import add_routes as add_vehicle_routes
    add_vehicle_routes(app, sess)

Endpoints (docs/V3.md "Vehicle profile", plus the small additions marked +):
  GET  /api/vehicle/profile            profile of this car (`source_chain`, `dbc`, `notes`, + facts, models, packs)
  POST /api/vehicle/profile      +     {make?, model?, year?, engine?}: what the user says the car is (empty clears)
  GET  /api/vehicle/models       +     OBDb makes and models (for a "which model?" picker)
  POST /api/vehicle/probe              Job kind "probe" (read-only); body {keys?: [..]} or {part: "merk"} (the long list of the make)
  GET  /api/vehicle/probe        +     last probe result (per command: antwoordt / niet_ondersteund / ...)
  GET  /api/vehicle/values             {items:[{key,label_nl,label_en,ecu,unit,value,group,source,confidence,available,...}]}
                                       query: available=1, group=, q=, limit=
  GET/POST/DELETE /api/vehicle/poll +  {keys:[mfr.x]} or {all_available:true}: start/stop publishing mfr.* on the bus
  GET/POST/DELETE /api/custom-pids     list / add ({..entry..} or {pids:[..]}) / delete (?id= or /{id}); PUT /{id} edits
  POST /api/custom-pids/import         multipart file: Torque CSV, Car Scanner CSV/.csp, OBDb JSON, WiCAN profile, AutoCAN export/pack
  GET  /api/custom-pids/export   +     ?format=autocan (JSON) | torque (CSV): headers X-Exported, X-Skipped, X-Skipped-Names; &dry=1 = JSON summary only
  GET  /api/packs, POST /api/packs/upload (multipart or JSON), DELETE /api/packs/{id}, GET /api/packs/example
  GET  /api/attribution                sources, licences, changes (?full=1 adds every OBDb repo)
  GET  /api/vehicle/dbc          +     bundled opendbc catalogue; GET /api/vehicle/dbc/{name} = DBC text
  GET  /api/kb/dtc-pack/{code}   +     kb.dtc.describe plus the open-data pack (?make=); INTEGRATOR may fold this into /api/kb/dtc
No endpoint transmits anything but read requests (service 01/21/22), and only the probe/poll ones touch the car at all.
"""
from __future__ import annotations

import json
import math
from typing import Any
from urllib.parse import quote

from aiohttp import web

from ..session.errors import BadRequest
from . import dbcs
from .manager import VehicleManager
from .packs import EXAMPLE

VEHICLES_KEY = web.AppKey("vehicles", VehicleManager)

MAX_UPLOAD = 6 * 1024 * 1024


def ok(data: Any) -> web.Response:
    """JSON that never contains NaN/Infinity (the browser's JSON.parse throws on them)."""
    def clean(o: Any) -> Any:
        if isinstance(o, float):
            return o if math.isfinite(o) else None
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        return o
    return web.json_response(clean(data), dumps=lambda o: json.dumps(o, default=str, allow_nan=False))


async def body_json(request: web.Request) -> dict:
    """Same contract as server.app.body_json (JSON object, Content-Type application/json), kept local so this module
    does not import the whole server."""
    if not request.can_read_body:
        return {}
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType(text="Content-Type moet application/json zijn.")
    try:
        text = await request.text()
    except UnicodeDecodeError as e:
        raise BadRequest("Ongeldige tekst in het verzoek.") from e
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as e:
        raise BadRequest("Ongeldige JSON in het verzoek.") from e
    if not isinstance(data, dict):
        raise BadRequest("Verwacht een JSON-object.")
    return data


async def _read_file(r: web.Request) -> tuple[str, bytes]:
    if not r.content_type.startswith("multipart/"):
        raise BadRequest("Stuur het bestand als multipart/form-data (veld 'file').")
    reader = await r.multipart()
    while True:
        part = await reader.next()
        if part is None:
            raise BadRequest("Geen bestand ontvangen (veld 'file').")
        if getattr(part, "name", None) in ("file", None) or getattr(part, "filename", None):
            data = bytearray()
            while True:
                chunk = await part.read_chunk(256 * 1024)
                if not chunk:
                    break
                data += chunk
                if len(data) > MAX_UPLOAD:
                    raise BadRequest("Dit bestand is groter dan 6 MB.")
            return part.filename or "bestand", bytes(data)


def add_routes(app: web.Application, session: Any) -> "Any":
    mgr = VehicleManager.from_session(session)
    app[VEHICLES_KEY] = mgr

    def q_int(r: web.Request, name: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(r.query.get(name, default))))
        except ValueError as e:
            raise BadRequest(f"'{name}' moet een geheel getal zijn.") from e

    async def h_profile(_r):
        return ok(mgr.profile_json())

    async def h_profile_set(r):
        return ok(mgr.set_choice(await body_json(r)))

    async def h_models(_r):
        return ok({"makes": [{"key": m.key, "name": m.name, "models": m.models, "models_without_data": m.empty_models,
                              "has_make_set": m.has_fallback} for m in mgr.bundle.makes()], "stats": mgr.bundle.stats()})

    async def h_probe(r):
        return ok(mgr.start_probe(await body_json(r)).to_json())

    async def h_probe_result(_r):
        return ok({"result": mgr.probe_result()})

    async def h_values(r):
        return ok(mgr.values(available_only=r.query.get("available") in ("1", "true"), group=r.query.get("group"),
                             q=r.query.get("q"), limit=q_int(r, "limit", 500, 1, 5000)))

    async def h_poll_get(_r):
        return ok(mgr.poller.status())

    async def h_poll_start(r):
        return ok(await mgr.poll_start(await body_json(r)))

    async def h_poll_stop(_r):
        return ok(await mgr.poll_stop())

    async def h_custom_list(_r):
        return ok(mgr.custom_list())

    async def h_custom_add(r):
        return ok(mgr.custom_add(await body_json(r)))

    async def h_custom_update(r):
        return ok(mgr.custom_update(r.match_info["id"], await body_json(r)))

    async def h_custom_delete(r):
        pid = r.match_info.get("id") or r.query.get("id")
        if not pid:
            body = await body_json(r) if r.can_read_body else {}
            pid = body.get("id")
        if not isinstance(pid, str) or not pid:
            raise BadRequest("Geef de 'id' van de PID die weg moet (?id= of /api/custom-pids/{id}).")
        return ok(mgr.custom_delete(pid))

    async def h_custom_export(r):
        out = mgr.custom_export(r.query.get("format", "autocan"))
        skipped = out["skipped"]
        if r.query.get("dry") in ("1", "true"):                      # what the file would hold, without the file (the UI says what was left out)
            return ok({"name": out["name"], "exported": out["exported"], "skipped": skipped})
        names = ", ".join(x["name"] for x in skipped)[:300]
        headers = {"Content-Disposition": f'attachment; filename="{out["name"]}"', "Cache-Control": "no-store",
                   "X-Exported": str(out["exported"]), "X-Skipped": str(len(skipped)), "X-Skipped-Names": quote(names, safe="")}
        return web.Response(body=out["text"].encode("utf-8"), content_type=out["type"], charset="utf-8", headers=headers)

    async def h_custom_import(r):
        name, data = await _read_file(r)
        return ok(mgr.import_file(name, data))

    async def h_packs(_r):
        return ok(mgr.packs_json())

    async def h_pack_upload(r):
        if r.content_type.startswith("multipart/"):
            _name, data = await _read_file(r)
            try:
                obj = json.loads(data.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError) as e:
                raise BadRequest("Dit bestand is geen geldig JSON-pakket.") from e
        else:
            obj = await body_json(r)
        return ok(mgr.pack_add(obj))

    async def h_pack_delete(r):
        return ok(mgr.pack_delete(r.match_info["id"]))

    async def h_pack_example(_r):
        return web.Response(text=EXAMPLE.read_text(encoding="utf-8"), content_type="application/json")

    async def h_attr(r):
        return ok(mgr.attribution(r.query.get("full") in ("1", "true")))

    async def h_dbc_catalog(_r):
        return ok({"dbc": dbcs.catalog(), "license": "MIT", "source": "https://github.com/commaai/opendbc"})

    async def h_dbc_text(r):
        text = dbcs.read_text(r.match_info["name"])
        if text is None:
            raise web.HTTPNotFound()
        return web.Response(text=text, content_type="text/plain", charset="latin-1")

    async def h_dtc_pack(r):
        from ..kb import dtc_packs
        return ok(dtc_packs.describe_with_packs(r.match_info["code"], None, r.query.get("make")))

    a = app.router
    a.add_get("/api/vehicle/profile", h_profile)
    a.add_post("/api/vehicle/profile", h_profile_set)
    a.add_get("/api/vehicle/models", h_models)
    a.add_post("/api/vehicle/probe", h_probe)
    a.add_get("/api/vehicle/probe", h_probe_result)
    a.add_get("/api/vehicle/values", h_values)
    a.add_get("/api/vehicle/poll", h_poll_get)
    a.add_post("/api/vehicle/poll", h_poll_start)
    a.add_delete("/api/vehicle/poll", h_poll_stop)
    a.add_get("/api/custom-pids", h_custom_list)
    a.add_post("/api/custom-pids", h_custom_add)
    a.add_delete("/api/custom-pids", h_custom_delete)
    a.add_get("/api/custom-pids/export", h_custom_export)
    a.add_post("/api/custom-pids/import", h_custom_import)
    a.add_put("/api/custom-pids/{id}", h_custom_update)
    a.add_delete("/api/custom-pids/{id}", h_custom_delete)
    a.add_get("/api/packs", h_packs)
    a.add_post("/api/packs/upload", h_pack_upload)
    a.add_get("/api/packs/example", h_pack_example)
    a.add_delete("/api/packs/{id}", h_pack_delete)
    a.add_get("/api/attribution", h_attr)
    a.add_get("/api/vehicle/dbc", h_dbc_catalog)
    a.add_get("/api/vehicle/dbc/{name}", h_dbc_text)
    a.add_get("/api/kb/dtc-pack/{code}", h_dtc_pack)

    async def on_cleanup(_app: web.Application) -> None:
        await mgr.shutdown()

    app.on_cleanup.append(on_cleanup)
    return mgr
