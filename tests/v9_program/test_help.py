"""Help without internet: every screen has a topic, every example in the script help is a valid script."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.script.parser import parse

HERE = Path(__file__).parent
JS = HERE.parents[1] / "autocan/web/js"

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")


@pytest.fixture(scope="module")
def out():
    res = subprocess.run(["node", str(HERE / "units.mjs")], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def test_every_example_is_a_script(out):
    lib = ("rekenhulp", "functie f(x)\n  geef x\n")
    assert len(out["examples"]) > 25
    for x in out["examples"]:
        for text in (x["placed"], x["alone"]):
            if not re.search(r"^(als|zolang|elke|bij|test|functie)", text, re.M):
                text += 'elke 5s\n  log "x"\n'                       # only a heading: it belongs above a real script
            parse(text, strict=True, libs=lambda _n: lib)
    assert out["indent"] == 'script "Proef"\nelke 5s\n  log "x"\n  zeg "a"\n  zeg "b"\n'


def test_every_screen_has_help_and_every_address_exists(out):
    app, nav = (JS / "app.js").read_text("utf-8"), (JS / "nav.js").read_text("utf-8")
    routes = set(re.findall(r"^  \{ id: '(\w+)', label: .*? C: \w+", app, re.M))
    tabs = {m[1]: re.findall(r"id: '(\w+)'", m[2]) for m in re.finditer(r"^  (\w+): \[(\{ id.*)\],", nav, re.M)}
    at = {a for x in out["topics"] for a in x["at"]}
    for a in at:
        route, _, tab = a.partition("?")
        assert route in routes, a
        assert not tab or tab in tabs[route], a
    assert routes - {a.partition("?")[0] for a in at} <= {"woorden", "ecus"}, "a screen without help"
    assert all(x["title"] and x["text"] and all(p.endswith(".") or p.endswith("?") for p in x["text"]) for x in out["topics"])


def test_the_right_topics_come_first(out):
    assert out["here"]["dtc"][0] == "foutcodes" and out["here"]["zelf"][0] == "zelftests" and "begin" in out["here"]["home"]
    assert out["found"] == [["kopie"], 0, 0]


def test_the_help_works_without_internet():
    app = (JS / "app.js").read_text("utf-8")
    assert "from './screens/v9/program-help.js'" in app, "loaded with the shell, so the service worker keeps it"
    assert "${help}</nav>" in app and "<${ScriptHelp}" in (JS / "screens/scripts.js").read_text("utf-8")


@pytest.mark.parametrize("name", ["v9/program.js", "v9/program-help.js", "script/help.js", "script/panel.js", "settings.js", "export.js", "scripts.js"])
def test_module_parses(name, tmp_path):
    copy = tmp_path / "m.mjs"
    copy.write_text((JS / "screens" / name).read_text("utf-8"), "utf-8")
    subprocess.run(["node", "--check", str(copy)], check=True, timeout=60)


@pytest.mark.parametrize("screen,part", [("settings.js", p) for p in ("ConnectAtStart", "LogTools", "UpdateCheck", "Receivers", "OutsideHint", "PluginsCard")]
                         + [("export.js", "BackupCard"), ("script/panel.js", "Disclosure")])
def test_part_is_on_its_screen(screen, part):
    assert f"<${{{part}}}" in (JS / "screens" / screen).read_text("utf-8")
