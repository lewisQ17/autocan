"""HTTP for the professional table editor. In-memory editing sessions only: nothing here writes an image. The result of a
session is an EditSet that the UI sends to the existing POST /api/tune/check and POST /api/tune/apply (human-only there).

GET  /api/tune/pro/editor/packs?image=&def=                    map packs (related tables)
POST /api/tune/pro/editor/sessions {image,def,tables[]|pack}   start a session (forbidden/unreadable tables are refused)
GET  /api/tune/pro/editor/sessions/{id}                        working values + counts
POST /api/tune/pro/editor/sessions/{id}/op {table|tables,op,sel,params}
     op "take" {table,image,def?,source_table?} takes the table's values over from another file
POST /api/tune/pro/editor/sessions/{id}/undo | redo | reset
POST /api/tune/pro/editor/sessions/{id}/copy {table,sel}       TSV text for the clipboard
GET  /api/tune/pro/editor/sessions/{id}/editset                changed cells as edits
POST /api/tune/pro/editor/sessions/{id}/check                  edits through policy.check_editset (existing /check)
POST /api/tune/pro/editor/sessions/{id}/axis {table,axis,index,value}|{table,axis,values[]}  change axis points (in memory)
POST /api/tune/pro/editor/sessions/{id}/propose {reason,note?,profile?,session?}  store the session's changes as a proposal
                                                               (an agent's proposal; a human applies it via /api/tune/apply)
POST /api/tune/pro/editor/axis {image,def,table,axis}          can this axis be edited, and why not
GET  /api/tune/pro/editor/compare?def=&table=&images=a,b,c&ref=0
"""
from __future__ import annotations

from ...i18n import t as _t
import secrets
from collections import OrderedDict
from typing import Any

from aiohttp import web

from ..policy import classify
from ..tables import TableError, is_editable, read_table
from . import editor as ed

MAX_SESSIONS = 16
MAX_COMPARE = 8


