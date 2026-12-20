"""python -m autocan.sim: argument parsing, serve() start/stop, and the real CLI process."""
from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time

from autocan.sim.__main__ import parse_args, serve


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_defaults():
    a = parse_args([])
    assert (a.elm_tcp, a.gvret_tcp, a.extended, a.host) == (35000, 2323, False, "127.0.0.1")
    a = parse_args(["--elm-tcp", "0", "--gvret-tcp", "23", "--extended"])
    assert (a.elm_tcp, a.gvret_tcp, a.extended) == (0, 23, True)


async def test_serve_both_emulators():
    elm_port, gv_port = free_port(), free_port()
    args = parse_args(["--elm-tcp", str(elm_port), "--gvret-tcp", str(gv_port), "--extended"])
    stop = asyncio.Event()
    task = asyncio.create_task(serve(args, stop))
    try:
        for _ in range(50):
            try:
                r, w = await asyncio.open_connection("127.0.0.1", elm_port)
                break
            except OSError:
                await asyncio.sleep(0.05)
        w.write(b"ATE0\r0100\r")
        await w.drain()
        data = b""
        while data.count(b">") < 2:
            data += await asyncio.wait_for(r.read(4096), 3.0)
        assert b"SEARCHING..." in data and b"41 00 BF BF A8 13" in data
        w.close()
        r2, w2 = await asyncio.open_connection("127.0.0.1", gv_port)
        w2.write(b"\xe7\xe7\xf1\x09")
        await w2.drain()
        got = await asyncio.wait_for(r2.read(4096), 2.0)
        assert b"\xf1\x09\xde\xad" in got or got.startswith(b"\xf1")
        w2.close()
    finally:
        stop.set()
        assert await asyncio.wait_for(task, 5.0) == 0


async def test_serve_reports_busy_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        args = parse_args(["--elm-tcp", str(busy), "--gvret-tcp", "0"])
        stop = asyncio.Event()
        assert await asyncio.wait_for(serve(args, stop), 5.0) == 1


def test_cli_process_starts_and_stops():
    elm_port = free_port()
    proc = subprocess.Popen([sys.executable, "-m", "autocan.sim", "--elm-tcp", str(elm_port), "--gvret-tcp", "0",
                             "--no-traffic"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", elm_port), timeout=0.5) as c:
                    c.sendall(b"ATI\r")
                    c.settimeout(2)
                    buf = b""
                    while b">" not in buf:
                        buf += c.recv(1024)
                    assert b"ELM327 v2.1" in buf
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("CLI did not start listening")
    finally:
        proc.terminate()
        out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0, out.decode()
    assert b"Simulatie klaar" in out
