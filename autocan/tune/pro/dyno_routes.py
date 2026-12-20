"""HTTP routes of the pro dyno area. H = human only (UI token + own Origin for non-GET). Everything computed is an ESTIMATE.

GET    /api/tune/pro/dyno/correction?std=&t_c=&p_kpa=&rh_pct=     atmospheric correction factor (J1349 / DIN 70020)
POST   /api/tune/pro/dyno/analyze {log, weight_kg, extra_kg?, cda_m2?, crr?, drivetrain_loss?, rot?, grade_pct?, std?, env?, save?, name?}
         save needs H; without save nothing is stored (agents may analyze)
POST   /api/tune/pro/dyno/roadload {log, weight_kg, extra_kg?, rot?}   coast-down fit of Crr and CdA
POST   /api/tune/pro/dyno/average {a, b}                         mean of two saved runs (opposite directions)
GET    /api/tune/pro/dyno/runs · GET /runs/{id} · DELETE /runs/{id} H
GET    /api/tune/pro/dyno/sheets · GET /sheets/{id} · POST /sheets H (multipart file + name?, basis?, std?, mapping?, units?) · DELETE /sheets/{id} H
POST   /api/tune/pro/dyno/overlay {sheet, run | log+params, basis?, corrected?}
The integrator calls add_routes(app, session, mgr) before the /api/{tail} catch-all.
"""
from __future__ import annotations

from ...i18n import t as _t
import json
from typing import Any

from aiohttp import web

from ...session.errors import BadRequest
from ..datalog import DatalogError, load_log
from . import dyno as dy

DYNO_KEY = web.AppKey("tune_pro_dyno", dy.ProDynoStore)
_P = "/api/tune/pro/dyno"
_FIELDS = {"name": 200, "basis": 20, "std": 20, "mapping": 4000, "units": 1000}


def add_routes(app: web.Application, session: Any, mgr: Any) -> dy.ProDynoStore:
    from ...server.app import body_json, ok, ui_token_ok

    home = getattr(mgr, "home", None) or getattr(session, "home")
    store = dy.ProDynoStore(home)
    app[DYNO_KEY] = store

    def need_human(r: web.Request) -> None:
        if not (ui_token_ok(r) and (r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None)):
            raise web.HTTPForbidden(text="Dit kan alleen een mens vanuit de AutoCAN-app zelf doen.")

    def is_human(r: web.Request) -> bool:
        return ui_token_ok(r) and (r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None)

    def log_of(i: Any):
        try:
            return load_log(i, home)
        except DatalogError as e:
            raise BadRequest(str(e)) from None

    def env_of(b: dict) -> dict | None:
        e = b.get("env")
        if not e:
            return None
        if not isinstance(e, dict):
            raise BadRequest(_t("env is een object {t_c, p_kpa, rh_pct}."))
        try:
            return {"t_c": float(e["t_c"]), "p_kpa": float(e["p_kpa"]), "rh_pct": float(e.get("rh_pct", 0.0))}
        except (KeyError, TypeError, ValueError):
            raise BadRequest(_t("env heeft getallen t_c, p_kpa en (optioneel) rh_pct nodig.")) from None

    def run_of(b: dict) -> dict:
        if b.get("run"):
            return store.run(str(b["run"]))
        return dy.analyze_log(log_of(b.get("log")), dy.clean_params(b), env_of(b), str(b.get("std") or "none"))

    async def h_corr(r):
        q = r.query
        try:
            t, p, rh = float(q.get("t_c", "")), float(q.get("p_kpa", "")), float(q.get("rh_pct", "0"))
        except ValueError:
            raise BadRequest(_t("t_c, p_kpa en rh_pct moeten getallen zijn.")) from None
        return ok(dy.correction_factor(q.get("std", "j1349"), t, p, rh))

    async def h_analyze(r):
        b = await body_json(r)
        res = dy.analyze_log(log_of(b.get("log")), dy.clean_params(b), env_of(b), str(b.get("std") or "none"))
        if b.get("save"):
            need_human(r)
            res = store.add_run(res, str(b.get("name") or ""))
        return ok(res)

    async def h_roadload(r):
        b = await body_json(r)
        p = dy.clean_params(b)
        return ok(dy.fit_road_load(dy.samples_from_log(log_of(b.get("log"))), p["weight_kg"], p["rot"], p["extra_kg"]))

    async def h_average(r):
        b = await body_json(r)
        return ok(dy.average_runs(store.run(str(b.get("a"))), store.run(str(b.get("b")))))

    async def h_runs(_r):
        return ok({"items": store.runs()})

    async def h_run(r):
        return ok(store.run(r.match_info["id"]))

    async def h_run_del(r):
        need_human(r)
        store.delete_run(r.match_info["id"])
        return ok({"ok": True})

    async def h_sheets(_r):
        return ok({"items": store.sheets()})

    async def h_sheet(r):
        return ok(store.sheet(r.match_info["id"]))

    async def h_sheet_add(r):
        need_human(r)
        data, fname, fields = None, "", {}
        async for part in await r.multipart():
            if part.name == "file":
                buf = bytearray()
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > dy.MAX_SHEET_BYTES:
                        raise web.HTTPRequestEntityTooLarge(max_size=dy.MAX_SHEET_BYTES, actual_size=len(buf))
                data, fname = bytes(buf), part.filename or ""
            elif part.name in _FIELDS:
                fields[part.name] = (await part.text())[:_FIELDS[part.name]]
        if not data:
            raise BadRequest(_t("Kies een CSV-bestand."))

        def js(k: str) -> dict | None:
            if not fields.get(k):
                return None
            try:
                v = json.loads(fields[k])
            except ValueError:
                raise BadRequest(_t("{k} is geen geldige JSON.", k=k)) from None
            if not isinstance(v, dict):
                raise BadRequest(_t("{k} moet een object zijn.", k=k))
            return v
        sheet = dy.parse_sheet(data, fname, js("mapping"), js("units"))
        return ok(store.add_sheet(sheet, fields.get("name") or None, fields.get("basis") or None, fields.get("std") or None))

    async def h_sheet_del(r):
        need_human(r)
        store.delete_sheet(r.match_info["id"])
        return ok({"ok": True})

    async def h_overlay(r):
        b = await body_json(r)
        return ok(dy.overlay(store.sheet(str(b.get("sheet"))), run_of(b), b.get("basis"), bool(b.get("corrected", True))))

    a = app.router
    a.add_get(_P + "/correction", h_corr)
    a.add_post(_P + "/analyze", h_analyze)
    a.add_post(_P + "/roadload", h_roadload)
    a.add_post(_P + "/average", h_average)
    a.add_get(_P + "/runs", h_runs)
    a.add_get(_P + "/runs/{id}", h_run)
    a.add_delete(_P + "/runs/{id}", h_run_del)
    a.add_get(_P + "/sheets", h_sheets)
    a.add_get(_P + "/sheets/{id}", h_sheet)
    a.add_post(_P + "/sheets", h_sheet_add)
    a.add_delete(_P + "/sheets/{id}", h_sheet_del)
    a.add_post(_P + "/overlay", h_overlay)
    return store
