"""Static checks of package d (v6 screens): retired words, no hex colours / gradients / glow in v6-screens.css, no claims about a real car,
and every screen module loads in node with its outside imports stubbed."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.web.test_web_names import RETIRED, _allowed, _visible_lines

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WEB = ROOT / "autocan" / "web"
V6 = WEB / "js" / "screens" / "v6"
CSS = WEB / "css" / "v6-screens.css"
MOCK = WEB / "mock_v6.js"
NODE = shutil.which("node")

SCREENS = {
    "topology.js": "TopologyScreen", "module.js": "ModuleScreen", "service.js": "ServiceScreen",
}


def _my_js() -> list[Path]:
    return sorted(V6.glob("*.js")) + [MOCK]


def test_files_exist():
    for name in list(SCREENS) + ["model.js", "wizard.js", "module-ident.js", "module-dtc.js", "module-live.js",
                                 "module-actuators.js", "module-service.js", "module-coding.js"]:
        assert (V6 / name).is_file(), name
    assert CSS.is_file() and MOCK.is_file()


def test_no_retired_words_in_my_files():
    bad = []
    for p in _my_js():
        for n, line in _visible_lines(p):
            for pat, use in RETIRED.items():
                m = re.search(pat, line, re.I)
                if m and not _allowed(p, line, m):
                    bad.append(f"{p.name}:{n}: '{m.group(0)}' -> {use}")
    assert not bad, "\n".join(bad)


def test_never_claims_a_real_car_test():
    phrase = re.compile(r"op een echte auto getest|getest op (een|jouw) (echte )?auto", re.I)
    for p in _my_js():
        assert not phrase.search(p.read_text()), p.name


def test_css_uses_tokens_only_and_no_slop():
    css = CSS.read_text()
    body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", body), "hex colour in v6-screens.css: use tokens"
    assert not re.search(r"\b(rgba?|hsla?)\(", body), "raw colour function: use tokens"
    assert "gradient" not in body
    assert not re.search(r"text-shadow|blur\(|drop-shadow", body)
    assert not re.search(r"box-shadow\s*:\s*(?!none)", body), "no shadows/glow"
    assert not re.search(r"border-(left|right)\s*:\s*([2-9]|\d{2,})px", body), "no side stripes"
    for m in re.finditer(r"border-radius\s*:\s*([^;]+);", body):
        for v in re.findall(r"(\d+(?:\.\d+)?)px", m.group(1)):
            assert float(v) <= 4, m.group(0)
        assert "%" not in m.group(1) and "999" not in m.group(1), m.group(0)


def test_screens_export_the_contract_names():
    for f, name in SCREENS.items():
        assert re.search(rf"export function {name}\b", (V6 / f).read_text()), f


def test_screens_write_only_through_the_contract_routes():
    """Starting a run sends the run_token and confirm.approve; the screens never call write routes of other packages."""
    wiz = (V6 / "wizard.js").read_text()
    assert "run_token" in wiz and "approve: true" in wiz and "onbevestigd_ok" in wiz
    assert "/api/v6/runs/preflight" in wiz and "/stop" in wiz
    allj = "\n".join(p.read_text() for p in V6.glob("*.js"))
    assert "/api/uds" not in allj and "/api/tune" not in allj, "raw UDS / tune writes do not belong in the v6 screens"


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
def test_every_screen_module_loads_with_stubbed_dependencies():
    r = subprocess.run([NODE, "--no-warnings", str(HERE / "import_screens.mjs")], capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-3000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    for f, name in SCREENS.items():
        assert out[f] == ["function", name] or out[f][0] == "function", (f, out[f])
    assert out["mock_v6.js"] == "function"
    assert out["mock_checks"]["topology_modules"] == 9
    assert out["mock_checks"]["gateway_lock"] is True
    assert out["mock_checks"]["run_final"] in ("gelukt", "niet_te_controleren")
    assert out["mock_checks"]["learn_blocked"] is True
    assert out["mock_checks"]["clear_gateway_refused"] is True
    assert out["mock_checks"]["stop"] == "gestopt"
    assert out["mock_checks"]["unknown_path"] is None
