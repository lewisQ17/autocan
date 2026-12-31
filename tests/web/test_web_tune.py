"""Tunen screen (docs/V4.md, UI role): wiring, the demo backend covers every HTTP path of the contract, the pure helpers (node), safety of
what the screen is allowed to call, and a browser run against the mock backend (a simulated ECU)."""
from __future__ import annotations

import json
import re
import subprocess
import sys

import pytest

from test_web import HERE, NODE, WEB, free_port, wait_http

JS = WEB / "js"
TUNE = JS / "screens" / "tune"


def _src(*parts) -> str:
    return WEB.joinpath(*parts).read_text(encoding="utf-8")


def _tune_sources() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in [JS / "screens" / "tune.js", *sorted(TUNE.glob("*.js"))])


def _node_eval(code: str) -> str:
    r = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


# ------------------------------------------------------------------ wiring
def test_files_exist_and_route_is_wired():
    for rel in ("js/screens/tune.js", "js/screens/tune/overview.js", "js/screens/tune/maps.js", "js/screens/tune/profiles.js",
                "js/screens/tune/logs.js", "js/screens/tune/write.js", "js/screens/tune/common.js", "js/screens/tune/pure.js", "mock_tune.js"):
        assert (WEB / rel).is_file(), rel
    app = _src("js", "app.js")
    assert "id: 'tune', label: 'Tunen', icon: 'engine'" in app and "import('./screens/tune.js')" in app
    groups = app[app.index("export const NAV_GROUPS"):app.index("];", app.index("export const NAV_GROUPS"))]
    assert "'tune'" in groups
    nav = _src("js", "nav.js")
    assert re.search(r"tune: \[\{ id: 'overzicht'.*\{ id: 'schrijven', label: 'Schrijven', expert: true \}\]", nav), "Schrijven is the only Expert tab"
    for tab in ("overzicht", "kaarten", "profielen", "logs"):
        assert f"{{ id: '{tab}'" in nav
    assert "import('./mock_tune.js')" in _src("mock.js")
    assert "export function install(" in _src("mock_tune.js")


def test_names_are_defined_once():
    names = _src("js", "names.js")
    for key in ("tunen: 'Tunen'", "kaarten: 'Kaarten'", "profielen: 'Profielen'", "stockBeeld:", "kaartdefinitie:"):
        assert key in names, key


def test_mock_covers_every_http_path_of_the_contract():
    contract = (HERE.parents[1] / "docs" / "V4.md").read_text(encoding="utf-8")
    block = contract[contract.index("## HTTP"):contract.index("## UI")]
    paths = sorted(set(re.findall(r"/api/tune/([a-z_/]+)", block)))
    assert len(paths) >= 18, paths
    mock = _src("mock_tune.js")
    for p in paths:
        parts = [x for x in p.split("/") if x]
        head = parts[0]
        assert f"sub === '{head}'" in mock, f"mock_tune.js does not answer /tune/{head}"
        if len(parts) > 1:
            assert f"'{parts[1]}'" in mock, f"mock_tune.js does not answer /tune/{p}"
    # the screen only calls paths the contract lists
    used = set(re.findall(r"/api/tune/([a-z_]+)", _src("js", "screens", "tune", "common.js")))
    assert used <= set(re.findall(r"/api/tune/([a-z_]+)", block)), used


def test_mock_is_labelled_simulated_and_never_claims_a_real_ecu():
    mock = _src("mock_tune.js")
    assert "SIMULATED" in mock and "(sim)" in mock
    assert re.search(r"Niet getest op een echte auto", mock)


# ------------------------------------------------------------------ safety of what the screen may call
def test_screen_calls_only_tune_endpoints_and_no_security_code():
    src = _tune_sources()
    for bad in ("/api/uds", "/api/send", "/api/console", "/api/coding", "/api/agent/proposals/", "securityAccess", "seedKey", "seed_key", "0x27", "sgw bypass"):
        assert bad.lower() not in src.lower(), bad
    for url in re.findall(r"""['"`](/api/[a-z0-9_/{}$.\-]*)""", src):
        assert url.startswith(("/api/tune", "/api/v8/")), url
    assert "dangerouslySetInnerHTML" not in src


