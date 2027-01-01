"""Gear profiles, value lists per engine, the settings block, and the chassis number on the bus."""
from pathlib import Path

import pytest

from autocan.decode.fingerprint import BroadcastVin
from autocan.functions.manager import SHORTEST_BLOCK, FunctionsManager
from autocan.kb.giulia import GIULIA_2_0_PETROL, gear_profile
from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore, builtin_packs
from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle

ROOT = Path(__file__).resolve().parents[2]


def profile(tmp_path, engine, model="Giulia", vin=None):
    car = {"vin": vin, "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2019}, "ecus": [], "values": []}
    return ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p")).resolve(facts_from_vehicle(car, {"model": model, **({"engine": engine} if engine else {})}))


def read(p, did, *data, module="18DA10F1"):
    c = next(c for c in p.commands if c.hdr == module and c.pid == bytes.fromhex(did))
    return {s.id: round(s.decode(bytes(data)).value, 2) for s in c.signals}, c


def test_gearing_per_model_and_none_when_it_is_not_public():
    assert gear_profile("Giulia", "2.0") is GIULIA_2_0_PETROL and gear_profile("", None) is GIULIA_2_0_PETROL
    assert gear_profile("Stelvio", "2.0").final_drive == 3.73 and gear_profile("Giulia Quadrifoglio", "2.9").final_drive == 3.09
    st = gear_profile("Stelvio", "2.2")
    assert st.fuel == "diesel" and st.final_drive == 3.27
    assert gear_profile("Giulia", "2.2") is None and gear_profile("Stelvio", "2.9") is None and gear_profile("Stelvio", None) is None and gear_profile("Tonale", None) is None


def block(length=210, **at):
    b = bytearray(length)
    b[11:21] = b"OUTPUT-SIT"
    for k, v in at.items():
        b[int(k[1:]) - 1] = v
    return bytes(b)


def test_a_block_that_is_too_short_says_so():
    v = FunctionsManager().import_proxi(block(SHORTEST_BLOCK - 20).hex(), 1)
    assert any("korter" in w for w in v["warnings"])


def test_the_gateway_text_no_longer_tells_you_to_buy_a_cable():
    from autocan.functions import manager
    text = " ".join([*manager.SGW_NEEDS_NL, manager.SGW_REFUSAL_NL]).lower()
    assert "bypass" not in text and "aanmeld" in text


def frames(vin="ZARGAEEN0J7000001"):
    raw = vin.encode() + b"\0" * 4
    return [bytes([i]) + raw[i * 7:i * 7 + 7] for i in range(3)]


def test_chassis_number_from_the_bus():
    b = BroadcastVin()
    a, m, z = frames()
    assert b.feed(0x416, z) is None and b.feed(0x417, a) is None and b.feed(0x416, a) is None
    assert b.feed(0x416, m) == "ZARGAEEN0J7000001"
    bad = BroadcastVin()
    for f in (a, m, z[:-1] + b"X"):
        bad.feed(0x416, f)
    assert bad.vin is None


@pytest.mark.parametrize("did", [0x1003, 0x18E4, 0x3807, 0x194E])
def test_the_simulated_diesel_can_answer_the_list(did):
    from autocan.sim import giorgio_petrol
    assert did in giorgio_petrol.DIESEL
