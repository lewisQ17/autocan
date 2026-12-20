"""The double-click files for real, in a temp folder: a copy of the project without .venv, a fresh environment, a real install from the
package server, a real start and a real HTTP check; the second start; the three problem messages (Python too old, no internet, no
Python at all). macOS/Linux shell only (start.sh / start.command); start.bat was NOT run (no Windows here). Skipped without internet."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "install"))
import bootstrap as bs  # noqa: E402

pytestmark = [pytest.mark.skipif(os.name == "nt", reason="start.sh draait niet op Windows"),
              pytest.mark.skipif(shutil.which("bash") is None, reason="bash ontbreekt")]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """The AutoCAN folder as a user gets it: no .venv, no tests, no caches."""
    dest = tmp_path_factory.mktemp("zip") / "AutoCAN"
    shutil.copytree(ROOT, dest, ignore=shutil.ignore_patterns(".venv", ".git", "tests", "__pycache__", ".claude", "build", "*.egg-info", "wheels"))
    return dest


def _env(tmp: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AUTOCAN_", "PIP_", "VIRTUAL_ENV"))}
    env.update({"AUTOCAN_HOME": str(tmp / "home"), "PYTHONDONTWRITEBYTECODE": "1", **extra})
    return env


def _start_background(folder: Path, tmp: Path, port: int, **extra):
    log = open(tmp / f"start-{port}.log", "w")
    proc = subprocess.Popen(["bash", str(folder / "start.command"), "--no-browser", "--port", str(port)], cwd=str(folder), stdout=log,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True, env=_env(tmp, **extra))
    return proc, tmp / f"start-{port}.log"


def _wait_state(port: int, proc, timeout: float):
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            return None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=3) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.5)
    return None


def _stop(proc) -> None:
    """Stop the launcher AND what it started: the launcher runs AutoCAN as a child, so signal the whole process group
    (each launcher gets its own group via start_new_session). Stopping only the launcher left AutoCAN running for days."""
    import signal
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


def _run(folder: Path, tmp: Path, *args: str, **extra) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(folder / "start.sh"), "--no-browser", *args], cwd=str(folder), capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, start_new_session=True, env=_env(tmp, **extra), timeout=300)


def test_first_start_installs_everything_into_its_own_environment_and_serves_the_app(folder, tmp_path):
    if not bs.internet_works():
        pytest.skip("geen internet: de eerste installatie kan niet echt draaien")
    port = _free_port()
    proc, log = _start_background(folder, tmp_path, port)
    try:
        state = _wait_state(port, proc, 400)
        out = log.read_text()
        assert state is not None, out[-3000:]
        assert (folder / ".venv" / bs.STAMP_NAME).is_file() and (folder / ".venv" / "bin" / "python").exists()
        assert "[3/3] Onderdelen installeren" in out and "Klaar. Dit hoeft maar één keer." in out
        assert state["conn"]["state"] == "disconnected" and state["dev_tools"] is False and state["demo"] is False   # a normal start offers no simulation
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as r:
            assert r.status == 200 and b"AutoCAN" in r.read()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/js/screens/start.js", timeout=10) as r:
            assert b"StartGuide" in r.read()
        # a second double-click while it runs opens the existing one instead of failing
        again = _run(folder, tmp_path, "--port", str(port))
        assert again.returncode == 0 and "draait al" in again.stdout, again.stdout + again.stderr
    finally:
        _stop(proc)
    # the second start finds everything ready and is quick
    port2 = _free_port()
    t0 = time.time()
    proc2, log2 = _start_background(folder, tmp_path, port2)
    try:
        assert _wait_state(port2, proc2, 60) is not None, log2.read_text()[-2000:]
        assert "Al klaar." in log2.read_text() and "Onderdelen installeren" not in log2.read_text()
        assert time.time() - t0 < 30
    finally:
        _stop(proc2)


def test_python_that_is_too_old_gets_a_plain_message_and_a_stop(folder, tmp_path):
    res = _run(folder, tmp_path, AUTOCAN_MIN_PYTHON="3.99", AUTOCAN_VENV=str(tmp_path / "v"))
    assert res.returncode == 2, res.stdout
    assert "AutoCAN kan nog niet starten" in res.stdout and "te oud" in res.stdout
    assert "python.org" in res.stdout or "apt install" in res.stdout      # macOS wijst naar python.org, Linux naar apt
    assert "Traceback" not in res.stdout + res.stderr and not (tmp_path / "v").exists()


def test_no_internet_on_the_first_install_gets_a_plain_message_and_leaves_a_clean_retry(folder, tmp_path):
    res = _run(folder, tmp_path, AUTOCAN_VENV=str(tmp_path / "v2"), PIP_INDEX_URL="http://127.0.0.1:9/simple", PIP_RETRIES="0",
               PIP_DEFAULT_TIMEOUT="2", HTTPS_PROXY="", HTTP_PROXY="")
    assert res.returncode == 2, res.stdout[-2000:]
    assert "geen internet" in res.stdout and "Dubbelklik opnieuw" in res.stdout and "Traceback" not in res.stdout + res.stderr
    assert not (tmp_path / "v2" / bs.STAMP_NAME).exists()          # no stamp: the next start installs again instead of trusting half an install


def test_no_python_at_all_gets_a_plain_message(folder, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for c in ("bash", "uname", "dirname", "id", "grep", "cat"):
        os.symlink(shutil.which(c), bin_dir / c)
    res = subprocess.run([str(bin_dir / "bash"), str(folder / "start.sh"), "--no-browser"], cwd=str(folder), capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, timeout=60,
                         env={"HOME": str(tmp_path), "PATH": str(bin_dir), "AUTOCAN_ONLY_PATH": "1", "AUTOCAN_HOME": str(tmp_path / "home")})
    assert res.returncode == 2, res.stdout + res.stderr
    assert "er staat geen Python op je computer" in res.stdout and "python.org" in res.stdout or "apt install" in res.stdout


def test_offline_install_from_the_wheelhouse_needs_no_internet(folder, tmp_path):
    """scripts/download-onderdelen.py fills install/wheels on a computer WITH internet; the second computer installs from it."""
    if not bs.internet_works():
        pytest.skip("geen internet: de onderdelen kunnen niet worden gedownload")
    copy = tmp_path / "AutoCAN"
    shutil.copytree(folder, copy, ignore=shutil.ignore_patterns(".venv"))
    chosen = bs.choose_python(bs.find_pythons(), bs.MIN_PYTHON)       # the Python the launcher itself will pick, so the wheels fit
    assert chosen, "geen geschikte Python"
    got = subprocess.run([*chosen["cmd"], str(copy / "scripts" / "download-onderdelen.py")], capture_output=True, text=True, timeout=300)
    if got.returncode != 0:
        pytest.skip("downloaden voor deze Python lukt niet: " + got.stdout[-300:])
    assert list((copy / "install" / "wheels").glob("*.whl"))
    port = _free_port()
    log = open(tmp_path / "w.log", "w")
    proc = subprocess.Popen(["bash", str(copy / "start.sh"), "--no-browser", "--port", str(port)], cwd=str(copy), stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True, env=_env(tmp_path, AUTOCAN_VENV=str(tmp_path / "vw"), PIP_INDEX_URL="http://127.0.0.1:9/simple",
                                                              PIP_RETRIES="0", PIP_DEFAULT_TIMEOUT="2"))
    try:
        assert _wait_state(port, proc, 300) is not None, (tmp_path / "w.log").read_text()[-2500:]
        assert "geen internet nodig" in (tmp_path / "w.log").read_text()
    finally:
        _stop(proc)