def test_screen_never_offers_edit_for_forbidden_tables_in_the_source():
    maps = _src("js", "screens", "tune", "maps.js")
    assert "const locked = !!tv.forbidden" in maps and "${!locked && html`<${Card} title=${t('Wijzigen')}" in maps
    assert "${!locked && html`<div class=\"row wrap\"" in maps, "apply button is not rendered for a locked table"


def test_write_start_needs_every_check_the_charger_and_the_typed_serial():
    write = _src("js", "screens", "tune", "write.js")
    assert "startBlockers(" in write and "disabled=${blockers.length > 0}" in write
    assert "send(false)" in write and "danger" in write


def test_tune_text_claims_nothing_untested_and_says_the_not_tested_line_in_one_place():
    common = _src("js", "screens", "tune", "common.js")
    assert "nog niet op een echte auto getest" in common
    others = "\n".join(p.read_text(encoding="utf-8") for p in TUNE.glob("*.js") if p.name != "common.js")
    assert not re.search(r"nog (nooit|niet) op een echte|niet op een echte auto getest", others, re.I), "only common.js (NOT_TESTED) says it"
    for claim in ("getest op een echte auto: ja", "veilig voor je motor", "garandeert", "gegarandeerd"):
        assert claim not in _tune_sources().lower(), claim


