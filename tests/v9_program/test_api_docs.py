"""Every address of the program is documented, the OpenAPI file lists every read route, and the example client really works."""
import asyncio
import json
import os
import re
import sys
from pathlib import Path

from autocan.v9.program.routedoc import AREAS, markdown, routes

ROOT = Path(__file__).resolve().parents[2]


async def test_every_address_is_in_the_docs(app):
    rows = routes(app.c.server.app)
    assert len(rows) > 700 and {r["path"] for r in rows if not r["area"]} == set(), "describe the new part in AREAS (routedoc.py)"
    text = (ROOT / "docs/API-ROUTES.md").read_text("utf-8")
    have = set(re.findall(r"^\| (\w+) \| `([^`]+)`", text, re.M))
    missing = {(r["method"], r["path"]) for r in rows} - have
    assert not missing, f"run: python -m autocan.v9.program.routedoc > docs/API-ROUTES.md ({sorted(missing)[:5]})"
    assert not have - {(r["method"], r["path"]) for r in rows}, "documented but gone"
    assert set(AREAS) >= {r["area"] for r in rows} and "API-ROUTES.md" in (ROOT / "docs/API.md").read_text("utf-8")
    assert markdown(app.c.server.app).startswith("# Every address")


async def test_human_marks_are_what_the_server_does(app):
    """Without the token of the page every H route refuses, whatever is sent; another refusal is at least marked h."""
    rows = routes(app.c.server.app)
    assert sum(r["human"] for r in rows) > 200
    wrong = []
    for r in rows:
        if r["path"] in ("/api/ws", "/api/discover") or r["path"].endswith("estop"):      # a pressed stop refuses others for its own reason
            continue
        resp = await app.c.request(r["method"], re.sub(r"\{[^}]*\}", "1", r["path"]), json={} if r["method"] != "GET" else None)
        if (resp.status != 403) if r["human"] else (resp.status == 403 and not r["maybe"]):
            wrong.append((r["method"], r["path"], resp.status))
    assert not wrong


async def test_openapi_has_every_read_route(app):
    doc = await app("GET", "/api/openapi.json")
    reads = {r["path"] for r in routes(app.c.server.app) if r["method"] == "GET"} - {"/api/ws"}
    assert reads <= set(doc["paths"])
    row = doc["paths"]["/api/v8/can/row"]["get"]
    assert {"bus", "id"} <= {p["name"] for p in row["parameters"]}
    assert doc["paths"]["/api/v9/garage/costs"]["get"]["x-ui-only"] is True
    assert [p["name"] for p in doc["paths"]["/api/trips/{id}"]["get"]["parameters"] if p["in"] == "path"] == ["id"]


async def test_the_example_client_reads_with_a_token(app):
    await app("PUT", "/api/agent/level", {"level": 1})
    token = (await app("POST", "/api/agent/tokens", {"name": "voorbeeld"}))["token"]
    env = {**os.environ, "AUTOCAN_AGENT_TOKEN": token, "AUTOCAN_URL": str(app.c.make_url("")).rstrip("/")}

    async def run(*args):
        p = await asyncio.create_subprocess_exec(sys.executable, str(ROOT / "docs/examples/autocan_client.py"), *args, env=env,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), 30)
        return p.returncode, out.decode(), err.decode()
    rc, out, _ = await run()
    assert rc == 0 and "yes get_state" in out and "no  start_scan" in out
    rc, out, _ = await run("get_state")
    assert rc == 0 and "conn" in json.dumps(json.loads(out))
    rc, _, err = await run("bestaat_niet")
    assert rc == 1 and err.strip()
