"""Formulas AutoCAN keeps itself for one engine (data/packs/ingebouwd): right car only, and the numbers a real car gave."""
import pytest

from autocan.vehicles.commands import TRUSTED_LAYERS
from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore, builtin_packs
from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle, stated_fuel

B = ObdbBundle()
PETROL = [{"key": "fuel_type", "text": "Benzine"}]


def profile(tmp_path, model="Giulia", engine=None, values=(), ecus=()):
    car = {"vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2024}, "ecus": [{"name": n} for n in ecus], "values": list(values)}
    return ProfileResolver(B, PackStore(tmp_path / "packs")).resolve(facts_from_vehicle(car, {"model": model, **({"engine": engine} if engine else {})}))


def read(p, did, *data, module="18DA10F1"):
    c = next(c for c in p.commands if c.hdr == module and c.pid == bytes.fromhex(did))
    return {s.name: round(s.decode(bytes(data)).value, 2) for s in c.signals}, c


def test_petrol_gets_the_petrol_formula_and_diesel_keeps_its_own(tmp_path):
    p = profile(tmp_path, engine="2.0 benzine")
    assert p.source_chain[0]["kind"] == "model_engine" and p.source_chain[1]["kind"] == "obdb_model"
    got, c = read(p, "1935", 0x46)
    assert len([c for c in p.commands if c.address and c.address.tx_id == 0x18DA10F1 and c.pid == bytes.fromhex("1935")]) == 1       # asked once, one formula
    assert got == {"Inlaatlucht na de tussenkoeler": 30} and c.layer in TRUSTED_LAYERS and c.unsupported is None and c.signals[0].confidence == "likely"
    d = profile(tmp_path, engine="2.2 diesel")
    assert [c["kind"] for c in d.source_chain[:2]] == ["model_engine", "obdb_model"] and d.source_chain[0] != p.source_chain[0]
    assert any("Roetfilter" in s.name for c in d.commands for s in c.signals)
    c = next(c for c in d.commands if c.address and c.address.tx_id == 0x18DA10F1 and c.pid == bytes.fromhex("195A"))
    assert c.signals[0].decode(bytes([0x8B, 0x78])).value == pytest.approx(1.936, abs=0.01)        # the diesel counts from -33.768 bar
    assert read(p, "195A", 0x0A, 0xE8)[0] == {"Turbodruk (absoluut)": 2792}


def test_it_is_not_used_for_another_engine_or_car_and_says_so_when_unsure(tmp_path):
    for p in (profile(tmp_path, engine="2.9 V6 benzine"), profile(tmp_path, values=PETROL, ecus=["Bosch MED17.3.5"]), profile(tmp_path),
              profile(tmp_path, model="Tonale", engine="2.0 benzine")):
        assert "model_engine" not in [c["kind"] for c in p.source_chain]
    p = profile(tmp_path, values=PETROL)                                              # petrol, but which one nobody said
    _got, c = read(p, "1935", 0x46)
    assert c.signals[0].confidence == "uncertain" and "Vul de motor in" in c.signals[0].reason
    other = [s for c in profile(tmp_path, engine="2.0 benzine").commands if c.layer.startswith("obdb") and c.address and c.address.tx_id == 0x18DA10F1 for s in c.signals]
    assert other and all(s.confidence == "uncertain" for s in other)                  # what the mixed list says about this engine stays doubtful


@pytest.mark.parametrize("did,data,want", [                                           # seen in a public recording of a 2017 Giulia 2.0
    ("195A", (0x0A, 0xE8), 2792), ("1302", (0x00, 0x57), 87), ("192D", (0x08,), 8)])
def test_numbers_a_real_car_gave(tmp_path, did, data, want):
    assert list(read(profile(tmp_path, engine="2.0 benzine"), did, *data)[0].values()) == [want]


def test_battery_record_gives_four_values(tmp_path):
    rec = bytearray(13)
    rec[1], rec[6], rec[9:11], rec[11:13] = 82, 58, (10080).to_bytes(2, "big"), (32768 - 1250).to_bytes(2, "big")
    got, _ = read(profile(tmp_path, engine="2.0 benzine"), "1005", *rec, module="18DA40F1")
    assert list(got.values()) == [82, 18, 12.6, -10]


def test_every_entry_names_its_source_and_is_only_read():
    for pack in builtin_packs():
        assert len(pack["pids"]) > 30
        for e in pack["pids"]:
            assert e["source"] and e["confidence"] in ("likely", "uncertain") and e["command"].startswith("22") and e["group"]
    assert stated_fuel("2.0 benzine") == "benzine" and stated_fuel("2.2 JTDm") == "diesel" and stated_fuel("2.0 turbo") is None
