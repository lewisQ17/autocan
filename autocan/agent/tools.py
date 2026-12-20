"""ToolRegistry: runs the tools of tooldefs.py over a SessionApi. It knows nothing about levels or tokens (service.py
decides who may call what); it only does what a tool means and never goes round the Guard.

Everything that reaches the car goes through the Session methods the UI buttons use, so the Guard rules of docs/V2.md
apply unchanged: critical ids, module allowlist, comfort bus, speed gate, rate limit, noodstop, backup-before-write.
This file adds three more things on top, all stricter than the UI:
- UDS reads are limited to 0x22 and 0x19 on physical diagnostic addresses (even when writing is on);
- coding by an agent never touches a byte or function that is not explicitly released (policy.py), and only a plan the
  agent made itself can be applied, never with a claimed "charger connected";
- bus-touching tools are rate limited (a loop must not flood the bus).
"""
from __future__ import annotations

from ..i18n import t as _t
import contextvars
import hashlib
import logging
import re
import time
from collections import OrderedDict, deque
from typing import Any, Callable

from ..core.model import Blocked, Busy
from ..session.core import is_diag_id, is_functional_id, needs_write, parse_hex
from ..session.signals import STALE_AFTER
from . import policy
from .api import SessionApi, maybe
from .loopback import expand
from .tooldefs import BY_NAME, TOOLS, ToolDef
from .untrusted import mask_hex_vin

log = logging.getLogger("autocan.agent.tools")

BUS_WINDOW_S = 5.0
BUS_MAX_IN_WINDOW = 12
UDS_READ_SIDS = frozenset({0x22, 0x19})
UDS_19_SUBFUNCTIONS = frozenset({0x01, 0x02, 0x03, 0x04, 0x06, 0x0A})
PLAN_TTL = 900.0
MAX_PLANS = 50


# The name of the token whose call is running (set by service.py around execute): a tune request records which agent asked.
CURRENT_AGENT: contextvars.ContextVar[str | None] = contextvars.ContextVar("autocan_agent_name", default=None)

_OPAQUE_BACKUP = re.compile(r"^bk_[0-9a-f]{20}$")


def opaque_backup_id(real_id: str) -> str:
    """The id an agent sees for a coding backup. The real id starts with the VIN (the folder name), which the tool layer masks
    and the input schema would reject; this one is the same in every list and every restore, and carries no VIN."""
    return "bk_" + hashlib.sha256(real_id.encode()).hexdigest()[:20]


def _hide_backup_ids(result: Any) -> Any:
    if isinstance(result, dict):
        for key in ("backup", "restored_from"):
            if isinstance(result.get(key), str):
                result[key] = opaque_backup_id(result[key])
    return result


def _hex_int(text: str) -> int:
    return int(text, 16)


