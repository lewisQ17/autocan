"""Makes autocan/web/mock_v8_data.json: what the real program answers on the simulated car, for the screens of v8 and v9 in the demo (?mock=1).

    PYTHONPATH=. python -m tests.v9_program.make_mock          # writes the file; test_demo.py says which address is missing
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "autocan/web/mock_v8_data.json"
MAX = 60_000
SCRIPT = 'script "Proef"\nbij knop "Markeer"\n  log "gedrukt"\nelke 1s\n  schrijf "metingen" snelheid, toerental\ntest "Motor loopt"\n  verwacht toerental > 500 binnen 5s\n'
AXIS = {"name": "Toerental", "unit": "rpm", "address": "0x80", "count": 4, "dtype": "u16", "scale": "X"}
DEF = {"format": "autocan-caldef", "version": 1, "name": "Voorbeeld", "image_size": 4096, "tables": [
    {"name": "Brandstof hoofd", "address": "0x100", "rows": 3, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "mg", "category": "brandstof",
     "x_axis": AXIS, "y_axis": {"name": "Belasting", "unit": "%", "values": [20, 40, 60]}}]}


def calibration(delta: int = 0) -> bytes:
    b = bytearray((i * 7 + 3) % 251 for i in range(4096))
    for at, values in ((0x80, (1000, 2000, 3000, 4000)), (0x100, [500 + 20 * i + delta for i in range(12)])):
        for i, v in enumerate(values):
            b[at + 2 * i:at + 2 * i + 2] = v.to_bytes(2, "big")
    return bytes(b)


async def collect() -> dict:
    import aiohttp
    from aiohttp.test_utils import TestClient, TestServer

    from autocan.server.app import UI_TOKEN_KEY, make_app
    from autocan.v9.program.routedoc import routes

    got: dict[str, object] = {}
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        head = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("")).rstrip("/")}

        async def ask(method, path, body=None, data=None, keep=None):
            r = await c.request(method, path, json=body, data=data, headers=head)
            raw = await r.read()
            ok = r.status == 200 and r.content_type == "application/json"
            if ok and keep is not None and len(raw) <= MAX:
                got[f"{method} {keep}"] = json.loads(raw)
            elif keep is not None:
                print("niet bewaard:", method, path, r.status, len(raw), raw[:120].decode("utf-8", "replace"), file=sys.stderr)
            return json.loads(raw) if ok else None

        def upload(raw, name, **fields):
            f = aiohttp.FormData(fields)
            f.add_field("file", raw, filename=name, content_type="application/octet-stream")
            return f

        await ask("POST", "/api/connect", {"kind": "simulator", "transport": "virtual", "address": "giulia", "options": {"alles": True, "v3": True}})
        await ask("POST", "/api/monitor/start", {})
        await ask("POST", "/api/record/start", {"note": "Voorbeeld"})
        await asyncio.sleep(3)
        await ask("POST", "/api/record/stop", {})
        rec = (await ask("GET", "/api/recordings"))["items"][0]["name"]
        A, R = "/api/v8/analyse", f"/api/v8/analyse/rec/{quote(rec)}"
        await ask("POST", "/api/dbc/load", {"name": "fca_giorgio"})
        for _ in range(100):
            if (await ask("POST", f"{A}/open", {"name": rec}) or {}).get("state") == "ready":
                break
            await asyncio.sleep(0.1)
        await ask("POST", f"{A}/open", {"name": rec}, keep=f"{A}/open")
        await ask("GET", f"{A}/open?name={quote(rec)}", keep=f"{A}/open")
        table = await ask("GET", f"{R}/table?offset=0", keep=f"{A}/rec/*/table")
        await ask("GET", f"{R}/at?t=1&offset=0", keep=f"{A}/rec/*/at")
        row = next((x for x in table["rows"] if x.get("signals")), table["rows"][0])
        sig = await ask("GET", f"{R}/signals?id={row['id']}&x={int(bool(row.get('x')))}", keep=f"{A}/rec/*/signals")
        await ask("GET", f"{R}/talks", keep=f"{A}/rec/*/talks")
        if sig and sig["signals"]:
            s = sig["signals"][0]
            await ask("POST", f"{R}/series", {"specs": [{"bus": row["bus"], "id": row["id"], "x": bool(row.get("x")), "db": s.get("db"), "signal": s.get("name")}], "points": 200},
                      keep=f"{A}/rec/*/series")
        await ask("GET", f"{A}/dbc?name=fca_giorgio", keep=f"{A}/dbc")
        C = "/api/v8/can"
        msg = (await ask("GET", f"{C}/dbc/messages", keep=f"{C}/dbc/messages"))["messages"][0]
        await ask("GET", f"{C}/dbc/message?db={quote(msg['db'])}&name={quote(msg['name'])}", keep=f"{C}/dbc/message")
        await ask("GET", f"{C}/row?bus={row['bus']}&id={row['id']}&x={int(bool(row.get('x')))}", keep=f"{C}/row")
        await ask("GET", f"{C}/stream?limit=60", keep=f"{C}/stream")

        T = "/api/v8/tabletools"
        ids = [(await ask("POST", "/api/tune/images", data=upload(calibration(d), f"voorbeeld{d}.bin", label=f"Voorbeeld {d}")) or {}).get("id") for d in (0, 30)]
        for part, extra in (("hex", "&length=256"), ("hex/overview", ""), ("hex/next", "&after=0")):
            await ask("GET", f"{T}/{part}?image={ids[0]}&other={ids[1]}{extra}", keep=f"{T}/{part}")
        d = (await ask("POST", "/api/tune/defs", data=upload(json.dumps(DEF).encode(), "voorbeeld.json")) or {}).get("id")
        await ask("GET", f"{T}/defs/{d}", keep=f"{T}/defs/*")
        await ask("GET", f"{T}/match?image={ids[0]}", keep=f"{T}/match")
        await ask("GET", f"{T}/switches?image={ids[0]}&def={d}", keep=f"{T}/switches")

        S = "/api/v8/scripttools"
        sid = (await ask("POST", "/api/scripts", {"text": SCRIPT}) or {}).get("id")
        await ask("POST", f"/api/scripts/{sid}/enable", {"enabled": True})
        await ask("POST", f"{S}/scripts/{sid}/test", {"name": "Motor loopt"})
        await asyncio.sleep(1.5)
        for part in ("files", "test", "values"):
            await ask("GET", f"{S}/scripts/{sid}/{part}", keep=f"{S}/scripts/*/{part}")

        for r in routes(c.server.app):
            p = r["path"]
            if r["method"] == "GET" and re.match(r"/api/v[89]/", p) and "{" not in p and f"GET {p}" not in got:
                x = await c.get(p, headers=head)
                if x.status == 200 and x.content_type == "application/json":
                    raw = await x.read()
                    if len(raw) <= MAX:
                        got[f"GET {p}"] = json.loads(raw)
    got["GET /api/v9/garage/tyres"]["car_name"] = "Giulia"          # the real answer is a Dutch sentence part, the example has no language
    return got


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(AUTOCAN_HOME=tmp, AUTOCAN_DEV="1")
        got = asyncio.run(collect())
    OUT.write_text(json.dumps({"about": "Answers of the real program on the simulated car; no real car. Made by tests/v9_program/make_mock.py.", "answers": got},
                              ensure_ascii=False, separators=(",", ":"), sort_keys=True).replace(tmp, "/demo") + "\n", "utf-8")
    print(len(got), "antwoorden,", OUT.stat().st_size, "bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
