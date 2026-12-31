"""Checks for the browser UI (autocan/web): offline-safe assets, module graph, JS syntax, and headless-browser
end-to-end runs against the mock backend and against a tiny real HTTP/WS server (tests/web/fake_server.py).

Browser tests need node + playwright-core (+ Chrome or a Playwright Chromium); they are skipped otherwise.
"""
from __future__ import annotations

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

OWN_JS = sorted(p for p in WEB.rglob("*.js") if "vendor" not in p.parts)
ALL_TEXT = OWN_JS + [WEB / "index.html", WEB / "css" / "app.css"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, timeout: float = 10.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status == 200:
                    return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"server did not start: {url}")


# ------------------------------------------------------------------ static checks
def test_required_files_exist():
    for rel in ["index.html", "mock.js", "css/app.css", "js/boot.js", "js/main.js", "js/app.js", "js/api.js",
                "vendor/preact.module.js", "vendor/hooks.module.js", "vendor/htm.module.js",
                "vendor/uPlot.esm.js", "vendor/uPlot.min.css", "js/help.js", "js/search.js", "js/widgets.js",
                "js/screens/home.js", "js/screens/dashboards.js", "manifest.webmanifest", "sw.js", "icons/icon-192.png",
                "icons/icon-512.png", "icons/icon-maskable-512.png"]:
        assert (WEB / rel).is_file(), rel


@pytest.mark.parametrize("path", ALL_TEXT, ids=lambda p: str(p.relative_to(WEB)))
def test_no_network_assets(path: Path):
    """Offline in a car: nothing may load from the internet."""
    src = path.read_text(encoding="utf-8")
    bad = re.findall(r"""(?:from\s+|import\s*\(\s*|src=|href=|url\()\s*['"]?(https?://|//)""", src)
    assert not bad, f"{path.name} loads a remote resource"
    assert not any(h in src for h in ("fonts.googleapis", "cdn.jsdelivr", "unpkg.com", "cdnjs"))


def test_vendor_has_no_bare_imports():
    for p in (WEB / "vendor").glob("*.js"):
        for spec in re.findall(r"""\b(?:from|import)\s*["']([^"'\s]+)["']""", p.read_text(encoding="utf-8")):
            assert spec.startswith("."), f"{p.name} imports bare specifier {spec!r}"


def test_module_graph_resolves():
    for p in OWN_JS:
        for spec in re.findall(r"""(?:^|\s)(?:import|export)[^'"]*?from\s+['"]([^'"]+)['"]|import\(\s*['"]([^'"]+)['"]""",
                               p.read_text(encoding="utf-8"), flags=re.M):
            spec = spec[0] or spec[1]
            if spec.startswith("."):
                assert (p.parent / spec).resolve().is_file(), f"{p.relative_to(WEB)} -> {spec}"


def test_real_path_does_not_depend_on_mock():
    users = [p.relative_to(WEB) for p in OWN_JS if "mock.js" in p.read_text(encoding="utf-8") and p.name != "mock.js"]
    assert "mock_v2" not in (WEB / "js" / "main.js").read_text(encoding="utf-8")
    assert [str(u) for u in users] == ["js/boot.js"], users
    boot = (WEB / "js" / "boot.js").read_text(encoding="utf-8")
    assert "get('mock') === '1'" in boot


def test_no_raw_html_injection_of_data():
    """Only icons.js may use dangerouslySetInnerHTML (constant SVG paths)."""
    for p in OWN_JS:
        if "dangerouslySetInnerHTML" in p.read_text(encoding="utf-8"):
            assert p.name == "icons.js", p


