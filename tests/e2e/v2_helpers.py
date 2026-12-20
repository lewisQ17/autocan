"""Helpers for the v2 end-to-end tests. The simulator's DriveCycle is steered through its private phase table; only tests do that."""
from __future__ import annotations

import asyncio
import time

from autocan.server.app import SESSION_KEY


def sess(client):
    return client.server.app[SESSION_KEY]


def car_of(client):
    return sess(client).conn.adapter.car


def ui_headers(client) -> dict:
    """What the browser UI sends: its own Origin (browsers add it on every POST) and the UI header."""
    from autocan.server.app import UI_TOKEN_KEY
    return {"X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY], "Origin": str(client.make_url("/")).rstrip("/")}


async def connect(client, **options) -> dict:
    r = await client.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": "giulia",
                                                "options": options})
    assert r.status == 200, await r.text()
    st = await r.json()
    assert st["conn"]["state"] == "connected"
    return st


def hold(car, phase: str = "stand") -> None:
    """Pin the simulated drive cycle in one phase ('stand' = 0 km/h, ignition on, engine running)."""
    car.drive._phases = [(phase, 1e9)]
    car.drive._phase_idx = 0
    car.drive._phase_t = 0.0
    car.state.speed_kmh = 0.0 if phase == "stand" else car.state.speed_kmh


def go_reverse(car) -> None:
    """Into the simulated reverse manoeuvre (rolls backwards slowly), for as long as the test wants."""
    car.drive._phases = [("reverse", 1e9)]
    car.drive._phase_idx = 0
    car.drive._phase_t = 0.0
    car.state.reverse = True


async def wait_for(cond, timeout: float = 15.0, what: str = "voorwaarde"):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = cond()
        if asyncio.iscoroutine(last):
            last = await last
        if last:
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(f"{what} niet bereikt binnen {timeout} s (laatste waarde: {last!r})")


async def wait_job(client, job_id: str, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = await (await client.get(f"/api/jobs/{job_id}")).json()
        if job["state"] != "running":
            return job
        await asyncio.sleep(0.1)
    raise AssertionError("job did not finish in time")
