"""Dutch aliases must point at keys that really exist (PID keys, derived keys, bundled-DBC signals)."""
from __future__ import annotations

import re
from pathlib import Path

import cantools

from autocan.kb import pids
from autocan.session import aliases
from autocan.session.derived import DerivedSignals
from autocan.session.signals import ALIASES, SignalBus

DBC_DIR = Path(__file__).resolve().parents[2] / "autocan" / "dbc"


def _pid_keys() -> set[str]:
    keys: set[str] = set()
    for p in pids.all():
        for v in pids.decode(p.pid, bytes(max(p.bytes, 1))):
            keys.add(v.key)
        keys.add(p.key)
    return keys


def test_aliases_are_merged_into_the_bus_table():
    DerivedSignals(SignalBus())
    for k, v in aliases.ALIASES_NL.items():
        assert ALIASES[k] == v


def test_alias_names_are_lowercase_ascii_identifiers():
    for k in aliases.ALIASES_NL:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", k), k


def test_pid_targets_exist_in_kb_pids():
    keys = _pid_keys()
    for name, target in aliases.ALIASES_NL.items():
        if "." in target:
            continue
        assert target in keys, f"alias {name} -> {target} is not a kb.pids key"


def test_derived_targets_are_published_by_derived_signals():
    for name, target in aliases.ALIASES_NL.items():
        if target.startswith("afgeleid."):
            assert target.split(".", 1)[1] in DerivedSignals.PUBLISHED, f"{name} -> {target}"


def test_dbc_targets_exist_in_a_bundled_dbc():
    sigs: set[str] = set()
    for f in DBC_DIR.glob("*.dbc"):
        db = cantools.database.load_file(str(f))
        for m in db.messages:
            for s in m.signals:
                sigs.add(f"dbc.{m.name}.{s.name}")
    for name, target in aliases.ALIASES_NL.items():
        if target.startswith("dbc."):
            assert target in sigs, f"alias {name} -> {target} is not in a bundled DBC"


def test_required_dutch_names_from_the_contract_exist():
    for n in ("snelheid", "toerental", "koelvloeistof", "gaspedaal", "accu", "versnelling", "achteruit"):
        assert n in aliases.ALIASES_NL


def test_alias_resolves_through_the_bus():
    bus = SignalBus()
    DerivedSignals(bus)
    bus.publish("speed", 42, "km/u", "obd")
    assert bus.get("snelheid").value == 42
    assert bus.fresh("snelheid") == 42
    assert bus.fresh("toerental") is None
