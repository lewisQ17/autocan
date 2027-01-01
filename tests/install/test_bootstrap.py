"""The first-start logic of install/bootstrap.py (the file behind start.command, start.bat and start.sh), without the network:
choosing a Python, the plain-Dutch problem messages, the state of an environment, and that every library AutoCAN imports is declared.
Simulation only where a Python or a network is faked; the real install and start are in test_launcher_real.py."""
from __future__ import annotations

import ast
import importlib.util
import re
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("autocan_bootstrap", ROOT / "install" / "bootstrap.py")
bs = importlib.util.module_from_spec(spec)
sys.modules["autocan_bootstrap"] = bs
spec.loader.exec_module(bs)


def fake(version, venv_ok=True, cmd="/x/python"):
    return {"cmd": [cmd], "version": version, "venv_ok": venv_ok}


JARGON = re.compile(r"\b(venv|virtualenv|pip|PATH|wheel|stderr|traceback|exception|dependency|dependencies|CAN-bus|OBD)\b", re.I)


def test_it_prefers_a_python_with_wheels_over_the_newest_one():
    found = [fake((3, 14, 8), cmd="/p/3.14"), fake((3, 12, 4), cmd="/p/3.12"), fake((3, 11, 5), cmd="/p/3.11")]
    assert bs.choose_python(found, (3, 11))["cmd"] == ["/p/3.12"]
    assert bs.choose_python([fake((3, 14, 8))], (3, 11))["version"] == (3, 14, 8)       # newer is still fine when it is all there is


def test_a_too_old_python_or_one_without_the_environment_part_is_never_chosen():
    assert bs.choose_python([fake((3, 9, 6)), fake((3, 10, 12))], (3, 11)) is None
    assert bs.choose_python([fake((3, 13, 1), venv_ok=False)], (3, 11)) is None
    assert bs.choose_python([], (3, 11)) is None


def test_find_pythons_skips_programs_that_do_not_run_and_removes_duplicates(tmp_path):
    good = bs.probe([sys.executable])
    assert good and good["version"][:2] == sys.version_info[:2]
    assert bs.probe([str(tmp_path / "bestaat-niet")]) is None                            # a Windows Store stub or a broken link
    found = bs.find_pythons([[sys.executable], [sys.executable], [str(tmp_path / "nee")]])
    assert len(found) == 1


@pytest.mark.parametrize("found, needle", [
    ([], "geen Python"),
    ([fake((3, 9, 6))], "te oud"),
    ([fake((3, 13, 1), venv_ok=False)], "mist een onderdeel"),
])
def test_every_python_problem_says_what_to_do_in_plain_dutch(found, needle, capsys):
    rc = bs.explain_no_python(found, (3, 11))
    out = capsys.readouterr().out
    assert rc == bs.EXIT_PROBLEM and needle in out
    assert "AutoCAN kan nog niet starten" in out and ("python.org" in out or "apt install" in out)
    assert "Traceback" not in out
    out = out.replace("'Add python.exe to PATH'", "")             # the words on the button of the Windows installer itself
    visible = [ln for ln in out.splitlines() if not ln.strip().startswith(("sudo", "Ubuntu", "Fedora"))]
    assert not JARGON.search("\n".join(visible)), out


def test_no_internet_is_recognised_and_explained_without_jargon(tmp_path, monkeypatch, capsys):
    log = tmp_path / "install.log"
    log.write_text("ERROR: Could not find a version that satisfies the requirement aiohttp\nWARNING: Retrying ... NewConnectionError\n")
    monkeypatch.setattr(bs, "internet_works", lambda *a, **k: False)
    assert bs.explain_install_failure(str(log), False) == bs.EXIT_PROBLEM
    out = capsys.readouterr().out
    assert "geen internet" in out and "Dubbelklik opnieuw" in out and "docs/START.md" in out
    assert not JARGON.search(out), out


def test_internet_works_is_false_for_an_address_nobody_listens_on():
    assert bs.internet_works("http://127.0.0.1:9/", timeout=2.0) is False


def test_a_certificate_problem_and_a_missing_build_are_told_apart(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bs, "internet_works", lambda *a, **k: True)
    log = tmp_path / "a.log"
    log.write_text("SSLError(SSLCertVerificationError('CERTIFICATE_VERIFY_FAILED'))\n")
    bs.explain_install_failure(str(log), False)
    assert "beveiligde verbinding" in capsys.readouterr().out
    log.write_text("error: Failed building wheel for frozenlist\n")
    bs.explain_install_failure(str(log), False)
    assert "Python 3.12" in capsys.readouterr().out