def add_routes(app: web.Application, session: Any, mgr: Any) -> None:
    from ...server.app import body_json, ok, ui_token_ok
    from ...session.errors import BadRequest, NotFound
    from ..routes import loopback_agent_name

    def is_human(r: web.Request) -> bool:
        return ui_token_ok(r) and (r.method in ("GET", "HEAD") or r.headers.get("Origin") is not None)

    sessions: OrderedDict[str, ed.EditorSession] = OrderedDict()
    a = app.router

    def _get(r: web.Request) -> ed.EditorSession:
        s = sessions.get(r.match_info["id"])
        if s is None:
            raise NotFound(_t("Deze bewerksessie bestaat niet (meer). Start een nieuwe."))
        sessions.move_to_end(s.id)
        return s

    def _bad(e: Exception) -> BadRequest:
        return BadRequest(str(e))

    def _changed(ch: list) -> list[dict]:
        return [{"table": t, "row": r, "col": c} for t, r, c in ch]

    async def h_packs(r):
        img, d = mgr._pair(r.query.get("image", ""), r.query.get("def", ""))
        return ok({"items": ed.build_packs(d, classify)})

    async def h_start(r):
        body = await body_json(r)
        img, d = mgr._pair(body.get("image"), body.get("def"))
        names = body.get("tables")
        pack = body.get("pack")
        if pack is not None:
            found = next((p for p in ed.build_packs(d, classify) if p["id"] == pack), None)
            if found is None:
                raise NotFound(_t("Dit pakket bestaat niet in de definitie."))
            names = found["tables"]
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise BadRequest(_t("Kies één of meer tabellen (lijst 'tables') of een 'pack'."))
        if len(names) > 40:
            raise BadRequest(_t("Te veel tabellen in één sessie (max 40)."))
        by = {t.name: t for t in d.tables}
        s = ed.EditorSession(id=secrets.token_hex(8), image=img.id, def_id=d.id)
        for n in dict.fromkeys(names):
            t = by.get(n)
            if t is None:
                raise NotFound(_t("De tabel '{n}' staat niet in de definitie.", n=n))
            cat, forbidden = classify(t)
            if forbidden:
                raise BadRequest(_t("'{n}' is verboden terrein en blijft alleen-lezen: {forbidden}", n=n, forbidden=forbidden))
            can, why = is_editable(t)
            if t.rows * t.cols > ed.MAX_TABLE_CELLS:
                raise BadRequest(_t("'{n}' is te groot voor de editor.", n=n))
            try:
                tv = read_table(img, t)
            except TableError as e:
                raise BadRequest(str(e)) from None
            xa, xw = ed.axis_edit_allowed(t, "x")
            ya, yw = ed.axis_edit_allowed(t, "y")
            s.tables[n] = ed.TableState(name=n, base=ed.deep(tv.values), values=ed.deep(tv.values), x=tv.x, y=tv.y,
                                        editable=can, reason=why or "",
                                        x_base=list(tv.x) if tv.x is not None else None,
                                        y_base=list(tv.y) if tv.y is not None else None,
                                        x_editable=xa and tv.x is not None, y_editable=ya and tv.y is not None,
                                        x_reason=xw, y_reason=yw)
        sessions[s.id] = s
        while len(sessions) > MAX_SESSIONS:
            sessions.popitem(last=False)
        return ok(s.summary())

    async def h_get(r):
        return ok(_get(r).summary())

    async def h_op(r):
        s = _get(r)
        b = await body_json(r)
        op = b.get("op")
        if not isinstance(op, str):
            raise BadRequest(_t("'op' ontbreekt."))
        if op == "take":
            return ok(_take(s, b))
        try:
            if isinstance(b.get("tables"), list):
                ch = s.apply_pack_op([str(n) for n in b["tables"]], op, b.get("sel"), b.get("params"))
            else:
                ch = s.apply_op(str(b.get("table", "")), op, b.get("sel"), b.get("params"))
        except ed.EditorError as e:
            raise _bad(e) from None
        return ok({**s.summary(), "changed_cells": _changed(ch)})

    def _take(s, b: dict) -> dict:
        """Take this table over from another file: {table, image (source), def? (the source's definition; needed when the
        source is another software version), source_table?}. Only the values in memory change."""
        src_img, src_def = mgr._pair(b.get("image"), b.get("def") or s.def_id)
        name = str(b.get("table", ""))
        src_name = str(b.get("source_table") or name)
        t = next((t for t in src_def.tables if t.name == src_name), None)
        if t is None:
            raise NotFound(_t("Deze tabel staat niet in de definitie."))
        try:
            tv = read_table(src_img, t)
            ch = s.apply_op(name, "replace", None, {"values": tv.values}, label="take")
        except (TableError, ed.EditorError) as e:
            raise _bad(e) from None
        return {**s.summary(), "changed_cells": _changed(ch)}

    async def h_undo(r):
        s = _get(r)
        done = s.do_undo()
        return ok({**s.summary(), "done": done})

    async def h_redo(r):
        s = _get(r)
        done = s.do_redo()
        return ok({**s.summary(), "done": done})

    async def h_reset(r):
        s = _get(r)
        b = await body_json(r) if r.can_read_body else {}
        t = b.get("table") if isinstance(b, dict) else None
        s.reset(t if isinstance(t, str) else None)
        return ok(s.summary())

    async def h_copy(r):
        s = _get(r)
        b = await body_json(r)
        ts = s.tables.get(str(b.get("table", "")))
        if ts is None:
            raise NotFound(_t("Deze tabel zit niet in deze bewerksessie."))
        try:
            rect = ed.make_rect(ts.values, b.get("sel"))
        except ed.EditorError as e:
            raise _bad(e) from None
        return ok({"tsv": ed.to_tsv(ts.values, rect), "rows": rect.rows, "cols": rect.cols})

    async def h_editset(r):
        s = _get(r)
        es = s.to_editset()
        return ok({"edits": ed.edits_json(es), "axis_edits": ed.axis_edits_json(es), "count": len(es.edits),
                   "axis_count": len(es.axis_edits)})

    async def h_check(r):
        s = _get(r)
        es = s.to_editset()
        b = await body_json(r) if r.can_read_body else {}
        body = {"image": s.image, "def": s.def_id, "edits": ed.edits_json(es), "axis_edits": ed.axis_edits_json(es)}
        if isinstance(b, dict) and b.get("profile"):
            body["profile"] = b["profile"]
        if isinstance(b, dict) and b.get("confirm_axis") is True and is_human(r):
            body["confirm_axis"] = True
        if not es.edits and not es.axis_edits:
            return ok({"issues": [], "blocking": False, "count": 0, "axis_count": 0})
        res = mgr.check(body)
        return ok({**res, "count": len(es.edits), "axis_count": len(es.axis_edits)})

    async def h_session_axis(r):
        s = _get(r)
        b = await body_json(r)
        try:
            ch = s.set_axis(str(b.get("table", "")), b.get("axis"), b.get("index"), b.get("value"), b.get("values"))
        except ed.EditorError as e:
            raise _bad(e) from None
        return ok({**s.summary(), "changed_points": ch})

    async def h_propose(r):
        """The session's changes as a stored proposal (manager.propose_edits): checked, never applied here."""
        s = _get(r)
        b = await body_json(r)
        reason = b.get("reason")
        if not isinstance(reason, str) or len(reason.strip()) < 3:
            raise BadRequest(_t("Geef een reden (waarom deze wijzigingen, wat verwacht je te meten)."))
        es = s.to_editset(reason=reason.strip()[:300])
        body = {"image": s.image, "def": s.def_id, "edits": ed.edits_json(es), "axis_edits": ed.axis_edits_json(es),
                "note": b.get("note") if isinstance(b.get("note"), str) else ""}
        for k in ("profile", "session"):
            if b.get(k) is not None:
                body[k] = b[k]
        human = is_human(r)
        return ok(mgr.propose_edits(body, human=human, author="" if human else loopback_agent_name(r)))

    async def h_axis(r):
        b = await body_json(r)
        img, d = mgr._pair(b.get("image"), b.get("def"))
        t = next((t for t in d.tables if t.name == b.get("table")), None)
        if t is None:
            raise NotFound(_t("Deze tabel staat niet in de definitie."))
        which = "y" if b.get("axis") == "y" else "x"
        allowed, why = ed.axis_edit_allowed(t, which)
        return ok({"table": t.name, "axis": which, "editable": allowed, "reason": why or None,
                   "rules": ["Verboden tabellen blijven alleen-lezen (T2).",
                             "De as blijft strikt stijgend of dalend.",
                             "Elk punt hoogstens 10 % van de stockwaarde weg, tenzij jij dat apart bevestigt.",
                             "Toepassen gaat langs dezelfde controle en goedkeuring als cellen."]})

    async def h_compare(r):
        q = r.query
        ids = [i for i in q.get("images", "").split(",") if i]
        if not ids or len(ids) > MAX_COMPARE:
            raise BadRequest(_t("Kies 1 tot {MAX_COMPARE} beelden (images=a,b,c).", MAX_COMPARE=MAX_COMPARE))
        name = q.get("table", "")
        named = []
        unit = x = y = None
        for i in ids:
            img, d = mgr._pair(i, q.get("def", ""))
            t = next((t for t in d.tables if t.name == name), None)
            if t is None:
                raise NotFound(_t("Deze tabel staat niet in de definitie."))
            cat, forbidden = classify(t)
            try:
                tv = read_table(img, t)
            except TableError as e:
                raise BadRequest(str(e)) from None
            unit, x, y = t.unit, tv.x, tv.y
            named.append((img.label or (img.id[:8]), tv.values, img.id, bool(img.stock)))
        try:
            ref = int(q.get("ref", "0"))
            res = ed.compare_matrices([(n[0], n[1]) for n in named], ref)
        except ValueError as e:
            raise BadRequest(str(e)) from None
        for it, n in zip(res["items"], named):
            it["image"], it["stock"] = n[2], n[3]
        return ok({**res, "table": name, "unit": unit, "x": x, "y": y, "forbidden": bool(forbidden),
                   "forbidden_reason": forbidden})

    base = "/api/tune/pro/editor"
    a.add_get(f"{base}/packs", h_packs)
    a.add_post(f"{base}/sessions", h_start)
    a.add_get(f"{base}/sessions/{{id}}", h_get)
    a.add_post(f"{base}/sessions/{{id}}/op", h_op)
    a.add_post(f"{base}/sessions/{{id}}/undo", h_undo)
    a.add_post(f"{base}/sessions/{{id}}/redo", h_redo)
    a.add_post(f"{base}/sessions/{{id}}/reset", h_reset)
    a.add_post(f"{base}/sessions/{{id}}/copy", h_copy)
    a.add_get(f"{base}/sessions/{{id}}/editset", h_editset)
    a.add_post(f"{base}/sessions/{{id}}/check", h_check)
    a.add_post(f"{base}/sessions/{{id}}/axis", h_session_axis)
    a.add_post(f"{base}/sessions/{{id}}/propose", h_propose)
    a.add_post(f"{base}/axis", h_axis)
    a.add_get(f"{base}/compare", h_compare)
