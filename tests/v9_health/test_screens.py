import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
@pytest.mark.parametrize("script,ok", [("units.mjs", "gezondheid rekenen ok"), ("render.mjs", "gezondheid schermen ok")])
def test_screens(script, ok):
    r = subprocess.run(["node", str(HERE / script)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert ok in r.stdout


def test_english_is_one_flat_list():
    cat = json.loads((HERE.parents[1] / "autocan/web/i18n/en/v9_health.json").read_text("utf-8"))
    assert len(cat) > 150 and all(isinstance(v, str) and v and " - " not in v and "—" not in v for v in cat.values())
