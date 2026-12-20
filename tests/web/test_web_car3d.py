"""Car3D (web/js/car3d.js): the 3D car. Static checks on the sources, the vendored three.js and the shell wiring, plus a browser run
(node + playwright, headless Chrome with software WebGL) against tests/web/car3d_harness.html: the canvas draws, every zone selects from the
button list, a click on the projected engine selects 'motor', a selection turns on the x-ray, reduced motion, an idle render loop,
no sideways scroll at 390 px, and the fallback without WebGL."""
from __future__ import annotations

import re
import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

ROOT = WEB.parent.parent
JS = WEB / "js"
MODULES = ["car3d.js", "car3d-scene.js", "car3d-model.js", "car3d-body.js", "car3d-decals.js", "car3d-materials.js", "car3d-env.js"]
VENDOR = WEB / "vendor" / "three"


def test_car3d_files_are_wired_into_the_shell():
    assert all((JS / m).is_file() for m in MODULES) and (WEB / "css" / "car3d.css").is_file()
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert html.index('href="css/carviz.css"') < html.index('href="css/car3d.css"')
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "const CACHE = 'autocan-shell-v5'" in sw
    for f in ["css/car3d.css", "js/car3d.js", "vendor/three/three.module.min.js", "vendor/three/OrbitControls.js"]:
        assert f"'{f}'" in sw, f


def test_three_is_vendored_for_offline_use():
    assert (VENDOR / "three.module.min.js").stat().st_size > 400_000
    lic = (VENDOR / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in lic and "three.js authors" in lic
    for p in VENDOR.glob("*.js"):
        for spec in re.findall(r"""\b(?:from|import)\s*["']([^"'\s]+)["']""", p.read_text(encoding="utf-8")):
            assert spec.startswith("."), f"{p.name} imports bare specifier {spec!r} (no import map, no build step)"
    assert "three 0.160.0" in (WEB / "vendor" / "VERSIONS.txt").read_text(encoding="utf-8")


def test_car3d_uses_tokens_only_and_respects_reduced_motion():
    css = (WEB / "css" / "car3d.css").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css), "car3d.css must use the app.css tokens, no literal colours"
    assert "prefers-reduced-motion: reduce" in css
    src = (JS / "car3d.js").read_text(encoding="utf-8")
    assert "export function Car3D" in src and "export function webglAvailable" in src
    assert "window.__" not in src and "window.__" not in (JS / "car3d-scene.js").read_text(encoding="utf-8"), "no test globals in production code"
    scene = (JS / "car3d-scene.js").read_text(encoding="utf-8")
    assert "Math.min(window.devicePixelRatio || 1, 2)" in scene, "devicePixelRatio is capped at 2"
    for needle in ("visibilitychange", "IntersectionObserver", "forceContextLoss", "controls.dispose()"):
        assert needle in scene, needle


def test_car3d_has_every_zone_of_the_2d_car():
    ids = re.search(r"export const ZONE_IDS = \[(.*?)\]", (JS / "carviz.js").read_text(encoding="utf-8"), re.S).group(1)
    ids = re.findall(r"'(\w+)'", ids)
    model = (JS / "car3d-model.js").read_text(encoding="utf-8")
    ml = re.search(r"export const ZONE_IDS = \[(.*?)\]", model, re.S).group(1)
    assert re.findall(r"'(\w+)'", ml) == ids
    for zid in ids:
        assert f"'{zid}'" in model and len(re.findall(rf"add\('{zid}'", model)) >= 1, f"no mesh for {zid}"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_car3d_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(ROOT)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/tests/web/car3d_harness.html")
        r = subprocess.run([NODE, str(HERE / "ui_car3d.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
