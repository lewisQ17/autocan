"""Fixtures for the v6 catalog + simulator tests. When package a (roles/forbidden) is not on disk yet, minimal stand-ins
following the shared contract are injected so this area can be tested on its own; the real modules win when present."""
from __future__ import annotations

import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest

SIM_KEY_FILE = Path(__file__).parent / "keys" / "sim_test_key.py"


def _install_stubs() -> None:
    try:
        if importlib.util.find_spec("autocan.service.forbidden") and importlib.util.find_spec("autocan.service.roles"):
            return
    except ModuleNotFoundError:
        pass
    roles = types.ModuleType("autocan.service.roles")
    roles.ROLES = ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera", "bcm", "ipc", "rfhub", "hvac", "radio",
                   "door", "seat", "tpms", "sgw", "immo", "keyless", "wcm", "peps", "other")
    roles.CRITICAL_ROLES = frozenset({"ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera"})
    roles.is_critical_role = lambda r: True if r is None else r in roles.CRITICAL_ROLES
    forb = types.ModuleType("autocan.service.forbidden")
    never_sids = {0x23, 0x28, 0x34, 0x35, 0x36, 0x37, 0x38, 0x3D, 0x85, 0x2C, 0x24, 0x87}
    never_roles = {"immo", "keyless", "wcm", "peps", "sgw"}
    words = re.compile(r"immobili|startonderbreker|sleutel|key prog|\bpin\b|km-stand|kilometer|odometer|\bvin\b|egr (off|uit)|"
                       r"dpf (off|delete|verwijder)|kat uit|catalyst off|lambda off|readiness|autoauth|sgw unlock", re.I)
    sidmap = {"session": 0x10, "routine": 0x31, "poll": 0x31, "io": 0x2F, "write": 0x2E, "security": 0x27, "reset": 0x11}

    def text_forbidden(text):
        m = words.search(str(text or ""))
        return f"verboden woord: {m.group(0)}" if m else None

    def recipe_problems(recipe, *, learned):
        out = []
        if recipe.get("module", {}).get("role") in never_roles:
            out.append("rol niet toegestaan")
        if learned and recipe.get("module", {}).get("role") == "rfhub":
            out.append("rfhub niet toegestaan voor geleerde recepten")
        for s in recipe.get("steps", []):
            sid = sidmap.get(s.get("type"))
            if sid in never_sids:
                out.append(f"dienst {sid:#x} verboden")
            if s.get("type") == "write" and str(s.get("did", "")).upper() in ("0XF190", "0XF18C"):
                out.append("VIN/serienummer schrijven verboden")
        for key in ("name_nl", "what_nl", "explain_nl"):
            r = text_forbidden(recipe.get(key))
            if r:
                out.append(r)
        return out
    forb.text_forbidden, forb.recipe_problems = text_forbidden, recipe_problems
    pkg = sys.modules.get("autocan.service")
    if pkg is None:
        import autocan.service as pkg  # namespace package: the folder exists (catalog.py)
    sys.modules["autocan.service.roles"] = roles
    sys.modules["autocan.service.forbidden"] = forb
    pkg.roles, pkg.forbidden = roles, forb


_install_stubs()


@pytest.fixture
def sim_key_fn():
    """The test-only key function, loaded like an owner's key file (exec of the file)."""
    ns: dict = {}
    exec(compile(SIM_KEY_FILE.read_bytes(), str(SIM_KEY_FILE), "exec"), ns)
    return ns["security_key"]
