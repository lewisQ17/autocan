import json

from autocan.agent.audit import ARG_LIMIT, AuditLog, summarize_args


def test_entries_are_numbered_newest_first_and_bounded(tmp_path):
    log = AuditLog(tmp_path / "log.jsonl", maximum=5)
    for i in range(8):
        log.add(tool=f"t{i}", outcome="ok")
    got = log.recent(10)
    assert [e["tool"] for e in got] == ["t7", "t6", "t5", "t4", "t3"]
    assert got[0]["n"] == 8


def test_survives_restart_and_a_half_line(tmp_path):
    p = tmp_path / "log.jsonl"
    log = AuditLog(p)
    log.add(tool="a", outcome="ok")
    log.add(tool="b", outcome="ok")
    with open(p, "a") as fh:
        fh.write('{"n": 3, "t": 1, "tool"')                 # power cut in the middle of a line
    again = AuditLog(p)
    assert [e["tool"] for e in again.recent()] == ["b", "a"]
    assert again.add(tool="c", outcome="ok")["n"] == 3


def test_args_are_clipped_and_cleaned():
    out = summarize_args({"text": "x" * 5000, "k": "a\x00b"})
    assert len(out["text"]) < ARG_LIMIT + 30 and out["k"] == "ab"


def test_file_rotates(tmp_path, monkeypatch):
    monkeypatch.setattr("autocan.agent.audit.MAX_FILE_BYTES", 300)
    log = AuditLog(tmp_path / "log.jsonl")
    for i in range(20):
        log.add(tool="x" * 20, outcome="ok", i=i)
    assert (tmp_path / "log.jsonl.1").exists()
    assert all(json.loads(line) for line in (tmp_path / "log.jsonl").read_text().splitlines())


def test_a_full_disk_never_raises(tmp_path, monkeypatch):
    log = AuditLog(tmp_path / "log.jsonl")
    monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError("vol")))
    assert log.add(tool="a", outcome="ok")["n"] == 1
