"""What may never happen: not starting because of one bad file, losing data without a word, or a switch that stays on."""
import json
import os
import sys
from types import SimpleNamespace

import pytest

from autocan.core import discovery
from autocan.desktop import __main__ as desktop
from autocan.desktop import message
from autocan.extras import common
from autocan.extras.common import JsonStore
from autocan.service.modules import _one_per_computer
from autocan.session import durable
from autocan.session import settings as st
from autocan.session.core import Session
from autocan.session.errors import BadRequest
from autocan.session.live import SILENT_AFTER, LivePoller

BAD = [b"\xff\xfe\x00rubbish", b"", b"{half", b"[]", b'"text"', b"7", b"[" * 100_000]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(durable, "SET_ASIDE", [])
    durable.UNREAD.clear()


def full(*_a, **_k):
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("raw", BAD)
def test_autocan_starts_with_any_damaged_file(tmp_path, monkeypatch, raw):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    names = ["settings", "garage", "maintenance", "alerts", "laps", "dyno", "integrations", "meldingen", "banden", "kosten", "keuring", "update", "accu", "gezondheid", "noodstop", "geleerd", "perf", "verbinding", "terugroepacties", "foutzoeken", "tankbeurten",
             "lan", "loaded", "scripts/_state", "tune/manager", "tune/state", "packs/x", "agent/state"]
    for n in names:
        (tmp_path / f"{n}.json").parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f"{n}.json").write_bytes(raw)
    (tmp_path / "trips").mkdir()
    (tmp_path / "trips" / "20260101-101010.json").write_bytes(raw)
    s = Session()
    assert s.guard.estop is True                                     # an emergency stop that cannot be read stays on
    assert (tmp_path / "garage.json.corrupt").read_bytes() == raw and "garage.json.corrupt" in durable.SET_ASIDE


def test_a_second_damaged_file_does_not_replace_the_first(tmp_path):
    p = tmp_path / "x.json"
    for i in range(3):
        p.write_text(f"bad {i}")
        durable.quarantine(p)
    assert [(tmp_path / f"x.json.corrupt{n}").read_text() for n in ("", "2", "3")] == ["bad 0", "bad 1", "bad 2"]


def test_a_failed_save_leaves_what_is_on_disk(tmp_path, monkeypatch):
    s = JsonStore(tmp_path / "a.json", lambda: {"items": []})
    s.data["items"].append("one")
    s.save()
    with monkeypatch.context() as m:
        m.setattr(common, "write_text_durable", full)
        s.data["items"].append("two")
        with pytest.raises(BadRequest):
            s.save()
    assert s.data == {"items": ["one"]} == json.loads((tmp_path / "a.json").read_text())


def test_a_file_that_could_not_be_read_is_never_overwritten(tmp_path, monkeypatch):
    p = tmp_path / "a.json"
    p.write_text('{"items": ["mine"]}')
    with monkeypatch.context() as m:
        m.setattr(type(p), "read_text", full)
        s = JsonStore(p, lambda: {"items": []})
    with pytest.raises(BadRequest):
        s.save()
    assert "mine" in p.read_text()


async def test_half_an_emoji_and_a_save_in_between(tmp_path, monkeypatch):
    s = JsonStore(tmp_path / "a.json", lambda: {"items": [], "more": {}})
    s.data["items"].append("\ud800")
    with pytest.raises(BadRequest):
        s.save()
    s.data["items"].append("fine")
    await s.asave()
    assert json.loads((tmp_path / "a.json").read_text()) == {"items": ["fine"], "more": {}}
    monkeypatch.setattr(common, "write_text_durable", full)
    s.data["items"].append("lost")
    with pytest.raises(BadRequest):
        await s.asave()
    assert s.data["items"] == ["fine"]


def test_an_older_file_gets_what_it_lacks_also_after_a_failed_save(tmp_path, monkeypatch):
    (tmp_path / "a.json").write_text('{"items": [1], "own": 5}')
    s = JsonStore(tmp_path / "a.json", lambda: {"items": [], "new": {}})
    monkeypatch.setattr(common, "write_text_durable", full)
    with pytest.raises(BadRequest):
        s.save()
    assert s.data == {"items": [1], "new": {}, "own": 5}


def test_a_damaged_file_that_cannot_be_set_aside_stays(tmp_path, monkeypatch):
    (tmp_path / "a.json").write_text("{half")
    monkeypatch.setattr(common, "quarantine", lambda p: None)
    s = JsonStore(tmp_path / "a.json", dict)
    with pytest.raises(BadRequest):
        s.save()
    assert (tmp_path / "a.json").read_text() == "{half" and "a.json" in durable.UNREAD


