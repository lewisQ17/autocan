"""aiohttp application: routes from docs/API.md, JSON errors, static UI, WebSocket hub.

Local-only by default: binds 127.0.0.1 and refuses cross-site requests (Origin/Host checks), so a web page in the
browser cannot drive the car through AutoCAN. `--lan` opens it to the local network, behind a pairing code and a
device cookie (server/lan.py); this computer itself stays as it was.
"""
from __future__ import annotations

import asyncio
import json
import logging
import hmac
import re
import secrets
import traceback
from pathlib import Path

from aiohttp import web

from ..core.model import (AdapterError, AdapterTimeout, Blocked, BusError, Busy, NoData, NotConnected,
                          Unsupported)
from ..i18n import lang_mw, t as _t
from ..protocols.uds import UdsNegative
from ..session import Session
from ..session.core import ConfirmRequired
from ..session.errors import BadRequest, NotFound
from .hub import Hub, safe_dumps
from .lan import COOKIE_MAX_AGE, COOKIE_NAME, LanAccess, PairDenied, is_loopback_peer, pair_page

log = logging.getLogger("autocan.server")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
MAX_BODY = 25 * 1024 * 1024
SESSION_KEY = web.AppKey("session", Session)
HUB_KEY = web.AppKey("hub", Hub)
OWN_KEY = web.AppKey("own_session", bool)
HOSTS_KEY = web.AppKey("allowed_hosts", frozenset)
LAN_KEY = web.AppKey("lan_access", LanAccess)
UI_TOKEN_KEY = web.AppKey("ui_token", str)
LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
_DENIED_NRC = {0x33, 0x34, 0x35, 0x36, 0x37}
# A real user in the app must make these requests themselves (docs/V2.md rules 3, 7, 9; docs/V3.md rule 8): not an agent,
# not MCP, not a script.
UI_HEADER = "X-AutoCAN-UI"
CLIENT_HEADER = "X-AutoCAN-Client"       # sent by `autocan mcp`; the marker is refused everywhere except the agent call routes
_UI_ONLY = re.compile(r"^/api/(agent/proposals/[^/]+/(approve|reject)|learned/[^/]+/test|coding/apply|coding/probe|"
                      r"coding/critical/(plan|apply|restore)|functions/align/apply|functions/learned/hunt|functions/learned/[^/]+/plan|"   # v7: drive-critical coding, human only
                      r"coding/backups/[^/]+/restore|scripts/estop/release|send|dtc/clear|ecus/[^/]+/didscan|"
                      r"tune/(apply|images/[^/]+/stock|flash/(backup|preflight|start|abort|dismiss)|"
                      r"requests/[^/]+/(approve|reject)))$")   # docs/V4.md T4/T6, v4.2
# v5 pro areas (docs/V5.md): changing requests only a human makes (POST/PUT/DELETE). The routes check it themselves too; this
# is the second layer. Reads (GET) of these areas stay open to agents, except the workshop (customer data, AVG/GDPR).
_UI_ONLY_PRO_WRITE = re.compile(r"^/api/tune/(checksums/fix|formats/(import|merge|defs)|"
                                r"pro/(mapfind/save|discover/(proposals/[^/]+/(confirm|reject)|requests/[^/]+/(approve|reject))|"
                                r"firsttest/runs/[^/]+/save|sensors(/start|/stop)?|dyno/(sheets(/[^/]+)?|runs/[^/]+)|"
                                r"extwrite/jobs(/[^/]+/(checklist|finish))?|ownread/(configs(/[^/]+(/(probe|read))?)?|job/cancel)))$")
# v6 werkplaatstablet (docs/V6.md §3.1): starting and answering a run, clearing fault codes, approving agent requests,
# confirming learned recipes, applying/undoing a module replacement, workshop reports and changing displays are the human's.
# Display start/stop/record stay open: the regex ends at displays/{id}. Every route checks is_human itself as well.
_UI_ONLY_V6 = re.compile(r"^/api/v6/(runs|runs/[^/]+/answer|modules/[^/]+/dtcs/clear|requests/[^/]+/(approve|reject)|"
                         r"learn/(tap/(start|stop|mark)|drafts/[^/]+/confirm|recipes/[^/]+)|replace/plans/[^/]+/(apply|undo)|"
                         r"report/(start|[^/]+/finish)|displays/[^/]+|share/(export|import|pending/[^/]+(/confirm)?))$")
# The workshop holds customers, VINs and plates: every method is the human's, except the anonymised history of a vehicle.
_UI_ONLY_WORKSHOP = re.compile(r"^/api/tune/workshop(/(?!vehicles/[^/]+/history$).*)?$")
# /api/uds is not on this list on purpose: reads stay open to agents and scripts; Session.uds itself refuses every changing
# service (and every non-diagnostic id) without the UI token.
# Choosing the agent level and handing out or revoking keys (PUT/POST/DELETE; agent/routes.py checks this a second time).
# v7 (docs/V7.md §4): the owner's own method plug-ins, key files and checksum definitions, and the checksum finder. Every
# method, reads included, is the human's: loading one of these runs his code or changes what verify/fix/flash use.
_UI_ONLY_V7 = re.compile(r"^/api/(v7/owner(/.*)?|v7/community/(?!info$).+|tune/checksums/(find|owner))$")
# v8 (docs/V8.md): every changing request of the v8 areas is the human's; reads stay open to agents.
_UI_ONLY_V8 = re.compile(r"^/api/v[89]/.+$")
# v9 (docs/V9.md): customers, invoices and back-ups of everything are private: every method is the human's.
_UI_ONLY_V9 = re.compile(r"^/api/v9/(garage|program/backup)(/.*)?$")
_UI_ONLY_AGENT = re.compile(r"^/api/agent/(level|tokens(/[^/]+)?)$")
# Changing these settings unlocks sending/writing: only the UI itself may do that.
_SENSITIVE_SETTINGS = re.compile(r"^/api/settings$")
_MCP_ALLOWED = re.compile(r"^/api/agent/(call|tools)$")
_UI_ONLY_MSG = "Dit kan alleen een mens vanuit de AutoCAN-app zelf doen."


