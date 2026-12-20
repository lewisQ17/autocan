"""Browser logic of the pro editor run in node (skipped without node): projection maths, selection helpers and the demo mock."""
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
const s = await import(u('js/screens/tune/pro/surface3d.js'));
const e = await import(u('js/screens/tune/pro/editor.js'));
const m = await import(u('mock_pro_editor.js'));
const out = {};
out.quads = s.surfaceQuads([[0, 1, 2], [3, 4, 5], [6, 7, 8]], 0.3, 0.6).map((q) => q.depth);
out.flat = s.surfacePoints([[5, 5], [5, 5]]).pts[0][0].z;
out.sel = e.selRect({ r: 2, c: 3 }, { r: 0, c: 1 });
out.pct = [e.pctLabel(e.pctOf(110, 100)), e.pctLabel(e.pctOf(1, 0))];
out.inSel = [e.inSel(out.sel, 1, 2), e.inSel(out.sel, 3, 2)];
const route = m.install({ HttpErr: Error });
const sess = await route('POST', '', ['tune', 'pro', 'editor', 'sessions'], { image: 'i', def: 'd', tables: ['Ontsteking_basis'] });
const op = await route('POST', '', ['tune', 'pro', 'editor', 'sessions', sess.id, 'op'], { table: 'Ontsteking_basis', op: 'add_pct', sel: { r0: 0, c0: 0, r1: 1, c1: 1 }, params: { value: 10 } });
out.changed = op.changed_cells.length;
const un = await route('POST', '', ['tune', 'pro', 'editor', 'sessions', sess.id, 'undo'], {});
out.undone = [un.done, un.tables['Ontsteking_basis'].changed];
// the demo editor uses the tables of the simulated definition (mock_tune.js) and edits X axis points like the backend
const packs = await route('GET', '', ['tune', 'pro', 'editor', 'packs'], {}, {});
out.packs = packs.items.map((p) => p.id);
const ax = await route('POST', '', ['tune', 'pro', 'editor', 'sessions', sess.id, 'axis'], { table: 'Ontsteking_basis', axis: 'x', index: 1, value: 1600 });
out.axis = [ax.tables['Ontsteking_basis'].x[1], ax.tables['Ontsteking_basis'].axis_changed.x];
try { await route('POST', '', ['tune', 'pro', 'editor', 'sessions', sess.id, 'axis'], { table: 'Ontsteking_basis', axis: 'x', index: 1, value: 999999 }); out.mono = 'accepted'; } catch (err) { out.mono = 'refused'; }
const es = await route('GET', '', ['tune', 'pro', 'editor', 'sessions', sess.id, 'editset'], {}, {});
out.axisEdits = es.axis_count;
console.log(JSON.stringify(out));
"""


def test_js_helpers_and_mock(tmp_path):
    f = tmp_path / "t.mjs"
    f.write_text(SCRIPT, encoding="utf-8")
    r = subprocess.run([NODE, str(f), str(ROOT)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["quads"] == sorted(out["quads"], reverse=True) and len(out["quads"]) == 4     # far to near
    assert out["flat"] == 0
    assert out["sel"] == {"r0": 0, "c0": 1, "r1": 2, "c1": 3}
    assert out["pct"][0].startswith("+10") and out["pct"][1] == "—"
    assert out["inSel"] == [True, False]
    assert out["changed"] == 4 and out["undone"] == [True, 0]
    assert out["packs"] == ["cat:begrenzers"], "demo packs follow the simulated definition (more than one allowed table)"
    assert out["axis"] == [1600, [1]] and out["mono"] == "refused" and out["axisEdits"] == 1


def test_pro_editor_measures_check_and_apply_against_the_chosen_profile():
    """Found by the real-backend click-through: without a profile the backend measures against "standaard", which allows no change at
    all, so the Pro-editor could never make a new image. The chooser offers the same profile select as the table editor and the editor
    sends it to the check and to the apply."""
    editor = (ROOT / "js" / "screens" / "tune" / "pro" / "editor.js").read_text(encoding="utf-8")
    slots = (ROOT / "js" / "screens" / "tune" / "pro" / "slots.js").read_text(encoding="utf-8")
    assert "PRO.check(sess.id, profile, axisOk)" in editor
    assert "...(profile ? { profile } : {})" in editor and "post('/api/tune/apply', body" in editor
    assert "useProfile(sel.base)" in slots and "aria-label=${t('Profiel voor de grenzen')}" in slots and "profile=${profile}" in slots
