"""Pure logic of the analyse screens in node; the bit reading is the same as the server's."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.decode.bits import make_run, swapped

HERE = Path(__file__).parent


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_screen_logic():
    res = subprocess.run(["node", str(HERE / "units.mjs")], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["big"] == [7, 6, 5, 4, 3, 2, 1, 0, 15, 14, 13, 12, 11, 10, 9, 8] and out["little"] == list(range(11, 3, -1))
    assert out["outside"] is None
    assert out["drag_big"] == {"start": 7, "length": 16}                 # byte 0 bit 7 down to byte 1 bit 0
    assert out["drag_little"] == {"start": 2, "length": 11}
    assert out["value_big"] == 1000 and out["value_signed"] == -41 and out["hex"] == [10, 255] and out["bad_hex"] is None
    assert out["undone"] == {"a": 2} and out["left"] == 1 and out["empty"] is None
    assert out["nearest"] == 2 and out["spark"].startswith("M0.0 9.0")
    assert out["screens"] == ["Viewer", "Compare", "ReplayBar", "Talks", "DbcEditor"]
    run = make_run(7, 16, "big", 2)
    big = int.from_bytes(bytes([0x0F, 0xA0]), "big")
    assert run.raw(big, swapped(big, 2)) * 0.25 == out["value_big"]
