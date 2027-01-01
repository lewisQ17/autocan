"""The screens: logic in node, and every part on the screen where the user already is."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "autocan/web/js/screens"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not here")
def test_logic():
    r = subprocess.run(["node", str(Path(__file__).with_name("units.mjs"))], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["objects"] == [[0x1018, 2], [0x1018, 2], [0x1008, 0], None, None, None]
    assert out["bits"] == "byte 0 bit 0, byte 1 bit 7" and out["many"] is True
    assert out["body"] == {"names": ["nEng"], "protocol": "xcp", "mode": "list", "tx": 0x3E1, "rx": 0x3E2, "extended": False, "bus": 0, "station": 0x39, "event": 1}
    assert out["no_address"] and out["nothing"] and out["long_id"] is True and out["kind"] == ["LIN", None]
    assert "Actieve storing : PID 110 FMI 0 , Koelvloeistoftemperatuur , waarde veel te hoog" in out["truck"] and "PID 300 AA BB" in out["truck"]
    assert "J1939" in out["toggle"][0] and out["toggle"][1] == ""


@pytest.mark.parametrize("screen,part", [
    ("monitor.js", "<${NormalCheck} running="), ("monitor.js", "<${CanopenRead}"), ("monitor.js", "<${OtherLines}"), ("v9/buses-other.js", "<${BusLog}"), ("can/dbc.js", "<${Measure}"),
    ("can/dbc.js", "<${FileChoice}"), ("can/dbc.js", ".fibex"), ("obdx/truck.js", "what: 'ident'"), ("obdx/truck.js", "what: 'frozen'")])
def test_part_is_on_its_screen(screen, part):
    assert part in (JS / screen).read_text(encoding="utf-8")
