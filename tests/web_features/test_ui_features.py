"""UI-FEATURES checks: the v3 screens parse, keep the safety promises in plain sight, keep the Eenvoudig texts jargon-free,
and (when playwright-core is available) render without errors at phone and desktop width."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "autocan" / "web"
SCREENS = WEB / "js" / "screens"
NEW = ("agents", "discover", "library", "functions", "garage", "export", "doctor")
EDITED = ("dtc", "live", "connect", "settings", "trips")
NODE = shutil.which("node")


def read(name: str) -> str:
    return (SCREENS / f"{name}.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", NEW + EDITED)
@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
def test_module_parses(name: str, tmp_path: Path) -> None:
    # --check needs a .mjs (or package type) to treat the file as an ES module.
    copy = tmp_path / f"{name}.mjs"
    copy.write_text(read(name), encoding="utf-8")
    subprocess.run([NODE, "--check", str(copy)], check=True, capture_output=True, text=True, timeout=30)


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
def test_mock_parses(tmp_path: Path) -> None:
    copy = tmp_path / "mock_v3_features.mjs"
    copy.write_text((WEB / "mock_v3_features.js").read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run([NODE, "--check", str(copy)], check=True, capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("name,export", [("agents", "AgentsScreen"), ("discover", "DiscoverScreen"), ("library", "LibraryScreen"),
                                         ("functions", "FunctionsScreen"), ("garage", "GarageScreen"), ("export", "ExportScreen"), ("doctor", "DoctorScreen")])
def test_screen_exports_what_the_shell_imports(name: str, export: str) -> None:
    assert re.search(rf"export function {export}\b", read(name))


def test_ai_settings_are_gone() -> None:
    src = read("settings")
    assert "./ai.js" not in src
    assert "ai_provider" not in src
    assert "AiSettings" not in src


def test_no_ai_as_product_word_in_new_screens() -> None:
    for name in NEW:
        assert not re.search(r"\bAI\b", read(name)), name


def test_agent_level_only_set_through_ui_put() -> None:
    src = read("agents")
    assert "put('/api/agent/level'" in src
    assert re.search(r"l\.n >= 3 && l\.n > \(level \?\? 0\)", src), "hogere niveaus moeten eerst bevestigd worden"


def test_every_level_is_explained() -> None:
    src = read("agents")
    for n in range(5):
        assert re.search(rf"\{{ n: {n}, name: t\('[^']+'\), short: t\('[^']*'\), can: t\('[^']{{30,}}'\)", src), f"niveau {n}"


def test_safety_relevant_function_requires_extra_confirmation() -> None:
    src = read("functions")
    assert "fn.safety_relevant" in src
    assert 'confirmDisabled=${!safetyAck}' in src
    assert "safety_confirm: true" in src


def test_compatibility_is_text_and_icon() -> None:
    src = read("library")
    for key in ("ja:", "deels:", "nee:"):
        assert key in src
    assert re.search(r"text: t\('Past bij je auto'\), icon:", src)


def test_function_states_never_guess() -> None:
    src = read("functions")
    assert "stateOf = (s) => STATE()[s] || STATE().onbekend" in src


def test_nothing_claims_to_work_on_a_real_car() -> None:
    # The sentence is said once on Thuis and on the screens that write or send (Functies' write dialog, Coderen); the rest says it does not guarantee.
    assert "Nog niet op een echte auto getest" in read("functions")
    assert "Nog nooit op een echte" in read("coding")
    assert "Reken er niet blind op" in read("discover")


# Texts a car owner reads in Eenvoudig mode. Technical terms appear only behind `expert` in these files.
JARGON_IN_PLAIN_TEXT = {
    "functions": ["ECU", "UDS", "DID", "NRC"],
    "doctor": ["ELM", "PID", "UDS", "baud"],
    "discover": ["ECU", "DBC", "bitrate"],
    "library": ["UDS", "ECU"],
    "garage": ["VIN", "ECU", "UDS"],
}


@pytest.mark.parametrize("name,terms", JARGON_IN_PLAIN_TEXT.items())
def test_plain_texts_avoid_jargon(name: str, terms: list[str]) -> None:
    src = read(name)
    # Only inspect text between tags and html attributes that show text; expert-gated blocks are stripped first.
    stripped = re.sub(r"\$\{expert[^`]*?`[^`]*`\}", "", src)
    visible = " ".join(re.findall(r">([^<>${}]+)<", stripped))
    for term in terms:
        assert not re.search(rf"\b{term}\b", visible), f"{name}: {term} in {visible[:200]}"


def test_gpx_export_and_route_svg_present() -> None:
    src = read("trips")
    assert "gpxText" in src and "routePath" in src and "application/gpx+xml" in src


def test_doctor_verdict_has_unknown_case() -> None:
    assert "VERDICT().onbekend" in read("doctor")


def test_browser_flows(tmp_path: Path) -> None:
    """Renders every feature screen in the demo backend at 390 and 1366 px; failures name the screen and width."""
    if NODE is None:
        pytest.skip("node niet gevonden")
    import http.server
    import socketserver
    import threading
    from functools import partial

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D102
            pass

    handler = partial(Quiet, directory=str(WEB))
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler) as srv:
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        out = tmp_path / "shots"
        res = subprocess.run([NODE, str(Path(__file__).with_name("ui_features.mjs")), f"http://127.0.0.1:{port}", str(out)],
                             capture_output=True, text=True, timeout=900)
        srv.shutdown()
    if res.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    print(res.stdout[-4000:])
    assert res.returncode == 0, res.stdout[-3000:] + res.stderr[-1000:]
