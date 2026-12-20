"""The live audit harness (tests/scriptlib/audit_live.py): it must never hang and never leave an app behind."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("audit_live", HERE / "audit_live.py")
audit_live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit_live)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie is dead for our purpose
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    except OSError:
        return True
    return bool(out) and not out.startswith("Z")


def test_stop_app_kills_the_app_and_what_it_started():
    # a shell that starts a child: stopping the app must also stop the child (own process group)
    proc = subprocess.Popen(["sh", "-c", "sleep 300 & echo $! ; wait"], stdout=subprocess.PIPE, text=True, start_new_session=True)
    child = int(proc.stdout.readline())
    audit_live._STARTED.append(proc)
    assert _alive(child)
    audit_live.stop_app(proc)
    assert proc.poll() is not None
    deadline = time.time() + 5
    while _alive(child) and time.time() < deadline:
        time.sleep(0.1)
    assert not _alive(child)
    assert proc not in audit_live._STARTED


def test_call_returns_an_error_instead_of_raising_when_the_app_is_gone():
    r = audit_live.call(f"http://127.0.0.1:{audit_live.free_port()}", "/api/state", timeout=2)
    assert r["_error"] == 0 and "_body" in r


def test_a_car_that_passes_its_hard_limit_is_written_down_incomplete_and_its_app_is_stopped():
    t0 = time.time()
    out = audit_live.run_car("giulia", seconds=20, only={"motor-te-warm"}, batch=8, limit=4)
    assert time.time() - t0 < 60  # the limit holds (startup is bounded by it, stopping the app takes seconds)
    assert out["incomplete"]
    assert out["measured"] == len(out["scripts"])
    assert audit_live._STARTED == []


def test_a_group_that_did_not_finish_is_not_reported_as_measured():
    out = audit_live.run_car("giulia", seconds=300, only=None, batch=8, limit=40)
    # whatever happened, nothing half measured may be in the result: every listed script has its observations
    for sid, info in out["scripts"].items():
        assert "install_error" in info or "seen" in info, sid
    assert audit_live._STARTED == []


def test_render_docs_shows_unmeasured_cars_honestly_and_drops_the_old_warning(tmp_path):
    from autocan.script.library import Library
    ids = [s.id for s in Library().all()][:3]
    one = {"script_id": "x", "needs": [], "optional": [], "actions": [], "needs_resolved": [], "seen": {}, "warnings": [],
           "log_entries": 1, "log_kinds": ["melding"], "log_sample": [], "verdict_live": {"compatible": "ja", "why": ""}}
    audit = {"giulia": {"scripts": {i: dict(one) for i in ids}},
             "golf": {"scripts": {}, "incomplete": "hard time limit of 5 s reached"}}
    dest = tmp_path / "S.md"
    dest.write_text("kop\n<!-- matrix:start -->\noud niet opnieuw gegenereerd\n<!-- matrix:end -->\nstaart\n", encoding="utf-8")
    audit_live.render_docs(audit, dest)
    text = dest.read_text(encoding="utf-8")
    assert text.startswith("kop") and text.rstrip().endswith("staart")
    assert "niet opnieuw gegenereerd" not in text
    assert "golf is niet volledig gemeten" in text
    assert f"| `{ids[0]}` | W ja | - |" in text


def test_classify_never_calls_a_missing_signal_a_success():
    assert audit_live.classify({"script_id": "a", "log_kinds": ["melding"], "seen": {"toeren": True}}) == "W"
    assert audit_live.classify({"script_id": "a", "log_kinds": [], "seen": {"toeren": True}}) == "K"
    assert audit_live.classify({"script_id": "a", "log_kinds": ["melding"], "seen": {"toeren": False}}) == "M"
    assert audit_live.classify({"script_id": "a", "log_kinds": ["fout"], "seen": {}}) == "F"
    assert audit_live.classify({"install_error": {}}) == "F"


def test_the_command_line_refuses_an_unknown_car(tmp_path):
    r = subprocess.run([sys.executable, str(HERE / "audit_live.py"), "--cars", "nope", "--out", str(tmp_path / "o.json")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "unknown car" in (r.stderr + r.stdout)
