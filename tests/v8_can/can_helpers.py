"""Helpers of the v8 can tests: the real app with the built-in simulator, requests made the way the browser makes them."""
from __future__ import annotations

import asyncio
import time

from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY

P = "/api/v8/can"
MIRROR = 0x3C0          # MIRROR_SWITCH_SIM on the simulated comfort bus (bus 1, 125 kbit/s)


def sess(c):
    return c.server.app[SESSION_KEY]


def area(c):
    return sess(c).can_area


def ui(c) -> dict:
    return {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": str(c.make_url("/")).rstrip("/")}


async def call(c, method: str, path: str, body=None, status: int = 200, headers=None):
    r = await c.request(method, P + path if path.startswith("/") and not path.startswith("/api/") else path,
                        json=body if method != "GET" else None, headers=ui(c) if headers is None else headers)
    out = await r.json()
    assert r.status == status, (r.status, out)
    return out


async def connect(c, send: bool = True, monitor: bool = True, **opts):
    await call(c, "POST", "/api/connect", {"kind": "simulator", "transport": "virtual", "address": "giulia", "options": opts})
    if send:
        await call(c, "PUT", "/api/settings", {"allow_send": True})
    if monitor:
        await call(c, "POST", "/api/monitor/start", {})


async def until(fn, timeout: float = 5.0):
    end = time.monotonic() + timeout
    while True:
        v = fn()
        if asyncio.iscoroutine(v):
            v = await v
        if v:
            return v
        assert time.monotonic() < end, "te lang gewacht"
        await asyncio.sleep(0.02)


def as_real_car(c, rate: int | None = 125_000, speed: float | None = 0.0):
    """The simulator dressed up as a real adapter: everything that asks "is this the simulator?" says no, so the full rules apply."""
    s = sess(c)
    ad = s.conn.adapter
    ad.info.kind = "gvret"
    ad.kind = "gvret"
    for b in ad.info.buses:
        if b.index == 1:
            b.bitrate = rate

    async def no_read():
        return None
    s._refresh_safety_signals = no_read
    if speed is not None:
        s.bus.publish("speed", speed, "km/u", "obd", "Snelheid")
    else:
        s.bus.unpublish("speed")


def row(**kw) -> dict:
    return {"id": "r1", "bus": 1, "can_id": MIRROR, "extended": False, "data": "00000000", "mode": "once", **kw}


def sent(c, arb=None) -> list:
    """What was sent, without the read questions AutoCAN itself asks while the monitor runs."""
    return [f for f in area(c).buffer.select() if not f.rx and (f.arb_id == arb if arb is not None else f.arb_id < 0x700)]
