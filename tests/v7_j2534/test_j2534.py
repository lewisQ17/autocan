"""J2534 (SAE J2534-1 04.04) PassThru adapter: ctypes wrapper, device discovery and AutoCAN adapter integration.

All tests use FakePassThru (tests/v7_j2534/fake_passthru.py); no real DLL or hardware.
"""
from __future__ import annotations

import asyncio
import json
import sys
import os

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from fake_passthru import ERR_BUFFER_EMPTY, ERR_DEVICE_NOT_CONNECTED, FakePassThru  # noqa: E402

from autocan.adapters import j2534  # noqa: E402
from autocan.core.adapter import ADAPTERS  # noqa: E402
from autocan.core.model import AdapterError, Blocked, CanFrame, DiagRequest  # noqa: E402


# ---- ctypes wrapper -----------------------------------------------------------------------------
def test_open_connect_version_and_close():
    lib = FakePassThru()
    pt = j2534.PassThru(lib)
    dev = pt.open()
    assert dev == 7
    chan = pt.connect(dev, j2534.CAN, j2534.CAN_ID_BOTH, 500_000)
    assert chan == 3
    assert lib.connected_with == {"protocol": j2534.CAN, "flags": j2534.CAN_ID_BOTH, "baud": 500_000}
    assert pt.read_version(dev) == {"firmware": "1.2.3", "dll": "4.5", "api": "04.04"}
    pt.disconnect(chan)
    pt.close(dev)
    assert ("disconnect", 3) in lib.calls and ("close", 7) in lib.calls


def test_error_carries_last_error_text():
    lib = FakePassThru(open_error=ERR_DEVICE_NOT_CONNECTED)
    pt = j2534.PassThru(lib)
    with pytest.raises(j2534.J2534Error) as ei:
        pt.open()
    assert ei.value.code == ERR_DEVICE_NOT_CONNECTED
    assert "Device not found" in str(ei.value)
    assert "ERR_DEVICE_NOT_CONNECTED" in str(ei.value)


def test_read_and_write_raw_can_11_and_29_bit():
    lib = FakePassThru()
    pt = j2534.PassThru(lib)
    lib.feed(0x7E8, b"\x03\x41\x0c\x10", extended=False)
    lib.feed(0x18DAF110, b"\x02\x50\x01", extended=True)
    msgs = pt.read_msgs(3, max_msgs=8, timeout_ms=0)
    assert [(m.arb_id, m.data, m.extended) for m in msgs] == [
        (0x7E8, b"\x03\x41\x0c\x10", False), (0x18DAF110, b"\x02\x50\x01", True)]
    assert pt.read_msgs(3, max_msgs=8, timeout_ms=0) == []          # ERR_BUFFER_EMPTY = no messages, no error
    pt.write_msgs(3, j2534.CAN, [(0x18DA10F1, b"\x02\x10\x03", True)], timeout_ms=50)
    w = lib.written[-1]
    assert w["id"] == 0x18DA10F1 and w["data"] == b"\x02\x10\x03"
    assert w["flags"] & j2534.CAN_29BIT_ID


def test_pass_all_filters_cover_11_and_29_bit():
    lib = FakePassThru()
    pt = j2534.PassThru(lib)
    pt.start_pass_all(3)
    kinds = {(f["type"], bool(f["mask"]["flags"] & j2534.CAN_29BIT_ID)) for f in lib.filters}
    assert kinds == {(j2534.PASS_FILTER, False), (j2534.PASS_FILTER, True)}
    assert all(f["mask"]["data"] == b"\x00\x00\x00\x00" for f in lib.filters)


def test_iso15765_flow_control_filter_29_bit_giorgio():
    lib = FakePassThru()
    pt = j2534.PassThru(lib)
    fid = pt.start_iso15765_flow(3, tx_id=0x18DA10F1, rx_id=0x18DAF110, extended=True)
    assert fid == 1
    f = lib.filters[0]
    assert f["type"] == j2534.FLOW_CONTROL_FILTER
    assert f["mask"]["data"] == b"\x1f\xff\xff\xff"
    assert f["pattern"]["data"] == (0x18DAF110).to_bytes(4, "big")
    assert f["fc"]["data"] == (0x18DA10F1).to_bytes(4, "big")
    assert f["pattern"]["protocol"] == j2534.ISO15765
    assert f["fc"]["flags"] & j2534.CAN_29BIT_ID and f["fc"]["flags"] & j2534.ISO15765_FRAME_PAD


def test_iso15765_flow_control_filter_11_bit():
    lib = FakePassThru()
    j2534.PassThru(lib).start_iso15765_flow(3, tx_id=0x7E0, rx_id=0x7E8, extended=False)
    f = lib.filters[0]
    assert f["mask"]["data"] == b"\x00\x00\x07\xff"
    assert not f["fc"]["flags"] & j2534.CAN_29BIT_ID


