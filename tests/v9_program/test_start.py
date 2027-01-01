"""Starting: one owner per data folder, a log that survives a crash, connecting and recording without anybody at the screen."""
import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

from autocan.__main__ import main, parse_args
from autocan.core.model import ConnState
from autocan.desktop.instance import AlreadyRunning
from autocan.desktop.runner import pick_free_port
from autocan.sim import VirtualCar
from autocan.sim.bus import SimBus
from autocan.sim.gvret_emulator import GvretEmulator
from autocan.v9.program.autoconnect import LastConnection, Unattended, connect_target
from autocan.v9.program.crashlog import CrashLog, scrub
from autocan.v9.program.startup import DataFolder


@pytest.fixture(autouse=True)
def info_level():
    root = logging.getLogger()
    before = root.level
    root.setLevel(logging.INFO)
    yield
    root.setLevel(before)


# ---- one owner ----
def test_a_second_program_on_the_same_folder_is_refused(home):
    with DataFolder(home) as d:
        d.lock.publish(port=8742)
        with pytest.raises(AlreadyRunning) as e:
            DataFolder(home).open()
        assert e.value.info["port"] == 8742
    DataFolder(home).open().close()


@pytest.mark.skipif(os.name == "nt", reason="signals")
def test_two_servers_the_second_one_says_where_the_first_is(home):
    port = pick_free_port()
    env = {**os.environ, "AUTOCAN_HOME": str(home), "PYTHONPATH": os.getcwd()}
    first = subprocess.Popen([sys.executable, "-m", "autocan", "--no-browser", "--port", str(port)], env=env, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1).close()
                break
            except OSError:
                time.sleep(0.2)
        second = subprocess.run([sys.executable, "-m", "autocan", "--no-browser", "--port", str(pick_free_port())], env=env, capture_output=True, text=True, timeout=60)
        assert second.returncode == 3 and f"127.0.0.1:{port}" in second.stderr
        assert (home / "logs" / "bezig.json").exists()
    finally:
        first.send_signal(signal.SIGTERM)
        first.wait(60)
    assert not (home / "logs" / "bezig.json").exists() and "AutoCAN draait op" in (home / "logs" / "autocan.log").read_text()
    first = subprocess.Popen([sys.executable, "-m", "autocan", "--no-browser", "--port", str(port)], env=env, stderr=subprocess.DEVNULL)
    for _ in range(150):
        if (home / "logs" / "bezig.json").exists():
            break
        time.sleep(0.2)
    first.kill()
    first.wait(10)
    with DataFolder(home) as d:
        assert d.log.last is not None, "killed: the next start knows"


# ---- log ----
def test_the_log_on_disk_holds_no_numbers_that_say_whose_car_it_is(home):
    c = CrashLog(home, "1.0")
    c.open()
    logging.getLogger("autocan.x").error("VIN ZARFAEBN7L7612345, serienummer: AB12-345, token acan_0011aabb_" + "x" * 43 + " op http://ik:geheim@host/")
    c.close()
    text = (home / "logs" / "autocan.log").read_text()
    for secret in ("ZARFAEBN7L7612345", "7612345", "AB12-345", "acan_0011", "geheim"):
        assert secret not in text
    assert "ZAR" in text and "***" in text
    assert scrub("KLASSENGEBOUWEN12") == scrub("KLASSENGEBOUWEN12") and scrub("12345678901234567") == "12345678901234567"


def test_a_crash_is_known_at_the_next_start(home):
    c = CrashLog(home, "1.0")
    c.open()
    threading.excepthook(threading.ExceptHookArgs((ValueError, ValueError("stuk"), None, threading.current_thread())))
    c._handler.flush()
    # no close(): the program is gone
    sys.excepthook, threading.excepthook = c._hooks
    logging.getLogger().removeHandler(c._handler)
    d = CrashLog(home, "1.1")
    last = d.open()
    assert last["version"] == "1.0" and any("achtergrondtaak" in x for x in last["lines"])
    assert "stuk" in d.text()
    d.close()
    assert CrashLog(home).open() is None


async def test_an_error_in_a_task_lands_in_the_log(caplog):
    loop = asyncio.get_running_loop()
    CrashLog.watch_loop(loop)
    loop.call_exception_handler({"message": "taak weg", "exception": RuntimeError("x")})
    assert any("taak weg" in r.message and r.exc_info for r in caplog.records)


