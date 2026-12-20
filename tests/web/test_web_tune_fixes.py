"""Review fixes in the Tunen screen: the image is tied to a computer, edits are checked under a chosen profile, the log
screen reads the backend's own names, and the unfinished-write note can be dismissed."""
from __future__ import annotations

import re
import subprocess

import pytest

from test_web import NODE, WEB

TUNE = WEB / "js" / "screens" / "tune"


def _src(name: str) -> str:
    return (TUNE / name).read_text(encoding="utf-8")


def _node(code: str) -> str:
    r = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_import_sends_attach_ident_and_stock_marking_has_an_offline_path():
    common, overview = _src("common.js"), _src("overview.js")
    assert "f.append('attach_ident', 'true')" in common
    assert "attach_ident: true" in common and "ecu: opts.ecu" in common
    assert "T.importImage(f, label.trim(), !!ident)" in overview            # a recognised computer is attached on import
    assert "{ attachIdent: true }" in overview and "{ ecu: typed }" in overview
    assert "data-tune-ecu-form" in overview                                  # the typed family/serial form


def test_manual_edits_send_the_chosen_profile():
    maps, common = _src("maps.js"), _src("common.js")
    assert "T.check(image, def, editsBody(name, edits), profile)" in maps
    assert "T.apply(image, def, editsBody(name, edits), profile)" in maps
    assert "data-tune-profile" in maps and "useProfile(sel.base)" in maps
    assert "export function useProfile" in common
    assert "...(profile ? { profile } : {})" in common


def test_write_tab_shows_recovery_steps_and_can_dismiss_the_journal_note():
    write, common = _src("write.js"), _src("common.js")
    assert "journal_pending.recovery" in write and "dismissJournal" in write
    assert "/api/tune/flash/dismiss" in common


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_log_screen_reads_the_backends_names():
    pure = (TUNE / "pure.js").as_uri()
    out = _node(f"""import * as P from {pure!r};
    console.log(JSON.stringify({{
      rows: P.sampleCount({{ rows: 120 }}), samples: P.sampleCount({{ samples: 7 }}), none: P.sampleCount({{}}),
      names: ['boost', 'iat', 'advance', 'retard', 'klop', 'oil', 'pedal', 'throttle'].map(P.signalName),
      defaults: P.DEFAULT_CHART_KEYS.filter((k) => ['rpm', 'boost', 'lambda', 'advance', 'retard'].includes(k)),
    }}));""")
    import json
    d = json.loads(out)
    assert d["rows"] == 120 and d["samples"] == 7 and d["none"] == 0
    assert d["names"] == ["Turbodruk", "Inlaattemperatuur", "Ontstekingsvoorsprong", "Ontsteking teruggenomen (indirect)",
                          "Klopindicatie (indirect)", "Olietemperatuur", "Gaspedaal", "Gasklep"]
    assert d["defaults"][:2] == ["rpm", "boost"]


def test_every_datalog_column_the_manager_returns_has_a_dutch_name():
    py = (WEB.parent.parent / "autocan" / "tune" / "manager.py").read_text(encoding="utf-8")
    cols = re.search(r'for col in \(([^)]*)\):', py).group(1)
    keys = re.findall(r'"([a-z_]+)"', cols)
    assert "boost" in keys and "advance" in keys
    pure = _src("pure.js")
    for k in keys:
        assert re.search(rf"\b{k}: \[", pure), f"SIGNAL_NL has no Dutch name for the backend series '{k}'"
