"""Demo mock and component syntax of the 'Eigen leesmethode' screen, run in node (skipped without node)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")
WEB = Path(__file__).resolve().parents[4] / "autocan" / "web"
P = "['tune', 'pro', 'ownread'"

SCRIPT = """
const m = await import('file://' + process.argv[1] + '/mock_pro_ownread.js');
class HttpErr extends Error { constructor(s, c, msg) { super(msg); this.status = s; this.code = c; } }
const route = m.install({ HttpErr, now: () => 1 });
const out = {};
const R = (method, tail, body) => route(method, '', ['tune', 'pro', 'ownread', ...tail], body || {}, {});
out.other = await route('GET', '', ['tune', 'status'], {}, {});
const st = await R('GET', ['status']);
out.keys = st.key_files.map((k) => k.approved);
out.hasText = st.notes_nl.length > 0 && st.cannot_nl.length > 0 && typeof st.warning_nl === 'string';
try { await R('POST', ['configs'], { name: 'Sleutelmodule', kind: 'motor', tx_id: '0x7E0' }); out.bad = false; } catch (e) { out.bad = e.status; }
const cfg = await R('POST', ['configs'], { name: 'Mijn motor', kind: 'motor', tx_id: '0x7E0', session: 2, memory_base: '0x0', image_size: 4096, read_regions: [[0, 4095]], read_service: 0x23 });
out.id = /^or_[0-9a-f]{12}$/.test(cfg.id);
const probe = await R('POST', ['configs', cfg.id, 'probe']);
out.probe = probe.outcome;
const job = await R('POST', ['configs', cfg.id, 'read']);
out.job = job.state;
let j = await R('GET', ['job']);
for (let i = 0; i < 20 && j.state === 'running'; i++) j = await R('GET', ['job']);
out.final = [j.state, typeof j.image.id, j.progress];
out.listed = (await R('GET', ['status'])).configs.length;
await R('DELETE', ['configs', cfg.id]);
out.after = (await R('GET', ['status'])).configs.length;
console.log(JSON.stringify(out));
"""


def test_mock_routes():
    r = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT, str(WEB)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"hasText": True, "keys": [True, False], "bad": 400, "id": True, "probe": "doorgelaten", "job": "running",
                   "final": ["done", "string", 1], "listed": 1, "after": 0}


@pytest.mark.parametrize("rel", ["js/screens/tune/pro/ownread.js", "mock_pro_ownread.js", "js/screens/tune/pro/slots.js", "js/screens/tune/overview.js", "mock.js"])
def test_module_syntax(rel):
    src = (WEB / rel).read_text(encoding="utf-8")
    r = subprocess.run([NODE, "--check", "--input-type=module"], input=src, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_wired_in():
    assert "ownread: [() => import('./ownread.js')" in (WEB / "js/screens/tune/pro/slots.js").read_text(encoding="utf-8")
    assert "'ownread'" in (WEB / "mock.js").read_text(encoding="utf-8")
    assert 'part="ownread"' in (WEB / "js/screens/tune/overview.js").read_text(encoding="utf-8")


def test_screen_text_is_honest_and_has_no_bypass_howto():
    src = (WEB / "js/screens/tune/pro/ownread.js").read_text(encoding="utf-8")
    assert "AutoCAN levert geen sleutels" in src and "Alleen lezen" in src
    assert "Instellingen" in src and "Gateway-proef" in src and "Uitlezen" in src
    low = src.lower()
    assert "seed-key" not in low and "seedkey" not in low
