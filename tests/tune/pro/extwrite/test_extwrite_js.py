"""Demo mock and component syntax of the 'Schrijven met een extern toestel' screen, run in node (skipped without node)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")
WEB = Path(__file__).resolve().parents[4] / "autocan" / "web"

SCRIPT = """
const m = await import('file://' + process.argv[1] + '/mock_pro_extwrite.js');
class HttpErr extends Error { constructor(s, c, msg) { super(msg); this.status = s; } }
const route = m.install({ HttpErr, now: () => 1 });
const out = {};
out.other = await route('GET', '', ['tune', 'status'], {}, {});
const job = await route('POST', '', ['tune', 'pro', 'extwrite', 'jobs'], { image: 'a'.repeat(64) }, {});
out.done0 = job.checklist_done;
try { await route('POST', '', ['tune', 'pro', 'extwrite', 'jobs', job.id, 'finish'], {}, {}); out.refused = false; } catch (e) { out.refused = e.status; }
await route('POST', '', ['tune', 'pro', 'extwrite', 'jobs', job.id, 'checklist'], { power_ok: 'lader', serial: 'X', backup_kept: true, tool: 'T', mode: 'bench' }, {});
await route('POST', '', ['tune', 'pro', 'extwrite', 'jobs', job.id, 'snapshot', 'before'], {}, {});
const a = await route('POST', '', ['tune', 'pro', 'extwrite', 'jobs', job.id, 'snapshot', 'after'], {}, {});
out.states = [...new Set(a.comparison.rows.map((r) => r.state))];
out.state = (await route('POST', '', ['tune', 'pro', 'extwrite', 'jobs', job.id, 'finish'], {}, {})).state;
console.log(JSON.stringify(out));
"""


def test_mock_routes():
    r = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT, str(WEB)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"done0": False, "refused": 400, "states": ["gelijk"], "state": "afgerond"}


@pytest.mark.parametrize("rel", ["js/screens/tune/pro/extwrite.js", "mock_pro_extwrite.js", "js/screens/tune/write.js", "js/screens/tune/pro/slots.js"])
def test_module_syntax(rel):
    src = (WEB / rel).read_text(encoding="utf-8")
    r = subprocess.run([NODE, "--check", "--input-type=module"], input=src, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
