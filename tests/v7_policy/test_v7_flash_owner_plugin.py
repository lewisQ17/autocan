"""v7 (docs/V7.md §4): the owner's own method plug-in (user file in <home>/tune/plugins, sha256-pinned when the human switched
eigen plug-ins on) may drive a REAL engine-computer family, human-only. AutoCAN ships none for real computers and no key or
signature bypass; the dry run says plainly when a computer asks for a key or a signature that only the owner's plug-in can give."""
import hashlib
import os

import pytest

from autocan.tune import flash as fl
from autocan.tune import plugins as pl
from autocan.tune.model import EcuIdent
from tests.tune.flash.flash_helpers import make_guard

MM = EcuIdent(0x7E0, family="mm10ja", serial="SER123")
SIZE = 64


class OkChecksum:
    name = "eigen-test"
    families = ("mm10ja",)

    def verify(self, data):
        return True


class Keyless(fl.UdsMethod):
    """Owner method that forgot the key: the computer asks for SecurityAccess."""
    name = "eigen-zonder-sleutel"
    families = ("mm10ja",)
    image_size = SIZE
    write_regions = ((0, SIZE),)
    security_level = 0x01


class WithKey(Keyless):
    name = "eigen-met-sleutel"

    def security_key(self, seed, level):
        return bytes(b ^ 0x5A for b in seed)


class NeedsSignature(WithKey):
    name = "eigen-handtekening"
    signature_required = True


class Signs(NeedsSignature):
    name = "eigen-tekent"

    def sign(self, data):
        return b"owner-signature"


def job(tmp_path, plugin):
    guard, _bus, _s = make_guard(tmp_path)
    return fl.FlashJob(tmp_path / "h", uds_factory=lambda: None, ident=MM, plugin=plugin, guard=guard,
                       checksum=OkChecksum(), adapter_kind="gvret", wired=True)


async def test_a_bug_in_the_owner_plugin_ends_the_job(tmp_path):
    class Buggy(WithKey):
        async def write(self, uds, image, progress):
            progress("overdracht", 0.5, "bezig")
            raise ValueError("SLEUTEL-GEHEIM")

    j = job(tmp_path, Buggy())
    j.preflight = lambda *a, **k: []
    st = await j.run(b"\x00" * SIZE, battery_v=13.0, charger_confirmed=True, typed_serial="SER123", backup_id="b1", human=True)
    assert st["state"] == "mislukt" and "ValueError" in str(st) and "GEHEIM" not in str(st) and j.recovery


async def test_no_plugin_says_key_or_signature_needs_own_plugin(tmp_path):
    r = await job(tmp_path, None).dry_run(b"\x00" * SIZE)
    assert not r["ok"]
    assert fl.NEEDS_OWN_PLUGIN_NL in r["problems"]
    assert "sleutel" in fl.NEEDS_OWN_PLUGIN_NL and "handtekening" in fl.NEEDS_OWN_PLUGIN_NL


async def test_security_without_owner_key_is_reported(tmp_path):
    r = await job(tmp_path, Keyless()).dry_run(b"\x00" * SIZE)
    assert not r["ok"] and any("sleutel" in p and "eigen plug-in" in p for p in r["problems"]), r


async def test_signature_without_owner_signer_is_reported(tmp_path):
    r = await job(tmp_path, NeedsSignature()).dry_run(b"\x00" * SIZE)
    assert not r["ok"] and any("handtekening" in p and "eigen plug-in" in p for p in r["problems"]), r
    ok = await job(tmp_path, Signs()).dry_run(b"\x00" * SIZE)
    assert ok["ok"], ok


async def test_owner_plugin_with_key_passes_dry_run_for_a_real_family(tmp_path):
    r = await job(tmp_path, WithKey()).dry_run(b"\x00" * SIZE)
    assert r["ok"] and r["method"] == "eigen-met-sleutel", r
    assert "simulator" in r["honesty"] or "echte" in r["honesty"]


def test_preflight_human_only(tmp_path):
    j = job(tmp_path, WithKey())
    probs = j.preflight(b"\x00" * SIZE, battery_v=13.0, charger_confirmed=True, typed_serial="SER123", backup_id=None,
                        human=False)
    assert any("mens" in p for p in probs)
    probs_h = j.preflight(b"\x00" * SIZE, battery_v=13.0, charger_confirmed=True, typed_serial="SER123", backup_id=None,
                          human=True)
    assert not any("Agents" in p for p in probs_h)


GOOD = '''
from autocan.tune.flash import UdsMethod
class P(UdsMethod):
    name = "mijn-mm10"
    families = ("mm10ja",)
    image_size = 64
    write_regions = ((0, 64),)
    security_level = 1
    def security_key(self, seed, level):
        return bytes(seed)
PLUGINS = [P()]
'''


def _write(home, text):
    d = pl.plugin_dir(home)
    d.mkdir(parents=True, exist_ok=True)
    p = d / "mijn_mm10.py"
    p.write_text(text)
    os.chmod(p, 0o600)
    return p


def test_owner_plugin_for_real_family_loads_only_pinned_and_enabled(tmp_path):
    p = _write(tmp_path, GOOD)
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    assert pl.load_user_plugins(tmp_path, enabled=False, approved={p.name: digest}) == ([], [])
    got, warn = pl.load_user_plugins(tmp_path, enabled=True, approved={})
    assert got == [] and warn                                               # not approved: not executed
    got, warn = pl.load_user_plugins(tmp_path, enabled=True, approved={p.name: digest})
    assert [g.name for g in got] == ["mijn-mm10"] and warn == []
    assert pl.for_ident(MM, "gvret", pl.builtin_plugins() + got).name == "mijn-mm10"
    p.write_text(GOOD + "\n# gewijzigd\n")
    got, warn = pl.load_user_plugins(tmp_path, enabled=True, approved={p.name: digest})
    assert got == [] and warn                                               # swapped after approval: refused


def test_repo_ships_no_real_ecu_plugin():
    assert [p.name for p in pl.builtin_plugins()] == ["sim"]
    assert pl.for_ident(MM, "gvret") is None
    with pytest.raises(fl.FlashError):
        fl.UdsMethod().security_key(b"\x01\x02", 1)
