"""v4.1 werkboek (tune sessions): signed files, append-only steps, human-only 'applied', markdown."""
from __future__ import annotations

import json

import pytest

from autocan.session.errors import BadRequest, NotFound
from autocan.tune.image import ImageStore
from autocan.tune.sessions import SessionStore


@pytest.fixture
def store(tmp_path):
    return SessionStore(tmp_path, ImageStore(tmp_path), clock=lambda: 1_700_000_000.0)


def test_create_steps_and_markdown(store):
    s = store.create({"goal": "meer koppel 3000-4500 tpm, zelfde gezondheid", "ecu_key": "sim:hw:sw:1"}, author="agent:x")
    assert s["trusted"] is True and s["steps"] == [] and s["id"].startswith("ts_")
    store.add_step(s["id"], {"kind": "log", "ref": "20250101-120000-stock", "text": "basislog"}, author="agent:x", human=False)
    store.add_step(s["id"], {"kind": "verdict", "verdict": "onbekend", "text": "nog geen tweede log"}, author="agent:x",
                   human=False)
    st = store.add_step(s["id"], {"kind": "applied", "ref": "a" * 64, "text": "toegepast"}, author="mens", human=True)
    assert st["n"] == 3
    got = store.get(s["id"])
    assert [x["kind"] for x in got["steps"]] == ["log", "verdict", "applied"]
    md = store.markdown(s["id"])
    assert "# Werkboek" in md and "Oordeel: onbekend" in md and "Toegepast (mens)" in md and "echte auto" in md
    assert store.list()[0]["steps"] == 3


def test_agent_cannot_add_applied_and_bad_steps_are_refused(store):
    sid = store.create({"goal": "zuiniger"}, author="agent:x")["id"]
    with pytest.raises(BadRequest, match="mens"):
        store.add_step(sid, {"kind": "applied", "ref": "abc"}, author="agent:x", human=False)
    for body in ({"kind": "wis"}, {"kind": "note"}, {"kind": "log"}, {"kind": "verdict", "verdict": "super", "text": "x"},
                 {"kind": "verdict", "verdict": "goed"}, {"kind": "note", "text": "x", "verdict": "goed"},
                 {"kind": "log", "ref": "../x"}):
        with pytest.raises(BadRequest):
            store.add_step(sid, body, author="agent:x", human=False)
    with pytest.raises(BadRequest):
        store.create({"goal": ""}, author="mens")


def test_tampered_file_is_untrusted_and_read_only(store, tmp_path):
    sid = store.create({"goal": "levensduur"}, author="mens")["id"]
    p = tmp_path / "tune" / "sessions" / f"{sid}.json"
    raw = json.loads(p.read_text())
    raw["goal"] = "iets anders"
    p.write_text(json.dumps(raw))
    got = store.get(sid)
    assert got["trusted"] is False and "handtekening" in got["warning"]
    with pytest.raises(BadRequest, match="handtekening"):
        store.add_step(sid, {"kind": "note", "text": "x"}, author="mens", human=True)
    assert "geen geldige handtekening" in store.markdown(sid)
    assert store.list()[0]["trusted"] is False


def test_ids_are_strict(store):
    for bad in ("../x", "ts_123", "ts_ZZZZZZZZZZZZ", ""):
        with pytest.raises(BadRequest):
            store.get(bad)
    with pytest.raises(NotFound):
        store.get("ts_000000000000")
