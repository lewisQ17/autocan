import asyncio
import types

import pytest

from autocan.core import discovery
from autocan.core import transport as tr
from autocan.core.model import AdapterError, NotConnected, Unsupported


# ---- factory / helpers -------------------------------------------------------------------
def test_make_transport_kinds():
    assert isinstance(tr.make_transport("serial", "/dev/cu.usbserial-1", {}), tr.SerialTransport)
    assert isinstance(tr.make_transport("bluetooth", "/dev/cu.OBDII", {}), tr.SerialTransport)
    assert isinstance(tr.make_transport("ble", "AA:BB:CC:DD:EE:FF", {}), tr.BleTransport)
    assert isinstance(tr.make_transport("tcp", "192.168.0.10:35000", {}), tr.TcpTransport)
    with pytest.raises(Unsupported):
        tr.make_transport("carrier-pigeon", "x", {})


def test_guess_and_parse():
    assert tr.guess_transport("/dev/cu.usbserial") == "serial"
    assert tr.guess_transport("COM5") == "serial"
    assert tr.guess_transport("AA:BB:CC:DD:EE:FF") == "ble"
    assert tr.guess_transport("12345678-1234-1234-1234-123456789ABC") == "ble"
    assert tr.guess_transport("192.168.0.10:35000") == "tcp"
    assert tr.parse_host_port("192.168.0.10:35000") == ("192.168.0.10", 35000)
    assert tr.parse_host_port("tcp://host") == ("host", 35000)
    assert tr.parse_host_port("[::1]:23") == ("::1", 23)


def test_serial_descriptions():
    assert tr.SerialTransport("/dev/cu.usbserial-1410", {"baud": 38400}).description.startswith("USB-serieel")
    assert tr.SerialTransport("/dev/cu.OBDII-SPPDev", {}).description.startswith("Bluetooth (SPP)")


# ---- TCP ---------------------------------------------------------------------------------
async def test_tcp_roundtrip_and_peer_close_lost_once():
    conns = []

    async def handle(reader, writer):
        conns.append(writer)
        data = await reader.read(100)
        writer.write(b"echo:" + data)
        await writer.drain()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    t = tr.TcpTransport(f"127.0.0.1:{port}", {})
    lost = []
    t.on_lost = lost.append
    await t.open()
    assert t.is_open and "127.0.0.1" in t.description
    await t.write(b"ATI\r")
    got = b""
    while len(got) < 9:
        chunk = await t.read(100, timeout=2.0)
        assert chunk
        got += chunk
    assert got == b"echo:ATI\r"
    assert await t.read(10, timeout=0.05) == b""        # timeout -> b""
    conns[0].close()
    await asyncio.sleep(0.1)
    assert len(lost) == 1 and not t.is_open
    with pytest.raises(NotConnected):
        await t.read(10, timeout=0.1)
    await t.close()
    await t.close()                                      # idempotent
    assert len(lost) == 1
    server.close()
    await server.wait_closed()


async def test_tcp_refused_dutch():
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    t = tr.TcpTransport(f"127.0.0.1:{port}", {})
    with pytest.raises(AdapterError) as ei:
        await t.open()
    assert "127.0.0.1" in str(ei.value)


