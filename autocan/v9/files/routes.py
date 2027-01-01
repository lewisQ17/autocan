"""HTTP routes of the V9 area files: everything under /api/v9/files/ (docs/V9.md).

GET  rec/{name}/signals.csv ?specs=all|JSON &t0 &t1 &layout=wide|long &step &sheet=1     decoded signals of an opened recording
POST rec/{name}/log {specs, t0, t1, step, name}         the same as a log of Tunen
POST logs/import (multipart "file")                     a measurement file as a log
GET  logs/shift ?a &b   POST logs/merge {a, b, shift}   two logs on one time axis
GET  logs/{id}.ld                                       a log as .ld
POST laps/import (multipart "file")                     a driven route as a lap session
GET  laps/{id}.vbo|.ld  ·  GET trips/{id}.vbo           routes for other programs
GET  dbc ?name &fmt=dbc|kcd|sym                         a loaded CAN description in another format
GET  desc  ·  POST desc (multipart)  ·  DELETE desc/{id}  ·  POST desc/link {module, file, ecu}
GET  desc/module ?key &tx &rx  ·  POST desc/decode {module, values: {did: hex}}     the person's own diagnostic descriptions
"""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

from aiohttp import web

from ...analyse.routes import OPEN_KEY, _num
from ...i18n import t as _t
from ...server.human import need_human
from ...session.errors import BadRequest, NotFound
from . import dbcwrite, diagdesc, export, logs, trackfiles

BASE = "/api/v9/files"
MAX_LOG_FILE = 512 * 1024 * 1024


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]+", "_", name).strip("_.")[:80] or "autocan"


def _file(data: bytes, name: str, kind: str = "application/octet-stream", extra: dict | None = None) -> web.Response:
    return web.Response(body=data, content_type=kind, headers={"Content-Disposition": f'attachment; filename="{_safe(name)}"', "Cache-Control": "no-store",
                                                               "X-Content-Type-Options": "nosniff", **(extra or {})})


