"""plugins.py: built-in sim plug-in, opt-in user plug-ins from <home>/tune/plugins only."""
import os
import sys

import pytest

from autocan.tune import plugins as pl
from autocan.tune.model import EcuIdent

SIM = EcuIdent(0x18DA5AF1, True, family="sim", serial="S")
MM = EcuIdent(0x7E0, family="mm10ja", serial="S")

GOOD = '''
class P:
    name = "mijn-methode"
    families = ("mm10ja",)
    def declares(self, ident, adapter_kind):
        return ident.family == "mm10ja"
    async def read(self, uds, progress=None, *, enter=True, leave=True):
        return None
    async def write(self, uds, data, progress=None):
        raise RuntimeError("nee")
PLUGINS = [P()]
'''


def _write(home, name, text, mode=0o600):
    d = pl.plugin_dir(home)
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(text)
    os.chmod(p, mode)
    return p


def test_builtin_is_only_sim():
    b = pl.builtin_plugins()
    assert [p.name for p in b] == ["sim"]
    assert isinstance(b[0], pl.MethodPlugin)
    assert pl.plugin_json(b[0])["families"] == ["sim"]


def test_sim_declares_only_on_simulator():
    sim = pl.SimMethod()
    assert sim.declares(SIM, "simulator")
    assert not sim.declares(SIM, "elm327")
    assert not sim.declares(MM, "simulator")
    assert pl.for_ident(SIM, "simulator").name == "sim"
    assert pl.for_ident(SIM, "pythoncan") is None
    assert pl.for_ident(MM, "simulator") is None


def test_sim_key_only_level_1():
    from autocan.tune.flash import FlashError
    sim = pl.SimMethod()
    assert sim.security_key(b"\x00\x00\x00\x00", 1) == b"SIM!"
    with pytest.raises(FlashError):
        sim.security_key(b"\x00\x00\x00\x00", 3)


def test_base_method_has_no_key():
    from autocan.tune.flash import FlashError, UdsMethod
    with pytest.raises(FlashError, match="geen sleutel"):
        UdsMethod().security_key(b"\x01\x02", 1)


def test_user_plugins_off_by_default(tmp_path):
    _write(tmp_path, "a.py", GOOD)
    assert pl.load_user_plugins(tmp_path) == ([], [])
    assert pl.load_user_plugins(tmp_path, enabled="true") == ([], [])
    assert [p.name for p in pl.available(tmp_path)] == ["sim"]


def test_user_plugin_loaded_when_enabled(tmp_path, caplog):
    _write(tmp_path, "a.py", GOOD)
    with caplog.at_level("WARNING"):
        got, warns = pl.load_user_plugins(tmp_path, enabled=True)
    assert [p.name for p in got] == ["mijn-methode"] and warns == []
    assert "sha256" in got[0].source
    assert any("gebruikers-plug-in laden" in r.message for r in caplog.records)
    allp = pl.available(tmp_path, user_enabled=True)
    assert pl.for_ident(MM, "elm327", allp).name == "mijn-methode"


def test_missing_dir(tmp_path):
    assert pl.load_user_plugins(tmp_path, enabled=True) == ([], [])


@pytest.mark.parametrize("text,needle", [
    ("x = 1\n", "PLUGINS"),
    ("raise ValueError('kapot')\n", "kon niet geladen"),
    ("class P:\n    name = 'p'\n    families = 'mm10ja'\nPLUGIN = P()\n", "families"),
    ("class P:\n    name = ''\nPLUGINS = [P()]\n", "naam"),
    ("class P:\n    name = 'p'\n    families = ('a',)\n    def declares(s, i, k): return True\nPLUGINS = [P()]\n", "read"),
    (GOOD.replace('"mijn-methode"', '"sim"'), "al bestaat"),
])
def test_bad_user_plugins_rejected(tmp_path, text, needle):
    _write(tmp_path, "b.py", text)
    got, warns = pl.load_user_plugins(tmp_path, enabled=True)
    assert got == [] and len(warns) == 1 and needle in warns[0]


@pytest.mark.skipif(sys.platform == "win32", reason="posix permissions")
def test_world_writable_and_symlink_refused(tmp_path):
    _write(tmp_path, "w.py", GOOD, mode=0o666)
    real = tmp_path / "elders.py"
    real.write_text(GOOD)
    os.symlink(real, pl.plugin_dir(tmp_path) / "s.py")
    got, warns = pl.load_user_plugins(tmp_path, enabled=True)
    assert got == []
    assert any("schrijfbaar" in w for w in warns) and any("gewoon bestand" in w for w in warns)


def test_duplicate_user_names(tmp_path):
    _write(tmp_path, "a.py", GOOD)
    _write(tmp_path, "b.py", GOOD)
    got, warns = pl.load_user_plugins(tmp_path, enabled=True)
    assert len(got) == 1 and len(warns) == 1


def test_for_ident_survives_broken_declares():
    class Bad:
        name = "bad"
        families = ("sim",)

        def declares(self, i, k):
            raise RuntimeError("x")
    assert pl.for_ident(SIM, "simulator", [Bad(), pl.SimMethod()]).name == "sim"