def test_tx_echo_and_indications_are_skipped():
    lib = FakePassThru()
    pt = j2534.PassThru(lib)
    lib.feed(0x7E0, b"\x01", rx_status=j2534.TX_MSG_TYPE)
    lib.feed(0x7E8, b"\x02", rx_status=j2534.START_OF_MESSAGE)
    lib.feed(0x7E8, b"\x03")
    msgs = pt.read_msgs(3, 8, 0)
    assert [m.data for m in msgs] == [b"\x03"]


# ---- discovery ----------------------------------------------------------------------------------
class _FakeWinreg:
    HKEY_LOCAL_MACHINE = "HKLM"
    KEY_READ = 1

    def __init__(self, tree):
        self.tree = tree

    def OpenKey(self, root, path, reserved=0, access=0):
        if path not in self.tree:
            raise OSError("missing")
        return path

    def EnumKey(self, key, i):
        subs = sorted({p[len(key) + 1:].split("\\")[0] for p in self.tree if p.startswith(key + "\\")})
        if i >= len(subs):
            raise OSError("done")
        return subs[i]

    def QueryValueEx(self, key, name):
        vals = self.tree[key]
        if name not in vals:
            raise OSError(name)
        return vals[name], 1

    def CloseKey(self, key):
        pass


def test_discover_windows_registry_both_views():
    base = "SOFTWARE\\PassThruSupport.04.04"
    wow = "SOFTWARE\\WOW6432Node\\PassThruSupport.04.04"
    tree = {base: {}, base + "\\Tactrix": {"Name": "OpenPort 2.0", "Vendor": "Tactrix",
                                           "FunctionLibrary": "C:\\op20pt32.dll", "CAN": 1, "ISO15765": 1},
            wow: {}, wow + "\\Mongoose": {"Name": "Mongoose", "Vendor": "Drew", "FunctionLibrary": "C:\\m.dll",
                                         "CAN": 1}}
    devs = j2534.list_devices(platform="win32", winreg=_FakeWinreg(tree), dirs=[])
    names = {d["name"]: d for d in devs}
    assert set(names) == {"OpenPort 2.0", "Mongoose"}
    assert names["OpenPort 2.0"]["library"] == "C:\\op20pt32.dll" and names["OpenPort 2.0"]["iso15765"]
    assert names["Mongoose"]["source"].startswith("register")
    assert names["Mongoose"]["iso15765"] is False


def test_discover_json_files(tmp_path):
    lib = tmp_path / "libfake.so"
    lib.write_bytes(b"x")
    (tmp_path / "dev.json").write_text(json.dumps({"name": "Macchina M2", "vendor": "Macchina",
                                                   "library": str(lib), "protocols": ["CAN", "ISO15765"]}))
    (tmp_path / "broken.json").write_text("{not json")
    devs = j2534.list_devices(platform="linux", dirs=[str(tmp_path)])
    assert len(devs) == 1
    d = devs[0]
    assert d["name"] == "Macchina M2" and d["library"] == str(lib) and d["can"] and d["iso15765"]


def test_discover_never_raises_on_missing_dirs():
    assert j2534.list_devices(platform="darwin", dirs=["/nonexistent/passthru"]) == []


def test_resolve_library_rejects_unknown_manual_path(tmp_path):
    bad = tmp_path / "evil.txt"
    bad.write_text("x")
    with pytest.raises(AdapterError):
        j2534.resolve_library(str(bad), {}, devices=[])
    with pytest.raises(AdapterError):
        j2534.resolve_library(str(tmp_path / "missing.so"), {}, devices=[])
    ok = tmp_path / "libpt.so"
    ok.write_bytes(b"x")
    with pytest.raises(AdapterError):          # manual path needs an explicit opt-in
        j2534.resolve_library(str(ok), {}, devices=[])
    assert j2534.resolve_library(str(ok), {"manual_library": True}, devices=[]) == (str(ok), None)


def test_resolve_library_by_device_name():
    devs = [{"name": "OpenPort 2.0", "library": "C:\\op20.dll"}]
    assert j2534.resolve_library("OpenPort 2.0", {}, devices=devs) == ("C:\\op20.dll", "OpenPort 2.0")
    with pytest.raises(AdapterError):
        j2534.resolve_library("Onbekend toestel", {}, devices=devs)


# ---- adapter ------------------------------------------------------------------------------------
@pytest.fixture
def fake(monkeypatch):
    lib = FakePassThru()
    monkeypatch.setattr(j2534, "list_devices", lambda **kw: [{"name": "Fake PT", "library": "/x/libfake.so"}])
    monkeypatch.setattr(j2534, "load_library", lambda path: lib)
    return lib


def test_adapter_registered():
    assert ADAPTERS.get("j2534") is j2534.J2534Adapter


