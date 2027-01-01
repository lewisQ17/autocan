"""HTTP routes of the v8 area tabletools: everything under /api/v8/tabletools/ (docs/V8.md).

Nothing here sends anything to a car. Every POST/PUT/DELETE is the human's (need_human); the switch and takeover routes
make new images in the file store, never anything more, and export/write check those like any edited image.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from aiohttp import web

from ..i18n import t as _t
from ..server.human import need_human
from ..session.errors import BadRequest, NotFound
from ..tune.defs import DefError
from ..tune.defs.export import EXPORT_FORMATS, export_def
from ..tune.image import ImageError
from . import defedit, hexview, identify, library, logtools, mapdata, switches, takeover

PREFIX = "/api/v8/tabletools"
_EXT = {"xdf": ("xdf", "application/xml"), "romraider": ("xml", "application/xml"), "csv": ("csv", "text/csv"),
        "a2l": ("a2l", "text/plain"), "mappack": ("json", "application/json")}


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    from ..server.app import body_json, ok
    from ..tune.routes import MAX_LOG_IMPORT, _read_multipart
    mgr = tune_mgr
    if mgr is None:
        return
    a = app.router

    def route(method: str, path: str, fn) -> None:
        async def handler(r: web.Request):
            if method != "GET":
                need_human(r)
            try:
                res = await fn(r)
            except (ImageError, DefError) as e:
                raise BadRequest(str(e)) from None
            return res if isinstance(res, web.StreamResponse) else ok(res)
        a.add_route(method, PREFIX + path, handler)

    def num(q, key: str, default: int) -> int:
        try:
            return int(str(q.get(key, default)), 0)
        except ValueError:
            raise BadRequest(_t("{k} moet een getal zijn.", k=key)) from None

    def attachment(data: bytes, name: str, ctype: str, extra: dict | None = None) -> web.Response:
        safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_.") else "_" for c in name)[:80] or "autocan"
        return web.Response(body=data, content_type=ctype,
                            headers={"Content-Disposition": f'attachment; filename="{safe}"', **(extra or {})})

    def image(image_id):
        return mgr._image(image_id)

    def other(q):
        return image(q["other"]).data if q.get("other") else None

    # ---- hex view ----
    async def hex_page(r):
        q = r.query
        return await asyncio.to_thread(lambda: hexview.page(
            image(q.get("image")).data, num(q, "offset", 0), num(q, "length", 256), q.get("view", "u8"),
            q.get("endian", "big") != "little", other(q)))

    async def hex_overview(r):
        q = r.query
        return await asyncio.to_thread(lambda: hexview.overview(
            image(q.get("image")).data, q.get("view", "u8"), q.get("endian", "big") != "little",
            num(q, "buckets", 512), num(q, "start", 0), num(q, "length", 0) or None, other(q)))

    async def hex_next(r):
        q = r.query
        data, b = image(q.get("image")).data, other(q)
        if b is None:
            raise BadRequest(_t("Kies een bestand om mee te vergelijken."))
        return {"offset": await asyncio.to_thread(hexview.next_difference, data, b, num(q, "after", 0))}

    # ---- definitions ----
    async def own(_r):
        return {"own": defedit.own_ids(mgr), "formats": list(EXPORT_FORMATS)}

    async def def_get(r):
        d = mgr.defs.get(r.match_info["id"])
        return {"id": d.id, "name": d.name, "own": d.id in defedit.own_ids(mgr), "image_size": d.image_size,
                "ecu_match": d.ecu_match, "tables": [defedit.table_json(t) for t in d.tables[:2000]]}

    async def def_preview(r):
        b = await body_json(r)
        img = image(b.get("image"))
        if not isinstance(b.get("table"), dict):
            raise BadRequest(_t("Een tabel moet een object zijn."))
        return await asyncio.to_thread(defedit.preview, img, b["table"])

    async def def_table(r):
        b = await body_json(r)
        img = image(b.get("image"))
        if not isinstance(b.get("table"), dict):
            raise BadRequest(_t("Een tabel moet een object zijn."))
        match = b.get("ecu_match")
        return defedit.upsert_table(mgr, b.get("def") or None, b["table"], replace_name=b.get("replace") or None,
                                    name=str(b.get("name") or ""), size=img.size,
                                    ecu_match=match if isinstance(match, dict) else None)

    async def def_table_delete(r):
        b = await body_json(r)
        return defedit.delete_table(mgr, r.match_info["id"], str(b.get("table", "")))

    async def def_meta(r):
        b = await body_json(r)
        d = defedit.get_own(mgr, r.match_info["id"])
        match = b.get("ecu_match")
        return defedit.save(mgr, str(b.get("name") or d.name), d.tables, size=d.image_size,
                            ecu_match=match if isinstance(match, dict) else d.ecu_match, replaces=d.id)

    async def def_copy(r):
        b = await body_json(r)
        return await asyncio.to_thread(defedit.copy_def, mgr, r.match_info["id"], str(b.get("name") or ""))

    async def def_delete(r):
        defedit.delete_def(mgr, r.match_info["id"])
        return {"ok": True}

    async def def_export(r):
        d = mgr.defs.get(r.match_info["id"])
        fmt = r.query.get("fmt", "csv")
        data, skipped = await asyncio.to_thread(export_def, d, fmt)
        ext, ctype = _EXT[fmt]
        stem = d.name.rsplit(".", 1)[0] if d.name.lower().endswith((".json", ".xdf", ".xml", ".csv", ".a2l")) else d.name
        return attachment(data, f"{stem}.{ext}", ctype, {"X-AutoCAN-Skipped": str(len(skipped))})

    async def match(r):
        img = image(r.query.get("image"))
        metas = mgr.list_defs()["items"]
        return {"items": await asyncio.to_thread(identify.matches, img.data, metas)}

    # ---- switches ----
    async def switch_list(r):
        q = r.query
        return await asyncio.to_thread(switches.listing, mgr, q.get("image"), q.get("def"))

    async def switch_set(r):
        b = await body_json(r)
        return switches.apply(mgr, b.get("image"), b.get("def"), b.get("id"), str(b.get("state", "")))

    # ---- take over ----
    async def locate(r):
        b = await body_json(r)
        src, d = mgr._pair(b.get("source"), b.get("def"))
        dst = image(b.get("target"))
        names = b.get("tables")
        if not isinstance(names, list) or not names or len(names) > takeover.MAX_TABLES:
            raise BadRequest(_t("Kies 1 tot {n} tabellen.", n=takeover.MAX_TABLES))
        by = {t.name: t for t in d.tables}
        if any(n not in by for n in names):
            raise NotFound(_t("Deze tabel staat niet in de definitie."))

        def run():
            out = []
            for n in names:
                p = takeover.locate(src.data, dst.data, by[n])
                if p["address"] is not None:
                    moved = takeover.moved(src.data, dst.data, by[n], p["address"])
                    tv = takeover.values_of(dst, moved)
                    p.update(values=tv.values, x=tv.x, y=tv.y, unit=by[n].unit,
                             source_values=takeover.values_of(src, by[n]).values)
                out.append(p)
            return out
        return {"items": await asyncio.to_thread(run)}

    async def confirm(r):
        """Only the proposals the human ticked become a definition for the other version."""
        b = await body_json(r)
        src, d = mgr._pair(b.get("source"), b.get("def"))
        dst = image(b.get("target"))
        picks = b.get("picks")
        if not isinstance(picks, list) or not picks or len(picks) > takeover.MAX_TABLES:
            raise BadRequest(_t("Bevestig minstens één voorstel."))
        by = {t.name: t for t in d.tables}
        out = []
        for p in picks:
            t = by.get(p.get("table")) if isinstance(p, dict) else None
            addr = p.get("address") if isinstance(p, dict) else None
            if t is None or isinstance(addr, bool) or not isinstance(addr, int) or not 0 <= addr < dst.size:
                raise BadRequest(_t("Een voorstel klopt niet (tabel of adres)."))
            moved = takeover.moved(src.data, dst.data, t, addr)
            takeover.values_of(dst, moved)
            out.append(moved)
        # forbidden stays forbidden: the name travels along, and the category is fixed from the source definition
        locked = {t.name for t in d.tables}
        out = [replace(t, category=_category_of(by[t.name], t)) if t.name in locked else t for t in out]
        label = dst.label or dst.id[:8]
        return await asyncio.to_thread(defedit.save, mgr, _t("{name} voor {label}", name=d.name, label=label), out,
                                       size=dst.size, ecu_match={})

    def _category_of(source, moved) -> str:
        from ..tune.policy import classify
        cat, why = classify(source)
        return cat if why else moved.category

    # ---- names, notes, versions ----
    async def lib(_r):
        return {**library.read(mgr), "tree": library.tree(mgr)}

    async def lib_image(r):
        b = await body_json(r)
        return library.set_image(mgr, r.match_info["id"], b.get("name"), b.get("note"))

    async def lib_table(r):
        b = await body_json(r)
        return library.set_table(mgr, str(b.get("def", "")), b.get("table"), b.get("note"))

    # ---- logs ----
    async def channels(_r):
        return {"items": logtools.channels(mgr)}

    async def channel_set(r):
        b = await body_json(r)
        return {"items": logtools.set_channel(mgr, b.get("name"), b.get("expr"), b.get("unit"))}

    async def log_data(r):
        from ..tune.datalog import DatalogError, query_log
        q = r.query
        lg = logtools.load(mgr, r.match_info["id"])

        def run():
            full, missing = logtools.with_channels(mgr, lg)
            cols = [c for c in q.get("columns", "").split(",") if c] or None
            f = lambda k: float(q[k]) if q.get(k) else None  # noqa: E731
            try:
                res = query_log(full, cols, f("from"), f("to"), num(q, "max", 2000), q.get("where"))
            except (DatalogError, ValueError) as e:
                raise BadRequest(str(e)) from None
            return {**res, "all_columns": [c for c in full.cols if full.col(c) is not None], "uncalculated": missing}
        return await asyncio.to_thread(run)

    async def log_csv(r):
        lg = logtools.load(mgr, r.match_info["id"])
        data = await asyncio.to_thread(lambda: logtools.csv_bytes(logtools.with_channels(mgr, lg)[0]))
        return attachment(data, f"{lg.id}.csv", "text/csv")

    async def log_delete(r):
        logtools.delete(mgr, r.match_info["id"])
        return {"ok": True}

    async def log_import(r):
        if not r.content_type.startswith("multipart/"):
            raise BadRequest(_t("Kies een logbestand."))
        data, filename, fields = await _read_multipart(r, MAX_LOG_IMPORT)
        return await asyncio.to_thread(logtools.import_ecu_log, mgr, data or b"", filename, fields.get("name", ""))

    # ---- histogram and correction ----
    async def histogram(r):
        b = await body_json(r)
        lg = logtools.load(mgr, b.get("log"))
        unit, table_values = "", None
        if b.get("table"):
            _t_def, tv = mapdata.table_axes(mgr, b.get("image"), b.get("def"), b.get("table"))
            if tv.x is None:
                raise BadRequest(_t("Deze tabel heeft geen assen; zonder assen weet AutoCAN niet bij welke cel een meting hoort."))
            xs, ys, unit, table_values = tv.x, tv.y, tv.unit, tv.values
        else:
            xs = mapdata.axis_list(b.get("xs"), "X")
            ys = mapdata.axis_list(b.get("ys"), "Y") if b.get("ys") else None

        def run():
            full, _m = logtools.with_channels(mgr, lg)
            return mapdata.histogram(full, b.get("x"), b.get("y"), b.get("z"), xs, ys, b.get("where"))
        return {**await asyncio.to_thread(run), "unit": unit, "table_values": table_values}

    async def correction(r):
        b = await body_json(r)
        lg = logtools.load(mgr, b.get("log"))

        def run():
            return mapdata.correction(mgr, logtools.with_channels(mgr, lg)[0], b)
        return await asyncio.to_thread(run)

    route("GET", "/hex", hex_page)
    route("GET", "/hex/overview", hex_overview)
    route("GET", "/hex/next", hex_next)
    route("GET", "/defs", own)
    route("GET", "/match", match)
    route("POST", "/defs/preview", def_preview)
    route("POST", "/defs/table", def_table)
    route("GET", "/defs/{id}", def_get)
    route("PUT", "/defs/{id}", def_meta)
    route("DELETE", "/defs/{id}", def_delete)
    route("DELETE", "/defs/{id}/table", def_table_delete)
    route("POST", "/defs/{id}/copy", def_copy)
    route("GET", "/defs/{id}/export", def_export)
    route("GET", "/switches", switch_list)
    route("POST", "/switches", switch_set)
    route("POST", "/takeover/locate", locate)
    route("POST", "/takeover/confirm", confirm)
    route("GET", "/library", lib)
    route("PUT", "/library/image/{id}", lib_image)
    route("PUT", "/library/table", lib_table)
    route("GET", "/channels", channels)
    route("POST", "/channels", channel_set)
    route("GET", "/logs/{id}/data", log_data)
    route("GET", "/logs/{id}/csv", log_csv)
    route("DELETE", "/logs/{id}", log_delete)
    route("POST", "/logs/import", log_import)
    route("POST", "/histogram", histogram)
    route("POST", "/correction", correction)
