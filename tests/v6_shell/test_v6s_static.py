"""Static checks of the v6 shell (package c): direction B has no glass, gradients, glow or pill shapes in the shared CSS; the shell
files and exports promised in the shared contracts exist; index.html links the new sheets; the mock loads the v6 demo files."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "autocan" / "web"
CSS = ["css/app.css", "css/shell-b.css", "css/screens-a.css", "css/screens-b.css"]


def _rules(text: str):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        yield m.group(1).strip(), m.group(2)


@pytest.mark.parametrize("name", CSS)
def test_no_glass_gradient_or_glow(name):
    t = (WEB / name).read_text()
    assert "backdrop-filter" not in t
    assert "linear-gradient" not in t and "radial-gradient" not in t and "conic-gradient" not in t
    assert not re.search(r"box-shadow:\s*0\s+0\s", t), "glow"
    assert not re.search(r"text-shadow:", t)
    assert "999px" not in t


@pytest.mark.parametrize("name", CSS)
def test_buttons_and_tabs_are_rectangular(name):
    bad = []
    for sel, body in _rules((WEB / name).read_text()):
        if not re.search(r"btn|button|tab|seg|chip|b-tool|b-doc|b-menu", sel):
            continue
        for m in re.finditer(r"border-radius:\s*([^;]+)", body):
            for v in re.findall(r"(\d+(?:\.\d+)?)px", m.group(1)):
                if float(v) > 6:
                    bad.append(f"{sel}: {m.group(0)}")
    assert not bad, bad


def test_tokens_and_aliases():
    t = (WEB / "css/app.css").read_text()
    root = t[t.index(":root {"): t.index("}", t.index(":root {"))]
    for tok in ("--bg", "--pane", "--sf", "--ink", "--dim", "--faint", "--line", "--sel", "--acc", "--ok", "--warn", "--err", "--lock", "--mono", "--sans"):
        assert re.search(rf"{tok}:", root), tok
    for old, new in (("--text", "--ink"), ("--text-2", "--dim"), ("--text-3", "--faint"), ("--accent", "--acc"), ("--crit", "--err"),
                     ("--glass", "--pane"), ("--glass-2", "--sf"), ("--glass-3", "--sel")):
        assert re.search(rf"{old}:\s*var\({new}\)", root), old
    assert "--radius: 4px" in root and "--radius-s: 3px" in root and "--shadow: none" in root
    assert ':root[data-theme="light"]' in t and "prefers-color-scheme: light" in t


def test_shell_css_has_every_shared_class():
    t = (WEB / "css/shell-b.css").read_text()
    for c in ("b-menu", "b-tool", "b-body", "b-tree", "b-ti", "b-ws", "b-doc", "b-props", "b-ph", "b-stat", "b-logdock", "b-sec", "b-t",
              "b-kv", "b-grp", "b-ff", "b-bits", "b-btn", "b-tabs", "b-note", "b-field", "b-steps", "b-empty", "b-scroll", "b-toolbar", "mono", "num"):
        assert re.search(rf"\.{re.escape(c)}\b", t), c
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", re.sub(r"/\*.*?\*/", "", t, flags=re.S)), "tokens only"
    assert not re.search(r"border-(left|right):\s*[2-9]px", t), "no side stripes"


def test_index_links_the_new_sheets_after_the_old_ones():
    t = (WEB / "index.html").read_text()
    order = [t.index(f'href="css/{n}"') for n in ("app.css", "screens-b.css", "shell-b.css", "v6-screens.css", "v6-tools.css")]
    assert order == sorted(order)


EXPORTS = {
    "shell/marks.js": ["StatusMark"], "shell/props.js": ["propsStore", "setProps", "clearProps", "useProps"],
    "shell/workspace.js": ["docsStore", "openDoc", "closeDoc"], "shell/tree-model.js": ["buildTree"], "shell/status-model.js": ["statusSegments"],
    "shell/theme.js": ["getTheme", "setTheme", "useTheme"], "shell/tree.js": ["Tree"], "shell/menubar.js": ["MenuBar", "ToolBar"],
    "shell/statusbar.js": ["StatusBar"], "shell/udslog.js": ["UdsLogDock"], "api.js": ["udsLog", "serviceRun", "v6Live"],
    "app.js": ["ROUTES", "go", "PRIMARY", "NAV_GROUPS", "REDIRECTS", "hashParam"],
}


@pytest.mark.parametrize("path", sorted(EXPORTS))
def test_contract_exports(path):
    t = (WEB / "js" / path).read_text()
    for name in EXPORTS[path]:
        assert re.search(rf"export (const|function|let|class|async function) {name}\b|export \{{[^}}]*\b{name}\b", t), f"{path}: {name}"


def test_routes_and_ws_events():
    app = (WEB / "js/app.js").read_text()
    for route, mod, exp in (("topologie", "screens/v6/topology.js", "TopologyScreen"), ("module", "screens/v6/module.js", "ModuleScreen"),
                            ("service", "screens/v6/service.js", "ServiceScreen"), ("displays", "screens/v6tools/displays.js", "DisplaysScreen"),
                            ("rapport", "screens/v6tools/report.js", "ReportScreen"), ("leren", "screens/v6tools/learntap.js", "LearnTapScreen"),
                            ("vervangen", "screens/v6tools/replace.js", "ReplaceScreen")):
        assert f"import('./{mod}'), '{exp}'" in app, route
        assert f"{{ id: '{route}'" in app
    api = (WEB / "js/api.js").read_text()
    for ev in ("'uds'", "'service_run'", "'v6_live'"):
        assert f"case {ev}" in api
    mock = (WEB / "mock.js").read_text()
    assert "mock_v6" in mock and mock.index("mock_v6") < mock.index("import('./mock_tune.js')")
    assert (WEB / "mock_v6_shell.js").exists()


@pytest.mark.parametrize("rel, after", [
    ("js/screens/v6/topology.js", "topo.reload(); refreshTree()"),
    ("js/screens/v6tools/learntap.js", "/confirm`"),
    ("js/screens/v6tools/learntap.js", "api.del(`/api/v6/learn/recipes/"),
    ("js/screens/v6tools/replace.js", "/apply`"),
    ("js/screens/v6tools/replace.js", "/undo`"),
])
def test_tree_refresh_is_dispatched_after_changes(rel, after):
    """The tree only reloads on 'autocan:v6-refresh': every action that changes modules or recipes must send it."""
    t = (WEB / rel).read_text()
    line = next((ln for ln in t.splitlines() if after in ln), None)
    assert line is not None, after
    assert "refreshTree()" in line, line


def test_refresh_helpers_dispatch_the_event():
    for rel in ("js/screens/v6/common.js", "js/screens/v6tools/common.js"):
        t = (WEB / rel).read_text()
        assert re.search(r"export const refreshTree = \(\) => .*dispatchEvent\(new Event\('autocan:v6-refresh'\)\)", t), rel
