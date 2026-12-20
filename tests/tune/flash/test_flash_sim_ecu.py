"""The simulator's fake flashable engine computer (sim/tune_ecu.py)."""
import pytest

from autocan.protocols.uds import UdsNegative
from autocan.sim.car import VirtualCar
from autocan.sim.tune_ecu import (SIM_CHECKSUM_REGIONS, SIM_FLASH_BASE, SIM_FLASH_SIZE, SIM_IDENT, SIM_ROUTINE_CHECK,
                                  SIM_ROUTINE_ERASE, TUNE_ECU_ADDRESS, TuneSimEcu, sim_checksum_fix, sim_checksum_ok,
                                  sim_security_key, sim_stock_image)
from flash_helpers import sim_adapter, tune_ecu, uds_for


def _addr(start=0, size=SIM_FLASH_SIZE) -> bytes:
    return (SIM_FLASH_BASE + start).to_bytes(4, "big") + size.to_bytes(4, "big")


def _ecu(**kw) -> TuneSimEcu:
    car = VirtualCar(tune_ecu=True, parked=True, broadcast=False, **kw)
    return tune_ecu(type("A", (), {"car": car})())


async def _unlock(e: TuneSimEcu) -> None:
    assert (await e.handle_uds(b"\x10\x02", False))[:2] == b"\x50\x02"
    seed = (await e.handle_uds(b"\x27\x01", False))[2:]
    assert await e.handle_uds(b"\x27\x02" + sim_security_key(seed), False) == b"\x67\x02"


def test_not_present_by_default_and_unique_address():
    assert not any(e.key == "TUNE" for e in VirtualCar().ecus)
    car = VirtualCar(tune_ecu=True)
    tune = [e for e in car.ecus if e.key == "TUNE"]
    assert len(tune) == 1 and tune[0].extended
    others = {e.spec.address for e in car.ecus if e.key != "TUNE"}
    assert TUNE_ECU_ADDRESS not in others
    assert len({(e.rx_id, e.extended) for e in car.ecus}) == len(car.ecus)


def test_from_options_and_other_cars():
    assert any(e.key == "TUNE" for e in VirtualCar.from_options({"tune_ecu": True}).ecus)
    assert not any(e.key == "TUNE" for e in VirtualCar(car="golf", tune_ecu=True).ecus)


def test_checksum_helpers():
    img = sim_stock_image(1)
    assert len(img) == SIM_FLASH_SIZE and sim_checksum_ok(img)
    assert img.startswith(b"AUTOCAN-SIM-TUNE")
    bad = bytearray(img)
    bad[100] ^= 0xFF
    assert not sim_checksum_ok(bytes(bad))
    assert sim_checksum_ok(sim_checksum_fix(bytes(bad)))
    assert not sim_checksum_ok(img[:-1])
    for r in SIM_CHECKSUM_REGIONS:
        assert 0 <= r["start"] < r["end"] <= SIM_FLASH_SIZE and r["crc_offset"] + 4 <= SIM_FLASH_SIZE


def test_cal_checksum_plugin_agrees_with_sim_layout():
    ck = pytest.importorskip("autocan.tune.checksum")
    plug = ck.for_family("sim") or ck.SimCrc32Plugin()
    img = sim_stock_image(3)
    assert plug.verify(img)
    bad = bytearray(img)
    bad[5000] ^= 1
    assert not plug.verify(bytes(bad))
    assert plug.fix(bytes(bad)) == sim_checksum_fix(bytes(bad))


def test_security_key_is_fake_xor():
    assert sim_security_key(b"\x00\x00\x00\x00") == b"SIM!"
    assert sim_security_key(sim_security_key(b"\x12\x34\x56\x78")) == b"\x12\x34\x56\x78"


async def test_session_02_only_when_standing():
    e = _ecu()
    e.car.state.speed_kmh = 30.0
    assert await e.handle_uds(b"\x10\x02", False) == b"\x7f\x10\x22"
    e.car.state.speed_kmh = 0.0
    assert (await e.handle_uds(b"\x10\x02", False))[:2] == b"\x50\x02"


async def test_security_access_rules():
    e = _ecu()
    assert await e.handle_uds(b"\x27\x01", False) == b"\x7f\x27\x7f"         # not in session 02
    await e.handle_uds(b"\x10\x02", False)
    assert await e.handle_uds(b"\x27\x02\x00\x00\x00\x00", False) == b"\x7f\x27\x24"   # key before seed
    for expected in (0x35, 0x35, 0x36):
        await e.handle_uds(b"\x27\x01", False)
        assert (await e.handle_uds(b"\x27\x02\x00\x00\x00\x00", False))[2] == expected
    assert await e.handle_uds(b"\x27\x01", False) == b"\x7f\x27\x36"         # locked out


