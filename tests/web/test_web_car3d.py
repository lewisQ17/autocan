"""Car3D (web/js/car3d.js): the 3D car. Static checks on the sources, the vendored three.js and the shell wiring, plus a browser run
(node + playwright, headless Chrome with software WebGL) against tests/web/car3d_harness.html: the canvas draws, every zone selects from the
button list, a click on the projected engine selects 'motor', a selection turns on the x-ray, reduced motion, an idle render loop,
no sideways scroll at 390 px, and the fallback without WebGL."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import struct
import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

ROOT = WEB.parent.parent
JS = WEB / "js"
MODULES = ["car3d.js", "car3d-scene.js", "car3d-data.js", "car3d-model.js", "car3d-screens.js", "car3d-materials.js", "car3d-env.js"]
BAKE = ROOT / "scripts" / "car3d"
ASSETS = WEB / "assets"
VENDOR = WEB / "vendor" / "three"


def baked(name):
    raw = gzip.decompress((ASSETS / name).read_bytes())
    n = struct.unpack("<I", raw[:4])[0]
    return json.loads(raw[4:4 + n]), len(raw) - 4 - n


def test_the_baked_car_matches_its_sources():
    """The app only gets finished data: a change in scripts/car3d must be followed by `node scripts/car3d/bake.mjs`."""
    src = re.search(r"SOURCES = \[(.*?)\]", (BAKE / "bake.mjs").read_text(encoding="utf-8")).group(1)
    h = hashlib.sha256()
    for f in re.findall(r"'([^']+)'", src):
        h.update((BAKE / f).read_bytes().replace(b"\r\n", b"\n"))
    head, size = baked("car3d-model.bin")
    assert head["src"] == h.hexdigest(), "run: node scripts/car3d/bake.mjs"
    assert head["rays"] >= 400, "this was a quick bake (coarse light): run node scripts/car3d/bake.mjs without options"
    for m in head["meshes"]:
        wide = 4 if m["wide"] else 2
        assert m["p"] + m["n"] * 8 <= size and m["q"] + m["n"] * 8 <= size and m["x"] + m["i"] * wide <= size, m["kind"]
    cabin = sum(m["i"] // 3 for m in head["meshes"] if m["zone"] in ("interieur", "stuur", "klimaat"))
    assert cabin > 100_000, f"the cabin is there in full detail ({cabin} triangles)"
    masks, msize = baked("car3d-masks.bin")
    assert [m["k"] for m in masks["masks"]] == ["side", "top", "front", "rear"] and sum(m["w"] * m["h"] * 4 for m in masks["masks"]) == msize
    assert (ASSETS / "car3d-model.bin").stat().st_size + (ASSETS / "car3d-masks.bin").stat().st_size < 3_000_000, "small enough for a phone on the wifi"


def test_shader_and_mask_painter_use_the_same_frames():
    pick = lambda p: re.search(r"export const MASK = \{(.*?)\}", p.read_text(encoding="utf-8")).group(1).replace(" ", "")
    assert pick(JS / "car3d-materials.js") == pick(BAKE / "body.js")


def test_car3d_files_are_wired_into_the_shell():
    assert all((JS / m).is_file() for m in MODULES) and (WEB / "css" / "car3d.css").is_file()
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert html.index('href="css/carviz.css"') < html.index('href="css/car3d.css"')
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "const CACHE = 'autocan-shell-v6'" in sw
    for f in ["css/car3d.css", "js/car3d.js", "js/car3d-data.js", "assets/car3d-model.bin", "assets/car3d-masks.bin", "vendor/three/three.module.min.js", "vendor/three/OrbitControls.js"]:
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
        assert any(m["zone"] == zid for m in baked("car3d-model.bin")[0]["meshes"]), f"no mesh for {zid}"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_car3d_in_the_browser():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(ROOT)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/tests/web/car3d_harness.html")
        r = subprocess.run([NODE, str(HERE / "ui_car3d.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=1800, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
