"""Desktop app: pure logic (port pick, lifecycle, single instance, CLI flags, packaging files). The window is always mocked."""
from __future__ import annotations

import ast
import asyncio
import inspect
import re
import socket
import struct
import sys
import urllib.request
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from autocan.desktop import __main__ as dm
from autocan.desktop import runner
from autocan.desktop.instance import AlreadyRunning, InstanceLock
from autocan.desktop.runner import ServerThread, pick_free_port, smoke_check
from autocan.session.coding import CodingManager

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")


class FakeWebview:
    def __init__(self, on_start=None):
        self.settings: dict = {}
        self.windows: list[tuple] = []
        self.started = False
        self.on_start = on_start

    def create_window(self, title, url, **kw):
        self.windows.append((title, url, kw))

    def start(self):
        self.started = True
        if self.on_start:
            self.on_start(self.windows[0][1])


# ---- port pick
def test_pick_free_port_is_free_and_loopback():
    port = pick_free_port()
    assert 1024 <= port <= 65535
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


# ---- CLI flags
def test_defaults():
    a = dm.parse_args([])
    assert (a.port, a.sim, a.sim_auto, a.smoke, a.no_single) == (0, False, None, False, False)


def test_flags():
    a = dm.parse_args(["--sim-auto", "golf", "--smoke", "--port", "9000", "--sim-sgw", "bypass"])
    assert (a.sim_auto, a.smoke, a.port, a.sim_sgw) == ("golf", True, 9000, "bypass")


@pytest.mark.parametrize("argv", [["--port", "70000"], ["--sim-auto", "nietbestaand"], ["--sim-sgw", "x"]])
def test_bad_flags_exit(argv):
    with pytest.raises(SystemExit):
        dm.parse_args(argv)


# ---- single instance
def test_second_lock_refused_and_released(tmp_path):
    p = tmp_path / "x.lock"
    first = InstanceLock(p).acquire()
    first.publish(port=1234)
    with pytest.raises(AlreadyRunning):
        InstanceLock(p).acquire()
    first.release()
    InstanceLock(p).acquire().release()       # free again after release


def test_lock_info_roundtrip(tmp_path):
    p = tmp_path / "x.lock"
    with InstanceLock(p) as lk:
        lk.publish(port=4321)
        if sys.platform != "win32":           # Windows byte locks also block readers
            assert lk.read_info()["port"] == 4321


def test_main_refuses_second_instance(tmp_path, capsys):
    p = tmp_path / "x.lock"
    with InstanceLock(p):
        wv = FakeWebview()
        assert dm.main([], webview_module=wv, lock_path=p) == dm.EXIT_ALREADY
        assert not wv.windows
    assert "draait al" in capsys.readouterr().err


# ---- lifecycle with a real local server, mocked window
def test_window_opens_server_url_and_server_stops_on_close(tmp_path):
    seen = {}

    def during(url):
        with urllib.request.urlopen(url, timeout=10) as r:
            seen["status"] = r.status
            seen["body"] = r.read().decode()
        seen["url"] = url

    wv = FakeWebview(on_start=during)
    assert dm.main(["--no-single"], webview_module=wv) == 0
    title, url, kw = wv.windows[0]
    assert title == "AutoCAN" and url.startswith("http://127.0.0.1:") and wv.started
    assert wv.settings.get("ALLOW_DOWNLOADS") is True
    assert seen["status"] == 200
    # the window counts as the human UI: the page carries the UI token, and only the loopback address is used
    assert re.search(r'name="autocan-ui-token" content="[\w-]{20,}"', seen["body"])
    port = int(url.rsplit(":", 1)[1].strip("/"))
    with socket.socket() as s:
        s.settimeout(2)
        assert s.connect_ex(("127.0.0.1", port)) != 0          # server stopped after the window closed


def test_lock_released_after_main(tmp_path):
    p = tmp_path / "x.lock"
    dm.main([], webview_module=FakeWebview(), lock_path=p)
    InstanceLock(p).acquire().release()


def test_smoke_mode_ok_without_window():
    wv = FakeWebview()
    assert dm.main(["--smoke", "--no-single"], webview_module=wv) == 0
    assert not wv.windows


def test_smoke_check_reports_unreachable():
    assert smoke_check(f"http://127.0.0.1:{pick_free_port()}/", timeout=1)


