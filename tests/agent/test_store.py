import json
import os
import stat

import pytest

from autocan.agent.store import DEFAULT_LEVEL, MAX_TOKENS, AgentStore
from autocan.core.model import Busy
from autocan.session.errors import BadRequest, NotFound


def test_fresh_install_is_level_1_read(tmp_path):
    s = AgentStore(tmp_path / "state.json")
    assert s.level == DEFAULT_LEVEL == 1 and s.share_vin is False and s.list_tokens() == []


def test_token_is_shown_once_and_only_a_hash_is_stored(tmp_path):
    p = tmp_path / "state.json"
    s = AgentStore(p)
    rec, secret = s.create_token("Claude Code")
    assert secret.startswith("acan_") and rec["name"] == "Claude Code" and "token" not in rec and "hash" not in rec
    raw = p.read_text()
    assert secret not in raw and secret.split("_", 2)[2] not in raw
    assert "hash" in json.loads(raw)["tokens"][0]
    assert all("hash" not in t and "token" not in t for t in s.list_tokens())
    assert s.verify(secret)["id"] == rec["id"]
    # a new process loads it and still accepts the same secret
    assert AgentStore(p).verify(secret)["name"] == "Claude Code"


@pytest.mark.parametrize("bad", [None, "", "acan_", 12, "Bearer x", "acan_zzzzzzzz_" + "a" * 43, "x" * 500, b"acan"])
def test_garbage_tokens_never_verify(tmp_path, bad):
    s = AgentStore(tmp_path / "state.json")
    s.create_token("a")
    assert s.verify(bad) is None


def test_wrong_secret_with_right_id_and_tampered_token(tmp_path):
    s = AgentStore(tmp_path / "state.json")
    rec, secret = s.create_token("a")
    wrong = f"acan_{rec['id']}_{'A' * 43}"
    assert s.verify(wrong) is None
    assert s.verify(secret[:-1] + ("A" if secret[-1] != "A" else "B")) is None
    assert s.verify(secret + "x") is None


def test_delete_revokes_and_unknown_id_is_404(tmp_path):
    s = AgentStore(tmp_path / "state.json")
    rec, secret = s.create_token("a")
    s.delete_token(rec["id"])
    assert s.verify(secret) is None
    with pytest.raises(NotFound):
        s.delete_token(rec["id"])
    assert AgentStore(tmp_path / "state.json").verify(secret) is None


def test_token_limit_and_name_rules(tmp_path):
    s = AgentStore(tmp_path / "state.json")
    for bad in (None, "", "   ", 5):
        with pytest.raises(BadRequest):
            s.create_token(bad)
    rec, _ = s.create_token("x" * 500)
    assert len(rec["name"]) <= 80
    for i in range(MAX_TOKENS - 1):
        s.create_token(f"t{i}")
    with pytest.raises(Busy):
        s.create_token("one too many")


@pytest.mark.parametrize("bad", [5, -1, True, "2", 2.0, None, [1]])
def test_level_must_be_an_int_0_to_4(tmp_path, bad):
    s = AgentStore(tmp_path / "state.json")
    with pytest.raises(BadRequest):
        s.set_level(bad)
    assert s.level == 1


def test_level_persists_and_share_vin_is_a_bool(tmp_path):
    p = tmp_path / "state.json"
    s = AgentStore(p)
    assert s.set_level(3, True) == 3
    again = AgentStore(p)
    assert again.level == 3 and again.share_vin is True
    with pytest.raises(BadRequest):
        s.set_level(2, "ja")
    assert s.level == 3


@pytest.mark.parametrize("content", ["{niet json", "[]", '{"level": 9}', '{"level": "x"}', '{"level": 2, "tokens": 5}'])
def test_unreadable_state_fails_closed_to_level_0(tmp_path, content):
    p = tmp_path / "state.json"
    p.write_text(content)
    s = AgentStore(p)
    assert s.level == 0 and s.list_tokens() == [] and s.share_vin is False
    assert (tmp_path / "state.json.corrupt").exists() and not p.exists()


def test_disk_failure_rolls_back_the_level(tmp_path, monkeypatch):
    s = AgentStore(tmp_path / "state.json")
    s.set_level(2)

    def boom(*a, **k):
        raise OSError("vol")
    monkeypatch.setattr("autocan.agent.store.write_text_durable", boom)
    with pytest.raises(BadRequest):
        s.set_level(4)
    assert s.level == 2
    with pytest.raises(BadRequest):
        s.create_token("x")
    assert s.list_tokens() == []


def test_touch_records_last_use_in_memory(tmp_path):
    t = [100.0]
    s = AgentStore(tmp_path / "state.json", clock=lambda: t[0])
    rec, _ = s.create_token("a")
    assert rec["last_used"] is None
    t[0] = 150.0
    s.touch(rec["id"])
    assert s.list_tokens()[0]["last_used"] == 150.0
