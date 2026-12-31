import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="node is nodig voor de JS-test")
def test_screen_logic():
    r = subprocess.run(["node", str(Path(__file__).with_name("logic_units.mjs"))], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
