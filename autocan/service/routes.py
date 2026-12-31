"""HTTP for the v6 engine (docs/V6.md §6). H = human only: the server fence _UI_ONLY_V6 refuses agents first and every H
handler checks is_human itself as well (same pattern as tune/pro).

GET  /api/v6/status | topology | modules/{key} | modules/{key}/dtcs | modules/{key}/dtcs/{dtc}/detail | recipes | recipes/{id}
     | runs | runs/{id} | udslog | requests
POST /api/v6/topology/scan | modules/{key}/ident/read | modules/{key}/dtcs/read | modules/{key}/dtcs/clear (H)
     | modules/{key}/dids/read | runs/preflight | runs (H) | runs/{id}/answer (H) | runs/{id}/stop | runs/stop-all
     | requests | requests/{id}/approve (H) | requests/{id}/reject (H)
"""
from __future__ import annotations

from ..i18n import t as _t
import logging
import re
from typing import Any

from aiohttp import web

from ..core.model import AdapterError
from ..session.errors import BadRequest
from . import forbidden as fb
from . import preconditions as pc

log = logging.getLogger("autocan.service.routes")

DISCLAIMER_NL = ("Niets van deze functies is op een echte auto getest. Recepten met 'onbevestigd' gebruiken nummers die niet "
                 "bewezen zijn voor jouw auto; 'leren nodig' betekent dat je een garage het eerst één keer moet doen terwijl AutoCAN meeluistert.")
_DID = re.compile(r"^(0[xX])?[0-9a-fA-F]{4}$")


def recipe_public(item: dict, *, simulation: bool) -> dict:
    try:
        from .catalog import recipe_public as cat_public
        pub = cat_public(item)
    except Exception:  # noqa: BLE001 - catalogue missing or an item it does not know: the minimal shape below
        mod = item.get("module") or {}
        pub = {"id": item.get("id"), "kind": item.get("kind"), "category": item.get("category"), "name_nl": item.get("name_nl"),
               "what_nl": item.get("what_nl"), "explain_nl": item.get("explain_nl"),
               "module": {"role": mod.get("role"), "names": list(mod.get("names") or []), "tx_id": mod.get("tx_id")},
               "critical": item.get("critical"), "confidence": item.get("confidence"), "confidence_nl": item.get("confidence"),
               "sources": list(item.get("sources") or []), "security": dict(item.get("security") or {}),
               "preconditions": dict(item.get("preconditions") or {}), "max_seconds": item.get("max_seconds"),
               "params": list(item.get("params") or []),
               "steps": [{"id": s.get("id"), "type": s.get("type"), "text_nl": s.get("text_nl")} for s in item.get("steps") or []],
               "verify": [{"type": v.get("type"), "text_nl": v.get("text_nl")} for v in item.get("verify") or []],
               "target_board_nl": list(item.get("target_board_nl") or []), "learn_hint_nl": item.get("learn_hint_nl"),
               "status": item.get("status"), "risk": item.get("risk"), "warnings_nl": list(item.get("warnings_nl") or []),
               "source": item.get("source"), "sim_only": bool(item.get("sim_only")), "runnable": item.get("status") == "klaar",
               "why_not_nl": [] if item.get("status") == "klaar" else ["Leren nodig: de nummers zijn nog niet bekend."]}
        if "tested_by_owner" in item:
            pub["tested_by_owner"] = bool(item["tested_by_owner"])
    why = list(pub.get("why_not_nl") or [])
    for p in fb.recipe_problems(item, learned=item.get("source") == "eigen"):
        if p not in why:
            why.append(p)
    if item.get("sim_only") and not simulation:
        why.append("Alleen voor de simulator.")
    pub["why_not_nl"] = why
    pub["runnable"] = not why and item.get("status") == "klaar"
    return pub


def _dids(body: dict) -> list[int]:
    raw = body.get("dids")
    if not isinstance(raw, list) or not raw or len(raw) > 32:
        raise BadRequest(_t("dids is een lijst van 1 tot 32 DID's, zoals '0xF190'."))
    out = []
    for d in raw:
        if not isinstance(d, str) or not _DID.match(d.strip()):
            raise BadRequest(_t("Een DID is 4 hex-tekens, zoals '0xF190'."))
        out.append(int(d.strip()[-4:], 16))
    return out


