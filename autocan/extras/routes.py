"""HTTP routes of the extras. INTEGRATOR wires them in before the /api/{tail} catch-all of server/app.py:

    from ..extras.routes import add_routes as add_extras_routes, build_manager as build_extras
    session.extras = build_extras(session);  await session.extras.start()      # Session.start(); close() on shutdown
    add_extras_routes(app, session)                                           # uses session.extras

GET/POST /api/doctor/run                   last result + help / start the adapter check (Job kind "doctor"; result in job.result)
GET/POST/PUT/DELETE /api/garage[/{id}]     cars; POST {name, vin?, km?, ...}; PUT {id?, ..., activate?}; DELETE needs ?confirm=1
GET/POST/DELETE /api/maintenance[/{id}]    POST {title|preset, interval_km?, interval_months?, last_km?, last_date?, due_km?, due_date?};
                                           POST /api/maintenance/{id}/done {km?, date?, note?}; GET ?car=<id>
GET /api/export/catalog                    what can be exported
POST /api/export                           {what:[...], format?: "csv"|{item: fmt}, excel?, trip_ids?, recordings?} -> {file, download, items}
GET /api/export/file/{name}                download an export or a converted log (kept one day)
GET /api/logs/formats, POST /api/logs/convert   JSON {recording, to, from?, start?} or multipart (file, to, from?, start?)
GET/PUT /api/integrations, POST /api/integrations/test   PUT and test need the UI's own token (a human), like coding
POST /api/gps, GET /api/gps                browser position (status only on GET: coordinates are never read back)
GET /api/trips/{id}/export.gpx|.kml        route of a trip (GPS points recorded while it ran)
GET/POST /api/dyno... GET /api/dyno, POST /api/dyno/run {weight_kg, source?:"live"|"trip", trip_id?, max_wait_s?, cda_m2?, crr?,
                                           drivetrain_loss?, rot?}, DELETE /api/dyno/{id}
GET/POST /api/laps, GET /api/laps/{id}     POST {action: set_line|clear_line|start|stop|delete_session, ...}
GET/PUT /api/alerts
GET /api/mode06[?cached=1]
GET /api/dtc/{code}/advice[?others=P0171,P0300&mil_flashing=1&make=...], GET /api/dtc/triage[?codes=...]
POST /api/log/bookmark {note?}, GET /api/log/bookmarks
GET /api/rates, GET /api/rates/hints[?features=dyno,tijden]
GET /api/purchase-check[?claimed_km=N]     Aankoopcontrole: verdict in plain Dutch from the last scan (+ POST {claimed_km?} the same)
GET /api/purchase-check/report[?claimed_km=N]   the same as a printable, self-contained HTML page
GET /api/lap-compare?a=<sid:n>&b=<sid:n>   two laps on one map: routes, gap along the lap, sectors, verdict (no a/b: best vs latest)
GET /api/trip-compare?a=<id>&b=<id>        two trips side by side: rows with differences, overlay series, route shapes, verdict lines

Response shapes (all text Dutch nl-BE, unknown = null, never a made-up number):
 doctor result  {verdict:"goed|beperkt|probleem", headline_nl, stages:[{id:"link|adapter|check|auto|speed", title_nl,
                 state:"ok|waarschuwing|mislukt|overgeslagen", detail_nl, tips_nl:[], facts, ms}], authenticity:{verdict:"kloon|mogelijk_kloon|
                 geen_kloon_tekens|eigen_chip|onbekend", label_nl, reasons_nl, banner}, impact:[{id, name_nl, verdict:"goed|beperkt|niet|
                 onbekend", why_nl}], facts:{hz_single, hz_batch, voltage, ...}, ios_note_nl, disclaimer_nl}
 garage         {cars:[{id,name,vin,make,model,year,engine,plate,fuel_type,fuel_price_eur_l,km,km_t,km_source,notes}], active, suggestion}
 maintenance    {car_id, items:[{id,title,interval_km,interval_months,last_km,last_date,due_km,due_date,status:"ok|binnenkort|te_laat|
                 onbekend|klaar", text_nl, next_km, next_date, remaining_km, remaining_days, history}], due, due_count, presets, summary_nl}
 export         {file, bytes, download, items:[{id, format, files, warnings}], text_nl}; catalog {items:[{id,label_nl,what_nl,formats,
                 available,count,default_format,privacy?}], log_formats}
 convert        {from, to, frames, skipped, ids, duration_s, start|null, warnings, file, download}
 integrations   {config:{mqtt,http,influx,include_vin} (secrets only as has_password/has_token), state:{mqtt:{state:"uit|verbinden|
                 verbonden|fout", last_ok, last_error_nl, sent}}, preview, privacy_nl, tested_nl, available_signals}
 gps POST       {accepted, stored, trip_id}        laps {line, running, session, current_lap_s, sessions, best_ever_s, limit_nl}
 dyno           {results:[{id,t,peak:{kw,pk,rpm,nm,nm_rpm,kw_wheel}, curve:[{rpm,kw_engine,nm}], quality:"laag|matig|redelijk",
                 warnings_nl, assumptions_nl, label_nl:"Schatting, geen meting"}], howto_nl, explain_nl, defaults, polling_hint}
 alerts         {enabled, sound, rules:[{id,signal,op,threshold,sustain_s,cooldown_s,severity,sound,enabled,only_if,state,current,text_nl}],
                 presets, signals}; WS event ("alert", {state:"actief|voorbij", source:"gebruiker", sound, title_nl, advice_nl, values})
 mode06         {available, reason_nl, verdict_nl, counts, ecus:[{name_nl, monitors:[{name_nl, group_nl, explain_nl, status, tests:[{label_nl,
                 value,min,max,unit:null,status,margin_pct,text_nl}]}]}], unit_note_nl}
 dtc advice     {code,title_nl,drive:"ja|voorzichtig|nee",why,cost_hint?:{level,text_nl,note_nl},first_checks,related:[{relation:
                 "kan_oorzaak_zijn|kan_gevolg_zijn",codes_present,why_nl}],conditions:[{if_nl,then,why_nl}],order_nl,confidence,disclaimer_nl}
 rates          {channels:[{key,label,unit,hz|null,n,age_s,quiet}], total_hz}; hints {plan:{fast,slow,groups,requests_per_round,slow_rounds},
                 expected_hz, missing_pids, suggestions:[{id,text_nl,verified,source,impact}]}
WS events added: "alert" (user alerts, same shape as the fixed alerts) and "lap" ({n,time_s,delta_best_s,text_nl}).
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Any

from aiohttp import web

from ..kb import model_facts, vin_models
from ..kb import vin as kb_vin
from ..session.errors import BadRequest, NotFound
from . import dyno as dyno_mod, logfmt, purchase as purchase_mod
from .manager import Deps, ExtrasManager

log = logging.getLogger("autocan.extras.routes")

EXTRAS_KEY = web.AppKey("extras_manager", ExtrasManager)
MAX_UPLOAD = 300 * 1024 * 1024
CONVERT_TIMEOUT = 900.0


def _ecu_name(rx: Any) -> str:
    """Conventional name of an OBD responder id (same table as the scan uses); a neutral label when unknown."""
    try:
        from ..session import scan
        tx, ext = scan.obd_tx_for(rx)
        name = scan.default_name(tx, rx, ext)
        return name or f"Module {rx:X}"
    except Exception:  # noqa: BLE001
        return f"Module {rx:X}" if isinstance(rx, int) else "Module"


def build_manager(session: Any) -> ExtrasManager:
    """Wire an ExtrasManager to a Session. Everything is looked up by name; what is missing is simply unavailable."""
    g = lambda name, default=None: getattr(session, name, default)      # noqa: E731
    trips, insights, perf, conn = g("trips"), g("insights"), g("perf"), g("conn")

    def rec_path(name: str) -> Path | None:
        try:
            return Path(session.recording_file(name))
        except Exception:  # noqa: BLE001 - not found / invalid name
            return None

    def recordings() -> list[dict]:
        from ..session import recorder as rec_mod
        return rec_mod.list_recordings()

    def adapter():
        return conn.connected_adapter() if conn is not None else None

    live = g("live")
    d = Deps(
        home=g("home") or Path.home() / ".autocan", bus=session.bus, get_adapter=adapter,
        conn_status=(conn.status if conn is not None else (lambda: {})),
        polling=(lambda: bool(getattr(live, "running", False))),
        sgw=(lambda: ((session.sgw.status() or {}).get("effective")) if g("sgw") is not None else None),
        emit=(session.emit if callable(g("emit")) else (lambda t, x: None)),
        trips_list=(trips.list if trips is not None else None), trip_get=(trips.get if trips is not None else None),
        trip_status=(trips.status if trips is not None else None),
        recording_mark=(g("recorder").mark if g("recorder") is not None else None),
        recordings_list=recordings, recording_path=rec_path,
        scan_history=(insights.history if insights is not None else None),
        vehicle=(lambda: g("vehicle")), dtc_list=(session.dtc_list if callable(g("dtc_list")) else None),
        signals=(session.signals_json if callable(g("signals_json")) else None),
        settings_get=(session.settings.as_dict if g("settings") is not None else None),
        settings_update=(session.settings.update if g("settings") is not None else None),
        report_html=((lambda: insights.report_html(g("vehicle"), trips.list() if trips else None, perf.results() if perf else None))
                     if insights is not None else None),
        coding_backups=(session.coding.backups if g("coding") is not None else None),
        coding_backup_get=(session.coding.backup_export if g("coding") is not None else None),
        ecu_name=_ecu_name,
        live_info=(lambda: {"pids": list(live.pids), "fast": sorted(live.fast), "interval_ms": live.interval_ms}) if live is not None else None,
        version=str(g("version") or ""))
    return ExtrasManager(d)


def add_routes(app: web.Application, session: Any, manager: ExtrasManager | None = None, *, ok: Any = None, body_json: Any = None) -> ExtrasManager:
    from ..server import app as server_app          # lazy: server.app imports the session layer

    ok = ok or server_app.ok
    body_json = body_json or server_app.body_json
    mgr = manager or getattr(session, "extras", None) or build_manager(session)
    app[EXTRAS_KEY] = mgr

    def is_human(r: web.Request) -> bool:
        if not server_app.ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def start_job(kind: str, fn: Any, exclusive: bool = True) -> dict:
        jobs = getattr(session, "jobs", None)
        if jobs is None:
            raise BadRequest("Taken zijn hier niet beschikbaar.")
        return jobs.start(kind, fn, exclusive=exclusive).to_json()

    def qlist(r: web.Request, name: str) -> list[str] | None:
        raw = r.query.get(name)
        if raw is None:
            return None
        return [x.strip() for x in raw.split(",") if x.strip()][:200]

    # ---- doctor ------------------------------------------------------------------------------------------------------------------
    async def h_doctor_get(_r):
        return ok({"last": mgr.doctor.last(), "running": mgr.doctor.running, **mgr.doctor.static_help()})

    async def h_doctor_run(_r):
        if mgr.doctor.running:
            raise BadRequest("De adaptercheck loopt al.")

        async def run(job) -> None:
            job.result = await mgr.doctor.run(job)
        return ok(start_job("doctor", run))

    # ---- garage ------------------------------------------------------------------------------------------------------------------
    async def h_garage_get(_r):
        return ok(mgr.garage.list())

    async def h_garage_facts(r):
        """What is publicly known about this model (kb/model_facts.py). {facts: null} when that is nothing."""
        car = mgr.garage.get(r.match_info["id"])
        d = kb_vin.decode(car["vin"]) if car.get("vin") else {}
        make, model, year = car.get("make") or d.get("manufacturer"), car.get("model") or d.get("model"), car.get("year") or d.get("model_year")
        engine = " ".join(x for x in (car.get("engine"), car.get("fuel_type")) if x) or (vin_models.giorgio_details(car.get("vin")) or {}).get("engine") or ""
        veh = getattr(session, "vehicles", None)
        seen = veh.facts() if veh is not None else None
        if seen is not None and (seen.vin == car["vin"] if car.get("vin") else len(mgr.garage.list()["cars"]) == 1 and not make):
            # the car that is connected: what the person chose for it and what the engine computer says about itself
            make, model, year = make or seen.make, model or seen.model, seen.year or year
            engine = " ".join([engine, seen.engine or "", *seen.ecu_names])
        return ok({"facts": model_facts.for_car(make, model, year, engine)})

    async def h_garage_post(r):
        return ok(mgr.garage.create(await body_json(r)))

    async def h_garage_put(r):
        body = await body_json(r)
        cid = r.match_info.get("id") or body.get("id") or r.query.get("id")
        if not cid:
            raise BadRequest("Geef de auto op (id).")
        return ok(mgr.garage.update(cid, body))

    async def h_garage_delete(r):
        cid = r.match_info.get("id") or r.query.get("id")
        if not cid:
            raise BadRequest("Geef de auto op (id).")
        if r.query.get("confirm") not in ("1", "true"):
            raise BadRequest("Een auto wissen verwijdert ook zijn onderhoud. Bevestig met ?confirm=1.")
        return ok(mgr.garage_delete(cid))

    # ---- maintenance -------------------------------------------------------------------------------------------------------------
    async def h_mnt_get(r):
        return ok(mgr.maintenance.list(r.query.get("car")))

    async def h_mnt_post(r):
        return ok(mgr.maintenance.create(await body_json(r)))

    async def h_mnt_done(r):
        return ok(mgr.maintenance.done(r.match_info["id"], await body_json(r)))

    async def h_mnt_delete(r):
        iid = r.match_info.get("id") or r.query.get("id")
        if not iid:
            raise BadRequest("Geef het onderhoud op (id).")
        return ok(mgr.maintenance.delete(iid))

    # ---- export / convert ----------------------------------------------------------------------------------------------------------
    async def h_export_catalog(_r):
        return ok(await mgr.exporter.catalog())

    async def h_export(r):
        return ok(await mgr.exporter.export(await body_json(r)))

    async def h_export_file(r):
        p = mgr.exporter.file_path(r.match_info["name"])
        return web.FileResponse(p, headers={"Content-Disposition": f'attachment; filename="{p.name}"', "X-Content-Type-Options": "nosniff"})

    async def h_log_formats(_r):
        return ok({"formats": logfmt.catalog(), "note_nl": "Zet een CAN-opname om naar het formaat van een ander programma."})

    async def h_convert(r):
        exp_dir = mgr.exporter.dir
        exp_dir.mkdir(parents=True, exist_ok=True)
        mgr.exporter._cleanup()
        params: dict[str, Any] = {}
        tmp_in: Path | None = None
        td = Path(tempfile.mkdtemp(prefix="autocan-up-", dir=str(exp_dir)))
        try:
            if (r.content_type or "").startswith("multipart/"):
                reader = await r.multipart()
                size = 0
                async for part in reader:
                    if part.filename is not None or part.name == "file":
                        tmp_in = td / "invoer.bin"
                        with open(tmp_in, "wb") as fh:
                            while True:
                                chunk = await part.read_chunk(256 * 1024)
                                if not chunk:
                                    break
                                size += len(chunk)
                                if size > MAX_UPLOAD:
                                    raise BadRequest(f"Het bestand is groter dan {MAX_UPLOAD // (1024 * 1024)} MB.")
                                await asyncio.to_thread(fh.write, chunk)
                        params["name"] = re.sub(r"[^A-Za-z0-9_.\-]", "_", part.filename or "opname")[:60]
                    elif part.name in ("to", "from", "start"):
                        params[part.name] = (await part.text()).strip()[:40]
                if tmp_in is None:
                    raise BadRequest("Geen bestand ontvangen (veld 'file').")
            else:
                body = await body_json(r)
                params.update({k: body.get(k) for k in ("to", "from", "start", "recording")})
                if not isinstance(params.get("recording"), str):
                    raise BadRequest("Geef een opname (recording) of upload een bestand.")
                p = Path(session.recording_file(params["recording"]))
                tmp_in = p
                params["name"] = p.stem
            to = params.get("to")
            if to not in logfmt.FORMATS:
                raise BadRequest("Kies een uitvoerformaat: " + ", ".join(logfmt.FORMATS) + ".")
            frm = params.get("from") or None
            if frm is not None and frm not in logfmt.FORMATS:
                raise BadRequest("Onbekend invoerformaat.")
            start = params.get("start")
            try:
                start = float(start) if start not in (None, "") else None
            except (TypeError, ValueError):
                raise BadRequest("'start' moet een tijdstip zijn in seconden sinds 1970.") from None
            stem = re.sub(r"\.[A-Za-z0-9]+$", "", params.get("name") or "opname") or "opname"
            ext = logfmt.FORMATS[to]["ext"]
            out = exp_dir / f"{stem}-{secrets.token_hex(3)}.{ext}"
            res = await asyncio.wait_for(asyncio.to_thread(logfmt.convert, tmp_in, out, to, from_fmt=frm, start=start), CONVERT_TIMEOUT)
            return ok({**res, "file": out.name, "download": f"/api/export/file/{out.name}"})
        finally:
            shutil.rmtree(td, ignore_errors=True)

    # ---- integrations ---------------------------------------------------------------------------------------------------------------
    async def h_int_get(_r):
        return ok(mgr.integrations.get())

    async def h_int_put(r):
        return ok(await mgr.integrations.put(await body_json(r), human=is_human(r)))

    async def h_int_test(r):
        body = await body_json(r)
        return ok(await mgr.integrations.test(body.get("target"), human=is_human(r)))

    # ---- gps / laps ------------------------------------------------------------------------------------------------------------------
    async def h_gps_post(r):
        return ok(mgr.gps.add_fix(await body_json(r)))

    async def h_gps_get(_r):
        return ok(mgr.gps.status())

    async def h_trip_gps(r):
        tid, fmt = r.match_info["id"], r.match_info["fmt"]
        fixes = mgr.gps.track(tid)
        trip = None
        if mgr.d.trip_get is not None:
            try:
                trip = await asyncio.to_thread(mgr.d.trip_get, tid)
            except (BadRequest, NotFound):
                trip = None
        from . import gps as gps_mod
        if fmt == "gpx":
            data, ctype = gps_mod.to_gpx(fixes, trip, f"AutoCAN-rit {tid}"), "application/gpx+xml"
        else:
            data, ctype = gps_mod.to_kml(fixes, trip, f"AutoCAN-rit {tid}"), "application/vnd.google-earth.kml+xml"
        return web.Response(body=data.encode("utf-8"), content_type=ctype, charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{tid}.{fmt}"'})

    async def h_laps_get(_r):
        return ok(mgr.laps.status())

    async def h_laps_post(r):
        body = await body_json(r)
        act = body.get("action")
        if act == "set_line":
            return ok(mgr.laps.set_line(body))
        if act == "clear_line":
            return ok(mgr.laps.clear_line())
        if act == "start":
            return ok(mgr.laps.start())
        if act == "stop":
            return ok(mgr.laps.stop())
        if act == "delete_session":
            return ok(mgr.laps.delete_session(str(body.get("id") or "")))
        raise BadRequest("Kies een actie: set_line, clear_line, start, stop of delete_session.")

    async def h_laps_session(r):
        return ok(mgr.laps.get_session(r.match_info["id"]))

    async def h_lap_compare(r):
        return ok(await asyncio.to_thread(mgr.laps.compare, r.query.get("a") or None, r.query.get("b") or None))

    # ---- dyno ------------------------------------------------------------------------------------------------------------------------
    async def h_dyno_get(_r):
        return ok(mgr.dyno_state())

    async def h_dyno_run(r):
        body = await body_json(r)
        params = dyno_mod.clean_params(body)
        src = body.get("source") or "live"
        if src == "trip":
            tid = body.get("trip_id")
            if not isinstance(tid, str):
                raise BadRequest("Kies een rit (trip_id).")
            return ok(await asyncio.to_thread(mgr.dyno_from_trip, tid, params))
        if src != "live":
            raise BadRequest("'source' is 'live' of 'trip'.")
        wait = body.get("max_wait_s", 120)
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not 10 <= wait <= 600:
            raise BadRequest("'max_wait_s' moet tussen 10 en 600 liggen.")

        async def run(job) -> None:
            job.result = await mgr.dyno_live(params, job, float(wait))
        out = start_job("dyno", run, exclusive=False)
        out["polling_hint"] = dyno_mod.polling_hint()
        return ok(out)

    async def h_dyno_delete(r):
        mgr.dyno_store.delete(r.match_info["id"])
        return ok({"ok": True})

    # ---- alerts / mode06 / advice / bookmark / rates ------------------------------------------------------------------------------------
    async def h_alerts_get(_r):
        return ok(mgr.alerts.get())

    async def h_alerts_put(r):
        return ok(mgr.alerts.put(await body_json(r)))

    async def h_mode06(r):
        if r.query.get("cached") in ("1", "true") and mgr.mode06.last() is not None:
            return ok(mgr.mode06.last())
        return ok(await mgr.mode06.read())

    async def h_advice(r):
        flashing = {"1": True, "true": True, "0": False, "false": False}.get(r.query.get("mil_flashing", ""))
        return ok(mgr.dtc_advice(r.match_info["code"], qlist(r, "others"), (r.query.get("make") or "")[:40] or None, flashing))

    async def h_triage(r):
        return ok(mgr.dtc_triage(qlist(r, "codes")))

    async def h_bookmark(r):
        body = await body_json(r)
        return ok(mgr.bookmarks.add(body.get("note")))

    async def h_bookmarks(_r):
        return ok({"items": mgr.bookmarks.list()})

    # ---- aankoopcontrole / trip compare ---------------------------------------------------------------------------------------------
    def claimed(r: web.Request, body: dict | None = None) -> float | None:
        raw = (body or {}).get("claimed_km") if body is not None else r.query.get("claimed_km")
        if isinstance(raw, str):
            raw = raw.strip().replace(",", ".")
            if raw == "":
                raw = None
            else:
                try:
                    raw = float(raw)
                except ValueError:
                    raise BadRequest("De kilometerstand van de verkoper moet een getal zijn.") from None
        return purchase_mod.clean_claimed({"claimed_km": raw})

    async def h_purchase_get(r):
        return ok(await asyncio.to_thread(mgr.purchase.run, claimed(r)))

    async def h_purchase_post(r):
        body = await body_json(r)
        return ok(await asyncio.to_thread(mgr.purchase.run, claimed(r, body if isinstance(body, dict) else {})))

    async def h_purchase_report(r):
        res = await asyncio.to_thread(mgr.purchase.run, claimed(r))
        return web.Response(text=mgr.purchase.report_html(res), content_type="text/html", charset="utf-8",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    async def h_trip_compare(r):
        return ok(await asyncio.to_thread(mgr.trips_compare, r.query.get("a", ""), r.query.get("b", "")))

    async def h_rates(_r):
        return ok(mgr.rates_report())

    async def h_hints(r):
        return ok(mgr.rate_hints(qlist(r, "features")))

    R = app.router
    R.add_get("/api/doctor/run", h_doctor_get)
    R.add_post("/api/doctor/run", h_doctor_run)
    R.add_get("/api/garage", h_garage_get)
    R.add_get("/api/garage/{id}/facts", h_garage_facts)
    R.add_post("/api/garage", h_garage_post)
    R.add_put("/api/garage", h_garage_put)
    R.add_put("/api/garage/{id}", h_garage_put)
    R.add_delete("/api/garage", h_garage_delete)
    R.add_delete("/api/garage/{id}", h_garage_delete)
    R.add_get("/api/maintenance", h_mnt_get)
    R.add_post("/api/maintenance", h_mnt_post)
    R.add_post("/api/maintenance/{id}/done", h_mnt_done)
    R.add_delete("/api/maintenance", h_mnt_delete)
    R.add_delete("/api/maintenance/{id}", h_mnt_delete)
    R.add_get("/api/export/catalog", h_export_catalog)
    R.add_post("/api/export", h_export)
    R.add_get("/api/export/file/{name}", h_export_file)
    R.add_get("/api/logs/formats", h_log_formats)
    R.add_post("/api/logs/convert", h_convert)
    R.add_get("/api/integrations", h_int_get)
    R.add_put("/api/integrations", h_int_put)
    R.add_post("/api/integrations/test", h_int_test)
    R.add_post("/api/gps", h_gps_post)
    R.add_get("/api/gps", h_gps_get)
    R.add_get(r"/api/trips/{id}/export.{fmt:gpx|kml}", h_trip_gps)
    R.add_get("/api/laps", h_laps_get)
    R.add_post("/api/laps", h_laps_post)
    R.add_get("/api/laps/{id}", h_laps_session)
    R.add_get("/api/lap-compare", h_lap_compare)
    R.add_get("/api/dyno", h_dyno_get)
    R.add_post("/api/dyno/run", h_dyno_run)
    R.add_delete("/api/dyno/{id}", h_dyno_delete)
    R.add_get("/api/alerts", h_alerts_get)
    R.add_put("/api/alerts", h_alerts_put)
    R.add_get("/api/mode06", h_mode06)
    R.add_get("/api/dtc/triage", h_triage)
    R.add_get("/api/dtc/{code}/advice", h_advice)
    R.add_post("/api/log/bookmark", h_bookmark)
    R.add_get("/api/log/bookmarks", h_bookmarks)
    R.add_get("/api/purchase-check", h_purchase_get)
    R.add_post("/api/purchase-check", h_purchase_post)
    R.add_get("/api/purchase-check/report", h_purchase_report)
    R.add_get("/api/trip-compare", h_trip_compare)
    R.add_get("/api/rates", h_rates)
    R.add_get("/api/rates/hints", h_hints)
    from . import motec as motec_mod      # route drawing + MoTeC CSV of a trip / lap session (one-line hook, owner: logging and track)
    motec_mod.add_track_routes(app, mgr, ok)
    return mgr
