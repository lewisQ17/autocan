"""autocan.script and autocan.session import each other; either may be imported first (fresh interpreter)."""
import subprocess
import sys

import pytest


@pytest.mark.parametrize("first", ["autocan.script", "autocan.script.engine", "autocan.session", "autocan.script.names", "autocan.agent"])
def test_import_either_order(first):
    r = subprocess.run([sys.executable, "-c", f"import {first}; import autocan.session, autocan.script; print('ok')"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr[-800:]