async def test_the_screen_can_fetch_the_log(app, home):
    assert (await app("GET", "log"))["unclean"] is None
    await app("GET", "log/file", status=403, headers={})
    logging.getLogger("autocan.x").warning("auto ZARFAEBN7L7612345")
    text = (await app("GET", "log/file", raw=True)).decode()
    assert "ZAR******" in text and "7612345" not in text


# ---- connecting by itself ----
def test_the_arguments():
    a = parse_args(["--connect", "gvret:tcp:10.0.0.2:23", "--opname"])
    assert a.connect == {"kind": "gvret", "transport": "tcp", "address": "10.0.0.2:23", "options": {}} and a.opname
    assert connect_target("last") == "last"
    assert connect_target("gvret:/dev/ttyACM0")["transport"] == "serial"
    assert connect_target("elm327:192.168.0.10:35000")["transport"] == "tcp"
    assert connect_target("pythoncan:socketcan:can0")["options"] == {"interface": "socketcan"}
    for bad in ("simulator:giulia", "gvret:", "iets"):
        with pytest.raises(SystemExit):
            parse_args(["--connect", bad])


async def test_last_connection_is_remembered_and_repeated(app, home):
    car = VirtualCar(seed=1)
    await car.start()
    emu = GvretEmulator(SimBus(car), port=0)
    port = await emu.start()
    body = {"kind": "gvret", "transport": "tcp", "address": f"127.0.0.1:{port}"}
    try:
        await app.s.connect(body)
        await app.s.disconnect()
        assert LastConnection(home).last["address"] == body["address"]
        await app("PUT", "connect", {"auto": True}, status=403, headers={})
        assert (await app("PUT", "connect", {"auto": True}))["last"]["kind"] == "gvret"
        assert LastConnection(home).auto
        u = app.s.unattended = Unattended(app.s, "last", record=True, wait=(0.05,), poll=0.05)
        u.start()
        for _ in range(200):
            if app.s.recorder.running and app.s.recorder.frames:
                break
            await asyncio.sleep(0.05)
        assert app.s.recorder.running and app.s.recorder.frames
        assert not app.s.settings.get("allow_send") and not app.s.settings.get("allow_write")
        assert "listen_only" not in LastConnection(home).last["options"]
        first = app.s.recorder.name
        await app.s._record_stop()                                   # the size limit: a new file follows
        for _ in range(100):
            if app.s.recorder.running:
                break
            await asyncio.sleep(0.05)
        assert app.s.recorder.running and app.s.recorder.name != first
        await app.s.record_stop()                                    # the human: no new file
        await asyncio.sleep(0.3)
        assert not app.s.recorder.running and not u.task.done()
        await app.s.disconnect()                                     # the human again: it stays disconnected
        await asyncio.sleep(0.3)
        assert app.s.conn.state == ConnState.DISCONNECTED and u.task.done()
    finally:
        await emu.stop()
        await car.stop()


async def test_it_keeps_trying_until_the_adapter_is_there(app, caplog):
    port = pick_free_port()
    app.s.unattended = u = Unattended(app.s, {"kind": "gvret", "transport": "tcp", "address": f"127.0.0.1:{port}", "options": {}}, wait=(0.05,), poll=0.05)
    u.start()
    await asyncio.sleep(0.5)
    assert app.s.conn.state != ConnState.CONNECTED and not u.task.done()
    assert sum("Automatisch:" in r.message for r in caplog.records) <= 2, "the same reason is said once"


def test_a_hand_picked_driver_is_not_opened_by_itself(home):
    c = LastConnection(home)
    c.remember({"kind": "j2534", "transport": "j2534", "address": "x", "options": {"library": "/tmp/x.so"}})
    c.remember({"kind": "simulator", "transport": "virtual", "address": "giulia", "options": {}})
    assert c.last is None
    (home / "verbinding.json").write_text(json.dumps({"auto": "ja", "last": {"kind": "simulator", "address": "x"}}))
    assert LastConnection(home).auto is False and LastConnection(home).last is None


def test_help_lists_the_commands(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for word in ("status", "scan", "codes", "opnemen", "rapport", "export", "backup", "herstel", "--connect", "--opname"):
        assert word in out


async def test_disconnect_during_an_automatic_attempt_is_a_human_taking_over(app):
    u = app.s.unattended = Unattended(app.s, "last", wait=(0.05,), poll=0.05)

    async def long():
        await asyncio.sleep(30)
    u.task = asyncio.ensure_future(u._do(long()))
    await asyncio.sleep(0.01)
    assert u.busy
    u.taken_over("link")
    with pytest.raises(asyncio.CancelledError):
        await u.task
