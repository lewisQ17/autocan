"""The arithmetic in the browser gives the same cents and the same answers as the server, and the parts stand on their screens."""
import json
import math
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.session.drive import perf_range
from autocan.v9.garage import money

HERE = Path(__file__).parent
JS = HERE.parents[1] / "autocan/web/js/screens"


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_screen_logic_matches_the_server():
    rnd = random.Random(7)
    lines = [{"qty": rnd.randint(1, 9999), "price": rnd.randint(0, 99999), "disc": rnd.choice([0, 0, 1000, 333, 10000])} for _ in range(500)]
    ranges = [[a, b] for a in (0, 5, 20, 60, 100, 351) for b in (0, 10, 20, 65, 70, 140, 351)]
    res = subprocess.run(["node", str(HERE / "units.mjs")], input=json.dumps({"lines": lines, "ranges": ranges}), capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["units"] == [1250, 1250, 125000, 0, None, None, None, None, None] and out["back"] == ["12,5", "0,05", "0", "1,5"]
    assert out["nets"] == [money.net(x) for x in lines]
    assert out["ranges"] == [perf_range(f"{a}-{b}") is not None for a, b in ranges]
    assert out["standing"] == [True, False, True, True, False]
    assert out["tyre"]["diameter"] == pytest.approx(631.9) and out["tyre"]["circumference"] == pytest.approx(631.9 * math.pi) and out["tyre"]["load"] == 91
    assert out["cmp"]["percent"] == pytest.approx((656.8 / 631.9 - 1) * 100) and out["cmp"]["lowerSpeed"] and not out["cmp"]["lowerLoad"]
    assert out["flot"] == pytest.approx(787.4) and out["nonsense"] == [None] * 4
    assert out["kg"] == [615, 1700, None] and out["kmh"] == [240, None]
    assert out["dot"][0]["week"] == 23 and out["dot"][0]["age"] == pytest.approx(7.57, abs=0.03)
    assert out["dot"][1] == {"old": True} and out["dot"][2] is None and out["dot"][3] is None


@pytest.mark.parametrize("screen, part", [("garage.js", "<${WorkPart}"), ("garage.js", "<${WorkSwitch}"), ("garage.js", "<${FleetCard}"), ("garage.js", "<${CostCard}"),
                                          ("trips.js", "<${TripTag}"), ("performance.js", "<${StartLight}"), ("performance.js", "<${SlipBtn}"), ("v7/tpms.js", "<${TyreTools}"),
                                          ("checkup.js", "<${BatteryMore}"), ("home.js", "<${DueBanner}")])
def test_part_is_on_its_screen(screen, part):
    assert part in (JS / screen).read_text("utf-8")
