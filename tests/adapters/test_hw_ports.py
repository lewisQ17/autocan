"""Serial / Bluetooth / WiFi port handling on macOS, Windows and Linux.

The error strings are the ones pyserial 3.5 raises on each system (pyserial serialposix.py / serialwin32.py): the text
is built from the OS error, so the same situation reads differently per platform.
"""
import asyncio
import types

import pytest

import autocan.core.discovery as disc
import autocan.core.transport as tr
from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import AdapterError
from elm_script import ElmScript
from hw_transcripts import can_car
from hw_wire import ScriptedWire


@pytest.mark.parametrize("path,exc,expect", [
    # Linux
    ("/dev/ttyUSB0", "could not open port /dev/ttyUSB0: [Errno 13] Permission denied: '/dev/ttyUSB0'", "dialout"),
    ("/dev/ttyUSB0", "Could not exclusively lock port /dev/ttyUSB0: [Errno 11] Resource temporarily unavailable", "bezet"),
    ("/dev/ttyUSB0", "could not open port /dev/ttyUSB0: [Errno 2] No such file or directory: '/dev/ttyUSB0'", "bestaat niet"),
    ("/dev/rfcomm0", "could not open port /dev/rfcomm0: [Errno 16] Device or resource busy: '/dev/rfcomm0'", "bezet"),
    # macOS
    ("/dev/cu.usbserial-110", "Could not exclusively lock port /dev/cu.usbserial-110: [Errno 35] Resource temporarily unavailable", "bezet"),
    ("/dev/cu.OBDII", "could not open port /dev/cu.OBDII: [Errno 6] Device not configured: '/dev/cu.OBDII'", "bestaat niet"),
    # Windows
    ("COM3", "could not open port 'COM3': PermissionError(13, 'Access is denied.', None, 5)", "toegang"),
    ("COM9", "could not open port 'COM9': FileNotFoundError(2, 'The system cannot find the file specified.', None, 2)", "bestaat niet"),
    ("COM5", "could not open port 'COM5': OSError(22, 'The semaphore timeout period has expired.', None, 121)", "reageert niet"),
])
def test_serial_open_errors_read_as_the_real_cause_in_dutch(path, exc, expect):
    assert expect in tr._serial_error_text(path, Exception(exc))


def test_macos_tty_is_swapped_for_cu_only_when_cu_exists(monkeypatch):
    monkeypatch.setattr(tr.sys, "platform", "darwin")
    monkeypatch.setattr(tr.os.path, "exists", lambda p: p == "/dev/cu.OBDII")
    assert tr._normalise_serial_path("/dev/tty.OBDII") == "/dev/cu.OBDII"
    assert tr._normalise_serial_path("/dev/tty.other") == "/dev/tty.other"
    monkeypatch.setattr(tr.sys, "platform", "linux")
    assert tr._normalise_serial_path("/dev/tty.OBDII") == "/dev/tty.OBDII"


@pytest.mark.parametrize("path,bt", [
    ("/dev/cu.OBDII", True), ("/dev/cu.vLinker-FS", True), ("/dev/rfcomm0", True),
    ("/dev/cu.usbserial-1410", False), ("/dev/cu.wchusbserial1420", False), ("/dev/cu.usbmodem1101", False),
    ("/dev/ttyUSB0", False), ("/dev/ttyACM0", False), ("COM3", False),
])
def test_bluetooth_or_usb_guess(path, bt):
    assert tr._looks_bluetooth(path) is bt


def test_windows_com_ports_get_the_long_open_time_because_they_may_be_bluetooth():
    assert tr._default_open_timeout("COM5") == 15.0
    assert tr._default_open_timeout("\\\\.\\COM12") == 15.0
    assert tr._default_open_timeout("/dev/ttyUSB0") == 8.0
    assert tr._default_open_timeout("/dev/cu.OBDII") == 15.0


def test_guess_transport_per_platform_spelling():
    g = tr.guess_transport
    assert g("COM3") == "serial" and g("com12") == "serial"
    assert g("/dev/ttyUSB0") == "serial" and g("/dev/cu.usbserial-1410") == "serial"
    assert g("192.168.0.10:35000") == "tcp" and g("tcp://192.168.0.10:35000") == "tcp"
    assert g("AA:BB:CC:DD:EE:FF") == "ble"                                   # Linux / Windows BLE address
    assert g("6E4F4A0C-2B5A-4C3E-9F1B-1A2B3C4D5E6F") == "ble"                # macOS CoreBluetooth UUID


def _port(device, description="n/a", vid=None, pid=None, manufacturer=None):
    return types.SimpleNamespace(device=device, description=description, vid=vid, pid=pid, product=None,
                                 manufacturer=manufacturer)


def test_discovery_recognises_adapters_on_each_platform(monkeypatch):
    monkeypatch.setattr(disc.sys, "platform", "win32")
    e = disc._serial_entry(_port("COM7", "Standard Serial over Bluetooth link (COM7)"))
    assert e["kind_guess"] is None and "Bluetooth" in e["hint"]                # a nameless BT link proves nothing
    e = disc._serial_entry(_port("COM4", "USB Serial Port (COM4)", vid=0x1A86, pid=0x7523, manufacturer="wch.cn"))
    assert e["kind_guess"] == "elm327" and "CH340" in e["hint"]
    monkeypatch.setattr(disc.sys, "platform", "darwin")
    assert disc._serial_entry(_port("/dev/tty.OBDII")) is None                  # the cu.* twin is listed instead
    assert disc._serial_entry(_port("/dev/cu.Bluetooth-Incoming-Port")) is None
    e = disc._serial_entry(_port("/dev/cu.OBDII"))
    assert e["kind_guess"] == "elm327" and "koppelen" in e["hint"]
    monkeypatch.setattr(disc.sys, "platform", "linux")
    e = disc._serial_entry(_port("/dev/ttyUSB0", "FT232R USB UART", vid=0x0403, pid=0x6001))
    assert e["kind_guess"] == "elm327"


async def test_wifi_adapter_that_is_already_taken_by_a_phone_app_says_so():
    # many WiFi ELM327 clones accept one TCP client only: a second one is refused or reset
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    t = tr.TcpTransport(f"127.0.0.1:{port}")
    with pytest.raises(AdapterError, match="één verbinding"):
        await t.open()


async def test_j1939_protocol_number_is_not_lost_when_reading_ATDPN():
    # ATDPN prints 'A' + number for an automatically found protocol, a lone 'A' for protocol 10 (SAE J1939)
    for answer, num in (("A6", 6), ("6", 6), ("A7", 7), ("A", 10), ("AA", 10), ("B", 11)):
        chip = ElmScript({**can_car(), "ATDPN": answer})
        wire = ScriptedWire(chip)
        a = Elm327Adapter("scripted", {}, transport=wire)
        await a.connect()
        assert a._proto == num, (answer, a._proto)
        await a.close()
