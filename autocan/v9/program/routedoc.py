"""What the HTTP door offers, read from the program itself: the routes that are registered, the fields their handlers read, and who may use
them. agent/openapi.py and docs/API-ROUTES.md are made from it, so neither can promise a route that is not there.

    python -m autocan.v9.program.routedoc > docs/API-ROUTES.md        # after adding a route; tests/v9_program/test_api_docs.py compares
"""
from __future__ import annotations

import ast
import inspect
import re
import sys
import textwrap
from typing import Any

# The start of an address -> what that part is about. The longest match counts. A new part needs a line here (the test says so).
AREAS = {
    "/api/state": "everything the screens need at once: connection, settings, counters",
    "/api/discover": "adapters found on this computer and network", "/api/car": "what kind of car this is",
    "/api/connect": "connect to an adapter", "/api/disconnect": "let the adapter go", "/api/scan": "read the car (a job)",
    "/api/vehicle": "the last scan, and the signals of the make", "/api/jobs": "running and finished jobs",
    "/api/dtc": "fault codes: list, explanation, read again, clear", "/api/freeze": "the values stored with a fault code",
    "/api/pids": "standard values this car supports", "/api/live": "which values are read continuously", "/api/ecus": "control modules",
    "/api/uds": "one read request to a module", "/api/monitor": "the CAN monitor", "/api/send": "send one CAN frame (only when sending is allowed)",
    "/api/dbc": "signal files", "/api/record": "start and stop a recording", "/api/recordings": "recordings on disk", "/api/kb": "knowledge base",
    "/api/settings": "settings", "/api/log": "the log on the screen and bookmarks", "/api/ws": "live events (WebSocket)",
    "/api/scripts": "scripts: text, check, library, packs, log", "/api/signals": "every current value", "/api/drive": "values while driving",
    "/api/sgw": "security gateway", "/api/trips": "trips", "/api/trip-compare": "compare two trips", "/api/trip": "start and stop a trip",
    "/api/perf": "acceleration runs", "/api/battery": "12 volt battery test", "/api/keuring": "readiness for the periodic inspection",
    "/api/history": "earlier scans", "/api/report": "report of the last scan", "/api/learned": "learned buttons", "/api/learn": "learn a button from the traffic",
    "/api/coding": "read and change settings of modules, with backups", "/api/sim": "press a switch of the simulated car", "/api/lan": "paired devices",
    "/api/agent": "access for programs and AI agents", "/api/openapi.json": "this description as OpenAPI 3.1", "/api/custom-pids": "own values",
    "/api/packs": "car packs", "/api/attribution": "sources and licences", "/api/decode": "find out what unknown messages mean",
    "/api/functions": "functions of the car and recipes", "/api/doctor": "check the adapter", "/api/garage": "cars", "/api/maintenance": "maintenance",
    "/api/export": "take data along", "/api/logs": "convert log files", "/api/integrations": "MQTT, web address, InfluxDB", "/api/gps": "position",
    "/api/laps": "lap times", "/api/lap-compare": "compare laps", "/api/dyno": "power estimate", "/api/alerts": "warnings while driving",
    "/api/mode06": "self-tests of the engine", "/api/purchase-check": "check before buying a car", "/api/rates": "how often each value is read",
    "/api/motec": "export for track software", "/api/tune": "tables of the engine computer: files, limits, proposals, writing",
    "/api/tune/logs": "logs for tuning", "/api/tune/sessions": "workbook of a tuning goal", "/api/tune/requests": "what an agent asks the human",
    "/api/tune/flash": "writing an engine computer", "/api/tune/pro": "editor, map search, dyno, first test, own read-out",
    "/api/tune/formats": "calibration files of other formats", "/api/tune/checksums": "checksums of an image", "/api/tune/workshop": "workshop: customers, cars, jobs",
    "/api/v6/status": "workshop tablet: state", "/api/v6/topology": "which modules are on which bus", "/api/v6/modules": "one module: identity, codes, values",
    "/api/v6/recipes": "service functions and tests", "/api/v6/runs": "running a service function", "/api/v6/udslog": "every diagnostic message",
    "/api/v6/requests": "service functions an agent asks for", "/api/v6/learn": "compare two read-outs", "/api/v6/replace": "replacing a module",
    "/api/v6/reports": "before and after reports", "/api/v6/report": "before and after reports", "/api/v6/displays": "own displays", "/api/v6/share": "share a recipe",
    "/api/v7/owner": "own methods and keys", "/api/v7/community": "what worked on other cars", "/api/v7/odocheck": "mileage check", "/api/v7/tpms": "tyre pressure",
    "/api/v8/can": "CAN workbench: stream, filters, sending, playback, signals", "/api/v8/analyse": "charts, compare, ISO-TP and recordings",
    "/api/v8/tabletools": "table editor tools: bytes, comparing, axes, files", "/api/v8/flashtools": "flash file, rehearsal, checks",
    "/api/v8/obdx": "OBD over other protocols: network, trucks, older cars", "/api/v8/scripttools": "script language: names, format, debug, tests",
    "/api/v9/giulia": "one round through an Alfa Romeo Giulia", "/api/v9/networks": "how many networks the car and adapter offer",
    "/api/v9/buses": "bus analysis, trucks, CANopen, measuring", "/api/v9/files": "recordings and signal files of other programs",
    "/api/v9/knowledge": "knowledge of the make, lamps, symptoms, repair", "/api/v9/garage": "work orders, invoices, costs, tyres (all methods: the human)",
    "/api/v9/health": "engine, battery and filter checks", "/api/v9/program": "backup, log, connecting at start, plug-ins, messages, languages",
}
_QUERY = re.compile(r"""(?:\bquery|\bq)(?:\.get\(|\[)["'](\w+)["']|_q\w*\(\w+, ["'](\w+)["']""")
_MAYBE = re.compile(r"\bis_human\(|ui_token_ok\(|\n {8,}need_human\(")          # the answer depends on who asks
_BODY = re.compile(r"""(?:\b(?:b|body|d|data|req)|body_json\(\w+\)\))(?:\.get\(|\[)["'](\w+)["']""")