def test_port_from_the_arguments():
    assert bs.port_from(["--lan"]) == bs.DEFAULT_PORT
    assert bs.port_from(["--port", "9001"]) == 9001 and bs.port_from(["--port=9002", "--lan"]) == 9002
    assert bs.port_from(["--port", "abc"]) == bs.DEFAULT_PORT


def test_the_dependencies_it_installs_are_the_ones_pyproject_declares():
    deps = bs.read_dependencies([sys.executable])
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    assert deps == declared + [str(ROOT / "native")]           # the Rust extension (native/) is built from its folder, after the rest
    assert bs.dist_names(deps)[-1] == "autocan-native"
    assert bs.dist_names(["aiohttp>=3.9", "python-can>=4.4", "x[extra]>=1", "y ; python_version<'3.12'"]) == ["aiohttp", "python-can", "x", "y"]


def test_environment_state_is_none_install_broken_or_ok(tmp_path):
    import subprocess
    venv = tmp_path / "venv"
    deps = ["pip>=20"]                                  # a real environment with pip in it: the one package every fresh venv has
    assert bs.venv_state(str(venv), deps, (3, 11)) == "none"
    # a folder that has a python which does not run: the environment is recreated, not trusted
    py = Path(bs.venv_python(str(venv)))
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 1\n")
    py.chmod(0o755)
    assert bs.venv_state(str(venv), deps, (3, 11)) == "broken"
    # a real, working environment without the install stamp: packages must be installed
    import shutil
    shutil.rmtree(venv)
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, capture_output=True)
    assert bs.venv_state(str(venv), deps, (3, 11)) == "install"
    (venv / bs.STAMP_NAME).write_text('{"deps": ["other"], "python": "3.11.0"}')
    assert bs.venv_state(str(venv), deps, (3, 11)) == "install"                          # the list of dependencies changed
    bs.write_stamp(str(venv), deps)
    assert bs.venv_state(str(venv), deps, (3, 11)) == "ok"                               # stamp right, packages present
    assert bs.venv_state(str(venv), ["pip>=20", "bestaat-echt-niet"], (3, 11)) == "install"   # stamp from another list
    bs.write_stamp(str(venv), ["pip>=20", "bestaat-echt-niet"])
    assert bs.venv_state(str(venv), ["pip>=20", "bestaat-echt-niet"], (3, 11)) == "install"   # stamp right, package gone
    assert bs.venv_state(str(venv), deps, (3, 99)) == "broken"                           # a minimum version nobody has


def test_the_environment_goes_with_the_user_data_when_the_folder_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("AUTOCAN_VENV", raising=False)
    monkeypatch.setattr(bs.os, "access", lambda *a, **k: False)
    assert Path(bs.venv_dir()) == tmp_path / "home" / "venv"
    monkeypatch.setenv("AUTOCAN_VENV", str(tmp_path / "eigen"))
    assert Path(bs.venv_dir()) == tmp_path / "eigen"


def test_a_file_that_was_dragged_out_of_the_folder_is_explained(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bs, "ROOT", str(tmp_path))
    rc, venv = bs.prepare()
    assert rc == bs.EXIT_PROBLEM and venv is None
    assert "Pak het zip-bestand eerst helemaal uit" in capsys.readouterr().out


