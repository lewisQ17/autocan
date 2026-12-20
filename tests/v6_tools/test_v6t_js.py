"""JS-logica van de v6-gereedschapsschermen (model.js + mock) via node. Overgeslagen zonder node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


@pytest.fixture(scope="module")
def res() -> dict:
    r = subprocess.run([NODE, "--no-warnings", str(HERE / "units_tools.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_decode_channel(res):
    assert res["decode"] == [30, -41, "01AB", None, None]


def test_playback_index(res):
    assert res["play"] == [-1, 0, 1, 2, -1]


def test_report_diff(res):
    assert res["diff"][0] == {"fixed": ["P1"], "new": ["U3"], "still": ["P2"]}
    assert res["diff"][1] == {"fixed": [], "new": [], "still": []}


def test_labels_ranges_rates(res):
    assert res["tx"].startswith("740  Routine  31 01 AA BB")
    assert res["range"] == [{"from": 2, "to": 5}, {"from": 3, "to": 3}, {"from": None, "to": None}]
    assert res["rate"] == 10
    assert res["series"] == [[1, 2]]
    assert res["stage"] == ["opnemen", "kiezen", "concept"]


def test_mock_answers_every_tools_route(res):
    assert all(res["mockAnswers"]) and res["mockOther"] is True
    assert res["draftBlocked"] is True and res["draftOk"] is True and res["rfhubRefused"] is True


def test_mock_times_are_seconds_like_the_server(res):
    """Bug 2026-12-19: Meekijken en leren showed 21/01/1970: the mock divided the seconds clock by 1000 a second time.
    Server (taplearn.py: time.time()) and mock both give seconds; when() multiplies by 1000 once."""
    assert res["traceStarted"] and all(1.69e9 < t <= 1.7e9 for t in res["traceStarted"]), res["traceStarted"]