def ui_token_ok(request: web.Request) -> bool:
    """True when the request carries this process's UI token AND does not look like an agent call.

    An agent's own requests carry its Authorization: Bearer token (HTTP) or the MCP client marker; those never count as the
    human, even with a valid UI token. Honest limit (docs/V3.md): a local process with a shell can still fetch the page
    without those headers; the token fences browsers and well-behaved agents, not a hostile local process.
    """
    token = request.app.get(UI_TOKEN_KEY)
    if token is None or "Authorization" in request.headers or CLIENT_HEADER in request.headers:
        return False
    return hmac.compare_digest(request.headers.get(UI_HEADER, "").encode(), token.encode())


# ---- errors ---------------------------------------------------------------------------------------
def error_extra(e: AdapterError) -> dict:
    """Structured detail some errors carry: per-line script errors for the editor."""
    to_json = getattr(e, "to_json", None)
    if callable(to_json):
        try:
            extra = to_json()
            return extra if isinstance(extra, dict) else {}
        except Exception:  # noqa: BLE001 - the Dutch message still reaches the user
            log.exception("foutdetails opbouwen faalde")
    return {}


def error_for(e: AdapterError) -> tuple[int, str]:
    if isinstance(e, ConfirmRequired):
        return 400, "blocked"
    if isinstance(e, BadRequest):
        return 400, "bad_request"
    if isinstance(e, NotFound):
        return 404, "bad_request"
    if isinstance(e, Blocked):
        return 403, "blocked"
    if isinstance(e, UdsNegative):
        return (403, "blocked") if e.nrc in _DENIED_NRC else (422, "unsupported")
    if isinstance(e, NotConnected):
        return 409, "not_connected"
    if isinstance(e, Busy):
        return 409, "busy"
    if isinstance(e, Unsupported):
        return 422, "unsupported"
    if isinstance(e, NoData):
        return 504, "no_data"
    if isinstance(e, AdapterTimeout):
        return 504, "timeout"
    if isinstance(e, BusError):
        return 502, "bus_error"
    return 500, "internal"


def jerr(status: int, code: str, msg: str) -> web.Response:
    return web.json_response({"error": msg, "code": code}, status=status)


def _split_host(hostport: str) -> tuple[str, int | None]:
    """'127.0.0.1:8742' -> ('127.0.0.1', 8742); '[::1]:8742' -> ('[::1]', 8742); 'localhost' -> ('localhost', None)."""
    hp = (hostport or "").strip().lower()
    if hp.startswith("["):
        name, _, rest = hp.partition("]")
        name += "]"
        port = rest[1:] if rest.startswith(":") else ""
    else:
        name, _, port = hp.partition(":")
    try:
        return name, (int(port) if port else None)
    except ValueError:
        return name, -1


# v8 areas (docs/V8.md): module name -> add_routes(app, session, tune_mgr). One failing area must not take the app down.
V8_AREAS = ("can", "analyse", "tabletools", "flashtools", "obdx", "scripttools")
V9_AREAS = ("giulia", "networks", "buses", "files", "knowledge", "garage", "health", "program")


def _add_v8_routes(app: web.Application, sess: Any, tune_mgr: Any) -> None:
    import importlib
    for area in V8_AREAS:
        try:
            importlib.import_module(f"autocan.{area}.routes").add_routes(app, sess, tune_mgr)
        except Exception:  # noqa: BLE001 - its screens show the 404
            log.exception("v8-onderdeel %s kon niet starten", area)
    for area in V9_AREAS:
        try:
            importlib.import_module(f"autocan.v9.{area}.routes").add_routes(app, sess, tune_mgr)
        except Exception:  # noqa: BLE001 - its screens show the 404
            log.exception("v9-onderdeel %s kon niet starten", area)


