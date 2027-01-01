"""HTTP routes of the V9 area buses: everything under /api/v9/buses/ (docs/V9.md). Reads are open; every changing request is the human's.

GET  live                         what this bus turned out to be: CANopen nodes, a boat
POST file {name, j1939?, node?}   a choice about a loaded signal file
POST j1939/ask {what}             a truck: who are you, stored faults, freeze frames and tests (obdx/j1939_ask.py)
POST canopen/read                 one value of a CANopen node (SDO upload)
GET/POST/DELETE normal ...        learn what is normal, compare with it (can/baseline.py)
GET/POST measure ...              XCP/CCP with an A2L file (measure.py)
GET/POST j1708 ...                old trucks: a log file, or an RS-485 adapter that is only read
POST sent, GET sent.csv           a SENT sensor signal out of a logic analyser export
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from aiohttp import web

from ...can import baseline
from ...can.store import JsonFile
from ...i18n import t as _t
from ...obdx.j1939_ask import TruckAsk
from ...server.human import need_human
from ...session.errors import BadRequest, NotFound
from . import a2lmeas, canopen, j1708, n2k, otherlog, reader, sent
from .measure import Measuring

log = logging.getLogger("autocan.buses")

BASE = "/api/v9/buses"
MAX_FILE = 64 * 1024 * 1024
GRAPH_POINTS = 1500


class Kinds:
    """Recognises boats and CANopen in the live traffic. O(1) per frame."""

    def __init__(self, session: Any):
        self.s = session
        self.nodes: dict[int, dict[int, int]] = {}                # bus -> node -> its last state
        self.known: dict[int, set[int]] = {}
        self.fast = n2k.FastPackets()
        self.offered = False
        self.tasks: set[asyncio.Task] = set()

    def on_frame(self, f: Any) -> None:
        if f.error or not f.rx:
            return
        if not f.extended:
            if 0x700 < f.arb_id <= 0x77F and len(f.data) == 1 and f.data[0] & 0x7F in (0, 4, 5, 0x7F):
                self.nodes.setdefault(f.bus, {})[f.arb_id & 0x7F] = f.data[0] & 0x7F
            return
        if not n2k.maybe(f.arb_id, True):
            return
        pgn = n2k.pgn_of(f.arb_id)
        p = n2k.entry(pgn)
        if p is None:
            return
        whole = self.fast.feed((f.bus, f.arb_id), f.data, f.ts) if p["fast"] else f.data if len(f.data) == 8 else None
        if whole is None:
            return
        if p["fast"] and len(self.s.agg.whole) < 4096:
            self.s.agg.whole[f.arb_id] = whole
        known = self.known.setdefault(f.bus, set())
        if len(known) < 3:
            known.add(pgn)
            if len(known) == 3 and not self.offered and not self.s.dbc.is_loaded(n2k.NAME):
                self.offered = True                               # once: who takes it off the list does not want it back
                task = asyncio.get_running_loop().create_task(self._load())
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)

    async def _load(self) -> None:
        try:
            await self.s.dbc.load_bundled(n2k.NAME, persist=False)
            self.s.agg.redecode()
        except Exception:  # noqa: BLE001 - names are an extra, the monitor must go on
            log.exception("NMEA 2000-namen laden mislukt")

    def status(self) -> dict:
        return {"canopen": [{"bus": bus, "nodes": [{"node": n, "state": canopen.state_text(s)} for n, s in sorted(nodes.items())]}
                            for bus, nodes in sorted(self.nodes.items())],
                "boat": any(len(k) >= 3 for k in self.known.values())}


class Normal:
    """Learning and comparing, one at a time, in the background."""

    def __init__(self, session: Any):
        self.s = session
        self.file = JsonFile(session.home / "can" / "normal.json", "normal")
        self.job: dict | None = None
        self.task: asyncio.Task | None = None
        self.collector: baseline.Collector | None = None

    def car(self) -> tuple[str, str]:
        active = self.s.extras.garage.active() or {}
        return str(active.get("id") or ""), str(active.get("name") or "")

    def saved(self) -> dict | None:
        ident = self.car()[0]
        return next((x for x in self.file.items() if x.get("car") == ident), None)

    def status(self) -> dict:
        item, job = self.saved(), self.job
        out = {"saved": item and {"made": item["made"], "ids": len(item["rows"]), "seconds": item["seconds"], "source": item["source"]},
               "car": self.car()[1], "job": None}
        if job:
            out["job"] = {k: v for k, v in job.items() if k != "findings"}
            if job["state"] == "busy" and self.collector is not None:
                out["job"]["left"] = max(0, round(self.collector.start + self.collector.seconds - time.time()))
            if "findings" in job:
                rows = job["findings"]
                out["job"] |= {"total": len(rows), "findings": [{**f, "text": baseline.explain(f), "msg": self.s.dbc.message_name(f["id"], f["x"])}
                                                               for f in rows[:200]]}
        return out

    def begin(self, what: str, body: dict) -> dict:
        if self.job and self.job["state"] == "busy":
            raise BadRequest(_t("Er loopt al iets. Even geduld."))
        name = body.get("recording")
        if what == "compare" and self.saved() is None:
            raise BadRequest(_t("Leer eerst wat normaal is voor deze auto."))
        if name is None:
            seconds = body.get("seconds", 60)
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 5 <= seconds <= 900:
                raise BadRequest(_t("Kies 5 tot 900 seconden."))
            if not self.s.monitor_running:
                raise BadRequest(_t("Start eerst de monitor."))
            self.collector = baseline.Collector(float(seconds))
            self.s.agg.observers.append(self.collector.on_frame)
        elif not isinstance(name, str):
            raise BadRequest(_t("Kies een opname."))
        self.job = {"what": what, "state": "busy", "error": None, "source": name}
        self.task = asyncio.create_task(self._run(what, name, body.get("add") is True), name="can-normaal")
        return self.status()

    async def _run(self, what: str, name: str | None, add: bool) -> None:
        job = self.job
        try:
            if name is None:
                await asyncio.sleep(self.collector.seconds)
                self._detach()
                traffic, seconds = self.collector.need(), self.collector.seconds
                result = await asyncio.to_thread(self._work, what, traffic, seconds)
            else:
                result = await asyncio.to_thread(self._recording, what, name)
            if what == "compare":
                job.update(state="done", **result)
            else:
                await asyncio.to_thread(self._save, result[0], result[1], name, add)
                job.update(state="done")
        except asyncio.CancelledError:
            job.update(state="error", error=_t("Gestopt."))
            raise
        except BadRequest as e:
            job.update(state="error", error=str(e))
        except Exception:  # noqa: BLE001 - must end as a sentence on the screen
            log.exception("vergelijken met normaal mislukt")
            job.update(state="error", error=_t("Dit lukte niet. Bekijk het logboek."))
        finally:
            self._detach()

    def _detach(self) -> None:
        if self.collector is not None and self.collector.on_frame in self.s.agg.observers:
            self.s.agg.observers.remove(self.collector.on_frame)

    def _recording(self, what: str, name: str) -> Any:
        from ...analyse import index
        from ...session import recorder
        path = recorder.resolve(name)
        idx = index.load(path) or index.build(path)
        try:
            return self._work(what, baseline.from_index(idx), idx.duration)
        finally:
            idx.close()

    def _work(self, what: str, traffic: Any, seconds: float) -> Any:
        if what == "compare":
            return baseline.compare(self.saved()["rows"], traffic, seconds)
        return baseline.learn(traffic), seconds

    def _save(self, rows: list[dict], seconds: float, source: str | None, add: bool) -> None:
        if not rows:
            raise BadRequest(_t("Er kwam geen enkel bericht binnen. Staat het contact aan?"))
        old, ident = self.saved(), self.car()[0]
        if add and old:
            rows, seconds = baseline.merge(old["rows"], rows), seconds + old["seconds"]
        item = {"car": ident, "made": time.time(), "seconds": round(seconds), "source": source, "rows": rows}
        self.file.write([x for x in self.file.items() if x.get("car") != ident] + [item])

    def forget(self) -> dict:
        ident = self.car()[0]
        self.file.write([x for x in self.file.items() if x.get("car") != ident])
        self.job = None
        return self.status()

    async def close(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)


async def _upload(r: web.Request) -> tuple[str, bytes]:
    need_human(r)
    if not r.content_type.startswith("multipart/"):
        raise BadRequest(_t("Kies een bestand."))
    parts = await r.multipart()
    while (part := await parts.next()) is not None:
        if part.name != "file":
            continue
        buf = bytearray()
        while chunk := await part.read_chunk(1 << 18):
            buf += chunk
            if len(buf) > MAX_FILE:
                raise BadRequest(_t("Dit bestand is te groot."))
        return (part.filename or "")[:120], bytes(buf)
    raise BadRequest(_t("Kies een bestand."))


def _whole(body: dict, key: str, low: int, high: int) -> int:
    v = body.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise BadRequest(_t("{key} moet een getal van {a} tot {b} zijn.", key=key, a=low, b=high))
    return v


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    """Routes of this area; changing requests are the human's (guard_mw and need_human)."""
    from ...server.app import body_json, ok
    kinds, normal, measuring = Kinds(session), Normal(session), Measuring(session)
    session.agg.observers.append(kinds.on_frame)
    old: dict[str, Any] = {"reader": None, "sent": None, "log": None}

    def get(path: str, fn: Any) -> None:
        async def handler(r: web.Request) -> web.Response:
            out = fn(r)
            return ok(await out if asyncio.iscoroutine(out) else out)
        app.router.add_get(f"{BASE}/{path}", handler)

    def change(path: str, fn: Any, method: str = "POST") -> None:
        async def handler(r: web.Request) -> web.Response:
            need_human(r)
            out = fn(r, await body_json(r))
            return ok(await out if asyncio.iscoroutine(out) else out)
        app.router.add_route(method, f"{BASE}/{path}", handler)

    def upload(path: str, fn: Any) -> None:
        async def handler(r: web.Request) -> web.Response:
            return ok(await fn(*await _upload(r)))
        app.router.add_post(f"{BASE}/{path}", handler)

    # ---- what kind of bus is this, and the files that describe it -----------------------------------------------------
    async def option(r: web.Request, b: dict) -> dict:
        name, loose = str(b.get("name") or ""), b.get("j1939")
        if loose is not None and not isinstance(loose, bool):
            raise BadRequest(_t("{key} moet true of false zijn.", key="j1939"))
        node = None if b.get("node") is None else _whole(b, "node", 1, 127)
        loaded = await session.dbc.set_option(name, j1939=loose, node=node)
        session.agg.redecode()
        return {"loaded": loaded}

    def sdo(r: web.Request, b: dict) -> Any:
        return reader.upload(session, _whole({"bus": 0, **b}, "bus", 0, 15), _whole(b, "node", 1, 127), _whole(b, "index", 0, 0xFFFF),
                             _whole(b, "sub", 0, 255))
    trucks = TruckAsk(session)
    get("live", lambda r: kinds.status())
    change("j1939/ask", lambda r, b: trucks.ask(b.get("what")))
    change("file", option)
    change("canopen/read", sdo)

    # ---- normal ------------------------------------------------------------------------------------------------------
    get("normal", lambda r: normal.status())
    change("normal/learn", lambda r, b: normal.begin("learn", b))
    change("normal/compare", lambda r, b: normal.begin("compare", b))
    change("normal", lambda r, b: normal.forget(), "DELETE")

    # ---- measuring ---------------------------------------------------------------------------------------------------
    async def a2l(name: str, data: bytes) -> dict:
        return measuring.set_file(name, await asyncio.to_thread(a2lmeas.parse, data))
    get("measure", lambda r: measuring.status())
    get("measure/names", lambda r: measuring.search(r.query.get("q", "")[:80]))
    upload("measure/file", a2l)
    change("measure/start", lambda r, b: measuring.start(b))
    change("measure/stop", lambda r, b: measuring.stop())

    # ---- J1708 -------------------------------------------------------------------------------------------------------
    async def ports() -> dict:
        from ...core.discovery import _list_serial_blocking
        return {"ports": [{"path": p["path"], "text": p["description"]} for p in await asyncio.to_thread(_list_serial_blocking)]}

    def old_status() -> dict:
        rd = old["reader"]
        return {"running": bool(rd and rd.running), "port": rd.port if rd else None, "error": rd.error and _t(rd.error) if rd else None,
                **(rd.net.status() if rd else {})}

    async def old_stop() -> dict:
        if old["reader"]:
            await asyncio.to_thread(old["reader"].stop)
        return old_status()

    async def old_start(r: web.Request, b: dict) -> dict:
        await old_stop()
        port = str(b.get("port") or "")
        if port not in [p["path"] for p in (await ports())["ports"]]:
            raise BadRequest(_t("Kies een poort uit de lijst."))
        rd = j1708.Reader(port)
        await asyncio.to_thread(rd.start)
        old["reader"] = rd
        return old_status()

    async def old_file(name: str, data: bytes) -> dict:
        return {"name": name, **await asyncio.to_thread(j1708.read_log, data)}
    get("j1708", lambda r: old_status())
    get("j1708/ports", lambda r: ports())
    upload("j1708/file", old_file)
    change("j1708/start", old_start)
    change("j1708/stop", lambda r, b: old_stop())

    # ---- LIN and FlexRay lines of a log ------------------------------------------------------------------------------
    async def log_rows() -> dict:
        if old["log"] is None:
            return {"name": None, "rows": []}
        name, frames = old["log"]
        return {"name": name, "count": len(frames), "rows": await asyncio.to_thread(otherlog.rows, frames, session.dbc)}

    async def log_file(name: str, data: bytes) -> dict:
        old["log"] = (name, await asyncio.to_thread(otherlog.read, data))
        return await log_rows()

    async def log_line(r: web.Request) -> dict:
        row = r.query.get("row", "")
        if old["log"] is None or not row.isdecimal():
            raise BadRequest(_t("Open eerst een bestand."))
        return await asyncio.to_thread(otherlog.line, old["log"][1], session.dbc, int(row), r.query.get("signal", ""))
    upload("log", log_file)
    get("log", lambda r: log_rows())
    get("log/line", log_line)

    # ---- SENT --------------------------------------------------------------------------------------------------------
    async def sent_file(name: str, data: bytes) -> dict:
        res = await asyncio.to_thread(sent.read, data)
        old["sent"] = (name, res)
        frames = res["frames"]
        step = max(1, len(frames) // GRAPH_POINTS)
        rows = [(f["t"], *sent.channels(f["data"])) for f in frames[::step] if f["ok"]]
        return {"name": name, "count": len(frames), **{k: res[k] for k in ("tick_us", "nibbles", "bad", "legacy")}, "slow": res["slow"][-200:],
                "t": [x[0] for x in rows], "a": [x[1] for x in rows], "b": [x[2] for x in rows]}
    upload("sent", sent_file)

    async def sent_csv(r: web.Request) -> web.Response:
        if old["sent"] is None:
            raise NotFound(_t("Open eerst een bestand."))
        text = await asyncio.to_thread(sent.to_csv, old["sent"][1])
        return web.Response(text=text, content_type="text/csv", headers={"Content-Disposition": 'attachment; filename="sent.csv"'})
    app.router.add_get(f"{BASE}/sent.csv", sent_csv)

    async def cleanup(_app: web.Application) -> None:
        await normal.close()
        await measuring.stop()
        await old_stop()
        for task in list(kinds.tasks):
            task.cancel()
        if kinds.on_frame in session.agg.observers:
            session.agg.observers.remove(kinds.on_frame)
    app.on_cleanup.append(cleanup)
