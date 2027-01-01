"""The demo (?mock=1) knows every read address of v8 that a screen uses, with answers of the real program."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan.v9.program.routedoc import routes

HERE = Path(__file__).parent
WEB = HERE.parents[1] / "autocan/web"
# The list that leads to these is empty in the demo, or a file is downloaded: no screen asks for them there.
NEVER_ASKED = re.compile(r"/(flashtools/(backups|configs|logs)/\{id\}|obdx/record/\{name\}(/csv)?|scripttools/scripts/\{id\}/files/\{name\}|tabletools/(logs/\{id\}/(csv|data)|defs/\{id\}/export))$")


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
async def test_every_read_address_of_v8_has_an_answer(app):
    paths = [r["path"] for r in routes(app.c.server.app) if r["method"] == "GET" and r["path"].startswith("/api/v8/") and not NEVER_ASKED.search(r["path"])]
    concrete = {re.sub(r"\{what\}", w, re.sub(r"\{(?!what)[^}]*\}", "iets", p)): p for p in paths for w in (("table", "at", "signals", "talks") if "{what}" in p else ("",))}
    res = subprocess.run(["node", str(HERE / "demo.mjs")], input=json.dumps(sorted(concrete)), capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    missing = [p for p, ok in json.loads(res.stdout).items() if not ok]
    assert not missing, f"run tests/v9_program/make_mock.py: {missing}"
    assert len(concrete) > 30


def test_the_answers_are_marked_and_carry_nothing_of_a_computer():
    text = (WEB / "mock_v8_data.json").read_text("utf-8")
    d = json.loads(text)
    assert "no real car" in d["about"] and "GET /api/v9/program/languages" in d["answers"]
    assert not re.search(r"/home/|/root/|/Users/|/tmp/|\b192\.168\.", text)
    assert "'./mock_v8.js'" in (WEB / "mock.js").read_text("utf-8")