@web.middleware
async def guard_mw(request: web.Request, handler):
    """Local-only protection against a web page driving the car through AutoCAN.

    - Host must be one of the loopback names AND carry the port we really listen on (DNS rebinding). In LAN mode also
      this machine's names and plain IP addresses; a DNS name that points here by rebinding is still refused.
    - LAN mode: a device other than this computer needs the pairing cookie for everything except the pairing page.
    - Approving agent proposals, the test fire of a learned action, coding writes and releasing the noodstop need the
      UI's own header and its Origin, so agents, MCP and scripts cannot reach them (docs/V2.md rules 3, 7, 9; V3.md rule 8).
    - On /api/: a present Origin must be exactly our own origin (blocks cross-site POST/PUT/DELETE and WebSocket
      upgrades; a missing Origin = curl/tests/same-origin GET and is allowed), and Sec-Fetch-Site must be
      same-origin or none (a cross-site <img src=/api/discover> sends no Origin but does send Sec-Fetch-Site).
    """
    host_ok = request.app.get(HOSTS_KEY)
    lan = request.app.get(LAN_KEY)
    if host_ok:
        name, port = _split_host(request.host)
        sock = request.transport.get_extra_info("sockname") if request.transport is not None else None
        own_port = sock[1] if sock else None
        known = name in host_ok or (lan is not None and lan.host_allowed(name))
        if not known or (own_port is not None and (port if port is not None else 80) != own_port):
            return jerr(403, "blocked", "Toegang geweigerd: onbekende hostnaam.")
    if lan is not None and not is_loopback_peer(request.remote) and request.path != "/pair" \
            and not lan.authorized(request.cookies.get(COOKIE_NAME)):
        if request.path.startswith("/api/"):
            return jerr(401, "pair_required", "Koppel dit toestel eerst met de code op het hoofdscherm van AutoCAN.")
        raise web.HTTPSeeOther("/pair")
    if request.path.startswith("/api/"):
        origin = request.headers.get("Origin")
        if origin is not None:
            from urllib.parse import urlsplit
            o = urlsplit(origin)
            if o.scheme != request.scheme or o.netloc.lower() != (request.host or "").lower():
                return jerr(403, "blocked", "Toegang geweigerd: verzoek van een andere website.")
        site = request.headers.get("Sec-Fetch-Site")
        if site is not None and site.lower() not in ("same-origin", "none"):
            return jerr(403, "blocked", "Toegang geweigerd: verzoek van een andere website.")
        if CLIENT_HEADER in request.headers and not _MCP_ALLOWED.match(request.path):
            return jerr(403, "blocked", _UI_ONLY_MSG)
        # The UI header carries a random per-process token that only the page we serve knows (see h_index): a constant
        # value would let any local process, an agent with a shell included, claim to be the human.
        ui_ok = ui_token_ok(request)
        if request.method == "POST" and _UI_ONLY.match(request.path):
            if not ui_ok or origin is None:
                return jerr(403, "blocked", _UI_ONLY_MSG)
        elif request.method in ("PUT", "POST", "DELETE") and _UI_ONLY_AGENT.match(request.path):
            if not ui_ok or origin is None:
                return jerr(403, "blocked", _UI_ONLY_MSG)
        elif request.method == "PUT" and _SENSITIVE_SETTINGS.match(request.path) and not ui_ok:
            return jerr(403, "blocked", _UI_ONLY_MSG)
        if request.method in ("POST", "PUT", "DELETE") and _UI_ONLY_PRO_WRITE.match(request.path):
            if not ui_ok or origin is None:
                return jerr(403, "blocked", _UI_ONLY_MSG)
        if request.method in ("POST", "PUT", "DELETE") and _UI_ONLY_V6.match(request.path):
            if not ui_ok or origin is None:
                return jerr(403, "blocked", _UI_ONLY_MSG)
        if _UI_ONLY_V7.match(request.path):
            if not ui_ok or (request.method not in ("GET", "HEAD") and origin is None):
                return jerr(403, "blocked", _UI_ONLY_MSG)
        if request.method not in ("GET", "HEAD") and _UI_ONLY_V8.match(request.path):
            if not ui_ok or origin is None:
                return jerr(403, "blocked", _UI_ONLY_MSG)
        if _UI_ONLY_WORKSHOP.match(request.path) or _UI_ONLY_V9.match(request.path):
            if not ui_ok or (request.method not in ("GET", "HEAD") and origin is None):
                return jerr(403, "blocked", _UI_ONLY_MSG)
    return await handler(request)


_PRIVATE = ("/api/v9/garage", "/api/tune/workshop")


@web.middleware
async def error_mw(request: web.Request, handler):
    try:
        return await handler(request)
    except AdapterError as e:
        status, code = error_for(e)
        msg = str(e) or _t("Er ging iets mis.")
        # the log is open to other programs and goes along with a bug report: no sentence of the customer files in it, they name people
        (log.info if status < 500 else log.warning)("%s %s -> %d %s: %s", request.method, request.path, status,
                                                     code, "(tekst weggelaten)" if request.path.startswith(_PRIVATE) else msg)
        extra = error_extra(e)
        if extra:
            return web.json_response({"error": msg, "code": code, **extra}, status=status, dumps=safe_dumps)
        return jerr(status, code, msg)
    except web.HTTPException as e:
        if request.path.startswith("/api/") and e.status >= 400:
            msg = {404: _t("Niet gevonden."), 405: _t("Deze methode is hier niet toegestaan."),
                   413: _t("Het bestand is te groot."), 415: _t("Stuur de gegevens als JSON (Content-Type: application/json).")}.get(e.status, _t("Het verzoek was niet geldig."))
            return jerr(e.status, "bad_request", msg)
        raise
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - unexpected bug: full traceback in the log, short Dutch message out
        if request.path.startswith(_PRIVATE):
            log.error("Interne fout bij %s %s: %s\n%s", request.method, request.path, type(e).__name__, "".join(traceback.format_tb(e.__traceback__)))
        else:
            log.exception("Interne fout bij %s %s", request.method, request.path)
        return jerr(500, "internal", f"Er ging iets mis in AutoCAN ({type(e).__name__}). Bekijk het logboek.")


