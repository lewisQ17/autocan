"""A listen-only setting the owner put on a third-party GVRET device is not lifted by AutoCAN; our own firmware's
power-up listen-only and buses we restored ourselves are (security review 2026-11-16)."""
import pytest

from autocan.adapters import gvret as gv
from autocan.adapters.gvret import GvretAdapter


async def configured(own_fw: bool, address: str = "127.0.0.1:1"):
    ad = GvretAdapter(address, {"transport": "tcp"})
    written = []

    async def fake_write(data):
        written.append(data)
    ad._write = fake_write
    dev = [(True, True, 500000), (True, False, 125000), (True, True, 500000)]   # bus 0 + 2 listen-only on the device
    await ad._configure(3, dev, {}, own_fw)
    return ad


async def test_third_party_listen_only_stays_the_owners_choice():
    ad = await configured(False)
    assert 0 not in ad._auto_passive and 2 not in ad._auto_passive
    assert 1 in ad._auto_passive                 # a bus that was active on the device: we made it passive, ours to lift


async def test_own_firmware_listen_only_is_the_power_up_default():
    ad = await configured(True)
    assert {0, 1, 2} <= ad._auto_passive


async def test_bus_we_restored_ourselves_is_ours_again():
    gv._RESTORED.add(("127.0.0.1:9", 0))
    try:
        ad = await configured(False, "127.0.0.1:9")
        assert 0 in ad._auto_passive and 2 not in ad._auto_passive
    finally:
        gv._RESTORED.discard(("127.0.0.1:9", 0))
