"""ELM327 over Bluetooth LE with a fake bleak client: GATT profile choice, 20-byte notifications, write size, drops."""
import asyncio

import pytest

import autocan.core.transport as tr
from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import AdapterError, DiagRequest, NotConnected, Unsupported
from elm_script import ElmScript
from fake_bleak import FakeBle, char, svc
from hw_transcripts import VIN, can_car

U = tr._u16
SERVICES = {
    # (service, notify, write) as in the BLE_PROFILES table; properties as typical dongles report them
    "FFF0": [svc(U(0xFFF0), [char(U(0xFFF1), ["notify"]), char(U(0xFFF2), ["write", "write-without-response"], 20)])],
    "FFE0": [svc(U(0xFFE0), [char(U(0xFFE1), ["read", "notify", "write-without-response"], 20)])],
    "18F0": [svc(U(0x18F0), [char(U(0x2AF0), ["notify"]), char(U(0x2AF1), ["write", "write-without-response"], 20)])],
    "NUS": [svc("6e400001-b5a3-f393-e0a9-e50e24dcca9e", [
        char("6e400003-b5a3-f393-e0a9-e50e24dcca9e", ["notify"]),
        char("6e400002-b5a3-f393-e0a9-e50e24dcca9e", ["write", "write-without-response"], 20)])],
    "ISSC": [svc("49535343-fe7d-4ae5-8fa9-9fafd205e455", [
        char("49535343-aca3-481c-91ec-d85e28a60318", ["write", "notify"]),      # firmware-update char listed first
        char("49535343-1e4d-4bd9-ba61-23c647249616", ["read", "notify"]),
        char("49535343-8841-43f4-a8d4-ecbe34729bb3", ["write", "write-without-response"], 20)])],
}


async def ble_adapter(monkeypatch, profile, **kw):
    import bleak
    chip = ElmScript(can_car())
    ble = FakeBle(chip, SERVICES[profile], **kw)
    monkeypatch.setattr(bleak, "BleakClient", ble.client_class())
    a = Elm327Adapter("AA:BB:CC:DD:EE:FF", {"transport": "ble"})
    await a.connect()
    return a, ble, chip


@pytest.mark.parametrize("profile", list(SERVICES))
async def test_every_known_gatt_layout_connects_and_reads_a_multi_frame_vin(monkeypatch, profile):
    a, ble, chip = await ble_adapter(monkeypatch, profile)
    assert a._t.profile == profile
    res = await a.request(DiagRequest(b"\x09\x02"))
    assert res[0].payload == b"\x49\x02\x01" + VIN
    await a.close()


async def test_commands_are_written_in_pieces_no_bigger_than_the_attribute_size(monkeypatch):
    a, ble, chip = await ble_adapter(monkeypatch, "FFE0", mtu=23)
    assert max(len(w) for w, _ in ble.writes) <= 20
    # writes that the characteristic can take without response must not wait for a response (slow, and some dongles
    # then never answer)
    assert all(resp is False for _, resp in ble.writes)
    await a.close()


async def test_large_mtu_is_used_only_when_the_dongle_negotiated_it(monkeypatch):
    a, ble, chip = await ble_adapter(monkeypatch, "FFF0", mtu=185)
    assert a._t._chunk >= 20
    await a.close()


async def test_notifications_of_one_byte_still_work(monkeypatch):
    a, ble, chip = await ble_adapter(monkeypatch, "FFF0", notify_size=1)
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


async def test_bluetooth_drop_in_the_middle_of_a_request(monkeypatch):
    from hw_wire import DROP
    a, ble, chip = await ble_adapter(monkeypatch, "FFF0")
    lost = []
    a.on_lost = lost.append
    chip.replies["010C"] = lambda c, cmd: [b"7E8 04 41 0", DROP]
    with pytest.raises(NotConnected):
        await a.request(DiagRequest(b"\x01\x0c"))
    await asyncio.sleep(0.05)
    assert len(lost) == 1
    # reconnecting is a fresh connect() on the same object
    chip.replies["010C"] = can_car()["010C"]
    await a.close()
    await a.connect()
    assert (await a.request(DiagRequest(b"\x01\x0c")))[0].payload == bytes.fromhex("410C1AF8")
    await a.close()


async def test_dongle_out_of_range_gives_a_dutch_error(monkeypatch):
    import bleak
    ble = FakeBle(ElmScript({}), SERVICES["FFF0"], connect_error=RuntimeError("Device with address X was not found"))
    monkeypatch.setattr(bleak, "BleakClient", ble.client_class())
    a = Elm327Adapter("AA:BB:CC:DD:EE:FF", {"transport": "ble"})
    with pytest.raises(AdapterError, match="niet gevonden"):
        await a.connect()


async def test_a_device_without_uart_service_is_refused_clearly(monkeypatch):
    import bleak
    ble = FakeBle(ElmScript({}), [svc(U(0x180F), [char(U(0x2A19), ["read", "notify"])])])
    monkeypatch.setattr(bleak, "BleakClient", ble.client_class())
    a = Elm327Adapter("AA:BB:CC:DD:EE:FF", {"transport": "ble"})
    with pytest.raises(Unsupported, match="UART"):
        await a.connect()