async def body_json(request: web.Request) -> dict:
    if not request.can_read_body:
        return {}
    if request.content_type != "application/json":
        # also closes the CORS "simple request" hole (text/plain / form posts need no preflight)
        raise web.HTTPUnsupportedMediaType(text="Content-Type moet application/json zijn.")
    try:
        text = await request.text()
    except UnicodeDecodeError as e:
        raise BadRequest(_t("Ongeldige tekst in het verzoek.")) from e
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as e:
        raise BadRequest(_t("Ongeldige JSON in het verzoek.")) from e
    if not isinstance(data, dict):
        raise BadRequest(_t("Verwacht een JSON-object."))
    return data


def ok(data) -> web.Response:
    return web.json_response(data, dumps=safe_dumps)


# ---- routes ---------------------------------------------------------------------------------------
def _s(request: web.Request) -> Session:
    return request.app[SESSION_KEY]


def _with_pairing_code(r: web.Request, state: dict) -> dict:
    """The pairing code is for the screen of this computer: never for a paired phone, an agent or a script."""
    lan = r.app.get(LAN_KEY)
    if lan is None or not is_loopback_peer(r.remote):
        return state
    if not ui_token_ok(r):
        return state
    return {**state, "lan": {**state["lan"], "code": lan.code_shown}}


async def h_state(r):
    return ok(_with_pairing_code(r, _s(r).state_json()))


async def h_discover(r):
    ble = r.query.get("ble", "1") not in ("0", "false", "no")
    return ok(await _s(r).discover(ble))


async def h_connect(r):
    body = await body_json(r)
    opts = body.get("options") if isinstance(body, dict) else None
    if isinstance(opts, dict) and (opts.get("manual_library") or opts.get("library")) and not ui_token_ok(r):
        # loading a chosen driver file runs its code: only the human in the app picks one (v7, J2534)
        return jerr(403, "blocked", _UI_ONLY_MSG)
    return ok(await _s(r).connect(body))


async def h_disconnect(r):
    return ok(await _s(r).disconnect())


async def h_scan(r):
    body = await body_json(r)
    deep = body.get("deep", False)
    if not isinstance(deep, bool):
        raise BadRequest(_t("deep moet true of false zijn."))
    return ok(_s(r).start_scan(deep, human=ui_token_ok(r)))


async def h_vehicle(r):
    return ok(_s(r).vehicle)


async def h_job(r):
    return ok(_s(r).job(r.match_info["id"]))


async def h_job_cancel(r):
    return ok(await _s(r).cancel_job(r.match_info["id"]))


async def h_dtc(r):
    return ok(_s(r).dtc_list())


async def h_dtc_read(r):
    return ok(await _s(r).dtc_read())


async def h_dtc_clear(r):
    return ok(await _s(r).dtc_clear(await body_json(r)))


async def h_freeze(r):
    return ok(_s(r).freeze_frames())


async def h_pids(r):
    return ok(_s(r).pid_list())


async def h_live_start(r):
    return ok(await _s(r).live_start(await body_json(r)))


async def h_live_stop(r):
    return ok(await _s(r).live_stop())


async def h_ecus_scan(r):
    return ok(_s(r).start_ecu_scan(await body_json(r), human=ui_token_ok(r)))


async def h_uds(r):
    return ok(await _s(r).uds(await body_json(r), human=ui_token_ok(r)))


async def h_ecu_dtcs(r):
    return ok(await _s(r).ecu_dtcs(r.match_info["key"]))


async def h_mon_start(r):
    return ok(await _s(r).monitor_start(await body_json(r)))


async def h_mon_stop(r):
    return ok(await _s(r).monitor_stop())


async def h_mon_table(r):
    return ok(_s(r).monitor_table())


async def h_mon_clear(r):
    return ok(_s(r).monitor_clear())


async def h_send(r):
    return ok(await _s(r).send(await body_json(r), human=ui_token_ok(r)))


async def h_dbc(r):
    return ok(_s(r).dbc_list())


async def h_dbc_load(r):
    s = _s(r)
    if r.content_type.startswith("multipart/"):
        reader = await r.multipart()
        while True:
            part = await reader.next()
            if part is None:
                raise BadRequest(_t("Geen bestand ontvangen (veld 'file')."))
            if getattr(part, "name", None) == "file":
                data = bytearray()
                while True:
                    chunk = await part.read_chunk(256 * 1024)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > 20 * 1024 * 1024:
                        raise BadRequest(_t("Dit DBC-bestand is groter dan 20 MB."))
                return ok(await s.dbc_load(filename=part.filename or "eigen.dbc", data=bytes(data)))
    body = await body_json(r)
    return ok(await s.dbc_load(name=body.get("name")))


async def h_dbc_delete(r):
    return ok(_s(r).dbc_unload(r.match_info["name"]))


async def h_rec_start(r):
    return ok(await _s(r).record_start(await body_json(r)))


async def h_rec_stop(r):
    return ok(await _s(r).record_stop())


async def h_rec_mark(r):
    return ok(_s(r).record_mark(await body_json(r)))


async def h_recordings(r):
    return ok(await _s(r).recordings())


async def h_recording_get(r):
    p = _s(r).recording_file(r.match_info["name"])
    return web.FileResponse(p, headers={"Content-Disposition": f'attachment; filename="{p.name}"',
                                        "Cache-Control": "no-store"})


async def h_recording_delete(r):
    return ok(await _s(r).recording_delete(r.match_info["name"]))


async def h_kb_dtc(r):
    return ok(_s(r).kb_dtc(r.match_info["code"]))


async def h_kb_dtc_search(r):
    return ok(_s(r).kb_dtc_search(r.query.get("q", "")))


