"""Shared by the flashtools tests: the app over HTTP with the simulated engine computer. Nothing here ever touches a real car."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import aiohttp

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY
from autocan.sim.tune_ecu import SIM_IDENT

SERIAL = SIM_IDENT[0xF18C]
V8 = "/api/v8/flashtools"
NODE = shutil.which("node")
WEB = Path(__file__).resolve().parents[2] / "autocan" / "web" / "js"


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


async def j(resp, status=200):
    body = await resp.text()
    assert resp.status == status, (resp.status, body[:800])
    return json.loads(body)


async def get(c, path, status=200):
    return await j(await c.get(path, headers=ui(c)), status)


async def post(c, path, body=None, status=200):
    return await j(await c.post(path, json=body or {}, headers=ui(c)), status)


async def upload(c, data: bytes, name: str, status=200):
    f = aiohttp.FormData()
    f.add_field("file", data, filename=name, content_type="application/octet-stream")
    return await j(await c.post(f"{V8}/image", data=f, headers=ui(c)), status)


async def connect(c, **opts):
    """Connected, writing allowed, and a measured charging voltage (the parked simulator has no charger: 12.4 V)."""
    await j(await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                               "options": {"tune_ecu": True, "parked": True, "broadcast": False, **opts}}))
    sess = c.server.app[SESSION_KEY]
    sess._battery_v = lambda: 13.6
    await j(await c.put("/api/settings", json={"allow_write": True}, headers=ui(c)))
    return next(e for e in sess.conn.adapter.car.ecus if e.key == "TUNE")


async def wait(c, path, pick, timeout=40.0):
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        st = pick(await get(c, path))
        if st["state"] != "running":
            return st
        await asyncio.sleep(0.05)
    raise AssertionError("time-out")


async def backup(c):
    await post(c, f"{V8}/backups", {"charger_connected": True})
    st = await wait(c, f"{V8}/status", lambda s: s["backup_job"])
    assert st["state"] == "done", st
    return st


async def flash(c, body, timeout=40.0):
    await post(c, "/api/tune/flash/start", body)
    return await wait(c, "/api/tune/flash/status", lambda s: s, timeout)


def start_blockers(args: dict) -> list[str]:
    """The screen's own rule for the start button (pure.js), run in node on what the server answered."""
    code = (f"globalThis.localStorage={{getItem:()=>null,setItem(){{}},removeItem(){{}}}};const m=await import({json.dumps((WEB / 'screens/tune/pure.js').as_uri())});"
            f"console.log(JSON.stringify(m.startBlockers({json.dumps(args)})));")
    r = subprocess.run([NODE, "--no-warnings", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout.strip().splitlines()[-1])


GETS = ("/api/tune/status", "/api/tune/images", "/api/tune/defs", "/api/tune/flash/status", f"{V8}/status", f"{V8}/backups", f"{V8}/logs",
        f"{V8}/configs")


async def record(c) -> dict:
    """What the server answers right now to everything the write screen asks for."""
    return {f"GET {p}": await get(c, p) for p in GETS}


async def render(answers: dict, steps: list) -> dict:
    """The write screen in node (render.mjs) on those answers, with a few clicks. {"out": [{text, buttons}], "problems", "calls"}"""
    p = await asyncio.create_subprocess_exec(NODE, "--no-warnings", str(Path(__file__).with_name("render.mjs")), stdin=asyncio.subprocess.PIPE,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await asyncio.wait_for(p.communicate(json.dumps({"answers": answers, "steps": steps}).encode()), 30)
    assert p.returncode == 0, err.decode()[-2000:]
    res = json.loads(out.decode().strip().splitlines()[-1])
    assert res["problems"] == [], res["problems"]
    return res
