"""HTTP routes of the workshop area (customers, vehicles, file history, job cards, report, exchange, search).

H = human only (this process's UI token; own Origin for anything but GET). Customer data is personal data, so every route is
human-only except GET /api/tune/workshop/vehicles/{id}/history, which agents (level 1) may read WITHOUT customer, VIN, plate or notes.
The integrator calls add_routes(app, session, mgr) before the /api/{tail} catch-all and adds the UI-only pattern for
`tune/workshop/.*` to server/app.py::_UI_ONLY when it wants the guard middleware to refuse agents there too.

GET/POST  /api/tune/workshop/customers H        GET/PUT/DELETE /customers/{id} H      GET /customers/{id}/export H (json, GDPR)
GET/POST  /api/tune/workshop/vehicles H (?customer=)   GET/PUT/DELETE /vehicles/{id} H   POST /vehicles/{id}/files H
GET       /api/tune/workshop/vehicles/{id}/history      agents ok, anonymised
GET/POST  /api/tune/workshop/jobs H (?vehicle=)  GET/PUT /jobs/{id} H  POST /jobs/{id}/close H {status}  GET /jobs/{id}/report H (html)
GET       /api/tune/workshop/search?q= H
POST      /api/tune/workshop/exchange/export H {images[], def?, passphrase, sender?, note?, ecu_key?}  -> .autocan-tune zip
POST      /api/tune/workshop/exchange/verify H multipart file+passphrase  -> summary (stores nothing)
POST      /api/tune/workshop/exchange/import H multipart file+passphrase  -> images stored (never stock, never applied)
"""
from __future__ import annotations

from ...i18n import t as _t
import logging
from typing import Any

from aiohttp import web

from ...session.errors import BadRequest
from ..image import ImageError
from . import exchange as ex
from .workshop import WorkshopStore

log = logging.getLogger("autocan.tune.workshop")
WORKSHOP_KEY = web.AppKey("tune_workshop", WorkshopStore)
_P = "/api/tune/workshop"


async def _read_package(r: web.Request) -> tuple[bytes, str]:
    data, phrase = None, ""
    reader = await r.multipart()
    async for part in reader:
        if part.name == "file":
            buf = bytearray()
            while True:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > ex.MAX_TOTAL:
                    raise web.HTTPRequestEntityTooLarge(max_size=ex.MAX_TOTAL, actual_size=len(buf))
            data = bytes(buf)
        elif part.name == "passphrase":
            phrase = (await part.text())[:ex.MAX_PASS + 1]
    if not data:
        raise BadRequest(_t("Kies een .autocan-tune-bestand."))
    return data, phrase