def status(session: Any) -> dict:
    v6 = session.v6
    engine = v6.engine
    run = engine.active()
    sess = None
    if run is not None and engine._active is not None:
        kind = engine._active.session_kind
        sess = {"ecu_key": run["ecu_key"], "kind": kind,
                "label_nl": {1: "Standaardsessie", 3: "Uitgebreide sessie"}.get(kind, f"Sessie {kind:02X}")}
    buses, adapter = [], None
    try:
        ad = session.conn.connected_adapter()
    except Exception:  # noqa: BLE001
        ad = None
    if ad is not None and getattr(ad, "info", None) is not None:
        fps = round(float(session.agg.fps), 1) if getattr(session, "monitor_running", False) else None
        can = getattr(session, "can_area", None)
        for b in ad.info.buses:
            buses.append({"index": b.index, "name": b.name, "bitrate": b.bitrate,
                          "load_pct": can.stats.load_pct(session, b.index) if can is not None else None,
                          "fps": fps if getattr(session, "monitor_bus", None) in (None, b.index) else None})
        adapter = {"name": ad.info.name, "wired": pc.adapter_wired(session)}
    eff, _setting = pc.sgw_state(session)
    label = {"aanwezig": "Gateway aanwezig", "waarschijnlijk": "Gateway waarschijnlijk", "afwezig": "Geen gateway",
             "omzeild": "Gateway omzeild"}.get(str(eff), "Gateway niet gekend")
    state = eff if eff in ("aanwezig", "waarschijnlijk", "afwezig", "omzeild") else None
    try:
        batt = session._battery_v()
    except Exception:  # noqa: BLE001
        batt = None
    return {"session": sess, "bus": buses, "sgw": {"state": state, "label_nl": label}, "battery_v": batt, "adapter": adapter,
            "estop": bool(session.guard.estop),
            "mode": "schrijven aan" if session.settings.get("allow_write") is True else "alleen-lezen", "run": run}


