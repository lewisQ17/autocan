"""Shared helpers for the real-app browser tests added in v3.2: start the simulator (ELM327 over TCP) and/or the real app as
subprocesses with their own AUTOCAN_HOME, wait until they are up, and run a node/playwright script against them.
Simulator only; nothing here touched a real car."""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

import pytest

from test_real_app import NODE, ROOT, HERE, _free_port, _get


def _stop(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()


@contextlib.contextmanager
def sim_elm(tmp: Path, *sim_args: str):
    """`python -m autocan.sim` with the ELM327 emulator on a free TCP port (no GVRET). Yields the port."""
    port = _free_port()
    log = open(tmp / "sim.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "autocan.sim", "--elm-tcp", str(port), "--gvret-tcp", "0", *sim_args],
                            cwd=str(ROOT), env={**os.environ, "PYTHONPATH": str(ROOT)}, stdout=log, stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            import socket
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
            if proc.poll() is not None:
                pytest.fail("simulator startte niet: " + (tmp / "sim.log").read_text()[-1500:])
            time.sleep(0.2)
        else:
            pytest.fail("simulator luistert niet")
        yield port
    finally:
        _stop(proc)
        log.close()


@contextlib.contextmanager
def real_app(tmp: Path, *app_args: str, wait_connected: bool = False, dev: bool = True):
    """The real app (`python -m autocan ...`) with its own AUTOCAN_HOME. Yields (base_url, home).
    `dev=True` (default) starts it with AUTOCAN_DEV=1 like a developer: the simulated cars are then offered on the Verbinden screen, which
    the tests that connect the simulator by hand need. `dev=False` is the app a normal user starts (no simulator anywhere)."""
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    port = _free_port()
    log = open(home / "server.log", "w")
    env = {**os.environ, "AUTOCAN_HOME": str(home), "PYTHONPATH": str(ROOT)}
    if dev:
        env["AUTOCAN_DEV"] = "1"
    else:
        env.pop("AUTOCAN_DEV", None)
    proc = subprocess.Popen([sys.executable, "-m", "autocan", *app_args, "--no-browser", "--port", str(port)], cwd=str(ROOT),
                            env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                st = _get(base, "/api/state")
                if not wait_connected or (st.get("conn") or {}).get("state") == "connected":
                    break
            except (urllib.error.URLError, OSError, ValueError):
                pass
            if proc.poll() is not None:
                pytest.fail("AutoCAN startte niet: " + (home / "server.log").read_text()[-2000:])
            time.sleep(0.4)
        else:
            pytest.fail("AutoCAN werd niet klaar")
        yield base, home
    finally:
        _stop(proc)
        log.close()


def run_node(script: str, *args: str, timeout: int = 420) -> subprocess.CompletedProcess:
    res = subprocess.run([NODE, str(HERE / script), *args], capture_output=True, text=True, timeout=timeout)
    if res.returncode == 77:
        pytest.skip("playwright-core niet gevonden")
    return res
