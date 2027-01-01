"""DoIP: every module found and read through a real socket, against a gateway around the simulated car's own modules."""
import pytest

from autocan.adapters import doip
from autocan.adapters.doip import DoipAdapter, parse_addresses
from autocan.core.model import AdapterError, Blocked, DiagRequest, NoData
from autocan.protocols.uds import discover_ecus
from autocan.session import scan
from autocan.sim.car import VirtualCar
from autocan.v9.networks import known
from autocan.v9.networks.sim import DoipGateway


@pytest.fixture
async def gateway():
    made = []

    async def start(options=None, **kw):
        car = VirtualCar(broadcast=False)
        gw = DoipGateway(car, **kw)
        port = await gw.start()
        ad = DoipAdapter(f"127.0.0.1:{port}", options)
        await ad.connect()
        made.append((ad, gw))
        return ad, gw
    yield start
    for ad, gw in made:
        await ad.close()
        gw.stop()


async def test_module_scan_finds_every_module_and_reads_its_codes(gateway, job):
    ad, gw = await gateway()
    v = await scan.ecu_scan(ad, job, None, (0,), True)
    assert {e["tx_id"] for e in v["ecus"]} == set(gw.ecus)
    ecm = next(e for e in v["ecus"] if e["tx_id"] == 0x1010)
    assert ecm["key"] == "1010" and ecm["address"] == "1010" and ecm["extended"] is False and ecm["source"] == "doip"
    assert "P0420" in [d["code"] for d in ecm["dtcs"]["uds"]] and ecm["identification"]
    assert v["vin"] == gw.car.vin
    assert all(doip.is_module_address(a) or a == 0xE400 for a in gw.asked)          # never a tester or reserved address


async def test_a_low_address_is_written_with_four_digits():
    assert scan.new_ecu(0x10, 0x10, False, 0, "doip")["address"] == "0010"
    assert scan.new_ecu(0x10, 0x10, False, 0, "doip")["name"] == "Module 0010"


async def test_full_scan_without_obd_answers_still_gives_the_modules(gateway, job):
    ad, gw = await gateway(obd=False)
    v, _ = await scan.full_scan(ad, job, False, None)
    assert len(v["ecus"]) == len(gw.ecus) and v["summary"] and v["scanned_at"]


async def test_functional_answers_carry_the_address_of_the_module(gateway, job):
    ad, _ = await gateway(obd=True)
    got = await ad.request(DiagRequest(b"\x01\x00"))
    assert {r.rx_id for r in got} == {0x1010, 0x1018}
    v, _ = await scan.full_scan(ad, job, True, None)
    ecm = next(e for e in v["ecus"] if e["key"] == "1010")
    assert ecm["supported_pids"] and [d["code"] for d in ecm["dtcs"]["stored"]]
    assert len([e for e in v["ecus"] if e["tx_id"] == 0x1010]) == 1                # one module, not one per language


async def test_addresses_are_remembered_per_car_and_asked_first(gateway, job):
    far = VirtualCar(broadcast=False).ecus[0]
    ad, gw = await gateway({"addresses": "6F00"}, extra={0x6F00: far})
    await scan.ecu_scan(ad, job, None, (0,), True)
    assert 0x6F00 in known.recall(gw.car.vin)
    again, gw2 = await gateway(extra={0x6F00: far})
    v = await scan.ecu_scan(again, job, None, (0,), True)
    assert 0x6F00 in [e["tx_id"] for e in v["ecus"]] and known.recall("ANDERE AUTO") == []
    typed = await gateway({"addresses": "6F00"})
    assert typed[0].probe_addresses()[0] == 0x6F00


async def test_the_wide_range_only_with_a_gateway_that_refuses_quickly(gateway, monkeypatch):
    far = VirtualCar(broadcast=False).ecus[0]
    ad, gw = await gateway(extra={0x1A01: far})
    assert 0x1A01 in [e["tx_id"] for e in await discover_ecus(ad)]
    silent, gw2 = await gateway(refuse=False)
    monkeypatch.setattr(silent, "probe_addresses", lambda wide=False: [] if not wide else type(silent).probe_addresses(silent, True))
    silent._asked = 500
    await discover_ecus(silent)
    assert set(gw2.asked) <= {0xE400, *gw2.ecus}


async def test_writing_stays_refused_on_a_found_module(gateway):
    ad, gw = await gateway()
    with pytest.raises(Blocked):
        await ad.request(DiagRequest(b"\x14\xff\xff\xff", tx_id=0x1010))
    with pytest.raises(NoData):
        await ad.request(DiagRequest(b"\x3e\x00", tx_id=0x1234, timeout=0.5))


def test_typed_addresses():
    assert parse_addresses("4010, 1000-1003;10") == [0x4010, 0x1000, 0x1001, 0x1002, 0x1003, 0x10]
    assert parse_addresses("") == []
    assert parse_addresses("0DFE-1001") == [0x0DFE, 0x0DFF, 0x1000, 0x1001]      # the testers in between are left out
    for bad in ("zz", "0E00", "E400", "2000-1000", "1000-7FFF", "-5"):
        with pytest.raises(AdapterError):
            parse_addresses(bad)
