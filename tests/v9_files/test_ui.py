"""Logic of the V9 file parts in node, and that the buttons stand where the person already is."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).parents[2] / "autocan" / "web" / "js" / "screens"


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_screen_logic():
    p = subprocess.run(["node", str(Path(__file__).with_name("units.mjs"))], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out["keys"] == ["A", "B", "C", "a * B"] and out["dropped"] == ["A", "C"] and out["kept"] == ["A", "B", "a * B"]
    assert out["reused"] == ["A", "B", "a * B", "C"] and out["full"] == ["C2", "D3", "E4", "F5", "G6", "H7", "A8", "B9"]
    assert out["query"] == {"specs": '[{"id":1,"start":0}]', "layout": "wide", "step": "0.5", "sheet": "1", "t0": "1", "t1": "2"}
    assert out["all"] == {"specs": "all", "layout": "long"}
    assert "0x2F" in out["crc"][0] and "0x5A" in out["crc"][-1] and len(out["crc"]) == 3
    assert "0x1021" in out["crc2"][0] and "0x0001 0x0002" in out["crc2"][3] and len(out["crc2"]) == 5
    assert out["partner"] == ["speed", "gps_speed", ""]
    assert all(out["parts"]) and len(out["parts"]) == 8


@pytest.mark.parametrize("file,wanted", [
    ("recordings.js", [".mf4", ".rlog", ".zst"]), ("analyse/viewer.js", ["SaveSignals", "Against", "Formula", "CrcFind"]),
    ("tune/logs.js", [".ld", ".vbo", "TT.importFile"]), ("tune/tt/logs.js", ["TT.shiftOf", "TT.merge", 'type="range"', "TT.ldUrl"]),
    ("tune/tt/defs.js", ['value="a2l"', 'value="mappack"'])])
def test_where_the_person_finds_it(file, wanted):
    text = (WEB / file).read_text(encoding="utf-8")
    assert [w for w in wanted if w not in text] == []
