"""Fakes for the agent tests: a session without a car that records every call that would reach it."""
from __future__ import annotations

import asyncio
from typing import Any

from autocan.agent.tooldefs import BY_NAME, validate

VIN = "ZARFANBN5K7612345"
UI = {"X-AutoCAN-UI": "ui-test-token", "Origin": ""}        # Origin is filled in by the client fixture


class FakeSettings:
    def __init__(self, **v: Any):
        self.v = {"allow_send": False, "allow_write": False, "units": "metric", "sgw": "auto", "auto_trip": True, **v}

    def get(self, key: str) -> Any:
        return self.v[key]

    def update(self, patch: dict) -> None:
        self.v.update(patch)


class Spy:
    """Any attribute is an async function that records itself in `calls` and returns {"ok": True, "via": name}."""

    def __init__(self, calls: list, prefix: str = "", **explicit: Any):
        self._calls, self._prefix, self._explicit = calls, prefix, explicit

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._explicit:
            return self._explicit[name]
        full = f"{self._prefix}{name}"

        async def fn(*a: Any, **k: Any) -> Any:
            self._calls.append((full, a, k))
            return {"ok": True, "via": full}
        return fn


class FakeSession:
    home = None

    def __init__(self, tmp_path=None, **settings: Any):
        self.calls: list[tuple[str, tuple, dict]] = []
        self.home = tmp_path
        self.settings = FakeSettings(**settings)
        self.vehicle: dict | None = {"vin": VIN, "vin_info": {"vin": VIN, "wmi": "ZAR", "serial": "612345",
                                                              "manufacturer": "Alfa Romeo", "model_year": 2019},
                                     "ecus": [{"key": "ecm", "identification": [{"did": 0xF190, "name": "VIN", "value": VIN}]}]}
        self.estop = False
        self.scripts_enabled: set[str] = set()
        self.signals: dict[str, dict] = {}
        self.rows: list[dict] = []
        self.uds_response: dict = {"ok": True, "data": "62f190" + VIN.encode().hex(), "decoded": f"VIN: {VIN}"}
        self.bus = Spy(self.calls, "bus.", snapshot=self._snapshot)
        self.guard = Spy(self.calls, "guard.", estop_status=self._estop_status)
        self.guard.estop = False                                # attribute read by SessionApi.estop_active
        self.coding = Spy(self.calls, "coding.")
        self.learned = Spy(self.calls, "learned.")
        self.learn = Spy(self.calls, "learn.")
        self.didscan = Spy(self.calls, "didscan.")
        self.sgw = Spy(self.calls, "sgw.")
        self.scripts = Spy(self.calls, "scripts.")

    def emit(self, typ: str, data: Any) -> None:
        return None

    def _snapshot(self) -> dict:
        return self.signals

    def _estop_status(self) -> dict:
        return {"estop": self.estop}

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name in ("learned_send", "conn"):
            raise AttributeError(name)

        async def fn(*a: Any, **k: Any) -> Any:
            self.calls.append((name, a, k))
            return {"ok": True, "via": name}
        return fn

    # specific answers
    async def state_json(self) -> dict:
        return {"conn": {"state": "connected", "detail": None,
                         "adapter": {"kind": "simulator", "name": "Sim", "protocol": "CAN", "capabilities": ["diag"],
                                     "address": "AA:BB:CC:DD:EE:FF"}},
                "vehicle": self.vehicle, "jobs": [], "live": {"running": False}, "monitor": {"running": False},
                "recording": {"running": False, "frames": 0, "name": "geheim.jsonl"},
                "settings": {"allow_send": False, "allow_write": False, "units": "metric", "theme": "dark"}}

    async def uds(self, body: dict) -> dict:
        self.calls.append(("uds", (body,), {}))
        return dict(self.uds_response)

    async def monitor_table(self) -> dict:
        return {"rows": self.rows}

    async def script_get(self, sid: str) -> dict:
        self.calls.append(("script_get", (sid,), {}))
        return {"id": sid, "enabled": sid in self.scripts_enabled, "text": "script \"x\""}

    def count(self, name: str) -> int:
        return sum(1 for c in self.calls if c[0] == name)

    def called(self) -> list[str]:
        return [c[0] for c in self.calls]


def sample_args(schema: dict) -> Any:
    """Smallest valid value for a tool schema (required fields only)."""
    kind = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if kind == "object":
        props = schema.get("properties", {})
        return {k: sample_args(props[k]) for k in schema.get("required", [])}
    if kind == "array":
        return [sample_args(schema.get("items", {}))] * max(1, schema.get("minItems", 1))
    if kind == "boolean":
        return True
    if kind == "integer":
        return max(schema.get("minimum", 0), 0)
    if kind == "number":
        return max(schema.get("minimum", 0), 1)
    if kind == "string":
        pat = schema.get("pattern", "")
        if pat.startswith("^ts_"):
            return "ts_" + "0" * 12
        if pat.startswith("^tr_"):
            return "tr_" + "0" * 12
        if pat.startswith("^ft_") or pat.startswith("^wv_") or pat.startswith("^xw_"):          # v5 pro ids (first test run, workshop vehicle)
            return pat[1:4] + "0" * 12
        if pat.startswith("^(tr|pr|rq|pb)_"):
            return "pr_" + "0" * 12
        if pat == "^[0-9a-fA-F]{6}$":                                  # v6 dtc_hex (P0420 = 042000)
            return "042000"
        if pat == "^[0-9a-f]{10}$":
            return "0" * 10
        if pat == "^[0-9a-f]{16}$":                                    # pro-editor session id
            return "0" * 16
        if "[PCBU" in pat:
            return "P0420"
        if pat.startswith("^(0[xX])?[0-9a-fA-F]{4}$"):
            return "F190"
        if pat.startswith("^(0[xX])?"):
            return "7E0"
        if pat == "^[0-9a-fA-F]+$":
            return "22F190"
        if pat.startswith("^[A-Za-z0-9]"):
            return "abc1"
        return "x" * max(schema.get("minLength", 1), 1)
    return None


def args_for(name: str) -> dict:
    a = sample_args(BY_NAME[name].schema)
    assert validate(BY_NAME[name].schema, a) is None, (name, a)
    return a


async def hang() -> None:
    await asyncio.sleep(3600)
