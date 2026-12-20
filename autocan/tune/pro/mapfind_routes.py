"""HTTP for the map finder (autocan/tune/pro/mapfind.py): search maps in an image without a definition, compare with the
original, and turn named maps into an AutoCAN JSON definition. Search results live in memory (last few images only).

POST /api/tune/pro/mapfind/scan {image, min_len?, max_len?}        search (seconds for a few MB; runs off the event loop)
GET  /api/tune/pro/mapfind/candidates?image=&confidence=&kind=&offset=&limit=
GET  /api/tune/pro/mapfind/preview?image=&id=                       raw values + axes of one candidate
POST /api/tune/pro/mapfind/compare {a, b}                           a = original, b = modified (same size)
POST /api/tune/pro/mapfind/export {image, name?, maps[{id,name,unit?,scale?,x_name?,x_unit?,x_scale?,y_*?,role?,
                                   description?}]}                  the JSON definition as text; a role only from a human
POST /api/tune/pro/mapfind/save  H  same body                       stores it as a definition (DefStore), human only

Read-only for agents (scan, candidates, preview, compare, export without roles). Saving changes what every other Tunen
screen reads, so only the human may (H: this process's UI token + our Origin; checked again in MapFindService.save).
"""
from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from typing import Any

from aiohttp import web

from . import mapfind as mf

MAX_CACHED = 4
MAX_PAGE = 500


class MapFindService:
    def __init__(self, mgr: Any):
        self.mgr = mgr
        self._cache: OrderedDict[str, mf.ScanResult] = OrderedDict()
        self._lock = asyncio.Lock()

    def _bad(self, msg: str):
        from ...session.errors import BadRequest
        return BadRequest(msg)

    def _image(self, image_id: Any):
        return self.mgr._image(image_id)

    def cached(self, image_id: str) -> mf.ScanResult:
        res = self._cache.get(image_id)
        if res is None:
            raise self._bad("Zoek eerst kaarten in dit beeld.")
        self._cache.move_to_end(image_id)
        return res

    def _store(self, image_id: str, res: mf.ScanResult) -> None:
        self._cache[image_id] = res
        self._cache.move_to_end(image_id)
        while len(self._cache) > MAX_CACHED:
            self._cache.popitem(last=False)

    async def scan(self, body: dict) -> dict:
        img = self._image(body.get("image"))
        opts = {}
        for k in ("min_len", "max_len"):
            v = body.get(k)
            if v is not None:
                if not isinstance(v, int) or isinstance(v, bool):
                    raise self._bad(f"'{k}' moet een geheel getal zijn.")
                opts[k] = v
        async with self._lock:                 # one search at a time: it is CPU heavy
            try:
                res = await asyncio.to_thread(mf.scan, img.data, **opts)
            except mf.MapFindError as e:
                raise self._bad(str(e)) from None
        self._store(img.id, res)
        return {"image": img.id, "summary": res.summary, **self._page(res, {})}

    @staticmethod
    def _page(res: mf.ScanResult, q: Any) -> dict:
        items = res.candidates
        conf = q.get("confidence")
        if conf in ("hoog", "middel", "laag"):
            order = {"hoog": 0, "middel": 1, "laag": 2}
            items = [c for c in items if order[c.confidence] <= order[conf]]
        kind = q.get("kind")
        if kind in ("2d", "1d"):
            items = [c for c in items if c.kind == kind]
        try:
            offset = max(0, int(q.get("offset") or 0))
            limit = max(1, min(MAX_PAGE, int(q.get("limit") or 200)))
        except (TypeError, ValueError):
            offset, limit = 0, 200
        return {"total": len(items), "offset": offset, "items": [c.to_json() for c in items[offset:offset + limit]]}

    def candidates(self, q: Any) -> dict:
        img_id = q.get("image")
        res = self.cached(str(img_id or ""))
        return {"image": img_id, "summary": res.summary, **self._page(res, q)}

    def preview(self, q: Any) -> dict:
        img = self._image(q.get("image"))
        res = self.cached(img.id)
        c = res.get(str(q.get("id") or ""))
        if c is None:
            raise self._bad("Onbekende kaart; zoek opnieuw.")
        try:
            return mf.preview(img.data, c)
        except mf.MapFindError as e:
            raise self._bad(str(e)) from None

    async def compare(self, body: dict) -> dict:
        a, b = self._image(body.get("a")), self._image(body.get("b"))
        if a.id == b.id:
            raise self._bad("Kies twee verschillende beelden.")
        if a.size != b.size:
            raise self._bad(f"De beelden zijn niet even groot ({a.size} en {b.size} bytes); vergelijken kan alleen bij "
                            "dezelfde software.")
        res = self._cache.get(a.id)
        if res is None:
            async with self._lock:
                try:
                    res = await asyncio.to_thread(mf.scan, a.data)
                except mf.MapFindError as e:
                    raise self._bad(str(e)) from None
            self._store(a.id, res)
        try:
            out = await asyncio.to_thread(mf.compare, a.data, b.data, res)
        except mf.MapFindError as e:
            raise self._bad(str(e)) from None
        return {"a": a.id, "b": b.id, **out}

    def _export(self, body: dict, human: bool) -> tuple[bytes, list[str], Any]:
        from ..manager import family_of_key
        img = self._image(body.get("image"))
        res = self.cached(img.id)
        try:
            raw, warnings = mf.export_def(img, res, body.get("maps"), human=human, def_name=str(body.get("name") or ""),
                                          family=family_of_key(img.ecu_key))
        except mf.MapFindError as e:
            raise self._bad(str(e)) from None
        return raw, warnings, img

    def export(self, body: dict, *, human: bool) -> dict:
        raw, warnings, img = self._export(body, human)
        return {"filename": f"autocan-kaarten-{img.id[:8]}.json", "text": raw.decode("utf-8"),
                "definition": json.loads(raw), "warnings": warnings}

    def save(self, body: dict, *, human: Any) -> dict:
        from ..manager import _require_human
        _require_human(human, "Gevonden kaarten als definitie bewaren")
        raw, warnings, img = self._export(body, True)
        meta = self.mgr.import_def(raw, f"autocan-kaarten-{img.id[:8]}.json")
        return {"def": meta, "warnings": warnings}


MAPFIND_KEY = web.AppKey("tune_mapfind", MapFindService)


def add_routes(app: web.Application, session: Any, mgr: Any) -> MapFindService:
    from ...server.app import body_json, ok, ui_token_ok

    svc = MapFindService(mgr)
    app[MAPFIND_KEY] = svc
    a = app.router

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    async def h_scan(r):
        return ok(await svc.scan(await body_json(r)))

    async def h_candidates(r):
        return ok(svc.candidates(r.query))

    async def h_preview(r):
        return ok(svc.preview(r.query))

    async def h_compare(r):
        return ok(await svc.compare(await body_json(r)))

    async def h_export(r):
        return ok(svc.export(await body_json(r), human=is_human(r)))

    async def h_save(r):
        return ok(svc.save(await body_json(r), human=is_human(r)))

    a.add_post("/api/tune/pro/mapfind/scan", h_scan)
    a.add_get("/api/tune/pro/mapfind/candidates", h_candidates)
    a.add_get("/api/tune/pro/mapfind/preview", h_preview)
    a.add_post("/api/tune/pro/mapfind/compare", h_compare)
    a.add_post("/api/tune/pro/mapfind/export", h_export)
    a.add_post("/api/tune/pro/mapfind/save", h_save)
    return svc
