"""State of health of the drive battery of an electric or hybrid car, read once at the end of a deep scan.

Two sources: the standard value (OBD PID B2, read by the scan itself when the car offers it) and the make's own value from the open
signal sets (OBDb, `suggestedMetric: stateOfHealth`). Reading only, a handful of requests. Nothing is calculated here: a figure is what
the battery computer says about itself. Figures that contradict each other are reported as such, never averaged.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable

from ..core.model import AdapterError
from .probe import ask_command

log = logging.getLogger("autocan.vehicles.traction")

METRIC = "stateOfHealth"
STANDARD_KEY = "hv_battery_health"     # kb/pids.py, PID B2
PLAUSIBLE = (20.0, 110.0)              # below: a dead or wrongly decoded value; some makes report a little over 100 when new
SPREAD_MAX = 5.0                       # percent points between two sources that still count as the same answer
MAX_COMMANDS = 8
TOTAL_TIMEOUT_S = 20.0
PACE_S = 0.06


def candidates(profile: Any) -> list[Any]:
    """The commands of this car that carry the health of the whole battery pack."""
    out = []
    for c in profile.commands:
        if c.unsupported is None and c.address is not None and any(_wanted(s) for s in c.signals):
            out.append(c)
    return out[:MAX_COMMANDS]


AUX = re.compile(r"\b(aux\w*|12 ?v\w*|starter|low voltage)\b", re.I)          # the small battery has a state of health too


def _wanted(s: Any) -> bool:
    return s.suggested == METRIC and not s.hidden and not AUX.search(s.name or "")


def judge(found: list[float]) -> dict:
    """{soh, values}: soh is None when the sources contradict each other."""
    values = sorted({round(v, 1) for v in found if PLAUSIBLE[0] <= v <= PLAUSIBLE[1]})
    if not values:
        return {"soh": None, "values": []}
    return {"soh": values[0] if values[-1] - values[0] <= SPREAD_MAX else None, "values": values}


async def read(adapter: Any, profile: Any, vehicle: dict, *, hold: Callable[[Any], str | None] | None = None,
               timeout: float = 1.0) -> dict:
    """{soh, values, basis, at}. `basis`: "standaard", "merk" or None when the car gave nothing."""
    standard = [float(v["value"]) for v in vehicle.get("values") or []
                if isinstance(v, dict) and v.get("key") == STANDARD_KEY and isinstance(v.get("value"), (int, float))]
    res = judge(standard)
    if res["values"]:
        return {**res, "basis": "standaard", "at": time.time()}
    found: list[float] = []

    async def ask_all() -> None:
        for cmd in candidates(profile):
            if hold is not None and hold(cmd):
                continue
            state, payload, _nrc = await ask_command(adapter, cmd, timeout)
            if state == "antwoordt" and payload is not None:
                data = cmd.response_data(payload) or b""
                for s in cmd.signals:
                    if not _wanted(s):
                        continue
                    d = s.decode(data, payload)
                    if d.ok and isinstance(d.value, (int, float)) and not isinstance(d.value, bool) and (d.unit or s.unit) == "%":
                        found.append(float(d.value))
            await asyncio.sleep(PACE_S)
    try:
        await asyncio.wait_for(ask_all(), TOTAL_TIMEOUT_S)
    except (asyncio.TimeoutError, AdapterError) as e:
        log.info("accugezondheid niet volledig gelezen: %s", e)
    res = judge(found)
    return {**res, "basis": "merk" if res["values"] else None, "at": time.time()}
