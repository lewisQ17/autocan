"""The command line for a schedule: every answer also as JSON, and nothing that writes to a car."""
import asyncio
import json
import zipfile

import pytest

from autocan.scripttools import cli


@pytest.fixture
async def run(app, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    port = str(app.c.server.port)

    async def go(*argv, code=0):
        capsys.readouterr()
        got = await asyncio.to_thread(cli.main, [*argv, "--port", port])
        out = capsys.readouterr()
        assert got == code, out.err + out.out
        return out.out
    go.app = app
    return go


async def test_without_a_connection_it_says_so(run):
    assert "Nog geen scan" in await run("status")
    await run("codes", "--opnieuw", code=1)
    await run("opnemen", "--seconden", "1", code=1)


async def test_scan_codes_record_report_and_export(run, tmp_path):
    await run.app.s.connect({"kind": "simulator", "transport": "virtual", "address": "giulia", "options": {"alles": True, "v3": True}})
    got = json.loads(await run("scan", "--json"))
    assert got["vehicle"]["ecus"] and got["dtcs"]
    lines = await run("codes")
    assert got["dtcs"][0]["code"] in lines
    status = json.loads(await run("status", "--json"))
    assert status["connection"]["state"] == "connected" and status["demo"] is True
    rec = json.loads(await run("opnemen", "--seconden", "1", "--json"))
    assert rec["frames"] > 0 and not run.app.s.recorder.running
    await run("rapport", "-o", "r.html")
    assert "<html" in (tmp_path / "r.html").read_text("utf-8")
    await run("rapport", "-o", "r.html", code=1)                       # never overwrites
    assert "foutcodes" in await run("export")
    await run("export", "foutcodes", "-o", "x.zip")
    assert zipfile.ZipFile(tmp_path / "x.zip").namelist()


def test_backup_and_restore(home, tmp_path, monkeypatch, capsys):
    (home / "garage.json").write_text('{"cars": []}')
    out = tmp_path / "b.zip"
    assert cli.main(["backup", "-o", str(out), "--json"]) == 0
    made = json.loads(capsys.readouterr().out)
    assert made["files"] >= 2 and made["code"]
    assert cli.main(["backup", "-o", str(out)]) == 1
    assert cli.main(["herstel", str(out), "--nakijken"]) == 0
    assert not (home / "herstel").exists()
    assert cli.main(["herstel", str(out)]) == 0 and (home / "herstel").exists()
    assert "start het opnieuw" in capsys.readouterr().out
    (tmp_path / "x.zip").write_bytes(b"niets")
    assert cli.main(["herstel", str(tmp_path / "x.zip")]) == 1


def test_the_list_and_the_parser_are_the_same():
    sub = next(a for a in cli.build_parser()._actions if a.dest == "command")
    assert set(sub.choices) | {"mcp"} == set(cli.COMMANDS)
