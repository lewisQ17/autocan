"""Helpers shared by the SERVER and E2E tests (imported by module name; tests use rootdir/prepend import)."""
from __future__ import annotations

import asyncio
import json
import time

from autocan.server.app import SESSION_KEY


def sess(client):
    return client.server.app[SESSION_KEY]


async def wait_job(client, job_id: str, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = await client.get(f"/api/jobs/{job_id}")
        assert r.status == 200
        job = await r.json()
        if job["state"] != "running":
            return job
        await asyncio.sleep(0.1)
    raise AssertionError("job did not finish in time")


async def ws_collect(ws, types: set[str], until, timeout: float = 10.0) -> list[dict]:
    """Collect WS messages of the given types until `until(msgs)` is true."""
    out: list[dict] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = await ws.receive(timeout=max(0.05, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            break
        if msg.type.name != "TEXT":
            break
        o = json.loads(msg.data)
        if o.get("type") in types:
            out.append(o)
            if until(out):
                return out
    return out


async def connect_sim(client, **opts) -> dict:
    r = await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                                "options": opts})
    assert r.status == 200, await r.text()
    st = await r.json()
    assert st["conn"]["state"] == "connected"
    return st


def ui_headers(client) -> dict:
    """What the browser UI sends: the per-process UI token and our own Origin (needed for human-only routes)."""
    from autocan.server.app import UI_TOKEN_KEY
    return {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("/")).rstrip("/")}


def parked(client, speed: float = 0.0) -> None:
    """A fresh, trusted speed on the signal bus (the guard decides raw sends and DTC clearing on it)."""
    sess(client).bus.publish("speed", speed, "km/u", "obd", "Snelheid")
