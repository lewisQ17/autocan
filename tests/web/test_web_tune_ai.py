"""Tunen > AI tab and the Functies learn flow (docs/V4.md v4.1): wiring, the mock answers every new endpoint, pure helpers (node).
The browser run of both screens is in ui_tune.mjs (tests/web/test_web_tune.py::test_tunen_in_both_modes_against_the_simulated_ecu)."""
from __future__ import annotations

import json
import re
import subprocess

import pytest

from test_web import HERE, NODE, WEB

TUNE = WEB / "js" / "screens" / "tune"
NEW_TUNE_PATHS = [
    "logs/config", "logs/live", "logs/now", "logs/import", "logs/compare", "/query", "/notes", "edits/propose", "proposals", "sessions",
]


def _src(*parts) -> str:
    return WEB.joinpath(*parts).read_text(encoding="utf-8")


def _node(code: str) -> str:
    r = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_ai_tab_is_wired_and_visible_in_both_modes():
    nav = _src("js", "nav.js")
    assert "{ id: 'ai', label: 'AI' }" in nav
    assert not re.search(r"\{ id: 'ai', label: 'AI', expert", nav), "the AI tab is for Eenvoudig too"
    tune = _src("js", "screens", "tune.js")
    assert "import('./tune/ai.js'), 'TuneAi'" in tune and "ai: Ai" in tune
    for f in ("ai.js", "ai_live.js", "ai_import.js", "ai_work.js"):
        assert (TUNE / f).is_file(), f
    assert "tuneAi: 'AI'" in _src("js", "names.js") and "werkboek: 'Werkboek'" in _src("js", "names.js")


def test_agent_card_reads_the_agent_door_outside_the_tune_screens():
    card = _src("js", "screens", "tuneagent.js")
    assert "/api/agent/status" in card and "#settings?tab=agents" in card
    assert "Tunen met een agent" in card or "starterPrompt" in card
    # the tune screens themselves only call /api/tune (test_web_tune.py), so the agent door lives in this one file
    assert "/api/agent" not in "\n".join(p.read_text(encoding="utf-8") for p in TUNE.glob("*.js"))


def test_mock_answers_every_new_endpoint():
    mock = _src("mock_tune.js")
    for needle in ("seg[2] === 'config'", "seg[2] === 'live'", "seg[2] === 'now'", "seg[2] === 'import'", "seg[2] === 'compare'", "seg[3] === 'query'",
                   "seg[3] === 'notes'", "sub === 'edits'", "sub === 'proposals'", "sub === 'sessions'", "seg[3] === 'markdown'", "seg[3] === 'steps'",
                   "seg[0] === 'functions' && seg[1] === 'learned'", "id === 'diff'", "id === 'export'", "id === 'import'"):
        assert needle in mock, needle
    assert "agent_proposals" in mock
    contract = (HERE.parents[1] / "docs" / "V4.md").read_text(encoding="utf-8")
    block = contract[contract.index("## HTTP"):contract.index("## UI")]
    for p in ("logs/config", "logs/live", "edits/propose", "proposals", "sessions"):
        assert p in block, f"docs/V4.md HTTP block does not list {p}"


def test_ai_screens_never_apply_through_an_agent_route_and_keep_the_human_apply():
    work = _src("js", "screens", "tune", "ai_work.js")
    assert "T.apply(" in work and "proposal: p.id" in work
    assert "disabled=${blocked || !edits.length}" in work, "a blocked proposal cannot be applied"
    src = "\n".join(p.read_text(encoding="utf-8") for p in [*TUNE.glob("*.js")])
    assert "/api/agent/proposals" not in src