def test_api_with_token_is_human_but_without_is_not():
    st = ServerThread()
    url = st.start()
    try:
        body = urllib.request.urlopen(url, timeout=10).read().decode()
        token = re.search(r'name="autocan-ui-token" content="([^"]+)"', body).group(1)
        req = urllib.request.Request(url + "api/state", headers={"X-AutoCAN-UI": token})
        assert urllib.request.urlopen(req, timeout=10).status == 200
        bad = urllib.request.Request(url + "api/state", headers={"Host": "evil.example"})
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(bad, timeout=10)
    finally:
        st.stop()
    assert not st.running


def test_closing_lets_a_running_write_finish(monkeypatch):
    """A slow or silent module: Session.shutdown waits for the write (up to 90 s). Closing the window may not cut that off."""
    from autocan.session import Session
    done = []
    real = Session.shutdown

    async def writing(self):
        await asyncio.sleep(17.0)            # longer than the 15 s the cleanup used to get
        done.append(True)
        await real(self)

    monkeypatch.setattr(Session, "shutdown", writing)
    st = ServerThread()
    st.start()
    st.stop()
    assert done and not st.running


def test_shutdown_times_fit_inside_each_other():
    """settle() < cleanup (window and --no-browser) < stop() and the service's TimeoutStopSec."""
    settle = inspect.signature(CodingManager.settle).parameters["timeout"].default
    stop = inspect.signature(ServerThread.stop).parameters["timeout"].default
    browser = float(re.search(r"wait_for\(runner\.cleanup\(\), ([\d.]+)\)", (ROOT / "autocan" / "__main__.py").read_text()).group(1))
    unit = int(re.search(r"^TimeoutStopSec=(\d+)$", (ROOT / "deploy" / "raspberrypi.sh").read_text(), re.M).group(1))
    assert settle < runner.CLEANUP_TIMEOUT < stop
    assert settle < browser < unit


def test_explicit_busy_port_is_an_error_not_silently_replaced():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        st = ServerThread(port=busy.getsockname()[1])
        with pytest.raises(RuntimeError):
            st.start()
        st.stop()


def test_missing_webview_is_a_clear_exit(monkeypatch, capsys):
    monkeypatch.setattr(dm, "_import_webview", lambda *_a: None)
    assert dm.main(["--no-single"]) == dm.EXIT_NO_WINDOW


# ---- packaging files
def test_spec_and_entry_parse_and_cover_data_and_native():
    spec = (ROOT / "packaging" / "autocan.spec").read_text()
    ast.parse(spec)
    ast.parse((ROOT / "packaging" / "entry.py").read_text())
    for needle in ('collect_data_files("autocan")', "autocan_native", "AutoCAN.app", "AutoCAN.ico", "webview"):
        assert needle in spec


def test_pyproject_has_desktop_group_and_gui_script():
    text = (ROOT / "pyproject.toml").read_text()
    assert "desktop = [" in text and "pywebview" in text
    assert 'autocan-desktop = "autocan.desktop.__main__:main"' in text


def test_workflow_is_manual_only_and_smoke_tests():
    wf = (ROOT / ".github" / "workflows" / "desktop.yml").read_text()
    assert re.search(r"^on:\n  workflow_dispatch:\n", wf, re.M)
    assert "push:" not in wf and "pull_request:" not in wf
    assert "macos-latest" in wf and "windows-latest" in wf and "--smoke" in wf


def test_icons_are_valid(tmp_path):
    sys.path.insert(0, str(ROOT / "packaging"))
    try:
        import make_icons
    finally:
        sys.path.remove(str(ROOT / "packaging"))
    paths = {p.name: p for p in make_icons.build(tmp_path)}
    png = paths["AutoCAN.png"].read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", png[16:24])
    assert (w, h) == (1024, 1024)
    idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
    assert len(zlib.decompress(idat)) == 1024 * (1 + 4 * 1024)
    ico = paths["AutoCAN.ico"].read_bytes()
    assert struct.unpack("<HHH", ico[:6]) == (0, 1, 6)
    icns = paths["AutoCAN.icns"].read_bytes()
    assert icns[:4] == b"icns" and struct.unpack(">I", icns[4:8])[0] == len(icns)
