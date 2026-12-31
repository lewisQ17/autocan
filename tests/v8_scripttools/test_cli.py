"""v8: the command line."""
from __future__ import annotations

import asyncio
import json

import pytest
from aiohttp.test_utils import TestServer

from autocan.__main__ import main, parse_args
from autocan.scripttools import cli
from autocan.server.app import SESSION_KEY, make_app


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def recording(home):
    d = home / "home" / "recordings"
    d.mkdir(parents=True)
    rows = [{"t": 1000.0 + i, "bus": 0, "id": 0x123, "d": "0102", "x": False} for i in range(5)]
    (d / "rit.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    from autocan.session import recorder
    assert list(recorder.iter_frames(recorder.resolve("rit.jsonl"))), "test file must be readable"


def test_existing_arguments_still_work():
    args = parse_args(["--port", "9000", "--sim", "--no-browser"])
    assert (args.port, args.sim, args.script) == (9000, True, [])
    assert parse_args(["--script", "a", "--script", "b"]).script == ["a", "b"]


def test_recordings_convert_check_and_dry_run(home, capsys):
    recording(home)
    assert main(["opnames"]) == 0 and "rit.jsonl" in capsys.readouterr().out
    assert main(["omzetten", "rit.jsonl", "candump"]) == 0
    assert "123#0102" in (home / "rit.log").read_text()
    assert main(["omzetten", "rit.jsonl", "candump"]) == 1          # never overwrites
    good = home / "a.script"
    good.write_text('bij bericht 0x123\n  log "{data[1]}"\n')
    assert main(["controleer", str(good)]) == 0
    capsys.readouterr()
    assert main(["droogtest", str(good), "--opname", "rit.jsonl"]) == 0
    assert "log\t2" in capsys.readouterr().out
    bad = home / "b.script"
    bad.write_text("als snelheid\n")
    assert main(["controleer", str(bad)]) == 1 and "regel" in capsys.readouterr().err
    assert main(["omzetten", "weg.jsonl", "asc"]) == 1


def test_no_app_running_is_said_plainly(home, capsys):
    assert main(["lees", "7E0", "F190", "--port", "1"]) == 1
    assert "Draait AutoCAN" in capsys.readouterr().err


async def test_dump_and_read_through_the_running_app(home, capsys):
    app = make_app()
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        sess = app[SESSION_KEY]
        sess.dev_tools = True
        await sess.connect({"kind": "simulator", "transport": "virtual", "address": "giulia",
                            "options": {"alles": True, "v3": True}})
        port = str(server.port)
        assert await asyncio.to_thread(cli.main, ["dump", "--port", port, "--aantal", "3", "--seconden", "8"]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert len(lines) == 3 and all(" can" in x and "[" in x for x in lines), lines
        assert not sess.monitor_running                      # left as found
        assert await asyncio.to_thread(cli.main, ["lees", "7E0", "F190", "--port", port]) == 0
        assert capsys.readouterr().out.startswith("62F190")
    finally:
        await server.close()