# ------------------------------------------------------------------ pure helpers (node)
@pytest.mark.skipif(not NODE, reason="node not installed")
def test_pure_helpers():
    pure = (TUNE / "pure.js").as_uri()
    code = f"""import * as P from {pure!r};
    const vals = [[1, 2, 3], [4, 5, 6]];
    const rect = P.rectOf({{ r: 0, c: 1 }}, {{ r: 1, c: 2 }});
    let e = P.setSelection(new Map(), vals, rect, {{ pct: 10 }});
    const back = P.setSelection(e, vals, P.rectOf({{ r: 0, c: 1 }}), {{ value: 2 }});
    const checks = [{{ id: 'a', ok: true }}, {{ id: 'b', ok: null }}];
    const base = {{ checks: [{{ id: 'a', ok: true }}], image: 'x', serialTyped: 'S1', serial: 'S1', charger: true, running: false }};
    console.log(JSON.stringify({{
      dec: [P.decimalsFor([[1, 2.5], [3, 4.125]]), P.decimalsFor([[1, 2]]), P.decimalsFor([[0.1 + 0.2]])],
      fmt: [P.fmt(12.5, 1), P.fmt(null), P.fmt(NaN)],
      delta: [P.deltaPct(110, 100), P.deltaPct(1, 0), P.deltaPct(null, 1)],
      pct: [P.pctText(3), P.pctText(-2.5), P.pctText(0), P.pctText(null)],
      heat: [P.heatT(5, 0, 10), P.heatT(-1, 0, 10), P.heatT(11, 0, 10), P.heatT(3, 3, 3), P.heatMix(0), P.heatMix(1)],
      mm: P.minMax(vals), minmaxEmpty: P.minMax([]),
      rect, cells: P.cellsOf(rect).length, inRect: [P.inRect(rect, 0, 1), P.inRect(rect, 0, 0)],
      selPlus10: [...e.entries()], backCleared: [...back.entries()],
      parse: [P.parseNumber('12,5'), P.parseNumber(' -3 '), P.parseNumber('1e3'), P.parseNumber(''), P.parseNumber('abc'), P.parseNumber('1.2.3')],
      body: P.editsBody('T', new Map([['1,0', 5], ['0,2', 7]]), 'r'),
      issues: [...P.issueCells([{{ table: 'T', severity: 'let_op', cells: [[0, 0]] }}, {{ table: 'T', severity: 'blok', cells: [[0, 0], [1, 1]] }}, {{ table: 'U', severity: 'blok', cells: [[2, 2]] }}], 'T').entries()],
      block: [P.hasBlock([{{ severity: 'let_op' }}]), P.hasBlock([{{ severity: 'blok' }}]), P.hasBlock([])],
      groups: P.groupByTable([{{ table: 'B' }}, {{ table: 'A' }}, {{ table: 'B' }}]).map((g) => [g.table, g.edits.length]),
      cl: [P.checklistState(checks).allOk, P.checklistState(checks.slice(0, 1)).allOk, P.checklistState([]).allOk, P.checklistState([{{ id: 'x', ok: false }}]).bad.length],
      start: [P.startBlockers(base).length, P.startBlockers({{ ...base, serialTyped: 'S2' }}).length, P.startBlockers({{ ...base, charger: false }}).length,
        P.startBlockers({{ ...base, checks: [{{ id: 'a', ok: null }}] }}).length, P.startBlockers({{ ...base, serial: null }}).length, P.startBlockers({{ ...base, running: true }}).length, P.startBlockers({{ ...base, image: null }}).length],
      forb: [P.isForbiddenCategory('verboden_emissie'), P.isForbiddenCategory('koppel'), P.isForbiddenCategory(undefined)],
      names: [P.categoryName('lucht_turbo'), P.categoryName('zzz'), P.roleName(null), P.roleName('torque_limit'), P.verdictOf('nope').lvl, P.verdictOf('stop').lvl, P.phaseName('wissen')],
      zip: P.ZIP_NAME('abcdef1234567890', 'mijn beeld/1'),
    }}));"""
    v = json.loads(_node_eval(code))
    assert v["dec"] == [3, 0, 1] and v["fmt"] == ["12,5", "—", "—"]
    assert v["delta"][0] == pytest.approx(10) and v["delta"][1] is None and v["delta"][2] is None, "no percentage of zero"
    assert v["pct"] == ["+3 %", "−2,5 %", "0 %", "—"]
    assert v["heat"] == [0.5, 0, 1, 0.5, 6, 52] and v["mm"] == [1, 6] and v["minmaxEmpty"] == [0, 0]
    assert v["cells"] == 4 and v["inRect"] == [True, False]
    assert [k for k, _ in v["selPlus10"]] == ["0,1", "0,2", "1,1", "1,2"] and v["selPlus10"][0][1] == pytest.approx(2.2)
    assert [k for k, _ in v["backCleared"]] == ["0,2", "1,1", "1,2"], "a cell typed back to the image value is no edit"
    assert v["parse"] == [12.5, -3, None, None, None, None]
    assert v["body"] == [{"table": "T", "row": 0, "col": 2, "value": 7, "reason": "r"}, {"table": "T", "row": 1, "col": 0, "value": 5, "reason": "r"}]
    assert dict(v["issues"]) == {"0,0": "blok", "1,1": "blok"}, "blok beats let_op, other tables ignored"
    assert v["block"] == [False, True, False] and v["groups"] == [["B", 2], ["A", 1]]
    assert v["cl"] == [False, True, False, 1], "unknown counts as not in order; an empty list never passes"
    assert v["start"] == [0, 1, 1, 1, 1, 1, 1]
    assert v["forb"] == [True, False, False]
    assert v["names"] == ["Lucht en turbo", "zzz", "Geen rol bekend", "Koppelgrens", "off", "crit", "Wissen"]
    assert v["zip"] == "autocan-tune-mijn-beeld-1-abcdef12.zip"


# ------------------------------------------------------------------ browser run
@pytest.mark.skipif(not NODE, reason="node not installed")
def test_tunen_in_both_modes_against_the_simulated_ecu():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_http(f"http://127.0.0.1:{port}/index.html")
        r = subprocess.run([NODE, str(HERE / "ui_tune.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=900, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)