def area_of(path: str) -> str | None:
    """The start of the address in AREAS, or None."""
    hits = [a for a in AREAS if path == a or path.startswith((a + "/", a + "."))]
    return max(hits, key=len) if hits else None


def _source(handler: Any) -> str:
    try:
        return inspect.getsource(handler)
    except (OSError, TypeError):          # the packaged program has no source: the fields are then simply not listed
        return ""


def _asks_human(src: str) -> bool:
    """Does the handler ask for the human whatever is sent? (A check behind an `if` is about one option, not about the route.)"""
    try:
        fn = ast.parse(textwrap.dedent(src)).body[0]
    except (SyntaxError, IndexError):
        return False
    calls = [s.value for s in getattr(fn, "body", []) if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)]
    return any("human" in (getattr(c.func, "id", "") or getattr(c.func, "attr", "")) for c in calls)


def _human(method: str, path: str, src: str) -> bool:
    """Only the human in the app (the fences of guard_mw, or the handler that asks it itself)."""
    from ...server import app as A
    if _asks_human(src) or A._UI_ONLY_V7.match(path) or A._UI_ONLY_WORKSHOP.match(path) or A._UI_ONLY_V9.match(path):
        return True
    if method == "GET":
        return False
    return any(rx.match(path) for rx in (A._UI_ONLY_V6, A._UI_ONLY_PRO_WRITE, A._UI_ONLY_V8, A._UI_ONLY_AGENT, A._SENSITIVE_SETTINGS)) \
        or (method == "POST" and bool(A._UI_ONLY.match(path)))


def routes(app: Any) -> list[dict]:
    """[{method, path, area, about, doc, query, body, human}] of every address under /api/, in order of area and path."""
    out = []
    for res in app.router.resources():
        path = res.canonical
        if not path.startswith("/api/") or path == "/api/{tail}":
            continue
        for r in res:
            if r.method in ("HEAD", "*"):
                continue
            src = _source(r.handler)
            area = area_of(path)
            out.append({"method": r.method, "path": path, "area": area, "about": AREAS.get(area or "", ""),
                        "doc": " ".join((inspect.getdoc(r.handler) or "").split("\n\n")[0].split()),
                        "query": list(dict.fromkeys(a or b for a, b in _QUERY.findall(src))),
                        "body": list(dict.fromkeys(_BODY.findall(src))) if r.method != "GET" else [], "human": _human(r.method, path, src), "maybe": bool(_MAYBE.search(src))})
    order = {"GET": 0, "POST": 1, "PUT": 2, "DELETE": 3}
    return sorted(out, key=lambda x: (x["area"] or x["path"], x["path"], order.get(x["method"], 9)))


HEAD = """# Every address of AutoCAN

Made from the program itself by `python -m autocan.v9.program.routedoc`; do not edit by hand. Shapes and rules of the main routes are in
[API.md](API.md). The same read routes are in the running program as OpenAPI 3.1: `GET /api/openapi.json`.

- **Query** and **Body** are the names the code reads. A name that is not used any more disappears by itself.
- **H** = only the human in the app: the request needs the token of the page and its Origin. Programs and agents get 403. They use
  `POST /api/agent/call` with a token from the Agents screen instead ([example](examples/README.md)).
- **h** = the handler looks who asks: something in it, or all of it, is only for the human.
- Everything listens on this computer only, unless you start with `--lan`; then every device pairs first.
"""


def markdown(app: Any) -> str:
    lines, area = [HEAD], object()
    for r in routes(app):
        if r["area"] != area:
            area = r["area"]
            lines += ["", f"## `{area}`", "", f"{(r['about'] or '?')[0].upper()}{r['about'][1:]}.", "", "| | Path | Query | Body | |", "|---|---|---|---|---|"]
        text = lambda names: ", ".join(f"`{n}`" for n in names)
        lines.append(f"| {r['method']} | `{r['path']}` | {text(r['query'])} | {text(r['body'])} | {'H' if r['human'] else 'h' if r['maybe'] else ''} |")
    return "\n".join(lines).replace("\n\n\n", "\n\n") + "\n"


if __name__ == "__main__":
    import os
    import tempfile

    from ...server.app import make_app
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["AUTOCAN_HOME"] = tmp
        sys.stdout.write(markdown(make_app()))
