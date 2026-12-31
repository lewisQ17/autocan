"""HTTP routes of the v8 area can: everything under /api/v8/can/ (docs/V8.md). Reads (GET) are open to agents; every changing request
is the human's: guard_mw refuses it first, need_human() a second time."""
from __future__ import annotations

import asyncio
import functools
from typing import Any

from aiohttp import web

from ..core.model import CanFrame
from ..i18n import t as _t
from ..server.human import need_human
from ..session.errors import BadRequest
from . import dbcsend
from .area import CanArea
from .filters import IdFilter, byte_pattern
from .sendlist import MAX_ROWS, parse_row


def _q_int(r: web.Request, key: str, default: int | None = None) -> int | None:
    v = r.query.get(key)
    if v in (None, ""):
        return default
    try:
        return int(v)
    except ValueError:
        raise BadRequest(_t("{key} moet een getal zijn.", key=key)) from None


def _b_int(body: dict, key: str) -> int | None:
    v = body.get(key)
    if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
        raise BadRequest(_t("{key} moet een getal zijn.", key=key))
    return v


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    from ..server.app import body_json, ok
    area = CanArea(session)
    session.can_area = area               # for the status bar (service/routes.py) and tests

    def human(fn):
        @functools.wraps(fn)
        async def handler(r: web.Request) -> web.Response:
            need_human(r)
            return ok(await fn(r, await body_json(r)))
        return handler

    # ---- bus figures and the row detail -------------------------------------------------------
    async def h_stats(r):
        return ok({"buses": area.stats.summary(session)})

    async def h_row(r):
        bus, arb = _q_int(r, "bus", 0), _q_int(r, "id")
        if arb is None:
            raise BadRequest(_t("{key} moet een getal zijn.", key="id"))
        return ok({"interval": session.agg.row_intervals(bus, arb, r.query.get("x") == "1")})

    # ---- stream -------------------------------------------------------------------------------
    async def h_stream(r):
        buf = area.buffer_for(r.query.get("frozen") == "1")
        page = await asyncio.to_thread(
            buf.page, before=_q_int(r, "before"), after=_q_int(r, "after"), limit=_q_int(r, "limit", 200),
            ids=IdFilter(r.query.get("ids", "")), bus=_q_int(r, "bus"), pattern=byte_pattern(r.query.get("bytes")))
        return ok({**page, "frozen": buf is area.frozen})

    @human
    async def h_freeze(r, body):
        if not isinstance(body.get("on"), bool):
            raise BadRequest(_t("on moet true of false zijn."))
        return area.freeze(body["on"])

    @human
    async def h_stream_save(r, body):
        buf = area.buffer_for(body.get("frozen") is True)
        text, pat = body.get("ids") or "", body.get("bytes")
        if not isinstance(text, str) or (pat is not None and not isinstance(pat, str)):
            raise BadRequest(_t("Dit ID-filter is ongeldig."))
        frames = await asyncio.to_thread(buf.select, lo=_b_int(body, "from"), hi=_b_int(body, "to"), ids=IdFilter(text),
                                         bus=_b_int(body, "bus"), pattern=byte_pattern(pat))
        return await area.save(frames, body.get("note"))

    # ---- saved filters ------------------------------------------------------------------------
    async def h_filters(r):
        return ok({"items": area.filters.list()})

    @human
    async def h_filter_save(r, body):
        return {"items": area.filters.save(body)}

    @human
    async def h_filter_delete(r, body):
        return {"items": area.filters.delete(r.match_info["name"])}

    # ---- sending ------------------------------------------------------------------------------
    encode = functools.partial(dbcsend.encode, session)

    async def h_state(r):
        return ok(area.state())

    @human
    async def h_send_start(r, body):
        rows = body.get("rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
            raise BadRequest(_t("Kies minstens één bericht."))
        parsed = [parse_row(x, encode) for x in rows]       # everything must be right before the first one leaves
        for row in parsed:
            area.rows.start(row)
        return area.state()

    @human
    async def h_send_check(r, body):
        """What this row will send (the first three messages) and whether the rules will always refuse it."""
        row = parse_row(body.get("row"), encode)
        first = row.payload(0)
        why = area.sender.stop_reason(None)
        if why is None and session.conn.connected_adapter() is not None:
            why = area.sender.problem(row.arb, row.ext, row.bus, first)
        return {"row": row.to_json(), "data": [row.payload(n).hex() for n in range(3)], "problem": why}

    @human
    async def h_send_stop(r, body):
        ident = body.get("id")
        if ident is None:
            await area.stop_all()
        else:
            await area.rows.stop(str(ident))
        return area.state()

    async def h_lists(r):
        return ok({"items": area.lists.list()})

    @human
    async def h_list_save(r, body):
        return {"items": area.lists.save(body)}

    @human
    async def h_list_delete(r, body):
        return {"items": area.lists.delete(r.match_info["name"])}

    async def h_dbc_messages(r):
        return ok(dbcsend.search(session, r.query.get("q", "")))

    async def h_dbc_message(r):
        return ok(dbcsend.describe(session, r.query.get("db", ""), r.query.get("name", "")))

    # ---- playback, random messages, narrowing down ----------------------------------------------
    @human
    async def h_play_check(r, body):
        plan, _name = await area.plan(body)
        return {**plan.to_json(), "blocked": area.sender.stop_reason(None)}

    @human
    async def h_play_start(r, body):
        return await area.play_start(body)

    @human
    async def h_fuzz_start(r, body):
        return await area.fuzz_start(body)

    async def h_fuzz_log(r):
        return ok({"frames": area.fuzz.tail(max(1, min(1000, _q_int(r, "limit", 200)))) if area.fuzz else []})

    @human
    async def h_fuzz_save(r, body):
        rows = list(area.fuzz.log) if area.fuzz else []
        return await area.save([CanFrame(arb_id=it.arb, data=it.data, ts=t, bus=it.bus, extended=it.ext, rx=False) for _i, t, it in rows], body.get("note"))

    @human
    async def h_bisect_start(r, body):
        return await area.bisect_start(body)

    @human
    async def h_bisect_do(r, body):
        b, what = area.need_bisect(), r.match_info["what"]
        if what == "answer":
            if not isinstance(body.get("happened"), bool):
                raise BadRequest(_t("Antwoord met ja of nee."))
            b.answer(body["happened"])
        elif what == "again":
            b.again()
        elif what == "undo":
            b.undo()
        else:
            await b.stop()
        return area.state()

    # ---- live door ----------------------------------------------------------------------------
    async def h_door(r):
        return ok(area.door.status())

    @human
    async def h_door_put(r, body):
        return await area.door.configure(body)

    p, a = "/api/v8/can", app.router
    a.add_get(p + "/stats", h_stats)
    a.add_get(p + "/row", h_row)
    a.add_get(p + "/stream", h_stream)
    a.add_post(p + "/stream/freeze", h_freeze)
    a.add_post(p + "/stream/save", h_stream_save)
    a.add_get(p + "/filters", h_filters)
    a.add_post(p + "/filters", h_filter_save)
    a.add_delete(p + "/filters/{name}", h_filter_delete)
    a.add_get(p + "/state", h_state)
    a.add_post(p + "/send/start", h_send_start)
    a.add_post(p + "/send/check", h_send_check)
    a.add_post(p + "/send/stop", h_send_stop)
    a.add_get(p + "/send/lists", h_lists)
    a.add_post(p + "/send/lists", h_list_save)
    a.add_delete(p + "/send/lists/{name}", h_list_delete)
    a.add_get(p + "/dbc/messages", h_dbc_messages)
    a.add_get(p + "/dbc/message", h_dbc_message)
    a.add_post(p + "/play/check", h_play_check)
    a.add_post(p + "/play/start", h_play_start)
    a.add_post(p + "/fuzz/start", h_fuzz_start)
    a.add_get(p + "/fuzz/log", h_fuzz_log)
    a.add_post(p + "/fuzz/save", h_fuzz_save)
    a.add_post(p + "/bisect/start", h_bisect_start)
    a.add_post(p + "/bisect/{what:answer|again|undo|stop}", h_bisect_do)
    a.add_get(p + "/door", h_door)
    a.add_put(p + "/door", h_door_put)

    async def on_startup(_app: web.Application) -> None:
        await area.start()

    async def on_cleanup(_app: web.Application) -> None:
        await area.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