@pytest.mark.skipif(not NODE, reason="node not installed")
@pytest.mark.parametrize("path", OWN_JS, ids=lambda p: str(p.relative_to(WEB)))
def test_js_syntax(path: Path, tmp_path):
    module = tmp_path / f"{path.stem}.mjs"              # .mjs = checked as a module in every version of node
    module.write_bytes(path.read_bytes())
    r = subprocess.run([NODE, "--check", str(module)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


# ------------------------------------------------------------------ v2 contract checks
V2_SCREENS = ["drive", "trips", "scripts", "coding"]


def _shell_source() -> str:
    """app.js plus the hub files (screens/hubs/*.js) that mount the screens into their routes and tabs."""
    parts = [(WEB / "js" / "app.js").read_text(encoding="utf-8")]
    parts += [p.read_text(encoding="utf-8") for p in sorted((WEB / "js" / "screens" / "hubs").glob("*.js"))]
    return "\n".join(parts)


def test_v2_screens_exist_and_are_routed():
    app = _shell_source()
    for name in V2_SCREENS:
        assert (WEB / "js" / "screens" / f"{name}.js").is_file(), name
        assert f"/{name}.js" in app, name
    assert "EstopFab" in app, "noodstop must be mounted by the shell, so it is on every screen"


def test_noodstop_is_one_tap():
    estop = (WEB / "js" / "estop.js").read_text(encoding="utf-8")
    assert "export async function tripEstop" in estop
    trip = estop[estop.index("export async function tripEstop"):estop.index("export function EstopFab")]
    assert "ask(" not in trip, "stopping must not ask for confirmation; releasing does"
    assert "confirm: true" in estop


def test_editor_has_no_example_gallery_the_library_has_the_examples():
    """M2: ready-made scripts live in the Bibliotheek only. The editor links there (no second list of examples); that nothing got lost
    is pinned in tests/scriptlib/test_library_names_one.py."""
    src = (WEB / "js" / "screens" / "scripts.js").read_text(encoding="utf-8")
    assert "export const EXAMPLES" not in src and "Gebruik dit voorbeeld" not in src
    assert "Begin vanuit de bibliotheek" in src and "#scripts?tab=bibliotheek" in src
    alerts = (WEB / "js" / "screens" / "alerts.js").read_text(encoding="utf-8")
    assert "Meer voorbeelden in de Bibliotheek" in alerts


def test_ui_reads_the_fields_the_coding_backend_sends():
    cat = pytest.importorskip("autocan.kb.coding_giulia")
    js = cat.CATALOG[0].to_json()
    for field in ("key", "byte", "name", "effect", "risk", "mask", "values", "prerequisites", "notes", "plannable", "refusal"):
        assert field in js, field


def test_learned_flags_known_to_ui_cover_guard():
    guard = pytest.importorskip("autocan.session.guard")
    # The flags are shown wherever learned actions appear (v2 Leren, v3 Ontdekken); the text stays with the screen that uses them.
    src = "\n".join(p.read_text(encoding="utf-8") for p in (WEB / "js" / "screens").glob("*.js"))
    for flag in guard.BLOCKING_FLAGS:
        assert f"{flag}:" in src, flag


def test_mock_labels_itself_demo():
    assert "S.demo = true" in (WEB / "mock_v2.js").read_text(encoding="utf-8")


# ------------------------------------------------------------------ v3 contract checks (docs/V3.md)
FEATURE_SCREENS = {"agents": "AgentsScreen", "discover": "DiscoverScreen", "library": "LibraryScreen", "functions": "FunctionsScreen",
                   "garage": "GarageScreen", "export": "ExportScreen", "doctor": "DoctorScreen"}


def test_v3_navigation_matches_contract():
    app = (WEB / "js" / "app.js").read_text(encoding="utf-8")
    assert "export const PRIMARY = ['home', 'dtc', 'drive', 'dash']" in app
    for gone in ("./screens/learn.js", "./screens/ai.js", "label: 'AI'", "label: 'Leren'"):
        assert gone not in app, gone
    assert "EstopFab" in app and "EstopBanner" in app, "noodstop must stay in the shell"
    groups = app[app.index("export const NAV_GROUPS"):app.index("];", app.index("export const NAV_GROUPS"))]
    for gone in ("'live'", "'overview'", "'trips'", "'library'", "'alerts'", "'doctor'", "'agents'", "'can'", "'rec'", "'coding'", "'perf'", "'selftests'"):
        assert gone not in groups, f"{gone} is a tab now, not a menu item"
    # One navigation source (tree, Meer sheet, location line): six groups with fixed ids; Rondleiding is an item of the Hulp group.
    assert re.findall(r"\{ id: '(\w+)', title: ", groups) == ["voertuig", "diagnose", "service", "coderen", "gegevens", "hulp"]
    assert "items: ['home', 'connect', 'topologie', 'garage', 'buying', 'kilometer']" in groups
    assert "'overige'" not in groups and "action: 'tour'" in groups
    # Fourteen screens remain (samenvoegplan) plus Tunen (docs/V4.md); the old ids are redirects to a tab (tests below).
    for route in ("home", "dtc", "drive", "dash", "connect", "garage", "buying", "export", "scripts", "functions", "discover", "settings", "woorden", "ecus", "tune"):
        assert f"id: '{route}'" in app, route
        assert f"'{route}'" in groups, f"{route} must be reachable from the menu"
    # ... plus the seven v6 workbench screens (docs/V6.md): topologie, module, service, displays, rapport, leren, vervangen
    routes = app[app.index("export const ROUTES = ["):app.index("];", app.index("export const ROUTES = ["))]
    assert len(re.findall(r"^  \{ id: '", routes, flags=re.M)) == 27, "fifteen routes + seven workbench routes + five v7 screens (incl. bijdragen)"


@pytest.mark.parametrize("name,export", FEATURE_SCREENS.items())
def test_feature_screens_are_routed_and_export_what_the_shell_imports(name: str, export: str):
    assert re.search(rf"import\('(\./|\.\./)(screens/)?{name}\.js'\)", _shell_source()), name
    path = WEB / "js" / "screens" / f"{name}.js"
    if not path.is_file():
        pytest.skip(f"{name}.js is delivered by UI-FEATURES")
    assert re.search(rf"export\s+(async\s+)?(function|const|class)\s+{export}\b", path.read_text(encoding="utf-8")), export


def test_service_worker_cache_was_bumped_for_the_tab_merge():
    src = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "const CACHE = 'autocan-shell-v6'" in src, "old phones must not mix cached old screens with the new app.js"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_redirect_table_covers_every_old_screen_and_points_at_real_tabs():
    import json
    nav = (WEB / "js" / "nav.js").as_uri()
    code = f"""import {{ REDIRECTS, TABS, resolveHash, parseHash }} from {nav!r};
    const routes = ['home','dtc','drive','dash','connect','garage','buying','export','scripts','functions','discover','settings','woorden','ecus','tune'];
    const r = (h, expert) => resolveHash(h, {{ expert, routeIds: routes }});
    console.log(JSON.stringify({{
      redirects: REDIRECTS, tabs: Object.fromEntries(Object.entries(TABS).map(([k, v]) => [k, v.map((t) => t.id)])),
      library: r('#library?leer=x', false), scripts: r('#scripts', false), scriptsTab: r('#scripts?tab=bibliotheek', false),
      canSimple: r('#can', false), canExpert: r('#can', true), plain: r('#dtc', false), unknown: r('#nope', true), empty: r('', true),
      slash: r('#/live', true),
    }}));"""
    v = json.loads(_node_eval(code))
    old_ids = {"overview", "live", "trips", "perf", "selftests", "scripts", "library", "alerts", "coding", "can", "rec", "doctor", "agents"}
    assert set(v["redirects"]) == old_ids
    for old, red in v["redirects"].items():
        assert red["tab"] in v["tabs"][red["route"]], old
    assert v["library"] == {"route": "scripts", "canonical": "scripts?leer=x&tab=bibliotheek"}, "query kept, tab added"
    assert v["scripts"]["canonical"] == "scripts?tab=eigen" and v["scriptsTab"] == {"route": "scripts", "canonical": None}
    assert v["canExpert"]["canonical"] == "discover?tab=monitor"
    assert v["canSimple"] == {"route": "discover", "canonical": "discover?tab=monitor"}, "the address keeps the Expert tab; the screen shows the first tab in Eenvoudig"
    assert v["plain"] == {"route": "dtc", "canonical": None}
    assert v["unknown"]["route"] is None and v["empty"]["route"] is None
    assert v["slash"]["canonical"] == "dash?tab=waarden"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_battery_has_one_source_and_one_text():
    import json
    bat = (WEB / "js" / "battery.js").as_uri()
    fmt = (WEB / "js" / "format.js").as_uri()
    code = f"""import {{ pickBattery }} from {bat!r};
    import {{ batteryLevel, BATT_TEXT, batteryInfo }} from {fmt!r};
    console.log(JSON.stringify({{
      live: pickBattery({{ v: 14.2, t: 5 }}, {{ v: 14.1, t: 1 }}), scan: pickBattery(null, {{ v: 12.5, t: 1 }}), none: pickBattery(null, {{ v: null }}),
      bad: pickBattery({{ v: 'x' }}, null), low: batteryInfo(11.5), warn: batteryInfo(12.0), unknown: batteryInfo(null), texts: BATT_TEXT, lvl: batteryLevel(15.2),
    }}));"""
    v = json.loads(_node_eval(code))
    assert v["live"]["v"] == 14.2 and v["live"]["source"] == "live", "a fresh live reading wins over the scan"
    assert v["scan"]["source"] == "scan" and v["scan"]["text"] == "Goed"
    assert v["none"]["v"] is None and v["none"]["level"] == "off" and v["none"]["text"] == "Onbekend", "nothing known stays unknown"
    assert v["bad"]["v"] is None
    assert v["low"]["level"] == "crit" and v["warn"]["level"] == "warn" and v["unknown"]["level"] == "off" and v["lvl"] == "warn"


def test_one_name_per_thing_and_one_interval_list():
    names = (WEB / "js" / "names.js").read_text(encoding="utf-8")
    assert "INTERVALS = [100, 250, 500, 1000, 2000]" in names
    for screen in ("live.js", "settings.js"):
        src = (WEB / "js" / "screens" / screen).read_text(encoding="utf-8")
        assert "[100, 250, 500, 1000, 2000]" not in src and "INTERVALS" in src, screen
    for forbidden in ("export function batteryInfo", "function batteryLevel", "const BATT_TEXT"):
        for screen in ("home.js", "overview.js"):
            assert forbidden not in (WEB / "js" / "screens" / screen).read_text(encoding="utf-8"), (forbidden, screen)


def test_service_worker_never_handles_api():
    src = (WEB / "sw.js").read_text(encoding="utf-8")
    assert "NEVER(url.pathname)" in src and "startsWith('/api/')" in src
    fetch_handler = src[src.index("addEventListener('fetch'"):]
    assert fetch_handler.index("NEVER(url.pathname)") < fetch_handler.index("respondWith"), "/api/ must be excluded before respondWith"
    assert "autocan-ui-token" in src, "the cached shell must have the token stripped"


def test_manifest_is_valid_and_offline_safe():
    import json
    m = json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert m["display"] == "standalone" and m["lang"] == "nl-BE"
    assert any(i["purpose"] == "maskable" for i in m["icons"])
    for icon in m["icons"]:
        assert (WEB / icon["src"]).is_file(), icon["src"]
        assert not icon["src"].startswith(("http:", "https:", "//"))
    html_src = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'rel="manifest"' in html_src


def _node_eval(code: str) -> str:
    r = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_home_verdict_keeps_unknown_unknown():
    import json
    home = (WEB / "js" / "screens" / "home.js").as_uri()
    code = f"""import {{ verdictFrom }} from {home!r};
    const c = (x) => verdictFrom(x);
    console.log(JSON.stringify({{
      noCar: c({{ connected: false, vehicle: null, dtcs: null }}),
      noScan: c({{ connected: true, vehicle: null, dtcs: null }}),
      clean: c({{ connected: true, vehicle: {{ mil: false }}, dtcs: [] }}),
      milNoCode: c({{ connected: true, vehicle: {{ mil: true }}, dtcs: [] }}),
      noAdvice: c({{ connected: true, vehicle: {{ mil: false }}, dtcs: [{{ code: 'P0420' }}], advice: {{ P0420: 'fout' }} }}),
      nee: c({{ connected: true, vehicle: {{}}, dtcs: [{{ code: 'P0300' }}, {{ code: 'P0420' }}],
                 advice: {{ P0300: {{ drive: 'nee', why: 'x' }}, P0420: {{ drive: 'voorzichtig' }} }} }}),
      ok: c({{ connected: true, vehicle: {{}}, dtcs: [{{ code: 'P0128' }}], advice: {{ P0128: {{ drive: 'ja', why: 'y', first_checks: ['thermostaat'] }} }} }}),
    }}));"""
    v = json.loads(_node_eval(code))
    for key in ("noCar", "noScan"):
        assert v[key]["drive"]["answer"] == "Nog onbekend" and v[key]["level"] == "off", key
    assert v["noCar"]["next"][0]["cta"]["route"] == "connect"
    assert v["clean"]["level"] == "ok" and v["clean"]["drive"]["level"] == "ok"
    assert v["milNoCode"]["level"] == "warn"
    assert v["noAdvice"]["drive"]["answer"] == "Nog onbekend", "no advice must not become 'ja'"
    assert v["nee"]["drive"]["level"] == "crit" and v["nee"]["level"] == "crit", "worst advice wins"
    assert v["ok"]["drive"]["level"] == "ok" and "thermostaat" in v["ok"]["next"][0]["text"]


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_dashboard_layout_survives_garbage():
    import json
    dash = (WEB / "js" / "screens" / "dashboards.js").as_uri()
    code = f"""import {{ sanitize, move, PRESETS }} from {dash!r};
    const a = sanitize({{ pages: [{{ name: 'x', tiles: [{{ key: 'rpm', kind: 'nope' }}, {{ nokey: 1 }}, 'rommel', null] }}, 'rommel', 5], active: 'weg' }});
    const b = sanitize('niet eens een object');
    const c = sanitize({{ pages: [] }});
    const list = [{{ id: 'a' }}, {{ id: 'b' }}, {{ id: 'c' }}];
    console.log(JSON.stringify({{ a, b, c,
      moved: move(list, 'a', 1).map((x) => x.id).join(''), edge: move(list, 'a', -1).map((x) => x.id).join(''),
      presets: Object.keys(PRESETS), turbo: PRESETS.turbo.build().tiles.map((t) => t.key) }}));"""
    v = json.loads(_node_eval(code))
    assert len(v["a"]["pages"]) == 1 and v["a"]["pages"][0]["tiles"] == [{"id": v["a"]["pages"][0]["tiles"][0]["id"], "key": "rpm", "kind": "getal"}]
    assert v["a"]["active"] == v["a"]["pages"][0]["id"], "an unknown active page falls back to the first"
    assert len(v["b"]["pages"]) == 1 and len(v["c"]["pages"]) == 1, "always at least one page"
    assert v["moved"] == "bac" and v["edge"] == "abc"
    assert set(v["presets"]) == {"beginner", "track", "eco", "turbo"}
    assert "afgeleid.boost_kpa" in v["turbo"]


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_csv_export_is_excel_safe():
    import json
    widgets = (WEB / "js" / "widgets.js").as_uri()
    code = f"""import {{ rowsToCsv }} from {widgets!r};
    console.log(JSON.stringify(rowsToCsv([{{ waarde: 'Accu;spanning', nu: 14.2, formule: '=1+1' }}, {{ waarde: 'x', extra: null }}])));"""
    text = json.loads(_node_eval(code))
    assert text.startswith("\ufeff"), "BOM so Excel reads UTF-8"
    assert '"Accu;spanning"' in text and "14,2" in text
    assert "'=1+1" in text, "values must never become Excel formulas"


# ------------------------------------------------------------------ browser end-to-end
def run_e2e(base: str, mode: str) -> None:
    r = subprocess.run([NODE, str(HERE / "ui_e2e.mjs"), base, mode], capture_output=True, text=True, timeout=600,
                       cwd=str(HERE))
    if r.returncode == 77:
        pytest.skip("playwright-core not available")
    print(r.stdout)
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_e2e_mock_backend():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        run_e2e(f"http://127.0.0.1:{port}", "mock")
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_e2e_real_client_path():
    port = free_port()
    srv = subprocess.Popen([sys.executable, str(HERE / "fake_server.py"), str(port)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_http(f"http://127.0.0.1:{port}/api/state")
        run_e2e(f"http://127.0.0.1:{port}", "real")
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_every_old_route_hash_lands_on_a_valid_route_and_tab_in_both_modes():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_routes.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_rijden_functies_ontdekken_verbinden_tabs_in_both_modes():
    """M4/M5/M7/M9: Rijden has one timer, one trip banner and an honest empty Ritten text; Functies/Coderen have separate titles and the write
    switch is named "Wijzigen in de auto toestaan"; Ontdekken and the Monitor count message kinds from one source; Verbinden names identical
    ports apart and Adapter testen has one steps list and one verdict; the agents card in Instellingen is only a link."""
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_drive_discover.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_scripts_screen_and_alle_waarden_tab_in_both_modes():
    """M2/M3/M6: Scripts has no example gallery or second log, pack names equal category names, Alle waarden is a tab of Mijn scherm with
    one refresh setting and one battery text, the probe lives on Ontdekken only."""
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_scripts_dash.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


# ------------------------------------------------------------------ UI safety list == server safety list
def _js_set(name: str) -> set[int]:
    src = (WEB / "js" / "format.js").read_text(encoding="utf-8")
    m = re.search(rf"export const {name} = new Set\(\[(.*?)\]\)", src, flags=re.S)
    assert m, name
    return {int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", m.group(1))}


def test_ui_safety_sets_equal_server_sets():
    from autocan.session import core
    assert _js_set("READ_ONLY_SIDS") == set(core.READ_ONLY_SIDS)
    assert _js_set("WRITE_SIDS") == set(core.WRITE_SIDS)
    assert _js_set("OBD_MODES") == set(core.OBD_MODES)
    assert _js_set("SAFE_SESSIONS") == set(core.SAFE_SESSIONS)
    for sid in (0x2F, 0x38, 0x3B, 0x87):
        assert sid in _js_set("WRITE_SIDS")


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_ui_needswrite_matches_server_needs_write():
    import json
    from autocan.session import core
    payloads = [bytes([sid]) for sid in range(256)] + [bytes.fromhex(h) for h in (
        "1001", "1002", "1003", "1004", "1041", "107e", "1081", "1082", "1083", "10", "22f190", "2ef19001", "3e00",
        "3e80", "1902ff", "3001", "0100", "0902", "0400", "0800")]
    code = (f"import {{ needsWrite }} from {(WEB / 'js' / 'format.js').as_uri()!r};"
            "const rows = JSON.parse(await new Promise((r) => { let d = ''; process.stdin.on('data', (c) => d += c);"
            " process.stdin.on('end', () => r(d)); }));"
            "console.log(JSON.stringify(rows.map(([h, f]) => needsWrite(h, f))));")
    rows = [[p.hex(), f] for p in payloads for f in (False, True)]
    r = subprocess.run([NODE, "--input-type=module", "-e", code], input=json.dumps(rows), capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    for (h, f), g in zip(rows, got):
        assert g == core.needs_write(bytes.fromhex(h), f), (h, f)
