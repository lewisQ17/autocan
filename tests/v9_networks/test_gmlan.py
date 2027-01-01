"""GMLAN modules of older GM cars: found by make, read, and never in the way of the car's own messages."""
import pytest

from autocan.core.model import AdapterError, Capability
from autocan.protocols import gmlan
from autocan.session import scan

from .conftest import every_id


async def test_scan_reads_identity_and_codes(sim, job):
    ad = await sim(gmlan=True)
    v = await scan.ecu_scan(ad, job, None, (0,), False, gate=every_id)
    mods = {e["key"]: e for e in v["ecus"]}
    assert "241" in mods, job.notes
    bcm = mods["241"]
    assert bcm["protocol"] == "gmlan" and {"Onderdeelnummer": "13312345", "Naam van de module": "BCM SIM"}.items() <= {
        i["name"]: i["value"] for i in bcm["identification"]}.items()
    codes = {d["code"]: d for d in bcm["dtcs"]["uds"]}
    assert set(codes) == {"B1234", "U0100"}                      # B1111 is only "supported", neither current nor history
    on = {c: [i for i, (_t, x) in enumerate(d["status"]) if x] for c, d in codes.items()}
    assert on == {"B1234": [0, 3], "U0100": [3]} and codes["B1234"]["ftb"] == 1
    # the second module loses the last code and the end marker once: read again, never shown half
    assert {d["code"] for d in mods["243"]["dtcs"]["uds"]} == {"C0035", "C0040"}


async def test_an_id_the_car_uses_itself_is_left_alone(sim):
    ad = await sim(gmlan=True)
    sent = []
    plain = ad._send

    async def spy(frame):
        sent.append(frame.arb_id)
        await plain(frame)
    ad._send = spy
    found = await gmlan.discover(ad)
    assert [m["tx_id"] for m in found] == [0x241, 0x243]
    assert 0x242 not in sent and 0x244 in sent


async def test_other_makes_get_no_gmlan_questions(sim, job):
    ad = await sim(gmlan=True)
    ad.car.vin = "ZARPAEBN0R7952024"
    v = await scan.ecu_scan(ad, job, None, (0,), False, gate=every_id)
    assert not any(e.get("protocol") for e in v["ecus"])
    assert gmlan.is_gm("Opel") and gmlan.is_gm("Holden (GM Australië)") and not gmlan.is_gm("Citroën") and not gmlan.is_gm(None)


async def test_a_module_that_keeps_losing_messages_says_so(sim):
    ad = await sim(gmlan=True)
    abs_ = ad._extras.modules[1]
    abs_.codes = abs_.codes[:1] * 2
    type(abs_).lose_once = property(lambda s: True, lambda s, v: None)
    try:
        with pytest.raises(AdapterError, match="niet volledig"):
            await gmlan.read_dtcs(ad, 0x243, timeout=0.2)
    finally:
        del type(abs_).lose_once


def test_loose_messages_need_an_adapter_that_shows_them():
    class Elm:
        capabilities = {Capability.DIAG}
    assert not gmlan.usable(Elm())
