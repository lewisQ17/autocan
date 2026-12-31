"""The pure JS of the scripts screens, and every touched module still parses."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "autocan" / "web" / "js"
MODULES = ["api.js", "screens/alerttap.js", "screens/scripts.js", "screens/script/logic.js", "screens/script/tiles.js",
           "screens/script/panel.js", "screens/script/console.js"]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


@pytest.mark.parametrize("name", ["units_scripts.mjs", "units_scriptsound.mjs"])
def test_js_units(name):
    subprocess.run(["node", str(ROOT / "tests" / "web" / name)], check=True, timeout=60)


@pytest.mark.parametrize("name", MODULES)
def test_module_parses(name, tmp_path):
    copy = tmp_path / "m.mjs"
    copy.write_text((JS / name).read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["node", "--check", str(copy)], check=True, timeout=60)


def test_alarm_and_speech_are_tapped():
    tap = (JS / "screens" / "alerttap.js").read_text(encoding="utf-8")
    assert "script_alarm: handleScriptAlarm" in tap and "script_say: speak" in tap and "beep('ernstig')" in tap