def add_routes(app: web.Application, session: Any, mgr: Any) -> WorkshopStore:
    from ...server.app import body_json, ok, ui_token_ok

    def resolve(kind: str, ref: str) -> bool | None:
        if kind == "image":
            return mgr.store.verify(ref) if len(ref) == 64 else False
        if kind == "session":
            try:
                mgr.sessions.get(ref)
                return True
            except Exception:  # noqa: BLE001
                return False
        return None

    store = WorkshopStore(mgr.home, mgr.store, resolve=resolve)
    app[WORKSHOP_KEY] = store
    a = app.router

    def human(r: web.Request) -> None:
        if not ui_token_ok(r) or (r.method not in ("GET", "HEAD") and r.headers.get("Origin") is None):
            raise BadRequest(_t("Klant- en werkplaatsgegevens beheer je alleen zelf in de AutoCAN-app; een agent heeft hier geen toegang toe."))

    def route(method: str, path: str, fn):
        async def h(r: web.Request):
            human(r)
            return await fn(r)
        getattr(a, f"add_{method}")(f"{_P}{path}", h)

    async def j(r):
        return await body_json(r)

    mid = lambda r, k="id": r.match_info[k]  # noqa: E731

    # customers
    async def customers(_r): return ok({"items": store.customers()})
    async def customer_new(r): return ok(store.customer_create(await j(r)))
    async def customer_get(r): return ok(store.customer_get(mid(r)))
    async def customer_put(r): return ok(store.customer_update(mid(r), await j(r)))

    async def customer_del(r):
        if (await j(r)).get("confirm") is not True:
            raise BadRequest(_t("Bevestig het verwijderen met confirm:true. Dit wist de klant, zijn voertuigen en opdrachten."))
        log.warning("werkplaats: klant %s verwijderd door de mens", mid(r))
        return ok(store.customer_delete(mid(r)))

    async def customer_export(r):
        name, data = store.customer_export(mid(r))
        return web.Response(body=data, content_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    # vehicles
    async def vehicles(r): return ok({"items": store.vehicles(r.query.get("customer") or None)})
    async def vehicle_new(r): return ok(store.vehicle_create(await j(r)))
    async def vehicle_get(r): return ok(store.vehicle_get(mid(r)))
    async def vehicle_put(r): return ok(store.vehicle_update(mid(r), await j(r)))
    async def vehicle_file(r): return ok(store.vehicle_add_file(mid(r), await j(r), author="mens"))

    async def vehicle_del(r):
        if (await j(r)).get("confirm") is not True:
            raise BadRequest(_t("Bevestig het verwijderen met confirm:true. Dit wist het voertuig en zijn opdrachten."))
        return ok(store.vehicle_delete(mid(r)))

    async def history(r):          # not human-only: anonymised
        return ok(store.history_anonymous(mid(r)))

    # jobs
    async def jobs(r): return ok({"items": store.jobs(r.query.get("vehicle") or None)})
    async def job_new(r): return ok(store.job_create(await j(r)))
    async def job_get(r): return ok(store.job_get(mid(r)))
    async def job_put(r): return ok(store.job_update(mid(r), await j(r)))
    async def job_close(r): return ok(store.job_close(mid(r), (await j(r)).get("status") or "klaar"))

    async def job_report(r):
        body = store.report_html(mid(r), workshop=r.query.get("workshop", ""))
        return web.Response(text=body, content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"})

    async def search(r): return ok({"items": store.search(r.query.get("q"))})

    # exchange
    async def x_export(r):
        b = await j(r)
        ids = b.get("images")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise BadRequest(_t("Kies de beelden die je wilt delen (lijst van beeld-id's)."))
        images, edits, ecu_key = [], [], b.get("ecu_key")
        for i in ids:
            try:
                img = mgr.store.get(i)
                meta = mgr.store.meta(i)
            except ImageError as e:
                raise BadRequest(str(e)) from None
            images.append({"name": img.label or "beeld", "data": img.data, "label": img.label, "image_id": img.id})
            edits += meta.get("edits") or []
            ecu_key = ecu_key or img.ecu_key
        definition = None
        if b.get("def"):
            try:
                definition = {"name": mgr.defs.meta(b["def"]).get("name") or "definitie",
                              "data": mgr.defs._path(b["def"], "def").read_bytes()}
            except OSError:
                raise BadRequest(_t("Deze definitie is niet leesbaar.")) from None
        data = ex.build_package(images=images, definition=definition, edits=edits, ecu_key=ecu_key, passphrase=b.get("passphrase"),
                                sender=b.get("sender") or "", note=b.get("note") or "")
        log.warning("werkplaats: uitwisselpakket gemaakt met %d beeld(en) door de mens", len(images))
        return web.Response(body=data, content_type="application/zip",
                            headers={"Content-Disposition": f'attachment; filename="tune-{ids[0][:12]}{ex.EXT}"',
                                     "Cache-Control": "no-store"})

    async def x_verify(r):
        data, phrase = await _read_package(r)
        return ok(ex.summary(ex.verify_package(data, phrase)))

    async def x_import(r):
        data, phrase = await _read_package(r)
        pkg = ex.verify_package(data, phrase)
        res = ex.import_package(pkg, mgr.store, mgr.defs)
        log.warning("werkplaats: uitwisselpakket geimporteerd (%d beeld(en)) door de mens", len(res["images"]))
        return ok({**ex.summary(pkg), **res})

    route("get", "/customers", customers); route("post", "/customers", customer_new)
    route("get", "/customers/{id}", customer_get); route("put", "/customers/{id}", customer_put)
    route("delete", "/customers/{id}", customer_del); route("get", "/customers/{id}/export", customer_export)
    route("get", "/vehicles", vehicles); route("post", "/vehicles", vehicle_new)
    route("get", "/vehicles/{id}", vehicle_get); route("put", "/vehicles/{id}", vehicle_put)
    route("delete", "/vehicles/{id}", vehicle_del); route("post", "/vehicles/{id}/files", vehicle_file)
    a.add_get(f"{_P}/vehicles/{{id}}/history", history)
    route("get", "/jobs", jobs); route("post", "/jobs", job_new)
    route("get", "/jobs/{id}", job_get); route("put", "/jobs/{id}", job_put)
    route("post", "/jobs/{id}/close", job_close); route("get", "/jobs/{id}/report", job_report)
    route("get", "/search", search)
    route("post", "/exchange/export", x_export); route("post", "/exchange/verify", x_verify)
    route("post", "/exchange/import", x_import)
    return store