async def h_kb_pid(r):
    raw = r.match_info["pid"]
    try:
        pid = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
    except ValueError:
        raise BadRequest(_t("PID moet een getal zijn (bv. 12 of 0x0c).")) from None
    return ok(_s(r).kb_pid(pid))


async def h_kb_vin(r):
    return ok(_s(r).kb_vin(r.match_info["vin"]))


async def h_settings_get(r):
    return ok(_s(r).settings_json())


async def h_settings_put(r):
    return ok(_s(r).settings_update(await body_json(r)))


async def h_log(r):
    try:
        n = int(r.query.get("n", "200"))
    except ValueError:
        raise BadRequest(_t("n moet een getal zijn.")) from None
    return ok(_s(r).log_lines(n))


async def h_ws(r):
    return await r.app[HUB_KEY].handle(r)


# ---- v2: signals, drive -------------------------------------------------------------------------
async def h_signals(r):
    return ok(_s(r).signals_json())


async def h_watch_start(r):
    return ok(await _s(r).drive_watch_start())


async def h_watch_stop(r):
    return ok(await _s(r).drive_watch_stop())


async def h_car(r):
    from ..session import carinfo
    return ok(carinfo.knowledge(_s(r), r.app))


async def h_sgw(r):
    return ok(_s(r).sgw.status())


async def h_trips(r):
    return ok(await _s(r).trips_list())


async def h_trip_get(r):
    return ok(await _s(r).trip_get(r.match_info["id"]))


async def h_trip_delete(r):
    return ok(await _s(r).trip_delete(r.match_info["id"]))


async def h_trip_start(r):
    return ok(_s(r).trip_start())


async def h_trip_stop(r):
    return ok(_s(r).trip_stop())


async def h_perf(r):
    return ok(_s(r).perf_json())


async def h_perf_arm(r):
    return ok(await _s(r).perf_arm(await body_json(r)))


async def h_perf_disarm(r):
    return ok(await _s(r).perf_disarm())


async def h_battery(r):
    return ok(_s(r).battery_test_start())


async def h_keuring(r):
    return ok(await _s(r).keuring())


async def h_history(r):
    return ok(await _s(r).history())


async def h_report(r):
    return web.Response(text=await _s(r).report_html(), content_type="text/html",
                        headers={"Cache-Control": "no-store"})


# ---- v2: learning, coding ---------------------------------------------------------------------
async def h_learn_start(r):
    return ok(await _s(r).learn_start(await body_json(r)))


async def h_learn_mark(r):
    body = await body_json(r)
    return ok(_s(r).learn.mark(r.match_info["id"], body.get("phase")))


async def h_learn_finish(r):
    return ok(await _s(r).learn.finish_async(r.match_info["id"]))


async def h_learn_save(r):
    body = await body_json(r)
    return ok(_s(r).learn.save(r.match_info["id"], body.get("index"), body.get("name"), body.get("as"),
                               body.get("max_speed_kmh")))


async def h_learn_correlate(r):
    return ok(_s(r).learn_correlate_start(await body_json(r)))


async def h_learned(r):
    return ok(_s(r).learned_items())


async def h_learned_delete(r):
    return ok(_s(r).learned_delete(r.match_info["id"]))


async def h_learned_test(r):
    return ok(await _s(r).learned_test(r.match_info["id"], await body_json(r)))


async def h_learned_dbc(r):
    return web.Response(text=_s(r).learned.to_dbc(), content_type="text/plain",
                        headers={"Content-Disposition": 'attachment; filename="autocan-geleerd.dbc"'})


async def h_didscan(r):
    return ok(_s(r).didscan_start(r.match_info["key"], await body_json(r)))


async def h_dids(r):
    return ok(_s(r).didscan.results(r.match_info["key"]))


async def h_coding_catalog(r):
    return ok(_s(r).coding.catalog())


async def h_coding_read(r):
    body = await body_json(r)
    return ok(await _s(r).coding.read(body.get("ecu"), body.get("did")))


async def h_coding_backups(r):
    return ok({"items": _s(r).coding.backups()})


