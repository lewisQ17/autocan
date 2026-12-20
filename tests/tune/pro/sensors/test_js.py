"""Demo mock and component syntax of the sensors + dyno screens, run in node (skipped without node)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")
WEB = Path(__file__).resolve().parents[4] / "autocan" / "web"

SCRIPT = """
const m = await import('file://' + process.argv[1] + '/mock_pro_sensors.js');
class HttpErr extends Error { constructor(s, c, msg) { super(msg); this.status = s; } }
const route = m.install({ HttpErr, now: () => 1 });
const out = {};
out.other = await route('GET', '', ['tune', 'status'], {}, {});
await route('PUT', '', ['tune', 'pro', 'sensors'], { channels: [{ id: 'a', type: 'aem_xseries' }] }, {});
out.ch = (await route('GET', '', ['tune', 'pro', 'sensors'], {}, {})).channels.length;
try { await route('PUT', '', ['tune', 'pro', 'sensors'], { channels: [{ id: 'a', type: 'innovate_mts' }] }, {}); out.refused = false; } catch (e) { out.refused = e.status; }
out.label = (await route('POST', '', ['tune', 'pro', 'dyno', 'analyze'], { log: 'x' }, {})).label_nl;
console.log(JSON.stringify(out));
"""


def test_mock_routes():
    r = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT, str(WEB)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"ch": 1, "refused": 400, "label": "Schatting, geen meting"}


@pytest.mark.parametrize("rel", ["js/screens/tune/pro/sensors.js", "js/screens/tune/pro/dyno.js", "mock_pro_sensors.js"])
def test_module_syntax(rel):
    src = (WEB / rel).read_text(encoding="utf-8")
    r = subprocess.run([NODE, "--check", "--input-type=module"], input=src, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_bad_frames_label_is_not_checksum_for_can_types():
    src = (Path(__file__).resolve().parents[4] / "autocan/web/js/screens/tune/pro/sensors.js").read_text()
    assert "badLabel" in src and "onverwachte lengte" in src
    assert "met foute controlesom` : ''" not in src


def test_warmup_removes_old_lambda_from_bus_and_link_stays_alive():
    from tests.tune.pro.sensors.test_spartan3 import hub, sx
    bus, h = hub()
    h.set_channels([{"id": "sp", "type": "spartan3_can"}])
    h.feed_frame(sx.sim_spartan3_frame(0.9))
    assert bus.get("ext_lambda").value == pytest.approx(0.9)
    t_ok = h.channels["sp"].last_t
    h.feed_frame(sx.sim_spartan3_frame(0.9, temp_c=300))
    assert bus.get("ext_lambda") is None and bus.get("ext_afr") is None   # a sensor that is not measuring leaves no number behind
    assert h.channels["sp"].last_t is not None and h.channels["sp"].last_t >= t_ok   # warming up is not a lost link
    assert "unpublish" in sx.__doc__ or "verwijderd" in sx.__doc__


ISP2_SCRIPT = """
const m = await import('file://' + process.argv[1] + '/mock_pro_sensors.js');
class HttpErr extends Error { constructor(s, c, msg) { super(msg); this.status = s; } }
const route = m.install({ HttpErr, now: () => 1 });
await route('PUT', '', ['tune', 'pro', 'sensors'], { channels: [{ id: 'iv', type: 'innovate_isp2', address: '/dev/x' }] }, {});
const v = await route('GET', '', ['tune', 'pro', 'sensors'], {}, {});
const p = (await route('GET', '', ['tune', 'pro', 'sensors', 'protocols'], {}, {})).items.find((x) => x.id === 'innovate_isp2');
console.log(JSON.stringify({ n: v.channels.length, state: v.channels[0].state, proto: p && p.status, archive: p && p.bron.includes('web.archive.org') }));
"""


def test_mock_accepts_innovate_isp2():
    r = subprocess.run([NODE, "--input-type=module", "-e", ISP2_SCRIPT, str(WEB)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {"n": 1, "state": "ok", "proto": "ingebouwd", "archive": True}


def test_isp2_form_and_labels_in_ui():
    src = (WEB / "js/screens/tune/pro/sensors.js").read_text(encoding="utf-8")
    assert "['innovate_isp2'," in src and "innovate_isp2: {" in src            # type choice + blank form
    assert "ty === 'innovate_isp2' ? t('met onbekend pakketformaat')" in src          # badLabel per type
    assert "type === 'innovate_isp2' && html" in src and "luistert alleen" in src
    assert "ISP1" in src
