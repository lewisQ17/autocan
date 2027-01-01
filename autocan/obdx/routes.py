"""HTTP routes of the v8 area obdx: everything under /api/v8/obdx/ (docs/V8.md). Changing requests are the human's."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from aiohttp import web

from ..core.model import Blocked
from ..extras.fuellog import FuelLog
from ..i18n import t as _t
from ..server.app import body_json, ok
from ..server.human import need_human
from ..session.core import ConfirmRequired
from ..session.errors import BadRequest
from ..session.guard import simulator_traffic
from . import j1939, workshop
from .j1939_ask import TruckAsk
from .record import Recorder, load, thin, wide_csv

log = logging.getLogger("autocan.obdx")


class Trucks:
    """J1939 listener plus the few things we can ask: always through Session.send, so every sending rule applies."""

    def __init__(self, session: Any):
        self.s = session
        self.listener = j1939.Listener(send=self._reply)
        self._tasks: set[asyncio.Task] = set()

    async def send(self, arb: int, data: bytes) -> None:
        with simulator_traffic():          # only has an effect while the built-in simulator is connected (docs/V8.md rule 4)
            await self.s.send({"id": arb, "extended": True, "data": data.hex()}, human=True)

    def _reply(self, arb: int, data: bytes) -> None:
        async def run() -> None:
            try:
                await self.send(arb, data)
            except Exception as e:  # noqa: BLE001 - refused by the guard: the transfer then simply stays incomplete
                log.warning("J1939-antwoord niet verzonden: %s", e)
        task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def request(self, pgn: int) -> None:
        await TruckAsk(self.s).request(pgn)            # claims an address first and leaves when another tester has the better right

    async def clear(self, body: dict) -> dict:
        which = body.get("which")
        if which not in ("dm3", "dm11"):
            raise BadRequest(_t("Kies actieve of oude storingen om te wissen."))
        if body.get("confirm") is not True:
            raise ConfirmRequired(_t("Bevestig eerst dat je de foutcodes wilt wissen (confirm: true)."))
        if not self.s.settings.get("allow_write"):
            raise Blocked(_t("Wissen staat uit. Zet 'Wijzigen in de auto toestaan' aan bij Instellingen."))
        if any(v["spn"] == 84 and v["value"] > 0 for v in self.listener.values.values()):
            raise Blocked(_t("Wissen kan alleen bij stilstand."))
        saved = await asyncio.to_thread(workshop._save, self.s.home, "gewist",
                                        {"at": time.time(), "vin": self.listener.vin, "j1939": self.listener.status()["faults"]})
        await self.request(j1939.PGN_DM11 if which == "dm11" else j1939.PGN_DM3)   # Session.send refuses while something is writing
        kind = "DM1" if which == "dm11" else "DM2"
        for key in [k for k, v in self.listener.dm.items() if v["kind"] == kind]:
            del self.listener.dm[key]           # what the truck says next is the truth, not the old list
        return {"sent": True, "saved": saved}


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    clear_all = workshop.ClearAll(session)
    rec = Recorder(session)
    trucks = Trucks(session)
    fuel = FuelLog(session.home, trips=lambda: session.trips.list())
    session.agg.observers.append(trucks.listener.on_frame)
    if session.guard.simulation is None:
        session.guard.simulation = session._is_simulation
    R, p = app.router, "/api/v8/obdx"

    def car_id() -> str | None:
        return (session.extras.garage.active() or {}).get("id")

    def get(path: str, fn) -> None:
        async def handler(r: web.Request):
            out = fn(r)
            return ok(await out if asyncio.iscoroutine(out) else out)
        R.add_get(p + path, handler)

    def change(path: str, fn, method: str = "POST") -> None:
        async def handler(r: web.Request):
            need_human(r)
            out = fn(r, await body_json(r))
            return ok(await out if asyncio.iscoroutine(out) else out)
        R.add_route(method, p + path, handler)

    change("/clear/plan", lambda r, b: clear_all.plan())
    change("/clear/apply", lambda r, b: clear_all.apply(b))
    change("/kwp", lambda r, b: workshop.kwp(session, b))
    change("/freeze", lambda r, b: workshop.freeze_compare(session))
    change("/mode05", lambda r, b: workshop.mode5(session))
    change("/mode09", lambda r, b: workshop.mode9(session))
    change("/evap", lambda r, b: workshop.evap_test(session, b))

    get("/record", lambda r: {**rec.status(), "files": rec.list()})
    change("/record/start", lambda r, b: rec.start())
    change("/record/stop", lambda r, b: rec.stop())

    async def data(r: web.Request):
        path = rec.path(r.match_info["name"])
        return ok(await asyncio.to_thread(lambda: thin(load(path))))

    async def export(r: web.Request):
        path = rec.path(r.match_info["name"])
        text = await asyncio.to_thread(lambda: wide_csv(load(path)))
        return web.Response(text=text, content_type="text/csv",
                            headers={"Content-Disposition": f'attachment; filename="waarden-{path.name}"'})

    async def remove(r: web.Request):
        need_human(r)
        rec.delete(r.match_info["name"])
        return ok({"ok": True})
    R.add_get(p + "/record/{name}", data)
    R.add_get(p + "/record/{name}/csv", export)
    R.add_delete(p + "/record/{name}", remove)

    def truck_status(r: web.Request) -> dict:
        return {**trucks.listener.status(), "monitoring": session.monitor_running}

    async def truck_dm2(r: web.Request, b: dict) -> dict:
        await trucks.request(j1939.PGN_DM2)
        return {"sent": True}
    get("/j1939", truck_status)
    change("/j1939/dm2", truck_dm2)
    change("/j1939/clear", lambda r, b: trucks.clear(b))

    async def doip_find(r: web.Request, b: dict) -> dict:
        from ..adapters import doip
        address = str(b.get("address") or "")[:100]
        return {"vehicles": await doip.discover(address or None)}
    change("/doip/discover", doip_find)

    get("/fuel", lambda r: fuel.view(car_id()))
    change("/fuel", lambda r, b: fuel.add(car_id(), b))

    def fuel_delete(r: web.Request, b: dict) -> dict:
        fuel.delete(r.match_info["id"])
        return {"ok": True}
    change("/fuel/{id}", fuel_delete, "DELETE")

    async def cleanup(_app: web.Application) -> None:
        await rec.stop()
        for t in list(trucks._tasks):
            t.cancel()
    app.on_cleanup.append(cleanup)