def test_settings_on_a_full_disk(tmp_path, monkeypatch):
    s = st.Settings(tmp_path / "settings.json")
    s.update({"allow_send": True, "allow_write": True})
    old = s.get("live_interval_ms")
    monkeypatch.setattr(st, "write_text_durable", full)
    with pytest.raises(BadRequest):
        s.update({"live_interval_ms": 999, "allow_send": False})
    assert s.get("live_interval_ms") == old and s.get("allow_send") is False
    s.update({"allow_write": False})                       # switching off never depends on the disk
    assert s.get("allow_write") is False


def test_a_start_that_fails_is_told(tmp_path, monkeypatch, capsys):
    told = []
    monkeypatch.setattr(message, "show", lambda text: told.append(text) or True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "file" / "sub"))
    (tmp_path / "file").write_text("in the way")
    assert desktop.main([], webview_module=SimpleNamespace(), lock_path=tmp_path / "l") == desktop.EXIT_ERROR
    assert "AUTOCAN_HOME" in told[0] and "Traceback" not in capsys.readouterr().err
    assert desktop.main(["--smoke"], lock_path=tmp_path / "l") == desktop.EXIT_ERROR and len(told) == 1


def test_the_dialog_gets_the_text_as_an_argument(monkeypatch):
    seen = []
    monkeypatch.setattr(message.sys, "platform", "darwin")
    monkeypatch.setattr(message.subprocess, "run", lambda cmd, **k: seen.append(cmd) or SimpleNamespace(returncode=0))
    nasty = '" & do shell script "x" & "'
    assert message.show(nasty) and seen[0][-1] == nasty and all(nasty not in x for x in seen[0][:-1])


def port(path, vid=None, description="n/a"):
    return SimpleNamespace(device=path, vid=vid, pid=None, description=description, product=None, manufacturer=None)


def test_ports_of_the_mainboard_are_no_adapters():
    assert discovery._serial_entry(port("/dev/ttyS4")) is None and discovery._serial_entry(port("/dev/ttyAMA0")) is None
    assert discovery._serial_entry(port("/dev/ttyUSB0", 0x0403)) and discovery._serial_entry(port("/dev/rfcomm0")) and discovery._serial_entry(port("COM3"))


def test_one_computer_on_two_addresses_is_shown_once():
    def m(key, address, role, n=None):
        return {"key": key, "address": address, "role": role, "dtc_count": n, "status": "x"}
    got = _one_per_computer([m("a", "7E0", "ecm", 2), m("b", "18DA10F1", "ecm"), m("c", "7E1", "tcm"), m("d", "7E2", None), m("e", "18DA28F1", "abs")])
    assert [x["key"] for x in got] == ["b", "c", "d", "e"] and got[0]["dtc_count"] == 2 and got[0]["also"] == "7E0"
    two = [m("a", "7E0", "ecm"), m("b", "7E1", "ecm"), m("c", "18DA10F1", "ecm")]
    assert _one_per_computer(two) == two and len(_one_per_computer([m("a", "7E0", "ecm") | {"bus": 0}, m("c", "18DA10F1", "ecm") | {"bus": 1}])) == 2


def test_a_car_that_stops_answering_is_noticed(monkeypatch):
    now, changed = [100.0], []
    p = LivePoller(lambda: None, lambda d: None, lambda: changed.append(p.silent))
    monkeypatch.setattr("autocan.session.live.time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0]))
    for _ in range(20):
        now[0] += 5
        p._listen(False)
    assert not p.silent                                              # never answered this question: an electric car may not know it
    p._listen(True)
    now[0] += SILENT_AFTER + 5
    p._listen(False)
    assert not p.silent                                              # one slow round says nothing
    for _ in range(4):
        p._listen(False)
    assert p.status()["silent"] is True
    p._listen(True)
    assert changed == [True, False]


def test_licence_texts_of_the_parts(tmp_path):
    sys.path.insert(0, os.fspath(common.Path(__file__).resolve().parents[2] / "packaging"))
    try:
        import licences
    finally:
        sys.path.pop(0)
    licences.write(tmp_path / "l")
    text = (tmp_path / "l" / "LIST.txt").read_text("utf-8")
    assert "aiohttp-" in text and "python-can-" in text and list((tmp_path / "l").glob("aiohttp-*.txt"))


def test_laps_survive_a_full_disk(tmp_path, monkeypatch):
    from autocan.extras.laps import LapTimer
    t = LapTimer(tmp_path)
    t.session = {"id": "s1", "started": 1, "ended": None, "laps": [{"n": 1, "time_s": 61.0}], "line": None}
    t._track = [[0, 50.0, 4.0, 1, None]]
    with monkeypatch.context() as m:
        m.setattr(common, "write_text_durable", full)
        with pytest.raises(BadRequest):
            t.stop()
    assert t.session and t.session["laps"]
    t.stop()
    assert [x["id"] for x in json.loads((tmp_path / "laps.json").read_text())["sessions"]] == ["s1"] and t.session is None