async def test_services_need_unlock_and_session():
    e = _ecu()
    for req in (b"\x31\x01\xff\x01", b"\x34\x00\x44" + _addr(), b"\x35\x00\x44" + _addr(), b"\x36\x01", b"\x37"):
        assert (await e.handle_uds(req, False))[2] == 0x7F
    await e.handle_uds(b"\x10\x02", False)
    for req in (b"\x31\x01\xff\x01", b"\x34\x00\x44" + _addr(), b"\x36\x01"):
        assert (await e.handle_uds(req, False))[2] == 0x33
    assert await e.handle_uds(b"\x34\x00\x44" + _addr(), True) is None      # functional: ignored


async def test_download_needs_erase_and_correct_sequence():
    e = _ecu()
    await _unlock(e)
    assert await e.handle_uds(b"\x34\x00\x44" + _addr(), False) == b"\x7f\x34\x70"          # not erased
    assert await e.handle_uds(b"\x34\x00\x44" + _addr(0, SIM_FLASH_SIZE + 1), False) == b"\x7f\x34\x31"
    assert await e.handle_uds(b"\x31\x01" + SIM_ROUTINE_ERASE.to_bytes(2, "big") + _addr(), False) == \
        b"\x71\x01\xff\x00\x00"
    assert not e.app_valid and all(b == 0xFF for b in e.flash)
    assert await e.handle_uds(b"\x36\x01", False) == b"\x7f\x36\x24"                       # no transfer yet
    assert await e.handle_uds(b"\x34\x00\x44" + _addr(), False) == b"\x74\x20\x01\x02"
    assert await e.handle_uds(b"\x36\x02" + b"\x00" * 16, False) == b"\x7f\x36\x73"        # wrong counter
    assert await e.handle_uds(b"\x36\x01" + b"\x00" * 257, False) == b"\x7f\x36\x31"       # too long
    assert await e.handle_uds(b"\x37", False) == b"\x7f\x37\x24"                            # not complete
    img = sim_stock_image(9)
    seq = 1
    for pos in range(0, SIM_FLASH_SIZE, 256):
        assert await e.handle_uds(bytes([0x36, seq]) + img[pos:pos + 256], False) == bytes([0x76, seq])
        seq = (seq + 1) & 0xFF
    assert await e.handle_uds(b"\x37", False) == b"\x77"
    assert bytes(e.flash) == img
    assert await e.handle_uds(b"\x31\x01" + SIM_ROUTINE_CHECK.to_bytes(2, "big"), False) == b"\x71\x01\xff\x01\x00"
    assert await e.handle_uds(b"\x11\x01", False) == b"\x51\x01"
    assert e.session == 1 and not e.unlocked and e.app_valid and e.resets == 1


async def test_check_routine_reports_bad_checksum():
    e = _ecu()
    await _unlock(e)
    e.flash[10] ^= 0xFF
    assert await e.handle_uds(b"\x31\x01" + SIM_ROUTINE_CHECK.to_bytes(2, "big"), False) == b"\x71\x01\xff\x01\x01"
    assert await e.handle_uds(b"\x31\x01\x12\x34", False) == b"\x7f\x31\x31"                # unknown routine


async def test_session_change_locks_again():
    e = _ecu()
    await _unlock(e)
    await e.handle_uds(b"\x10\x01", False)
    await e.handle_uds(b"\x10\x02", False)
    assert not e.unlocked
    assert (await e.handle_uds(b"\x35\x00\x44" + _addr(), False))[2] == 0x33


async def test_over_the_adapter_ident_and_upload():
    a = await sim_adapter()
    try:
        uds = uds_for(a)
        assert (await uds.read_did(0xF18C)).decode() == SIM_IDENT[0xF18C]
        assert (await uds.read_did(0xF197)).decode() == SIM_IDENT[0xF197]
        await uds.request(b"\x10\x02")
        seed = (await uds.request(b"\x27\x01"))[2:]
        await uds.request(b"\x27\x02" + sim_security_key(seed))
        r = await uds.request(b"\x35\x00\x44" + _addr(0, 512))
        assert r == b"\x75\x20\x01\x02"
        got = (await uds.request(b"\x36\x01"))[2:] + (await uds.request(b"\x36\x02"))[2:]
        assert got == bytes(tune_ecu(a).flash[:512])
        assert await uds.request(b"\x37") == b"\x77"
    finally:
        await a.close()


async def test_sgw_present_refuses_programming_session():
    a = await sim_adapter(sgw="present")
    try:
        uds = uds_for(a)
        assert await uds.read_did(0xF18C)                       # reading still works
        with pytest.raises(UdsNegative) as ei:
            await uds.request(b"\x10\x02")
        assert ei.value.nrc == 0x33
    finally:
        await a.close()