def _compact(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


class ToolRegistry:
    def __init__(self, api: SessionApi, *, share_vin: Callable[[], bool] = lambda: False,
                 extras: dict[str, Callable[..., Any]] | None = None, clock: Callable[[], float] = time.monotonic):
        self.api = api
        self._share_vin = share_vin
        self._extras = dict(extras or {})
        self._clock = clock
        self._bus_calls: deque[float] = deque()
        self._plans: OrderedDict[str, float] = OrderedDict()      # plan ids made through an agent tool

    @staticmethod
    def definitions(level: int | None = None) -> list[dict]:
        return [{"name": t.name, "description": t.description, "input_schema": t.schema, "min_level": t.level,
                 "kind": t.kind, "touches_bus": t.touches_bus}
                for t in TOOLS if level is None or t.level <= level]

    # ---- gates --------------------------------------------------------------------------------
    def _bus_gate(self) -> None:
        now = self._clock()
        while self._bus_calls and now - self._bus_calls[0] > BUS_WINDOW_S:
            self._bus_calls.popleft()
        if len(self._bus_calls) >= BUS_MAX_IN_WINDOW:
            raise Busy(_t("Te veel uitleesverzoeken na elkaar. Wacht enkele seconden."))
        self._bus_calls.append(now)

    def _remember_plan(self, result: Any) -> None:
        plan_id = result.get("plan_id") if isinstance(result, dict) else None
        if isinstance(plan_id, str) and plan_id:
            now = self._clock()
            self._plans[plan_id] = now
            while len(self._plans) > MAX_PLANS or (self._plans and now - next(iter(self._plans.values())) > PLAN_TTL):
                self._plans.popitem(last=False)

    def _own_plan(self, plan_id: str) -> bool:
        made = self._plans.get(plan_id)
        return made is not None and self._clock() - made <= PLAN_TTL

    async def precheck(self, name: str, a: dict) -> None:
        """Rules that depend on the arguments and must hold before anything runs or is stored as a proposal.
        Touches the car never. Raises Blocked (Dutch)."""
        if name == "plan_coding":
            policy.check_coding_changes(a["changes"])
        elif name == "plan_function":
            policy.check_function(await self._function_item(a["id"]))
        elif name == "apply_coding":
            if not self._own_plan(a["plan_id"]):
                raise Blocked(_t("Dit plan is niet door een agent gemaakt of is verlopen. Maak een nieuw plan met plan_coding of plan_function. Plannen van een mens past een agent niet toe."))
        elif name == "update_script":
            script = await self.api.call("script_get", a["id"])
            if isinstance(script, dict) and script.get("enabled"):
                raise Blocked(_t("Dit script staat aan. Zet het eerst uit met disable_script en wijzig het dan."))
        elif name == "set_alerts":
            await self._check_alerts_not_weakened(a)
        elif name == "send_learned_action":
            if self.api.estop_active():
                raise Blocked(_t("De noodstop staat aan. Een mens moet die eerst vrijgeven."))

    async def _check_alerts_not_weakened(self, body: dict) -> None:
        """An agent may tune thresholds, never silence the user's alerts: not switch alerts or the sound off, not switch a rule
        off, not remove rules."""
        if body.get("enabled") is False or body.get("sound") is False:
            raise Blocked(_t("Een agent zet de waarschuwingen of het geluid niet uit. Dat doet alleen de mens in de app."))
        rules = body.get("rules")
        if rules is None:
            return
        if not isinstance(rules, list):
            raise Blocked(_t("'rules' moet een lijst zijn."))
        if any(isinstance(r, dict) and r.get("enabled") is False for r in rules):
            raise Blocked(_t("Een agent zet geen waarschuwingsregel uit. Dat doet alleen de mens in de app."))
        current = await self.api.http("GET", "/api/alerts", None, None)
        have = current.get("rules") if isinstance(current, dict) else None
        if isinstance(have, list) and len(rules) < len(have):
            raise Blocked(_t("Een agent verwijdert geen waarschuwingsregels. Dat doet alleen de mens in de app."))

    async def _extra(self, name: str, *args: Any) -> Any:
        fn = self._extras.get(name)
        if fn is None:
            raise Blocked(_t("Deze gegevens zijn hier niet beschikbaar."))
        return await maybe(fn(*args))

    async def _function_item(self, fid: str) -> dict | None:
        data = await self.api.http("GET", "/api/functions", None, None)
        items = data.get("items") if isinstance(data, dict) else None
        return next((i for i in items or [] if isinstance(i, dict) and i.get("id") == fid), None)

    # ---- run ------------------------------------------------------------------------------
    async def execute(self, name: str, a: dict) -> Any:
        """Run a validated tool call and return its payload. Raises AdapterError subclasses with Dutch text."""
        tool = BY_NAME[name]
        if tool.touches_bus and (name != "get_dtcs" or a.get("refresh")):
            self._bus_gate()
        handler = getattr(self, f"_t_{name}", None)
        if handler is not None:
            return await handler(a)
        if tool.route is not None:
            result = await self._via_route(tool, a)
            if name == "plan_function":
                self._remember_plan(result)
            return result
        raise Blocked(_t("Deze tool is niet beschikbaar."))           # a table entry without a handler: fail closed

    async def _via_route(self, tool: ToolDef, a: dict) -> Any:
        r = tool.route
        assert r is not None
        path = expand(r.path, a, r.path_args)
        query = {k: a[k] for k in r.query_args if k in a}
        used = set(r.path_args) | set(r.query_args)
        body = {k: v for k, v in a.items() if k not in used} if r.body else None
        return await self.api.http(r.method, path, query or None, body)

    # ---- level 1: read --------------------------------------------------------------------
    async def _t_get_state(self, _a: dict) -> dict:
        st = await self.api.call("state_json")
        conn = st.get("conn") or {}
        adapter = conn.get("adapter") or {}
        settings = st.get("settings") or {}
        out = {
            "verbinding": {"state": conn.get("state"), "detail": conn.get("detail"),
                           "adapter": {k: adapter.get(k) for k in ("kind", "name", "protocol", "capabilities")}
                           if adapter else None},
            "gescand": st.get("vehicle") is not None,
            "taken": [{k: j.get(k) for k in ("id", "kind", "state", "progress", "step", "error")}
                      for j in st.get("jobs") or []],
            "live": st.get("live"), "monitor": st.get("monitor"),
            "opname": {k: (st.get("recording") or {}).get(k) for k in ("running", "frames")},
            "instellingen": {k: settings.get(k) for k in ("allow_send", "allow_write", "units", "sgw", "auto_trip")},
        }
        for extra in ("sgw", "trip", "scripts", "decode"):
            if extra in st:
                out[extra] = st[extra]
        return out

    async def _t_get_vehicle(self, _a: dict) -> dict:
        v = self.api.vehicle()
        if v is None:
            return {"bekend": False, "uitleg": "Er is nog geen scan gedaan. Gebruik start_scan als er een verbinding is."}
        return {"bekend": True, **v}

    async def _t_get_dtcs(self, a: dict) -> Any:
        return await self.api.call("dtc_read" if a.get("refresh") else "dtc_list")

    async def _t_get_freeze_frames(self, _a: dict) -> Any:
        return await self.api.call("freeze_frames")

    async def _t_get_signals(self, a: dict) -> dict:
        snap = await self.api.call("bus.snapshot")
        needle = (a.get("filter") or "").lower()
        now = time.time()
        items = []
        for key in sorted(snap):
            if needle and needle not in key.lower():
                continue
            s = snap[key]
            age = round(now - float(s.get("t") or 0.0), 1)
            fresh = age <= STALE_AFTER
            if a.get("only_fresh") and not fresh:
                continue
            items.append({"key": key, "waarde": s.get("v") if fresh else None, "laatst_gezien": s.get("v"),
                          "eenheid": s.get("u"), "label": s.get("label"), "bron": s.get("src"), "leeftijd_s": age,
                          "vers": fresh})
        return {"signalen": items[:200], "totaal": len(items),
                "uitleg": f"waarde is null als het signaal ouder is dan {STALE_AFTER:g} s: dat is onbekend, "
                          "niet de laatst geziene waarde."}

    async def _t_list_pids(self, _a: dict) -> Any:
        return await self.api.call("pid_list")

    async def _t_read_live_pids(self, a: dict) -> dict:
        return {"antwoorden": await self.api.read_pids(list(a["pids"]))}

    async def _t_list_trips(self, _a: dict) -> Any:
        return await self.api.call("trips_list")

    async def _t_get_trip(self, a: dict) -> dict:
        trip = dict(await self.api.call("trip_get", a["id"]))
        trip.pop("samples", None)
        return trip

    async def _t_get_perf(self, _a: dict) -> Any:
        return await self.api.call("perf_json")

    async def _t_get_monitor_summary(self, a: dict) -> dict:
        status = await self.api.call("monitor_status")
        table = await self.api.call("monitor_table")
        rows = sorted(table.get("rows") or [], key=lambda r: r.get("count") or 0, reverse=True)[:int(a.get("limit", 50))]
        share = self._share_vin()
        out = []
        for r in rows:
            row = {k: r.get(k) for k in ("bus", "id", "x", "count", "hz", "msg", "signals")}
            if share or not is_diag_id(int(r.get("id") or 0), bool(r.get("x"))):
                row["d"] = r.get("d")           # diagnostic frames can carry pieces of the VIN
            out.append(row)
        return {"status": status, "rijen": out}

    async def _t_list_learned(self, _a: dict) -> Any:
        return await self.api.call("learned_items")

    async def _t_get_coding_catalog(self, _a: dict) -> Any:
        return {"catalogus": await self.api.call("coding.catalog")}

    async def _t_list_coding_backups(self, _a: dict) -> Any:
        backups = await self.api.call("coding.backups")
        if not isinstance(backups, list):
            return {"backups": backups}
        return {"backups": [{**b, "id": opaque_backup_id(b["id"])} if isinstance(b, dict) and isinstance(b.get("id"), str) else b
                            for b in backups]}

    async def _t_get_job(self, a: dict) -> Any:
        return await self.api.call("job", a["id"])

    async def _t_kb_search(self, a: dict) -> dict:
        return self.api.kb_search(a["query"])

    async def _t_kb_dtc(self, a: dict) -> Any:
        return await self.api.call("kb_dtc", a["code"])

    async def _t_list_recordings(self, _a: dict) -> Any:
        return await self.api.call("recordings")

    async def _t_read_uds(self, a: dict) -> dict:
        tx = _hex_int(a["tx_id"])
        extended = a.get("extended")
        if extended is None:
            extended = tx > 0x7FF
        payload = parse_hex(a["data"], "Verzoek", 8)
        # Stricter than the session's own gate, which depends on allow_write: for an agent this list never widens.
        if payload[0] not in UDS_READ_SIDS or needs_write(payload):
            raise Blocked(_t("Een agent mag via UDS alleen lezen: dienst 0x22 (DID lezen) of 0x19 (foutinformatie)."))
        if payload[0] == 0x19 and (len(payload) < 2 or payload[1] not in UDS_19_SUBFUNCTIONS):
            raise Blocked(_t("Deze 0x19-subfunctie is niet toegelaten voor een agent."))
        if not is_diag_id(tx, extended) or is_functional_id(tx, extended):
            raise Blocked(_t("Een agent mag alleen een fysiek diagnose-adres aanspreken (0x700-0x7FF of 0x18DAxxxx)."))
        body: dict[str, Any] = {"tx_id": tx, "extended": extended, "bus": a.get("bus", 0), "data": payload.hex(),
                                "timeout": a.get("timeout", 2.0)}
        if "rx_id" in a:
            body["rx_id"] = _hex_int(a["rx_id"])
        out = dict(await self.api.call("uds", body))
        if not self._share_vin() and isinstance(out.get("data"), str):
            out["data"] = mask_hex_vin(out["data"])
        return out

    async def _t_read_ecu_dtcs(self, a: dict) -> Any:
        return await self.api.call("ecu_dtcs", a["ecu"])

    async def _t_get_ecu_dids(self, a: dict) -> Any:
        return await self.api.call("didscan.results", a["ecu"])

    async def _t_get_sgw(self, _a: dict) -> Any:
        return await self.api.call("sgw.status")

    async def _t_get_keuring(self, _a: dict) -> Any:
        return await self.api.call("keuring")

    async def _t_get_history(self, _a: dict) -> Any:
        return {"geschiedenis": await self.api.call("history")}

    async def _t_list_scripts(self, _a: dict) -> Any:
        return await self.api.call("scripts_list")

    async def _t_get_script(self, a: dict) -> Any:
        return await self.api.call("script_get", a["id"])

    async def _t_validate_script(self, a: dict) -> Any:
        return await self.api.call("scripts.validate", a["text"])

    async def _t_get_script_names(self, _a: dict) -> Any:
        return await self.api.call("scripts.names")

    async def _t_get_script_examples(self, _a: dict) -> Any:
        return {"items": await self.api.call("scripts.examples")}

    async def _t_get_script_log(self, a: dict) -> Any:
        return {"items": await self.api.call("scripts.log_entries", int(a.get("n", 100)))}

    async def _t_dry_run_script(self, a: dict) -> Any:
        return await self.api.call("script_dry_run", a["id"], _compact({"recording": a.get("recording")}))

    async def _t_get_estop(self, _a: dict) -> Any:
        return await self.api.call("guard.estop_status")

    async def _t_list_dbc(self, _a: dict) -> Any:
        return await self.api.call("dbc_list")

    async def _t_get_app_log(self, a: dict) -> Any:
        return await self.api.call("log_lines", int(a.get("n", 100)))

    async def _t_get_agent_activity(self, _a: dict) -> Any:
        return {"items": await self._extra("activity", 50)}

    # ---- Tunen (docs/V4.md T6): read-only POSTs, reached over the loopback like any route --------------------------
    async def _t_tune_ident(self, a: dict) -> Any:
        return await self.api.http("POST", "/api/tune/ident", None, dict(a))

    async def _t_tune_check(self, a: dict) -> Any:
        return await self.api.http("POST", "/api/tune/check", None, dict(a))

    async def _t_tune_request_action(self, a: dict) -> Any:
        """v4.2: a request is stored for the human; the agent's name comes from its token, never from the arguments."""
        return await self.api.http("POST", "/api/tune/requests", None, {**a, "agent": CURRENT_AGENT.get() or "onbekend"})

    async def _t_list_proposals(self, _a: dict) -> Any:
        return {"voorstellen": [{k: p.get(k) for k in ("id", "tool", "title", "state", "error", "token", "level_needed", "result")}
                                for p in await self._extra("proposals")]}

    async def _t_press_estop(self, _a: dict) -> Any:
        return await self.api.call("script_estop")

    # ---- level 2: scan, record, save ------------------------------------------------------
    async def _t_start_scan(self, a: dict) -> Any:
        return await self.api.call("start_scan", bool(a.get("deep", False)))

    async def _t_start_ecu_scan(self, a: dict) -> Any:
        return await self.api.call("start_ecu_scan", dict(a))

    async def _t_cancel_job(self, a: dict) -> Any:
        return await self.api.call("cancel_job", a["id"])

    async def _t_start_recording(self, a: dict) -> Any:
        return await self.api.call("record_start", dict(a))

    async def _t_stop_recording(self, _a: dict) -> Any:
        return await self.api.call("record_stop")

    async def _t_mark_recording(self, a: dict) -> Any:
        return await self.api.call("record_mark", {"note": a["note"]})

    async def _t_start_monitor(self, a: dict) -> Any:
        return await self.api.call("monitor_start", dict(a))

    async def _t_stop_monitor(self, _a: dict) -> Any:
        return await self.api.call("monitor_stop")

    async def _t_start_live(self, a: dict) -> Any:
        return await self.api.call("live_start", dict(a))

    async def _t_stop_live(self, _a: dict) -> Any:
        return await self.api.call("live_stop")

    async def _t_start_drive_watch(self, _a: dict) -> Any:
        return await self.api.call("drive_watch_start")

    async def _t_stop_drive_watch(self, _a: dict) -> Any:
        return await self.api.call("drive_watch_stop")

    async def _t_start_trip(self, _a: dict) -> Any:
        return await self.api.call("trip_start")

    async def _t_stop_trip(self, _a: dict) -> Any:
        return await self.api.call("trip_stop")

    async def _t_arm_perf(self, a: dict) -> Any:
        return await self.api.call("perf_arm", dict(a))

    async def _t_disarm_perf(self, _a: dict) -> Any:
        return await self.api.call("perf_disarm")

    async def _t_start_battery_test(self, _a: dict) -> Any:
        return await self.api.call("battery_test_start")

    async def _t_start_did_scan(self, a: dict) -> Any:
        body = _compact({"from": a.get("from_did"), "to": a.get("to_did")})
        return await self.api.call("didscan_start", a["ecu"], body)

    async def _t_start_correlate(self, a: dict) -> Any:
        return await self.api.call("learn_correlate_start", {"signal": a["signal"], "seconds": a.get("seconds", 30)})

    async def _t_learn_start(self, a: dict) -> Any:
        return await self.api.call("learn_start", dict(a))

    async def _t_learn_mark(self, a: dict) -> Any:
        return await self.api.call("learn.mark", a["id"], a["phase"])

    async def _t_learn_finish(self, a: dict) -> Any:
        return await self.api.call("learn.finish_async", a["id"])

    async def _t_learn_save(self, a: dict) -> Any:
        return await self.api.call("learn.save", a["id"], a["index"], a["name"], a["as"], a.get("max_speed_kmh"))

    async def _t_coding_read(self, a: dict) -> Any:
        return _hide_backup_ids(await self.api.call("coding.read", a["ecu"], _hex_int(a["did"])))

    async def _t_save_script(self, a: dict) -> Any:
        return await self.api.call("script_create", _compact({"text": a["text"], "name": a.get("name")}))

    async def _t_update_script(self, a: dict) -> Any:
        return await self.api.call("script_update", a["id"], {"text": a["text"]})

    async def _t_disable_script(self, a: dict) -> Any:
        return await self.api.call("script_disable", a["id"])

    async def _t_load_dbc(self, a: dict) -> Any:
        return await self.api.call("dbc_load", a["name"])

    # ---- level 3: act ---------------------------------------------------------------------
    async def _t_enable_script(self, a: dict) -> Any:
        return await self.api.call("script_enable", a["id"])         # Session.script_enable refuses during the noodstop

    async def _t_send_learned_action(self, a: dict) -> Any:
        return await self.api.send_learned(a["id"])                    # LearnedStore.send -> Guard: tested, speed, bus...

    async def _t_clear_dtcs(self, _a: dict) -> Any:
        return await self.api.call("dtc_clear", {"confirm": True})

    async def _t_delete_trip(self, a: dict) -> Any:
        return await self.api.call("trip_delete", a["id"])

    async def _t_delete_recording(self, a: dict) -> Any:
        return await self.api.call("recording_delete", a["name"])

    async def _t_delete_script(self, a: dict) -> Any:
        return await self.api.call("script_delete", a["id"])

    async def _t_delete_learned(self, a: dict) -> Any:
        return await self.api.call("learned_delete", a["id"])

    # ---- level 4: coding ------------------------------------------------------------------
    async def _t_plan_coding(self, a: dict) -> Any:
        body = _compact({"ecu": a["ecu"], "did": _hex_int(a["did"]), "changes": a["changes"], "index_base": a.get("index_base")})
        result = await self.api.call("coding_plan", body)
        self._remember_plan(result)
        return result

    async def _t_apply_coding(self, a: dict) -> Any:
        # charger_connected is a statement about the real world that only a human can make: never passed on.
        result = await self.api.call("coding_apply", {"plan_id": a["plan_id"], "confirm": True, "charger_connected": False})
        self._plans.pop(a["plan_id"], None)
        return _hide_backup_ids(result)

    async def _real_backup_id(self, given: str) -> str:
        """Map the opaque id from list_coding_backups to the stored one (an id that is not opaque is passed on as it is)."""
        if not _OPAQUE_BACKUP.match(given):
            return given
        listing = await self.api.call("coding.backups")
        for b in listing if isinstance(listing, list) else []:
            if isinstance(b, dict) and isinstance(b.get("id"), str) and opaque_backup_id(b["id"]) == given:
                return b["id"]
        raise Blocked(_t("Deze back-up bestaat niet (meer). Vraag de lijst opnieuw op met list_coding_backups."))

    async def _t_restore_coding_backup(self, a: dict) -> Any:
        real = await self._real_backup_id(a["id"])
        return _hide_backup_ids(await self.api.call("coding_restore", real, {"confirm": True, "charger_connected": False}))

    # ---- proxi-learn (pure comparison, no I/O, no car: level 1 although the input is too big for a GET) ---------------
    async def _t_diff_proxi_dumps(self, a: dict) -> Any:
        from ..functions.learn import diff_dumps
        return diff_dumps(a["before"], a["after"], a.get("index_base"))
