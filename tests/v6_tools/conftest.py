"""Fixtures voor package e (v6 gereedschappen). Ontbreken roles/forbidden/catalog van de andere pakketten, dan staan hier
kleine stand-ins die alleen het afgesproken contract volgen; zijn de echte er, dan worden die gebruikt."""
from __future__ import annotations

import asyncio
import importlib.util
import re
import sys
import types
from types import SimpleNamespace

import pytest

from autocan.core.model import CanFrame


def _missing(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is None
    except (ImportError, ValueError):
        return True


def _install_stubs() -> None:
    if _missing("autocan.service.roles"):
        m = types.ModuleType("autocan.service.roles")
        m.CRITICAL_ROLES = frozenset({"ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera"})

        def role_of(ecu):
            n = str(ecu.get("name") or "").upper()
            for needle, role in (("RFHUB", "rfhub"), ("RF HUB", "rfhub"), ("BCM", "bcm"), ("ECM", "ecm"), ("EPB", "epb"), ("IMMO", "immo"),
                                 ("HVAC", "hvac"), ("ABS", "abs")):
                if needle in n:
                    return role
            return None

        m.role_of = role_of
        m.is_critical_role = lambda r: True if r is None else r in m.CRITICAL_ROLES
        sys.modules["autocan.service.roles"] = m
    if _missing("autocan.service.forbidden"):
        f = types.ModuleType("autocan.service.forbidden")
        f.NEVER_SIDS = frozenset({0x23, 0x28, 0x34, 0x35, 0x36, 0x37, 0x38, 0x3D, 0x85, 0x2C, 0x24, 0x87})
        f.NEVER_ROLES = frozenset({"immo", "keyless", "wcm", "peps", "sgw"})
        f.LEARNED_NEVER_ROLES = f.NEVER_ROLES | {"rfhub"}
        f.LEARNED_NO_SECURITY_ROLES = frozenset({"bcm", "ipc", "rfhub", "sgw"})
        f.LEARNED_NO_WRITE_ROLES = frozenset({"ecm", "tcm", "ipc"})
        f.FORBIDDEN_WRITE_DIDS = frozenset({0xF190, 0xF18C})
        bad = re.compile(r"immobili|startonderbreker|sleutel|key ?prog|\bvin\b|odometer|kilometer", re.I)
        f.text_forbidden = lambda t: "Verboden onderwerp." if bad.search(t or "") else None

        def recipe_problems(r, *, learned):
            out = []
            role = (r.get("module") or {}).get("role")
            if role in f.LEARNED_NEVER_ROLES:
                out.append(f"Een eigen recept voor {role} wordt geweigerd.")
            for s in r.get("steps", []):
                if s["type"] == "security" and role in f.LEARNED_NO_SECURITY_ROLES:
                    out.append("Beveiligingstoegang op deze module wordt geweigerd.")
                if s["type"] == "write" and role in f.LEARNED_NO_WRITE_ROLES:
                    out.append("Schrijven in deze module wordt geweigerd.")
                if s["type"] == "write" and int(s["did"], 16) in f.FORBIDDEN_WRITE_DIDS:
                    out.append("Het chassisnummer of serienummer schrijven wordt geweigerd.")
            if f.text_forbidden(r.get("name_nl", "")):
                out.append("De naam bevat een verboden onderwerp.")
            return out

        f.recipe_problems = recipe_problems
        sys.modules["autocan.service.forbidden"] = f
    if _missing("autocan.service.catalog"):
        c = types.ModuleType("autocan.service.catalog")

        class RecipeV2Error(ValueError):
            pass

        def validate_recipe(item, *, source):
            if not re.match(r"^[a-z0-9_]{3,60}$", str(item.get("id", ""))) or "steps" not in item or "module" not in item:
                raise RecipeV2Error("ongeldig recept")
            out = dict(item)
            out["source"] = source
            return out

        c.RecipeV2Error, c.validate_recipe, c.SCHEMA = RecipeV2Error, validate_recipe, 2
        c.recipe_public = lambda it: {"id": it["id"], "name_nl": it.get("name_nl"), "source": it.get("source")}
        sys.modules["autocan.service.catalog"] = c


_install_stubs()


class FakeAdapter:
    """Elke verzending is een fout: meekijken mag nooit iets sturen."""

    def __init__(self):
        self.sends = 0

    async def send(self, *a, **k):
        self.sends += 1
        raise AssertionError("de meekijker mag nooit iets sturen")

    send_frame = request = send


class FakeSession:
    def __init__(self, ecus=None):
        self.adapter = FakeAdapter()
        self.agg = SimpleNamespace(observers=[])
        self.monitor_running = False
        self.monitor_calls = []
        self.vehicle = {"vin": "ZARFAEBN7J7123456", "vin_info": {"manufacturer": "Alfa Romeo", "model": "Giulia", "year": 2023},
                        "ecus": ecus if ecus is not None else []}
        self.events = []
        self.bus = SimpleNamespace(get=lambda k: None)
        self.v6 = SimpleNamespace()

    async def monitor_start(self, body):
        self.monitor_calls.append(body)
        self.monitor_running = True

    def emit(self, typ, data):
        self.events.append((typ, data))

    def push(self, arb_id, data, *, ext=False, bus=0, ts=1000.0, rx=True):
        f = CanFrame(arb_id=arb_id, data=bytes(data), ts=ts, bus=bus, extended=ext, rx=rx)
        for o in list(self.agg.observers):
            o(f)


def sf(payload: bytes) -> bytes:
    return bytes([len(payload)]) + payload + b"\x00" * (7 - len(payload))


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(h))
    (h / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    return h


ECUS = [
    {"key": "7E0:7E8", "name": "ECM", "tx_id": 0x7E0, "rx_id": 0x7E8, "extended": False, "bus": 0, "dtcs": {"uds": [{"code": "P0300", "title_nl": "Misfire"}]}},
    {"key": "740:748", "name": "BCM", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0, "dtcs": {"uds": [{"code": "B1000", "title_nl": "Lamp"}]}},
    {"key": "7A0:7A8", "name": "RFHUB", "tx_id": 0x7A0, "rx_id": 0x7A8, "extended": False, "bus": 0, "dtcs": {"uds": []}},
]


@pytest.fixture
def session():
    return FakeSession([dict(e) for e in ECUS])
