"""Checksums screen module loads in node and its demo mock answers every route (skipped without node)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")
ROOT = Path(__file__).resolve().parents[4] / "autocan" / "web"

SCRIPT = """
const u = (p) => 'file://' + process.argv[2] + '/' + p;
const c = await import(u('js/screens/tune/pro/checksums.js'));
const m = await import(u('mock_pro_checksums.js'));
class HttpErr extends Error { constructor(s, code, msg) { super(msg); this.status = s; } }
const route = m.install({ HttpErr });
const out = { component: typeof c.default };
const list = await route('GET', '', ['tune', 'checksums']);
out.mm10ja = list.coverage.find((r) => r.family === 'mm10ja').checksum;
out.algos = (await route('GET', '', ['tune', 'checksums', 'algorithms'])).items.length;
out.before = (await route('POST', '', ['tune', 'checksums', 'report'], { image: 'a', plugin: 'vwflash_simos18_1' })).ok;
out.fix = (await route('POST', '', ['tune', 'checksums', 'fix'], { image: 'a', plugin: 'vwflash_simos18_1' })).unchanged;
out.after = (await route('POST', '', ['tune', 'checksums', 'report'], { image: 'a', plugin: 'vwflash_simos18_1' })).ok;
try { await route('POST', '', ['tune', 'checksums', 'fix'], { image: 'a', plugin: 'medc17_rapport' }); out.medfix = 'ok'; } catch (e) { out.medfix = e.status; }
out.other = await route('GET', '', ['tune', 'formats']);
console.log(JSON.stringify(out));
"""


def test_component_and_mock(tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(SCRIPT, encoding="utf-8")
    r = subprocess.run([NODE, str(f), str(ROOT)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["component"] == "function" and out["mm10ja"] == "nee" and out["algos"] >= 3
    assert out["before"] is False and out["fix"] is False and out["after"] is True
    assert out["medfix"] == 400 and "other" not in out
