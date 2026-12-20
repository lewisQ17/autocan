"""ROLE C (understanding everywhere) UI checks: the browser verdict logic equals kb/ranges.py, the capability map keeps the safety
promises, layouts are kept per car, the demo data is generated from the kb, and (with playwright-core) the screens render at phone
and desktop width without errors or horizontal scroll."""
from __future__ import annotations

import itertools
import json
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "autocan" / "web"
HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node niet gevonden")

sys.path.insert(0, str(ROOT))
from autocan.kb import ranges  # noqa: E402
from autocan.kb.routes import payload  # noqa: E402


def node(script: str, stdin: str | None = None, timeout: int = 60) -> str:
    r = subprocess.run([NODE, "--no-warnings", str(HERE / script)], input=stdin, capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout


@pytest.mark.parametrize("rel", ["js/widgets.js", "js/help.js", "js/screens/live.js", "js/screens/dtc.js", "js/screens/discover.js",
                                 "js/screens/dashboards.js", "js/screens/ecus.js", "mock_v31_c.js"])
@needs_node
def test_module_parses(rel: str, tmp_path: Path) -> None:
    copy = tmp_path / (Path(rel).stem + ".mjs")
    copy.write_text((WEB / rel).read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run([NODE, "--check", str(copy)], check=True, capture_output=True, text=True, timeout=30)


def test_mock_data_is_generated_from_the_kb() -> None:
    r = subprocess.run([sys.executable, str(HERE / "gen_mock_data.py"), "--check"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, "mock_v31_c.js loopt achter op autocan/kb: draai tests/web_v31c/gen_mock_data.py"


@needs_node
def test_mock_exports_an_installer_and_serves_the_understanding_route() -> None:
    code = f"""import {{ install, UNDERSTANDING }} from {(WEB / 'mock_v31_c.js').as_uri()!r};
    const S = {{ conn: {{ state: 'connected' }} }};
    class HttpErr extends Error {{ constructor(s, c, m) {{ super(m); this.status = s; }} }}
    const r = install({{ S, HttpErr, Q: new URLSearchParams('fuel=diesel') }});
    const a = await r('GET', '/kb/understanding', ['kb', 'understanding'], {{}}, new URLSearchParams());
    const p = await r('GET', '/vehicle/profile', [], {{}}, new URLSearchParams());
    const none = await r('GET', '/iets-anders', [], {{}}, new URLSearchParams());
    console.log(JSON.stringify({{ same: a === UNDERSTANDING, fuel: p.fuel, none: none === undefined }}));"""
    out = subprocess.run([NODE, "--no-warnings", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"same": True, "fuel": "diesel", "none": True}


# ---------------------------------------------------------------- the browser verdicts equal the kb verdicts
SITUATIONS = [
    {}, {"rpm": 0}, {"rpm": 200, "speed": 0}, {"rpm": 800, "speed": 0, "coolant": 90, "run_time": 1500}, {"rpm": 800, "speed": 0, "coolant": 30, "run_time": 20},
    {"rpm": 2200, "speed": 80, "coolant": 92, "run_time": 1500}, {"rpm": 800, "speed": 0}, {"rpm": 800, "coolant": 90}, {"rpm": 900, "speed": 0, "run_time": 901},
    {"rpm": 1500, "speed": 0, "coolant": 74.9, "run_time": 899}, {"rpm": 3000, "speed": 120, "coolant": 100}, {"rpm": 0, "speed": 0, "coolant": 60},
]


def _cases() -> list[dict]:
    cases = []
    for e in ranges.RANGES.values():
        bounds = [b for r in e["rules"] for b in (r["lo"], r["hi"]) if b is not None] or [0, 50]
        values = sorted({*bounds, *(b - 0.1 for b in bounds), *(b + 0.1 for b in bounds), min(bounds) - 50, max(bounds) + 50}) + [None]
        for v, vals, fuel in itertools.product(values, SITUATIONS, (None, "benzine", "diesel")):
            cases.append({"key": e["key"], "pid": e["pid"], "value": v, "vals": vals, "fuel": fuel})
    cases += [{"key": k, "pid": None, "value": 5, "vals": SITUATIONS[3], "fuel": "benzine"} for k in ("afgeleid.accu", "module_voltage", "afgeleid.lambda", "geleerd.x")]
    cases += [{"key": "x", "pid": 0x7C, "value": 600, "vals": SITUATIONS[5], "fuel": "diesel"}]
    return cases


@needs_node
def test_browser_assess_equals_python_assess() -> None:
    cases = _cases()
    out = json.loads(node("parity.mjs", json.dumps({"payload": payload(), "cases": cases, "contexts": SITUATIONS})))
    assert len(out["out"]) == len(cases) and len(cases) > 1000
    bad = []
    for c, got in zip(cases, out["out"]):
        want = ranges.assess(c["key"], c["value"], c["vals"], pid=c["pid"], fuel=c["fuel"])
        want = {k: want[k] for k in ("verdict", "label_nl", "why_nl", "range_nl", "context_nl", "direction")}
        if got != want:
            bad.append((c, got, want))
    assert not bad, bad[:2]
    for vals, states in zip(SITUATIONS, out["ctx"]):
        assert states == sorted(ranges.context_states(vals)), vals


@needs_node
def test_browser_falls_back_to_the_ranges_on_each_pid() -> None:
    """Without GET /api/kb/understanding the verdicts still work: every PID in /api/pids carries its own range."""
    from autocan.kb import pids
    code = f"""import {{ makeAssessor }} from {(WEB / 'js' / 'widgets.js').as_uri()!r};
    const list = {json.dumps([p.as_dict() for p in pids.all()])};
    const a = makeAssessor(null, list, 'benzine');
    const vals = {{ rpm: 800, speed: 0, coolant: 90, run_time: 1500 }};
    console.log(JSON.stringify([a.assess('coolant_temp', 5, 91, vals).verdict, a.assess('x', 66, 12.5, vals).verdict, a.assess('speed', 13, 50, vals).verdict, a.assess('afgeleid.accu', null, 14.2, vals).verdict]));"""
    out = subprocess.run([NODE, "--no-warnings", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["normaal", "afwijkend", "onbekend", "normaal"]


# ---------------------------------------------------------------- capability map, graph helpers, layouts per car
@pytest.fixture(scope="module")
def units() -> dict:
    if NODE is None:
        pytest.skip("node niet gevonden")
    return json.loads(node("units.mjs"))


def test_module_kinds(units: dict) -> None:
    assert units["kinds"] == ["kritiek", "kritiek", "kritiek", "kritiek", "carrosserie", "carrosserie", "onbekend", "carrosserie", "onbekend"]


def test_critical_and_unknown_modules_are_never_writable(units: dict) -> None:
    c = units["cap"]
    for k in ("ecmNoSgw", "ecmSgw", "absSgw", "fcaUnknown", "nonFcaUnknown", "noDtcRead"):
        assert c[k]["coderen"] == "nee", k
    assert "alleen" in units["absWriteWhy"] and "altijd" in units["absWriteWhy"]


def test_security_gateway_blocks_clearing_and_writing(units: dict) -> None:
    c = units["cap"]
    assert c["ecmSgw"]["wissen"] == "nee" and c["absSgw"]["wissen"] == "nee" and c["bcmSgw"]["coderen"] == "nee"
    assert c["ecmNoSgw"]["wissen"] == "ja"
    assert "Security Gateway" in units["absIdWhy"]


def test_body_modules_need_write_services_switched_on(units: dict) -> None:
    c = units["cap"]
    assert c["bcmWriteOff"]["coderen"] == "nee" and c["bcmWriteOn"]["coderen"] == "misschien", "never a plain yes: only 'maybe, with backup'"


def test_unknown_stays_unknown(units: dict) -> None:
    c = units["cap"]
    assert c["fcaUnknown"]["wissen"] == "onbekend", "FCA from 2018 with an undetected gateway: we do not know"
    assert c["nonFcaUnknown"]["wissen"] == "misschien"
    assert c["noDtcRead"]["lezen"] == "onbekend" and c["bcmWriteOff"]["lezen"] == "onbekend"
    assert units["adapters"] == {"none": "onbekend", "one": "nee", "two": "misschien", "unk": "onbekend"}, "a second bus is never claimed as working"


def test_graph_helpers(units: dict) -> None:
    p = units["pearson"]
    assert p["lin"] == pytest.approx(1) and p["neg"] == pytest.approx(-1)
    assert p["flat"] is None and p["few"] is None, "no honest number without variation or data"
    r = units["possible"]
    assert r["u16"] == [-10, 16373.75] and r["s8"] == [-128, 127] and r["neg"] == [-255, 0]
    assert r["bad"] is None and r["tooLong"] is None


def test_multi_tiles_are_sanitized(units: dict) -> None:
    assert units["sanitize"] == [{"key": "rpm", "kind": "multi", "keys": ["rpm", "speed", "a", "b"]},
                                 {"key": "speed", "kind": "multi", "keys": ["speed"]}, {"key": "oil", "kind": "getal"}]


def test_layouts_are_kept_per_car(units: dict) -> None:
    assert units["legacy"] == {"last": "algemeen", "keys": ["algemeen"], "tiles": 1}
    assert all(g["keys"] for g in units["garbage"]) and units["garbage"][1]["last"] == "a"
    assert units["carOf"][0] is None and units["carOf"][1] is None and units["carOf"][2]["name"] == "Alfa Romeo (…2345)"
    s = units["switch"]
    assert s["v"] == 2 and s["last"] == "VIN-B-1234567890" and s["keys"] == ["VIN-A-1234567890", "VIN-B-1234567890", "algemeen"]
    assert "Auto A" in s["names"] and "Auto B" in s["names"]


def test_fuel_is_never_guessed(units: dict) -> None:
    assert units["fuel"] == ["diesel", "diesel", "benzine", None, None]


# ---------------------------------------------------------------- plain Dutch, honest promises
def _src(rel: str) -> str:
    return (WEB / rel).read_text(encoding="utf-8")


def test_dpf_card_is_honest_and_never_starts_a_regeneration() -> None:
    src = _src("js/screens/live.js")
    assert "is niet bevestigd" in src and "AutoCAN start zelf geen regeneratie" in src
    assert not re.search(r"post\([^)]*regener", src, re.I)
    g = _src("js/help.js")
    for key in ("dpf:", "regeneratie:", "sgw:", "tweedecan:", "merkspecifiek:", "richtwaarde:"):
        assert key in g
    assert "AutoCAN start geen regeneratie" in g


def test_garage_card_names_the_four_reasons() -> None:
    src = _src("js/screens/dtc.js")
    for t in ("Waarom ziet de garage meer dan ik?", "Algemeen of merkspecifiek", "Veel modules", "De Security Gateway", "Jouw adapter"):
        assert t.lower() in src.lower(), t
    assert "pinnen 12 en 13" in src


def test_new_visible_texts_avoid_technical_jargon() -> None:
    """Eenvoudig is for people who know nothing about cars: no NRC/DID/hex/DBC in the new plain texts."""
    for rel in ("js/screens/dtc.js", "js/screens/ecus.js", "js/screens/live.js"):
        src = _src(rel)
        for block in re.findall(r"(?:why|label|x|t):\s*'([^']{20,})'", src):
            assert not re.search(r"\b(NRC|DID|DBC|hex|payload|bitmask)\b", block), (rel, block)


def test_verdict_never_claims_without_a_range() -> None:
    src = _src("js/widgets.js")
    assert "STALE_VERDICT" in src and "Hiervoor hebben we geen richtwaarde" in src
    assert "if (!entry)" in src and "fuel !== 'benzine'" in src


# ---------------------------------------------------------------- browser run (playwright-core, installed Chrome)
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@needs_node
def test_screens_render_in_the_demo_backend(tmp_path: Path) -> None:
    port = _free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        r = subprocess.run([NODE, str(HERE / "ui_v31c.mjs"), f"http://127.0.0.1:{port}", str(tmp_path / "shots")], capture_output=True, text=True, timeout=420)
        if r.returncode == 77:
            pytest.skip("playwright-core niet beschikbaar")
        assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
        assert "ALL OK" in r.stdout
    finally:
        srv.terminate()
        srv.wait(timeout=10)
