import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = [*sorted((ROOT / "autocan/web/js/screens/obdx").glob("*.js")),
      *(ROOT / f"autocan/web/js/screens/{n}.js" for n in ("dtc", "ecus", "live", "dashboards", "connect", "selftests"))]


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_js_parses_and_pure_logic(tmp_path):
    for p in JS:
        copy = tmp_path / (p.stem + ".mjs")
        copy.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        subprocess.run(["node", "--check", str(copy)], check=True, timeout=30)
    for name in ("obdx_pure.mjs", "obdx_render.mjs"):
        out = subprocess.run(["node", str(ROOT / "tests/web" / name)], capture_output=True, text=True, timeout=30)
        assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("screen, part", [("dtc", "<${WorkshopCard}"), ("dtc", "<${TruckCard}"), ("ecus", "<${KwpCard}"),
                                          ("live", "<${ValueGraph}"), ("dashboards", "<${RecordBar}"), ("dashboards", "<${CustomTile}"),
                                          ("connect", "'doip'"), ("selftests", "ts.scaled")])
def test_part_is_on_its_screen(screen, part):
    assert part in (ROOT / f"autocan/web/js/screens/{screen}.js").read_text(encoding="utf-8")
