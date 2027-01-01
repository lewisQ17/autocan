import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_screens_render():
    r = subprocess.run(["node", str(HERE / "render.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "kennis render ok" in r.stdout
