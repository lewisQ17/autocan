"""The first-run path in the REAL app and a real browser (390 px): someone with no knowledge of cars and no Alfa gets the guide (plug, how
to connect per connection type, phone) and NEVER sees a simulator; with AUTOCAN_DEV=1 the developer group is there. Skipped without
node/playwright-core/Chrome."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests" / "web_real"))
from real_helpers import NODE, real_app   # noqa: E402

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


def _run(base: str, shots: Path, *extra: str):
    res = subprocess.run([NODE, str(HERE / "ui_start.mjs"), base, str(shots), *extra], capture_output=True, text=True, timeout=300)
    if res.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    print(res.stdout[-1500:])
    assert res.returncode == 0 and res.stdout.strip().endswith("OK"), res.stdout[-3000:] + res.stderr[-1500:]


def test_a_first_time_user_without_an_alfa_gets_the_guide_and_no_simulator(tmp_path):
    with real_app(tmp_path, dev=False) as (base, home):        # dev=False: the app a normal user starts (real_app defaults to developer mode)
        _run(base, tmp_path / "shots")
        assert "Traceback" not in (home / "server.log").read_text()


def test_with_dev_tools_the_developer_group_is_there_and_the_guide_too(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_DEV", "1")
    with real_app(tmp_path) as (base, home):
        _run(base, tmp_path / "shots", "dev")
        assert "Traceback" not in (home / "server.log").read_text()
