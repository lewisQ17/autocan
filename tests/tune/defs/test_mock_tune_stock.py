"""web/mock_tune.js mirrors the typed-ECU stock marking of manager.mark_stock / _typed_ecu_key (static checks + node run of
the pure key function when node is available)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.tune.manager import TuneManager

MOCK = Path(__file__).resolve().parents[3] / "autocan" / "web" / "mock_tune.js"
SRC = MOCK.read_text(encoding="utf-8")


def test_mock_handles_confirm_attach_ident_and_typed_ecu():
    i = SRC.index("seg[3] === 'stock'")
    blk = SRC[i:i + 1400]
    for needle in ("confirm !== true", "attach_ident === true", "body.ecu != null", "typedEcuKey(body.ecu)", "ecu_key: key"):
        assert needle in blk, needle


def test_mock_key_format_and_rules_match_the_backend():
    j = SRC.index("const typedEcuKey")
    fn = SRC[j:SRC.index("const mkImage", j)]
    assert "`${v.family}:${v.hardware || '?'}:${v.software || '?'}:${v.serial}`" in fn
    assert "x.trim().length > 64" in fn and "!v.family || !v.serial" in fn
    # same character class as the backend
    assert r"[\w .\-/+]+" in fn.replace("\\\\", "\\")


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_mock_typed_key_equals_backend_key():
    j = SRC.index("const typedEcuKey")
    fn = SRC[j:SRC.index("const mkImage", j)]
    code = ("class HttpErr extends Error { constructor(s,c,m){super(m);} }\n" + fn +
            "\nconsole.log(typedEcuKey({family:'mm10ja',hardware:'HW 1',serial:'S-9'}));"
            "\nconsole.log(typedEcuKey({family:'mm10ja',serial:'S-9'}));"
            "\ntry { typedEcuKey({family:'x'}); } catch (e) { console.log('ERR'); }")
    out = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    a, b, c = out.stdout.split("\n")[:3]
    assert a == TuneManager._typed_ecu_key({"family": "mm10ja", "hardware": "HW 1", "serial": "S-9"})
    assert b == TuneManager._typed_ecu_key({"family": "mm10ja", "serial": "S-9"})
    assert c == "ERR"