def test_every_library_autocan_imports_is_declared_in_pyproject():
    """A library used by the code but missing from pyproject.toml would fail on a clean install, never on a developer machine."""
    from importlib.metadata import packages_distributions
    declared = {re.split(r"[<>=!~\s\[;(]", d, maxsplit=1)[0].lower().replace("_", "-")
                for d in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]}
    declared.add("autocan-native")          # the Rust part in native/: installed by bootstrap.py from its folder, not from an index
    optional = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    desktop = {re.split(r"[<>=!~\s\[;(]", d, maxsplit=1)[0].lower().replace("_", "-") for d in optional.get("desktop", [])}
    dists = packages_distributions()
    newer_python = {"compression"}                                   # in the standard library from 3.14; its user falls back without it
    developer_scripts = {"build_dtc_nl", "nl_glossary"}              # data-building scripts next to their data, not part of the app
    missing = {}
    for p in (ROOT / "autocan").rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Import):
                mods = [a.name.split(".")[0] for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                mods = [n.module.split(".")[0]]
            else:
                continue
            for m in mods:
                if m in sys.stdlib_module_names or m == "autocan" or m in developer_scripts | newer_python:
                    continue
                owners = {d.lower().replace("_", "-") for d in dists.get(m, [])} | ({"pywebview"} if m == "webview" else set())   # extra, often not installed
                owners |= {"bleak"} if m == "CoreBluetooth" else set()    # macOS only: bleak itself installs it there
                allowed = declared | desktop if p.relative_to(ROOT).parts[:2] == ("autocan", "desktop") else declared   # the window app is an extra
                if not owners & allowed:
                    missing.setdefault(m, str(p.relative_to(ROOT)))
    assert not missing, f"niet in pyproject.toml gedeclareerd: {missing}"


def test_the_start_files_exist_have_the_right_line_endings_and_hand_over_to_the_bootstrap():
    for name in ("start.command", "start.sh", "start-telefoon.command", "start-telefoon.sh"):
        data = (ROOT / name).read_bytes()
        assert b"\r\n" not in data and data.startswith(b"#!/usr/bin/env bash"), name           # CRLF breaks a shell script
        assert sys.platform == "win32" or (ROOT / name).stat().st_mode & 0o111, f"{name} is niet uitvoerbaar (dubbelklikken werkt dan niet)"
    for name in ("start.bat", "start-telefoon.bat"):
        data = (ROOT / name).read_bytes()
        assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b""), f"{name} moet CRLF-regeleinden hebben"
        data.decode("ascii")                                                                      # cmd.exe garbles other bytes in a batch file
    assert "bootstrap.py" in (ROOT / "start.sh").read_text() and "bootstrap.py" in (ROOT / "start.bat").read_text()
    assert "--lan" in (ROOT / "start-telefoon.sh").read_text() and "--lan" in (ROOT / "start-telefoon.bat").read_text()
    assert "*.bat text eol=crlf" in (ROOT / ".gitattributes").read_text()


def test_the_start_text_never_offers_a_simulated_car():
    for name in ("install/bootstrap.py", "start.sh", "start.bat", "docs/START.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"demo-auto|simulator|gesimuleerd|--sim\b", text, re.I), name


def test_a_certificate_error_still_means_the_network_works(monkeypatch):
    """Python from python.org on a Mac has no root certificates until 'Install Certificates.command' ran: urllib then fails on TLS even
    though the internet is fine. That must not be reported as 'geen internet'."""
    import ssl
    import urllib.error

    def raise_ssl(*a, **k):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed"))
    monkeypatch.setattr(bs.urllib.request, "urlopen", raise_ssl)
    assert bs.internet_works("https://pypi.org/simple/") is True

    def raise_refused(*a, **k):
        raise urllib.error.URLError(ConnectionRefusedError())
    monkeypatch.setattr(bs.urllib.request, "urlopen", raise_refused)
    assert bs.internet_works("https://pypi.org/simple/") is False


def test_make_venv_never_deletes_a_folder_that_is_not_an_environment(tmp_path, capsys):
    """AUTOCAN_VENV may point at a folder with the person's own files: it is refused, nothing is removed."""
    victim = tmp_path / "mijn-bestanden"
    victim.mkdir()
    (victim / "belangrijk.txt").write_text("niet weggooien")
    called = []
    code = bs.make_venv([sys.executable, "-c", "import sys; sys.exit(3)"], str(victim))
    assert code == bs.EXIT_PROBLEM
    assert (victim / "belangrijk.txt").read_text() == "niet weggooien"
    assert "Er is niets verwijderd" in capsys.readouterr().out and not called
    # a real (broken) environment, recognised by its pyvenv.cfg, is still replaced
    old = tmp_path / "oud"
    old.mkdir()
    (old / "pyvenv.cfg").write_text("home = /nergens\n")
    (old / "rommel").write_text("x")
    assert bs.make_venv([sys.executable], str(old)) is None
    assert not (old / "rommel").exists() and (old / "pyvenv.cfg").exists()
    # an empty folder is fine
    empty = tmp_path / "leeg"
    empty.mkdir()
    assert bs.make_venv([sys.executable], str(empty)) is None