async def test_tcp_close_does_not_fire_lost():
    writers = []                                        # serverkant open houden, maar wel kunnen sluiten:
    server = await asyncio.start_server(lambda r, w: writers.append(w), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    t = tr.TcpTransport(f"127.0.0.1:{port}", {})
    lost = []
    t.on_lost = lost.append
    await t.open()
    await t.close()
    await asyncio.sleep(0.05)
    assert lost == []
    await t.open()                                      # reopen after close
    assert t.is_open
    await t.close()
    server.close()
    for w in writers:                                   # Python >= 3.12.1: wait_closed() wacht op elke open verbinding
        w.close()
    await server.wait_closed()


# ---- Serial (pyserial loop:// URL, no hardware) -------------------------------------------
async def test_serial_loopback_and_unplug():
    t = tr.SerialTransport("loop://", {"baud": 38400})
    lost = []
    t.on_lost = lost.append
    await t.open()
    await t.write(b"ATZ\r")
    got = b""
    for _ in range(20):
        got += await t.read(100, timeout=0.2)
        if len(got) >= 4:
            break
    assert got == b"ATZ\r"
    await t.set_baud(115200)
    assert t.baud == 115200 and "115200" in t.description

    # simulate unplug: the port starts raising in the reader thread
    def boom(*_a, **_k):
        raise OSError(6, "Device not configured")
    t._ser.read = boom
    await t.write(b"x")
    for _ in range(40):
        if lost:
            break
        await asyncio.sleep(0.05)
    assert len(lost) == 1 and "weggevallen" in lost[0]
    with pytest.raises(NotConnected):
        for _ in range(3):                  # bytes that arrived before the unplug are still delivered
            await t.read(10, timeout=0.1)
    await t.close()
    assert len(lost) == 1


async def test_serial_missing_port_dutch():
    t = tr.SerialTransport("/dev/cu.does-not-exist-autocan", {"baud": 38400})
    with pytest.raises(AdapterError, match="bestaat niet|kan niet geopend"):
        await t.open()


# ---- BLE GATT selection (fake bleak objects) ----------------------------------------------
def _char(uuid, props, mw=0):
    return types.SimpleNamespace(uuid=uuid, properties=props, max_write_without_response_size=mw)


def _svc(uuid, chars):
    return types.SimpleNamespace(uuid=uuid, characteristics=chars)


def test_ble_known_profile_fff0():
    t = tr.BleTransport("AA:BB:CC:DD:EE:FF", {})
    client = types.SimpleNamespace(mtu_size=185, services=[
        _svc(tr._u16(0x180A), [_char(tr._u16(0x2A29), ["read"])]),
        _svc(tr._u16(0xFFF0), [_char(tr._u16(0xFFF1), ["notify"]),
                               _char(tr._u16(0xFFF2), ["write", "write-without-response"], 182)]),
    ])
    t._select_chars(client)
    assert t.profile == "FFF0"
    assert t._notify_char.uuid.endswith("fff1-0000-1000-8000-00805f9b34fb") or "fff1" in t._notify_char.uuid
    assert t._with_response is True and t._chunk == 182


def test_ble_vlinker_single_char_and_generic_fallback():
    t = tr.BleTransport("x", {})
    v = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"
    client = types.SimpleNamespace(mtu_size=0, services=[
        _svc("e7810a71-73ae-499d-8c15-faa9aef0c3f2", [_char(v, ["notify", "write-without-response"], 20)])])
    t._select_chars(client)
    assert t.profile == "vLinker" and t._notify_char is t._write_char and t._chunk == 20
    assert t._with_response is False

    g = tr.BleTransport("x", {})
    client = types.SimpleNamespace(mtu_size=247, services=[
        _svc(tr._u16(0x1800), [_char(tr._u16(0x2A00), ["read", "write"])]),
        _svc("12345678-0000-0000-0000-000000000000", [_char("aaaa0001-0000-0000-0000-000000000000", ["indicate"]),
                                                     _char("aaaa0002-0000-0000-0000-000000000000", ["write"])])])
    g._select_chars(client)
    assert g.profile.startswith("generiek") and g._chunk == 244


def test_ble_override_and_no_uart():
    t = tr.BleTransport("x", {"ble_service": "FFE0", "ble_write_char": "FFE1", "ble_notify_char": "FFE1"})
    client = types.SimpleNamespace(mtu_size=23, services=[
        _svc(tr._u16(0xFFE0), [_char(tr._u16(0xFFE1), ["notify", "write-without-response"], 20)])])
    t._select_chars(client)
    assert t.profile == "handmatig"
    n = tr.BleTransport("x", {})
    with pytest.raises(Unsupported, match="UART"):
        n._select_chars(types.SimpleNamespace(mtu_size=23, services=[_svc(tr._u16(0x180F), [])]))


async def test_ble_chunked_write():
    t = tr.BleTransport("x", {})
    writes = []

    async def write_gatt_char(char, data, response):
        writes.append((bytes(data), response))

    t._client = types.SimpleNamespace(write_gatt_char=write_gatt_char, is_connected=True)
    t._write_char, t._chunk, t._with_response, t._open = object(), 20, False, True
    t._prepare_open()
    t._open = True
    await t.write(b"A" * 45)
    assert [len(w[0]) for w in writes] == [20, 20, 5]


async def test_ble_disconnect_callback_fires_lost_once():
    t = tr.BleTransport("x", {})
    lost = []
    t.on_lost = lost.append
    t._prepare_open()
    t._open = True
    t._on_disconnect(None)
    t._on_disconnect(None)
    await asyncio.sleep(0.01)
    assert lost == ["Bluetooth LE-verbinding verbroken."]


# ---- discovery ---------------------------------------------------------------------------
def _port(device, vid=None, pid=None, description="n/a", product=None, manufacturer=None):
    return types.SimpleNamespace(device=device, vid=vid, pid=pid, description=description, product=product,
                                 manufacturer=manufacturer)


def test_serial_entry_hints(monkeypatch):
    monkeypatch.setattr(discovery.sys, "platform", "darwin")
    e = discovery._serial_entry(_port("/dev/cu.usbmodem1", 0x0483, 0x5740, "STM32 Virtual ComPort"))
    assert e["kind_guess"] == "gvret" and e["vid"] == "0483" and e["pid"] == "5740"
    e = discovery._serial_entry(_port("/dev/cu.usbserial-A", 0x0403, 0x6015, "OBDLink SX", "OBDLink SX"))
    assert e["kind_guess"] == "elm327" and "OBDLink" in e["hint"]
    e = discovery._serial_entry(_port("/dev/cu.wchusbserial1", 0x1A86, 0x7523, "USB Serial"))
    assert e["kind_guess"] == "elm327" and "CH340" in e["hint"]
    e = discovery._serial_entry(_port("/dev/cu.OBDII-SPPDev"))
    assert e["kind_guess"] == "elm327" and "Bluetooth" in e["hint"] and e["description"] == "OBDII-SPPDev"
    e = discovery._serial_entry(_port("/dev/cu.BoseSpeaker"))
    assert e["kind_guess"] is None
    assert discovery._serial_entry(_port("/dev/cu.Bluetooth-Incoming-Port")) is None
    assert discovery._serial_entry(_port("/dev/tty.usbserial-A", 0x0403, 0x6001)) is None   # cu preferred


async def test_discover_never_raises(monkeypatch):
    class BadScanner:
        @staticmethod
        async def discover(**_kw):
            raise RuntimeError("Bluetooth device is turned off")

    import bleak
    monkeypatch.setattr(bleak, "BleakScanner", BadScanner)

    def slow_detect():
        import time
        time.sleep(10)
        return []
    monkeypatch.setattr(discovery, "_detect_python_can_blocking", slow_detect)
    monkeypatch.setattr(discovery, "_list_serial_blocking", lambda: [{"path": "/dev/cu.x"}])
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    res = await discovery.discover(ble=True, ble_timeout=0.5)
    assert loop.time() - t0 < 4.5
    assert res["ble"] == [] and "Bluetooth" in res["notes"]["ble"]
    assert res["python_can"] == [] and "python-can" in res["notes"]["python_can"]
    assert res["serial"] == [{"path": "/dev/cu.x"}]
    ids = {p["id"] for p in res["presets"]}
    assert {"sim", "wifi-elm", "esp32ret", "emu-elm", "emu-gvret"} <= ids
    wifi = next(p for p in res["presets"] if p["id"] == "wifi-elm")
    assert wifi["transport"] == "tcp" and wifi["address"] == "192.168.0.10:35000"


async def test_discover_ble_filters_by_name_and_service(monkeypatch):
    def adv(name, rssi, svcs=()):
        return types.SimpleNamespace(local_name=name, rssi=rssi, service_uuids=list(svcs))

    def dev(name):
        return types.SimpleNamespace(name=name)

    class Scanner:
        @staticmethod
        async def discover(**_kw):
            return {"A": (dev("IOS-Vlink"), adv("IOS-Vlink", -60)),
                    "B": (dev("Test iPhone"), adv("Test iPhone", -40)),
                    "C": (dev(None), adv(None, -70, [tr._u16(0xFFF0)])),
                    "D": (dev("OBDII"), adv("OBDII", -50))}

    import bleak
    monkeypatch.setattr(bleak, "BleakScanner", Scanner)
    out = await discovery._scan_ble(1.0, {})
    assert [e["address"] for e in out] == ["D", "A", "C"]
    assert all(e["kind_guess"] == "elm327" for e in out)


async def test_cancelled_serial_open_does_not_leak_the_port(monkeypatch):
    """Disconnect cancelling open() while pyserial still opens the port: the late port must be closed."""
    import time as _time
    from autocan.core.transport import SerialTransport

    opened = []

    class FakePort:
        def __init__(self):
            self.is_open = True
            self.in_waiting = 0

        def close(self):
            self.is_open = False

    def slow_open():
        _time.sleep(0.4)
        p = FakePort()
        opened.append(p)
        return p

    t = SerialTransport("/dev/cu.fake", {})
    monkeypatch.setattr(t, "_open_blocking", lambda: slow_open())
    task = asyncio.ensure_future(t.open())
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await t.close()
    for _ in range(50):
        if opened:
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.1)
    assert opened and not opened[0].is_open, "late-opened port must be closed"