async def h_coding_backup_download(r):
    """One backup as a file: JSON (all details) or hex text, to keep outside the app. Read-only."""
    rec = _s(r).coding.backup_export(r.match_info["id"])
    fmt = r.query.get("format", "json")
    base = re.sub(r"[^A-Za-z0-9_.\-]+", "_", str(rec.get("id") or "backup"))[:100]
    if fmt == "hex":
        text = (f"# module {(rec.get('ecu') or {}).get('name') or 'onbekend'}, DID {rec.get('did_hex')}, {rec.get('length')} bytes, sha256 {rec.get('sha256')}\n"
                f"# {rec.get('restore_hint_nl')}\n{rec.get('hex')}\n")
        return web.Response(text=text, content_type="text/plain", charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{base}.hex.txt"', "Cache-Control": "no-store"})
    if fmt != "json":
        raise BadRequest(_t("Kies format=json of format=hex."))
    return web.Response(text=json.dumps(rec, ensure_ascii=False, indent=1), content_type="application/json", charset="utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{base}.json"', "Cache-Control": "no-store"})


async def h_coding_restore(r):
    return ok(await _s(r).coding_restore(r.match_info["id"], await body_json(r), agent=False))  # route is human-only (HUMAN_ONLY)


async def h_coding_plan(r):
    return ok(await _s(r).coding_plan(await body_json(r)))


async def h_coding_apply(r):
    return ok(await _s(r).coding_apply(await body_json(r)))


def critical_changes(body: dict) -> list[dict]:
    """The changes of a drive-critical coding plan: `changes` ([{index, value[, mask]}]) as is, or `value_hex` = the new bytes
    from position 0 on (the app's form). The manager checks every value again."""
    ch = body.get("changes")
    if isinstance(ch, list):
        return ch
    v = body.get("value_hex")
    if not isinstance(v, str):
        raise BadRequest(_t("Geef de nieuwe waarde (hex) of de wijzigingen."))
    v = "".join(v.split())
    if not v or len(v) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", v):
        raise BadRequest(_t("De waarde moet hex zijn met een even aantal tekens."))
    return [{"index": i, "value": b} for i, b in enumerate(bytes.fromhex(v))]


def _human_or_403(r) -> None:
    # second layer next to the _UI_ONLY fence: these handlers act as the human, so they check it themselves too
    if not ui_token_ok(r) or r.headers.get("Origin") is None:
        raise Blocked(_UI_ONLY_MSG)


async def h_coding_critical_plan(r):
    _human_or_403(r)
    body = await body_json(r)
    return ok(await _s(r).coding_critical_plan(body.get("ecu"), body.get("did"), critical_changes(body)))


async def h_coding_critical_apply(r):
    _human_or_403(r)
    return ok(await _s(r).coding_critical_apply(await body_json(r)))


async def h_coding_critical_restore(r):
    _human_or_403(r)
    return ok(await _s(r).coding_critical_restore(await body_json(r)))


async def h_coding_probe(r):
    return ok(await _s(r).coding_probe(await body_json(r)))


# ---- v2: scripts ----------------------------------------------------------------------------------
async def h_scripts(r):
    return ok(_s(r).scripts_list())


async def h_script_create(r):
    return ok(_s(r).script_create(await body_json(r)))


async def h_script_get(r):
    return ok(_s(r).script_get(r.match_info["id"]))


async def h_script_update(r):
    return ok(await _s(r).script_update(r.match_info["id"], await body_json(r)))


async def h_script_delete(r):
    return ok(await _s(r).script_delete(r.match_info["id"]))


async def h_script_enable(r):
    return ok(await _s(r).script_enable(r.match_info["id"]))


async def h_script_disable(r):
    return ok(await _s(r).script_disable(r.match_info["id"]))


async def h_script_dry(r):
    return ok(await _s(r).script_dry_run(r.match_info["id"], await body_json(r)))


async def h_script_estop(r):
    return ok(_s(r).script_estop())


async def h_script_release(r):
    return ok(await _s(r).script_estop_release(await body_json(r)))


async def h_script_log(r):
    return ok({"items": _s(r).scripts.log_entries(200)})


async def h_script_names(r):
    return ok(_s(r).scripts.names())


async def h_script_examples(r):
    return ok({"items": _s(r).scripts.examples()})


async def h_script_validate(r):
    body = await body_json(r)
    return ok(_s(r).scripts.validate(body.get("text")))


async def h_script_format(r):
    body = await body_json(r)
    return ok({"text": _s(r).scripts.format_text(body.get("text"))})


async def h_sim_press(r):
    return ok(_s(r).sim_press(await body_json(r)))


# ---- v3: LAN pairing -------------------------------------------------------------------------------
async def h_pair_get(r):
    lan = r.app[LAN_KEY]
    if is_loopback_peer(r.remote) or lan.authorized(r.cookies.get(COOKIE_NAME)):
        raise web.HTTPSeeOther("/")
    return web.Response(text=pair_page(), content_type="text/html", headers={"Cache-Control": "no-store"})


async def h_pair_post(r):
    lan = r.app[LAN_KEY]
    origin = r.headers.get("Origin")
    if origin is not None:
        from urllib.parse import urlsplit
        if urlsplit(origin).netloc.lower() != (r.host or "").lower():
            return web.Response(text=pair_page("Dit verzoek komt van een andere website."), status=403, content_type="text/html")
    if r.content_length is None or r.content_length > 2048:
        return web.Response(text=pair_page("Dit formulier is niet geldig."), status=400, content_type="text/html")
    form = await r.post()
    try:
        cookie = lan.pair(form.get("code"), r.remote or "?")
    except PairDenied as e:
        return web.Response(text=pair_page(str(e)), status=e.status, content_type="text/html",
                            headers={"Cache-Control": "no-store"})
    resp = web.HTTPSeeOther("/")
    resp.set_cookie(COOKIE_NAME, cookie, max_age=COOKIE_MAX_AGE, httponly=True, samesite="Strict", path="/")
    raise resp


async def h_lan_status(r):
    return ok(_with_pairing_code(r, {"lan": _s(r).lan_status() if _s(r).lan_status else {"enabled": False}})["lan"])


async def h_lan_forget(r):
    """Forget every paired phone (a lost phone). Only a human in the app itself."""
    lan = r.app.get(LAN_KEY)
    if not ui_token_ok(r):
        return jerr(403, "blocked", _UI_ONLY_MSG)
    if lan is None:
        return jerr(409, "not_connected", "AutoCAN draait niet in netwerkmodus.")
    lan.forget_all()
    return ok({"ok": True})


async def h_index(r):
    """index.html with this process's UI token in a <meta> tag (api.js sends it as X-AutoCAN-UI)."""
    try:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    except OSError:
        raise web.HTTPNotFound() from None
    # An agent's own request (Bearer token / MCP marker) never gets the human's token (docs/V3.md rule 8).
    token = "" if ("Authorization" in r.headers or CLIENT_HEADER in r.headers) else r.app.get(UI_TOKEN_KEY, "")
    tag = f'<meta name="autocan-ui-token" content="{token}">'
    html = html.replace("<head>", "<head>\n  " + tag, 1) if "<head>" in html else tag + html
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


async def h_api_404(_r):
    return jerr(404, "bad_request", _t("Niet gevonden."))


@web.middleware
async def static_cache_mw(request: web.Request, handler):
    resp = await handler(request)
    if not request.path.startswith("/api/") and isinstance(resp, web.StreamResponse):
        p = request.path
        if p == "/" or p.endswith(".html"):
            resp.headers["Cache-Control"] = "no-cache"
        elif "Cache-Control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-cache"   # revalidate (ETag/Last-Modified): app updates show at once
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


def make_app(session: Session | None = None, host: str = "127.0.0.1", port: int | None = None, *, lan: bool = False,
             lan_names: tuple[str, ...] = (), announce_code=None) -> web.Application:
    app = web.Application(middlewares=[lang_mw, guard_mw, error_mw, static_cache_mw], client_max_size=MAX_BODY)
    own = session is None
    sess = session or Session()
    app[SESSION_KEY] = sess
    app[OWN_KEY] = own
    app[UI_TOKEN_KEY] = secrets.token_urlsafe(24)
    hub = Hub(sess)
    app[HUB_KEY] = hub
    if host in ("127.0.0.1", "localhost", "::1") and not lan:
        app[HOSTS_KEY] = frozenset(LOOPBACK | {"autocan.localhost"})
    elif lan:
        access = LanAccess(sess.home / "lan_devices.json", port, names=lan_names, on_change=sess.mark_state, announce=announce_code)
        app[LAN_KEY] = access
        app[HOSTS_KEY] = frozenset(LOOPBACK | {"autocan.localhost"})
        sess.lan_status = access.status
        hub.with_pairing_code = lambda data: {**data, "lan": {**data["lan"], "code": access.code_shown}}
        hub.sees_pairing_code = lambda req: (is_loopback_peer(req.remote) and req.headers.get("Origin") is not None
                                             and "Authorization" not in req.headers and CLIENT_HEADER not in req.headers)

    a = app.router
    a.add_get("/api/state", h_state)
    a.add_get("/api/discover", h_discover)
    a.add_get("/api/car", h_car)
    a.add_post("/api/connect", h_connect)
    a.add_post("/api/disconnect", h_disconnect)
    a.add_post("/api/scan", h_scan)
    a.add_get("/api/vehicle", h_vehicle)
    a.add_get("/api/jobs/{id}", h_job)
    a.add_post("/api/jobs/{id}/cancel", h_job_cancel)
    a.add_get("/api/dtc", h_dtc)
    a.add_post("/api/dtc/read", h_dtc_read)
    a.add_post("/api/dtc/clear", h_dtc_clear)
    a.add_get("/api/freeze", h_freeze)
    a.add_get("/api/pids", h_pids)
    a.add_post("/api/live", h_live_start)
    a.add_delete("/api/live", h_live_stop)
    a.add_post("/api/ecus/scan", h_ecus_scan)
    a.add_post("/api/uds", h_uds)
    a.add_post("/api/ecus/{key}/dtcs", h_ecu_dtcs)
    a.add_post("/api/monitor/start", h_mon_start)
    a.add_post("/api/monitor/stop", h_mon_stop)
    a.add_get("/api/monitor/table", h_mon_table)
    a.add_post("/api/monitor/clear", h_mon_clear)
    a.add_post("/api/send", h_send)
    a.add_get("/api/dbc", h_dbc)
    a.add_post("/api/dbc/load", h_dbc_load)
    a.add_delete("/api/dbc/{name}", h_dbc_delete)
    a.add_post("/api/record/start", h_rec_start)
    a.add_post("/api/record/stop", h_rec_stop)
    a.add_post("/api/record/mark", h_rec_mark)
    a.add_get("/api/recordings", h_recordings)
    a.add_get("/api/recordings/{name}", h_recording_get)
    a.add_delete("/api/recordings/{name}", h_recording_delete)
    a.add_get("/api/kb/dtc", h_kb_dtc_search)
    a.add_get("/api/kb/dtc/{code}", h_kb_dtc)
    a.add_get("/api/kb/pid/{pid}", h_kb_pid)
    a.add_get("/api/kb/vin/{vin}", h_kb_vin)
    a.add_get("/api/settings", h_settings_get)
    a.add_put("/api/settings", h_settings_put)
    a.add_get("/api/log", h_log)
    a.add_get("/api/ws", h_ws)
    from ..script.routes import add_routes as add_script_library_routes
    add_script_library_routes(app, sess)     # before GET /api/scripts/{id}: "library" and "export.zip" are not script ids
    # v2 (docs/V2.md): literal paths before their {id} siblings
    a.add_get("/api/signals", h_signals)
    a.add_post("/api/drive/watch", h_watch_start)
    a.add_delete("/api/drive/watch", h_watch_stop)
    a.add_get("/api/sgw", h_sgw)
    a.add_get("/api/trips", h_trips)
    a.add_get("/api/trips/{id}", h_trip_get)
    a.add_delete("/api/trips/{id}", h_trip_delete)
    a.add_post("/api/trip/start", h_trip_start)
    a.add_post("/api/trip/stop", h_trip_stop)
    a.add_get("/api/perf", h_perf)
    a.add_post("/api/perf/arm", h_perf_arm)
    a.add_delete("/api/perf/arm", h_perf_disarm)
    a.add_post("/api/battery/test", h_battery)
    a.add_get("/api/keuring", h_keuring)
    a.add_get("/api/history", h_history)
    a.add_get("/api/report", h_report)
    a.add_post("/api/learn/start", h_learn_start)
    a.add_post("/api/learn/correlate", h_learn_correlate)
    a.add_post("/api/learn/{id}/mark", h_learn_mark)
    a.add_post("/api/learn/{id}/finish", h_learn_finish)
    a.add_post("/api/learn/{id}/save", h_learn_save)
    a.add_get("/api/learned", h_learned)
    a.add_get("/api/learned.dbc", h_learned_dbc)
    a.add_delete("/api/learned/{id}", h_learned_delete)
    a.add_post("/api/learned/{id}/test", h_learned_test)
    a.add_post("/api/ecus/{key}/didscan", h_didscan)
    a.add_get("/api/ecus/{key}/dids", h_dids)
    a.add_get("/api/coding/catalog", h_coding_catalog)
    a.add_post("/api/coding/read", h_coding_read)
    a.add_get("/api/coding/backups", h_coding_backups)
    a.add_get("/api/coding/backups/{id}/download", h_coding_backup_download)
    a.add_post("/api/coding/backups/{id}/restore", h_coding_restore)
    a.add_post("/api/coding/plan", h_coding_plan)
    a.add_post("/api/coding/apply", h_coding_apply)
    a.add_post("/api/coding/critical/plan", h_coding_critical_plan)      # v7, human only (fence + handler)
    a.add_post("/api/coding/critical/apply", h_coding_critical_apply)
    a.add_post("/api/coding/critical/restore", h_coding_critical_restore)
    a.add_post("/api/coding/probe", h_coding_probe)            # schrijfrecht-proef: same bytes back, human only
    a.add_post("/api/scripts/estop", h_script_estop)
    a.add_post("/api/scripts/estop/release", h_script_release)
    a.add_get("/api/scripts/log", h_script_log)
    a.add_get("/api/scripts/names", h_script_names)
    a.add_get("/api/scripts/examples", h_script_examples)
    a.add_post("/api/scripts/validate", h_script_validate)
    a.add_post("/api/scripts/format", h_script_format)
    a.add_get("/api/scripts", h_scripts)
    a.add_post("/api/scripts", h_script_create)
    a.add_get("/api/scripts/{id}", h_script_get)
    a.add_put("/api/scripts/{id}", h_script_update)
    a.add_delete("/api/scripts/{id}", h_script_delete)
    a.add_post("/api/scripts/{id}/enable", h_script_enable)
    a.add_post("/api/scripts/{id}/disable", h_script_disable)
    a.add_post("/api/scripts/{id}/dry-run", h_script_dry)
    a.add_post("/api/sim/press", h_sim_press)
    a.add_get("/api/lan", h_lan_status)
    a.add_delete("/api/lan/devices", h_lan_forget)
    if lan:
        a.add_get("/pair", h_pair_get)
        a.add_post("/pair", h_pair_post)
    # v3 modules (docs/V3.md): each owns its routes. Lazy imports: these packages use this module's helpers.
    from ..agent.routes import add_routes as add_agent_routes
    from ..decode.routes import add_routes as add_decode_routes
    from ..extras.routes import add_routes as add_extras_routes
    from ..functions.routes import add_routes as add_function_routes
    from ..kb.routes import add_routes as add_kb_routes
    from ..tune.routes import add_routes as add_tune_routes
    from ..vehicles.routes import add_routes as add_vehicle_routes
    add_agent_routes(app, sess, service=sess.agent)
    sess.vehicles = add_vehicle_routes(app, sess)
    add_decode_routes(app, sess)
    add_function_routes(app, sess)
    add_extras_routes(app, sess)
    add_kb_routes(app, sess)
    tune_mgr = add_tune_routes(app, sess)    # v4 (docs/V4.md)
    from ..tune.pro.wiring import add_pro_routes
    add_pro_routes(app, sess, tune_mgr)      # v5 pro areas (docs/V5.md); each route checks the human itself as well
    try:
        from ..service.wiring import add_v6_routes
        add_v6_routes(app, sess)             # v6 werkplaatstablet (docs/V6.md); each H route checks the human itself as well
    except Exception:  # noqa: BLE001 - v6 failing must not take the rest of the app down; its screens show the 404
        log.exception("v6 (werkplaatstablet) kon niet starten")
    _add_v8_routes(app, sess, tune_mgr)
    a.add_route("*", "/api/{tail:.*}", h_api_404)
    a.add_get("/", h_index)
    a.add_get("/index.html", h_index)
    if WEB_DIR.is_dir():
        a.add_static("/", WEB_DIR, show_index=False, follow_symlinks=False)
    else:
        log.error("UI-map ontbreekt: %s", WEB_DIR)

    async def on_startup(app_: web.Application) -> None:
        await app_[SESSION_KEY].start()

    async def on_shutdown(app_: web.Application) -> None:
        await app_[HUB_KEY].close_all()

    async def on_cleanup(app_: web.Application) -> None:
        await app_[SESSION_KEY].shutdown()

    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)
    return app