def add_routes(app: web.Application, session: Any) -> None:
    from ..server.app import body_json, ok, ui_token_ok

    v6 = session.v6
    engine, modules, udslog, reqs = v6.engine, v6.modules, v6.udslog, v6.requests

    def is_human(r: web.Request) -> bool:
        if not ui_token_ok(r):
            return False
        return r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None

    def key(r) -> str:
        return r.match_info["key"]

    async def h_status(r):
        return ok(status(session))

    async def h_topology(r):
        return ok(modules.topology())

    async def h_scan(r):
        job = session.start_ecu_scan({})
        return ok({"job_id": job.get("id")})

    async def h_module(r):
        return ok(modules.module(key(r)))

    async def h_ident(r):
        return ok(await modules.ident(key(r)))

    async def h_dtcs(r):
        return ok(modules.dtcs_cached(key(r)))

    async def h_dtcs_read(r):
        body = await body_json(r)
        mask = body.get("mask", 0xFF)
        if isinstance(mask, bool) or not isinstance(mask, int) or not 0 < mask <= 0xFF:
            raise BadRequest(_t("mask is een getal van 1 tot 255."))
        return ok(await modules.dtcs(key(r), mask))

    async def h_dtc_detail(r):
        return ok(await modules.dtc_detail(key(r), r.match_info["dtc"]))

    async def h_dtcs_clear(r):
        return ok(await modules.clear_dtcs(key(r), human=is_human(r)))

    async def h_dids(r):
        body = await body_json(r)
        vals = await modules.read_dids(key(r), _dids(body), source="module")
        from ..kb import uds_info
        out = {}
        for did, v in vals.items():
            if isinstance(v, (bytes, bytearray)):
                text = None if did == 0xF190 else uds_info.decode_did(did, bytes(v))
                out[f"{did:04X}"] = {"hex": bytes(v).hex(), "text": text, "error_nl": None}
            else:
                out[f"{did:04X}"] = {"hex": None, "text": None, "error_nl": str(v) or "Niet gelezen."}
        return ok({"values": out})

    async def h_recipes(r):
        q = r.query
        items = engine.recipes(q.get("module") or None, q.get("kind") or None)
        if q.get("category"):
            items = [i for i in items if i.get("category") == q.get("category")]
        sim = engine._simulation()
        return ok({"items": [recipe_public(i, simulation=sim) for i in items], "disclaimer_nl": DISCLAIMER_NL})

    async def h_recipe(r):
        return ok(recipe_public(engine.recipe(r.match_info["id"]), simulation=engine._simulation()))

    async def _refresh():
        refresh = getattr(session, "_refresh_safety_signals", None)
        if refresh is not None:
            try:
                await refresh()
            except AdapterError:
                pass

    async def h_preflight(r):
        body = await body_json(r)
        await _refresh()
        return ok(engine.preflight(body.get("recipe_id"), body.get("ecu_key"), body.get("params"), human=is_human(r)))

    async def h_start(r):
        body = await body_json(r)
        return ok(await engine.start(body.get("recipe_id"), body.get("ecu_key"), body.get("params"), body.get("run_token"),
                                     body.get("confirm"), human=is_human(r)))

    async def h_runs(r):
        try:
            limit = int(r.query.get("limit", "20"))
        except ValueError:
            raise BadRequest(_t("limit moet een getal zijn.")) from None
        return ok({"items": engine.jobs(limit), "active": engine.active()})

    async def h_run(r):
        return ok(engine.job(r.match_info["id"]))

    async def h_answer(r):
        body = await body_json(r)
        return ok(await engine.answer(r.match_info["id"], body.get("step_id"), body.get("answer"), human=is_human(r)))

    async def h_stop(r):
        body = await body_json(r)
        return ok(await engine.stop(r.match_info["id"], body.get("reason_nl") or "Gestopt op jouw vraag."))

    async def h_stop_all(r):
        await engine.stop_all("Alles gestopt op jouw vraag.")
        return ok({"ok": True})

    async def h_udslog(r):
        try:
            since = int(r.query.get("since", "0"))
        except ValueError:
            raise BadRequest(_t("since moet een getal zijn.")) from None
        return ok(udslog.since(since))

    async def h_req_create(r):
        by = "mens" if is_human(r) else "agent"
        return ok(reqs.create(await body_json(r), by=by))

    async def h_req_list(r):
        return ok({"items": reqs.list()})

    async def h_req_approve(r):
        if not is_human(r):
            from ..core.model import Blocked
            raise Blocked(_t("Een verzoek goedkeuren kan alleen een mens, in de AutoCAN-app zelf."))
        item = reqs.get(r.match_info["id"])
        if item["state"] != "open":
            raise BadRequest(_t("Over dit verzoek is al beslist."))
        await _refresh()
        pf = engine.preflight(item["recipe_id"], item["ecu_key"], item["params"], human=True)
        reqs.decide(item["id"], "goedgekeurd")
        return ok(pf)

    async def h_req_reject(r):
        if not is_human(r):
            from ..core.model import Blocked
            raise Blocked(_t("Een verzoek afwijzen kan alleen een mens, in de AutoCAN-app zelf."))
        return ok(reqs.decide(r.match_info["id"], "afgewezen"))

    p = "/api/v6"
    a = app.router
    a.add_get(f"{p}/status", h_status)
    a.add_get(f"{p}/topology", h_topology)
    a.add_post(f"{p}/topology/scan", h_scan)
    a.add_get(f"{p}/modules/{{key}}", h_module)
    a.add_post(f"{p}/modules/{{key}}/ident/read", h_ident)
    a.add_get(f"{p}/modules/{{key}}/dtcs", h_dtcs)
    a.add_post(f"{p}/modules/{{key}}/dtcs/read", h_dtcs_read)
    a.add_post(f"{p}/modules/{{key}}/dtcs/clear", h_dtcs_clear)
    a.add_get(f"{p}/modules/{{key}}/dtcs/{{dtc}}/detail", h_dtc_detail)
    a.add_post(f"{p}/modules/{{key}}/dids/read", h_dids)
    a.add_get(f"{p}/recipes", h_recipes)
    a.add_get(f"{p}/recipes/{{id}}", h_recipe)
    a.add_post(f"{p}/runs/preflight", h_preflight)
    a.add_post(f"{p}/runs/stop-all", h_stop_all)
    a.add_post(f"{p}/runs", h_start)
    a.add_get(f"{p}/runs", h_runs)
    a.add_get(f"{p}/runs/{{id}}", h_run)
    a.add_post(f"{p}/runs/{{id}}/answer", h_answer)
    a.add_post(f"{p}/runs/{{id}}/stop", h_stop)
    a.add_get(f"{p}/udslog", h_udslog)
    a.add_post(f"{p}/requests", h_req_create)
    a.add_get(f"{p}/requests", h_req_list)
    a.add_post(f"{p}/requests/{{id}}/approve", h_req_approve)
    a.add_post(f"{p}/requests/{{id}}/reject", h_req_reject)