async def _upload(req: web.Request, limit: int, use: Callable[[Path, str], Any]) -> Any:
    """Write the uploaded file to a temporary place and hand it to `use` in a worker thread."""
    need_human(req)
    if not (req.content_type or "").startswith("multipart/"):
        raise BadRequest(_t("Kies een bestand."))
    async for part in await req.multipart():
        if part.name != "file":
            continue
        filename = Path(unquote(part.filename or "bestand").replace("\\", "/")).name[:120] or "bestand"
        with tempfile.TemporaryDirectory(prefix="autocan-") as folder:
            path, size = Path(folder) / "upload", 0
            with open(path, "wb") as fh:
                while chunk := await part.read_chunk(1 << 20):
                    size += len(chunk)
                    if size > limit:
                        raise BadRequest(_t("Het bestand is te groot."))
                    await asyncio.to_thread(fh.write, chunk)
            if not size:
                raise BadRequest(_t("Dit bestand is leeg."))
            return await asyncio.to_thread(use, path, filename)
    raise BadRequest(_t("Kies een bestand."))


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...server.app import body_json, ok
    from ...session.paths import home
    from ...tabletools.logtools import load
    descriptions = diagdesc.Descriptions(home())
    session.descriptions = descriptions                      # the module screens look fault texts up here
    a = app.router

    async def body(req: web.Request) -> dict:
        need_human(req)
        return await body_json(req)

    def specs_of(value: Any) -> Any:
        if isinstance(value, str) and value != "all":
            try:
                value = json.loads(value)
            except ValueError:
                raise BadRequest(_t("Kies eerst een signaal.")) from None
        return value

    # ---- signals of a recording ------------------------------------------------------------------------------------------
    async def signals_csv(req: web.Request) -> web.StreamResponse:
        name, q = req.match_info["name"], req.query
        idx = await req.app[OPEN_KEY].index(name)
        layout = "long" if q.get("layout") == "long" else "wide"
        with tempfile.TemporaryDirectory(prefix="autocan-") as folder:
            path = Path(folder) / "signals.csv"
            try:
                res = await asyncio.to_thread(export.write_csv, idx, session.dbc, path, specs_of(q.get("specs", "all")), t0=_num(q.get("t0")),
                                              t1=_num(q.get("t1")), layout=layout, step=_num(q.get("step"), 0.1), sheet=q.get("sheet") == "1")
            except (TypeError, ValueError):
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
            out = web.StreamResponse(headers={"Content-Type": "text/csv; charset=utf-8", "Cache-Control": "no-store",
                                              "Content-Disposition": f'attachment; filename="{_safe(Path(name).stem)}-signalen.csv"',
                                              "X-Rows": str(res["rows"]), "X-Cut": "1" if res["cut"] else "0"})
            out.content_length = path.stat().st_size
            await out.prepare(req)
            with open(path, "rb") as fh:
                while chunk := await asyncio.to_thread(fh.read, 1 << 20):
                    await out.write(chunk)
            await out.write_eof()
            return out

    async def signals_log(req: web.Request) -> web.Response:
        b = await body(req)
        name = req.match_info["name"]
        idx = await req.app[OPEN_KEY].index(name)

        def run() -> dict:
            try:
                g = export.as_group(idx, session.dbc, specs_of(b.get("specs", "all")), t0=_num(b.get("t0")), t1=_num(b.get("t1")),
                                    step=_num(b.get("step"), 0.1))
            except (TypeError, ValueError):
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
            return logs.store(tune_mgr, [g], name, name=str(b.get("name") or Path(name).stem)[:80],
                              start=0.0 if idx.meta["relative"] else idx.start)
        return ok(await asyncio.to_thread(run))

    # ---- logs ------------------------------------------------------------------------------------------------------------
    async def log_import(req: web.Request) -> web.Response:
        return ok(await _upload(req, MAX_LOG_FILE, lambda path, name: logs.import_file(tune_mgr, path, name)))

    async def log_shift(req: web.Request) -> web.Response:
        x, y = load(tune_mgr, req.query.get("a")), load(tune_mgr, req.query.get("b"))
        return ok(await asyncio.to_thread(logs.shift_of, x, y))

    async def log_merge(req: web.Request) -> web.Response:
        b = await body(req)
        return ok(await asyncio.to_thread(logs.merge, tune_mgr, b.get("a"), b.get("b"), _num(b.get("shift"), 0.0), str(b.get("name") or "")[:80]))

    async def log_ld(req: web.Request) -> web.Response:
        lg = load(tune_mgr, req.match_info["id"])
        return _file(await asyncio.to_thread(logs.log_ld, lg), f"{lg.id}.ld")

    # ---- routes ----------------------------------------------------------------------------------------------------------
    def laps() -> Any:
        return session.extras.laps

    async def laps_import(req: web.Request) -> web.Response:
        def use(path: Path, name: str) -> dict:
            if path.stat().st_size > trackfiles.MAX_BYTES:
                raise BadRequest(_t("Het bestand is te groot."))
            got = trackfiles.parse(path.read_bytes(), name)
            fx, notes = got["fixes"], list(got["notes"])
            start = got["start"]
            if not start:                                     # no date in the file: the laps are right, the day is that of reading it in
                start = time.time() - fx[-1]["t"]
                notes.append(_t("Het bestand zegt niet wanneer dit gereden is. De sessie staat daarom op vandaag."))
            s = laps().import_session([{**f, "t": f["t"] + start} for f in fx], line=got["line"], lap_numbers=got["laps"], source=name)
            how = {"zelf gekozen": _t("In het bestand staat geen start/finish-lijn. AutoCAN koos zelf een plek waar de route telkens langskomt; de "
                                      "rondetijden kloppen, maar tellen vanaf die plek."),
                   "rondenummers": _t("De start/finish-lijn is afgeleid uit de rondenummers in het bestand."),
                   "eigen lijn": _t("Geteld over de start/finish-lijn die je zelf gezet hebt.")}.get(s["imported"])
            return {"id": s["id"], "laps": len(s["laps"]), "summary": s["summary"], "notes": notes + ([how] if how else [])}
        return ok(await _upload(req, trackfiles.MAX_BYTES, use))

    def car() -> str:
        try:
            v = session.extras.garage.active() or {}
        except Exception:  # noqa: BLE001 - the name is a nicety, never a reason to refuse the export
            return ""
        return " ".join(str(x) for x in (v.get("make"), v.get("model"), v.get("year")) if x)

    async def laps_file(req: web.Request) -> web.Response:
        sid, fmt = req.match_info["id"], req.match_info["fmt"]
        s = laps().get_session(sid)
        fx = laps().track(sid)
        if fmt == "vbo":
            return _file(await asyncio.to_thread(lambda: trackfiles.write_vbo(fx, line=s.get("line"))), f"autocan-rondes-{sid}.vbo")
        return _file(await asyncio.to_thread(logs.laps_ld, fx, s, car()), f"autocan-rondes-{sid}.ld")

    async def trip_file(req: web.Request) -> web.Response:
        tid = req.match_info["id"]
        fx = await asyncio.to_thread(session.extras.gps.track, tid)
        if req.match_info["fmt"] == "vbo":
            return _file(await asyncio.to_thread(trackfiles.write_vbo, fx), f"autocan-rit-{tid}.vbo")
        return _file(await asyncio.to_thread(logs.laps_ld, fx, None, car()), f"autocan-rit-{tid}.ld")

    # ---- CAN descriptions ------------------------------------------------------------------------------------------------
    async def dbc_file(req: web.Request) -> web.Response:
        name = req.query.get("name", "")
        _source, db = session.dbc.database(name)
        fmt = req.query.get("fmt", "dbc")
        data, left = await asyncio.to_thread(dbcwrite.write, db, fmt)
        return _file(data, f"{Path(name).stem}.{fmt}", extra={"X-Left-Out": str(len(left))})

    # ---- diagnostic descriptions -------------------------------------------------------------------------------------------
    def address(v: Any) -> int | None:
        x = _num(v)
        return None if x is None else int(x)

    async def desc_list(_req: web.Request) -> web.Response:
        return ok(descriptions.items())

    async def desc_add(req: web.Request) -> web.Response:
        return ok(await _upload(req, diagdesc.MAX_FILE, lambda path, name: descriptions.add(path.read_bytes(), name)))

    async def desc_delete(req: web.Request) -> web.Response:
        need_human(req)
        await asyncio.to_thread(descriptions.remove, req.match_info["id"])
        return ok(descriptions.items())

    async def desc_link(req: web.Request) -> web.Response:
        b = await body(req)
        descriptions.link(str(b.get("module") or ""), str(b["file"]) if b.get("file") else None, int(_num(b.get("ecu"), 0)))
        return ok(descriptions.items())

    def found(key: str, tx: Any, rx: Any) -> tuple[dict, str, int, bool]:
        hit = descriptions.of(key, address(tx), address(rx))
        if hit is None:
            raise NotFound(_t("Er is nog geen beschrijving gekozen voor deze computer."))
        return descriptions.ecu(hit[0], hit[1]), *hit

    async def desc_module(req: web.Request) -> web.Response:
        q = req.query
        try:
            e, file, number, chosen = found(q.get("key", ""), q.get("tx"), q.get("rx"))
        except NotFound:
            return ok({"ecu": None})
        return ok({"ecu": {"name": e["name"], "file": file, "number": number, "chosen": chosen,
                           "dids": [{"did": k, "name": v["name"], "fields": len(v["fields"]), "uds": v["service"] == 0x22} for k, v in e["dids"].items()],
                           "dtcs": e["dtcs"], "routines": [{"id": k, "name": v} for k, v in e["routines"].items()]}})

    async def desc_decode(req: web.Request) -> web.Response:
        b = await body(req)
        e, *_rest = found(str(b.get("module") or ""), b.get("tx"), b.get("rx"))
        values = b.get("values")
        if not isinstance(values, dict) or len(values) > 64:
            raise BadRequest(_t("Het verzoek was niet geldig."))
        out = {}
        for did, text in values.items():
            item = e["dids"].get(str(did).upper())
            try:
                raw = bytes.fromhex(str(text))[:4096]
            except ValueError:
                raise BadRequest(_t("Het verzoek was niet geldig.")) from None
            out[did] = {"name": item["name"], "rows": diagdesc.decode(item, raw)} if item else None
        return ok({"values": out})

    for method, path, fn in (
            ("GET", "rec/{name}/signals.csv", signals_csv), ("POST", "rec/{name}/log", signals_log), ("POST", "logs/import", log_import),
            ("GET", "logs/shift", log_shift), ("POST", "logs/merge", log_merge), ("GET", r"logs/{id:[A-Za-z0-9_.\-]+}.ld", log_ld),
            ("POST", "laps/import", laps_import), ("GET", "laps/{id:[A-Za-z0-9]+}.{fmt:vbo|ld}", laps_file),
            ("GET", r"trips/{id:[A-Za-z0-9_\-]+}.{fmt:vbo|ld}", trip_file), ("GET", "dbc", dbc_file), ("GET", "desc", desc_list),
            ("POST", "desc", desc_add), ("DELETE", "desc/{id}", desc_delete), ("POST", "desc/link", desc_link), ("GET", "desc/module", desc_module),
            ("POST", "desc/decode", desc_decode)):
        a.add_route(method, f"{BASE}/{path}", fn)