async def test_adapter_connects_listen_only_and_monitors(fake):
    ad = j2534.J2534Adapter("Fake PT", {"activity_wait": 0.2})
    info = await ad.connect()
    try:
        assert info.kind == "j2534"
        assert info.buses[0].listen_only is True
        assert info.buses[0].bitrate == 500_000
        assert info.firmware == "1.2.3"
        assert fake.connected_with["protocol"] == j2534.CAN
        assert fake.connected_with["flags"] & j2534.CAN_ID_BOTH
        assert any("bevestigt" in n for n in info.extra["notes"])      # honest: no hardware listen-only
        got: list[CanFrame] = []
        await ad.start_monitor(got.append)
        fake.feed(0x123, b"\x01\x02")
        fake.feed(0x18FEF100, b"\xaa", extended=True)
        for _ in range(100):
            if len(got) >= 2:
                break
            await asyncio.sleep(0.01)
        assert [(f.arb_id, f.extended) for f in got] == [(0x123, False), (0x18FEF100, True)]
        assert fake.written == []                                       # nothing sent
    finally:
        await ad.close()
    assert ("disconnect", 3) in fake.calls and ("close", 7) in fake.calls


async def test_adapter_sends_nothing_while_listen_only(fake):
    ad = j2534.J2534Adapter("Fake PT", {"listen_only": True})
    await ad.connect()
    try:
        with pytest.raises(Blocked):
            await ad.send_frame(CanFrame(arb_id=0x7DF, data=b"\x02\x01\x00", bus=0))
        assert fake.written == []
    finally:
        await ad.close()


async def test_adapter_refuses_tx_without_traffic(fake):
    ad = j2534.J2534Adapter("Fake PT", {"activity_wait": 0.1})
    await ad.connect()
    try:
        with pytest.raises(Blocked):
            await ad.send_frame(CanFrame(arb_id=0x7DF, data=b"\x02\x01\x00", bus=0))
        assert fake.written == []
    finally:
        await ad.close()


async def test_adapter_obd_request_via_isotp(fake):
    ad = j2534.J2534Adapter("Fake PT", {"activity_wait": 1.0, "extended": False})
    await ad.connect()
    try:
        fake.feed(0x100, b"\x00")                      # traffic on the bus at the right bitrate

        async def ecu():
            for _ in range(200):
                if fake.written:
                    break
                await asyncio.sleep(0.01)
            fake.feed(0x7E8, b"\x04\x41\x0c\x1a\xf8\x55\x55\x55")
        task = asyncio.create_task(ecu())
        res = await ad.request(DiagRequest(payload=b"\x01\x0c", timeout=1.0, expect_multiple=False))
        await task
        assert res[0].rx_id == 0x7E8 and res[0].payload == b"\x41\x0c\x1a\xf8"
        assert fake.written[0]["id"] == 0x7DF and fake.written[0]["protocol"] == j2534.CAN
    finally:
        await ad.close()


async def test_adapter_read_error_reports_link_loss(fake):
    ad = j2534.J2534Adapter("Fake PT", {})
    lost: list[str] = []
    await ad.connect()
    ad.on_lost = lost.append
    try:
        fake.read_error = ERR_DEVICE_NOT_CONNECTED
        for _ in range(100):
            if lost:
                break
            await asyncio.sleep(0.01)
        assert lost and "USB link lost" in lost[0]
    finally:
        await ad.close()


async def test_adapter_connect_error_is_dutch_and_closes_device(monkeypatch):
    lib = FakePassThru(connect_error=0x19)   # ERR_INVALID_BAUDRATE
    monkeypatch.setattr(j2534, "list_devices", lambda **kw: [{"name": "Fake PT", "library": "/x/lib.so"}])
    monkeypatch.setattr(j2534, "load_library", lambda path: lib)
    ad = j2534.J2534Adapter("Fake PT", {})
    with pytest.raises(AdapterError) as ei:
        await ad.connect()
    assert "Baudrate not supported" in str(ei.value)
    assert ("close", 7) in lib.calls


async def test_bitrate_change_needs_reconnect(fake):
    ad = j2534.J2534Adapter("Fake PT", {})
    await ad.connect()
    try:
        from autocan.core.model import Unsupported
        with pytest.raises(Unsupported):
            await ad.configure_bus(0, bitrate=250_000)
        await ad.configure_bus(0, listen_only=False)
        assert ad.info.buses[0].listen_only is False
    finally:
        await ad.close()


def test_connection_manager_knows_kind():
    from autocan.session import connection
    assert "j2534" in connection.KINDS


def test_buffer_empty_constant_matches_spec():
    assert j2534.ERR_BUFFER_EMPTY == ERR_BUFFER_EMPTY == 0x10


async def test_discover_lists_j2534_devices_as_choices(monkeypatch):
    from autocan.core import discovery
    monkeypatch.setattr(j2534, "list_devices", lambda **kw: [
        {"name": "OpenPort 2.0", "vendor": "Tactrix", "library": "C:\\op20.dll", "can": True, "iso15765": True,
         "source": "register"}])

    async def none(notes):
        return []
    monkeypatch.setattr(discovery, "_scan_serial", none)
    monkeypatch.setattr(discovery, "_scan_python_can", none)
    res = await discovery.discover(ble=False)
    j = [p for p in res["presets"] if p["kind"] == "j2534"]
    assert j == [{"id": "j2534:OpenPort 2.0", "label": "J2534: OpenPort 2.0 (Tactrix)", "kind": "j2534",
                  "transport": "j2534", "address": "OpenPort 2.0", "options": {}}]
    assert res["j2534"][0]["library"] == "C:\\op20.dll"