def test_learn_flow_is_wired_in_functions_and_writes_only_the_strict_way():
    fl = _src("js", "screens", "functionslearn.js")
    for path in ("/api/functions/learned/diff", "/api/functions/learned", "/api/functions/learned/export", "/api/functions/learned/import"):
        assert path in fl, path
    assert "LearnCard" in _src("js", "screens", "functions.js")
    assert fl.count("/api/coding/critical/apply") == 1 == fl.count("/api/coding/read") and fl.count("/api/coding") == 2 and "critical_confirm" in fl and "CriticalDialog" in fl
    for bad in ("/api/uds", "securityAccess"):
        assert bad not in fl


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_pure_ai_helpers():
    pure = (TUNE / "pure.js").as_uri()
    out = _node(f"""import * as P from {pure!r};
    let b = P.emptyLive();
    b = P.mergeLive(b, {{ active: true, id: 'L1', cursor: 2, columns: ['rpm','boost'], units: {{rpm:'tpm',boost:'kPa'}}, rows: [[0,1000,null],[0.1,1100,101]], events: [{{seq:1,t:0.1,kind:'wot_start'}}], hz: 10 }});
    b = P.mergeLive(b, {{ active: true, id: 'L1', cursor: 3, columns: ['rpm','boost'], rows: [[0.2,1200,102]], events: [{{seq:1,t:0.1,kind:'wot_start'}}], hz: 10 }});
    const cap = P.mergeLive(P.emptyLive(), {{ id: 'L2', columns: ['rpm'], rows: Array.from({{length: 700}}, (_, i) => [i, i]) }});
    const fresh = P.mergeLive(b, {{ id: 'L9', active: true, cursor: 1, columns: ['rpm'], rows: [[0, 5]] }});
    console.log(JSON.stringify({{
      t: b.t, rpm: b.cols.rpm, boost: b.cols.boost, cursor: b.cursor, events: b.events.length, capLen: cap.t.length, capFirst: cap.t[0],
      fresh: fresh.t.length, freshCols: fresh.columns,
      groups: P.groupEdits([{{table:'A',row:0,col:0}},{{table:'B'}},{{table:'A',row:1,col:0}}]).map((g) => [g.table, g.edits.length]),
      change: P.changeText({{old: 12, value: 13}}, (v) => v + '!'), unknown: P.changeText({{old: null, value: 5}}),
      blocked: P.proposalBlocked({{issues:[{{severity:'blok'}}]}}), open: P.proposalBlocked({{issues:[{{severity:'let_op'}}]}}),
      headers: P.csvHeaders('Time (s);RPM;"Boost"\\n0;1;2'),
      override: P.mappingOverride([{{header:'a',column:'rpm'}},{{header:'b',column:null}},{{header:'c',column:'map'}}], {{a:'rpm', b:'boost', c:''}}),
      ev: P.eventText({{kind:'wot_start'}}), verdict: P.verdictName('let_op'), step: P.stepKindName('applied'),
      prompt: P.starterPrompt({{goal: 'soepeler pedaal', car: 'Test'}}),
    }}));""")
    d = json.loads(out)
    assert d["t"] == [0, 0.1, 0.2] and d["rpm"] == [1000, 1100, 1200] and d["boost"] == [None, 101, 102], "unknown stays null, never 0"
    assert d["cursor"] == 3 and d["events"] == 1, "the same event is not added twice"
    assert d["capLen"] == 600 and d["capFirst"] == 100
    assert d["fresh"] == 1 and d["freshCols"] == ["rpm"], "a new log id starts a new buffer"
    assert d["groups"] == [["A", 2], ["B", 1]]
    assert d["change"] == "12! → 13!" and d["unknown"] == "? → 5"
    assert d["blocked"] is True and d["open"] is False
    assert d["headers"] == ["Time (s)", "RPM", "Boost"]
    assert d["override"] == {"b": "boost", "c": ""}
    assert d["ev"] == "Volgas begint" and d["verdict"] == "Let op" and d["step"] == "Toegepast door jou"
    assert "soepeler pedaal" in d["prompt"] and "Tunen met een agent" in d["prompt"] and "onbekend" in d["prompt"]
    assert "\n\n\n" not in d["prompt"] and "getest op een echte" not in d["prompt"].replace("bewezen op een echte", "")


def test_requests_ui_is_wired_human_only_and_mocked():
    """v4.2: Tunen > AI > Verzoeken approves only through the human routes; a flash request goes through the Schrijven checklist;
    the Tunen menu entry shows the open count; the mock answers every request path."""
    work = _src("js", "screens", "tune", "ai_work.js")
    assert "export function RequestsCard" in work and "T.requestApprove(" in work and "T.requestReject(" in work
    assert "openTab('tune', 'schrijven')" in work and "pendingFlash.set(r)" in work
    assert "<${RequestsCard} />" in _src("js", "screens", "tune", "ai.js")
    write = _src("js", "screens", "tune", "write.js")
    assert "T.requestApprove(req.id, { serial: serialTyped.trim(), charger_connected: charger })" in write
    assert "disabled=${blockers.length > 0}" in write, "the full checklist still gates the approval of a flash request"
    common = _src("js", "screens", "tune", "common.js")
    for path in ("'/api/tune/requests'", "/api/tune/requests/${encodeURIComponent(id)}/approve", "/api/tune/requests/${encodeURIComponent(id)}/reject"):
        assert path in common, path
    app = _src("js", "app.js")
    assert "useTuneRequestsOpen" in app and "reqCount(r.id)" in app
    assert "verzoeken: 'Verzoeken'" in _src("js", "names.js")
    mock = _src("mock_tune.js")
    for needle in ("sub === 'requests'", "seg[3] === 'approve'", "seg[3] === 'reject'", "sub === 'checks'", "seg[2] === 'preflight'",
                   "seg[2] === 'dry_run'", "counts_for_flash: false"):
        assert needle in mock, needle
    contract = (HERE.parents[1] / "docs" / "V4.md").read_text(encoding="utf-8")
    block = contract[contract.index("## HTTP"):contract.index("## UI")]
    for p in ("/api/tune/requests", "/api/tune/checks/preflight", "/api/tune/checks/dry_run"):
        assert p in block, p
