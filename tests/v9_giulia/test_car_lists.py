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


def test_diesel_gets_its_own_list(tmp_path):
    p = profile(tmp_path, "2.2 diesel")
    assert [c["kind"] for c in p.source_chain][:2] == ["model_engine", "obdb_model"]
    assert read(p, "1003", 0x17, 0x70)[0] == {"alfa_koelvloeistof_temperatuur": 80.0}
    assert read(p, "3807", 0x00, 0x07, 0x2A)[0] == {"alfa_roetfilter_afstand_sinds_de_laatste_regeneratie": 183.4}
    got, c = read(p, "18E4", 0x0C, 0xCC)
    assert 49 < got["alfa_roetfilter_vulling"] < 51 and c.signals[0].group_nl == "Roetfilter" and c.signals[0].confidence == "likely"
    # the open list is written for the diesel: it keeps its own confidence here, unlike on the petrol
    assert any(s.confidence == "likely" for c in p.commands if c.layer == "obdb_model" and c.address and c.address.tx_id == 0x18DA10F1 for s in c.signals)
    assert "model_engine" not in [c["kind"] for c in profile(tmp_path, "2.9 V6").source_chain]


def test_engine_number_picks_the_list(tmp_path):
    assert profile(tmp_path, "55273835").source_chain[0]["name"].endswith("2.0 benzine")
    assert profile(tmp_path, "55266388", "Stelvio").source_chain[0]["name"].endswith("2.2 diesel")


def test_contested_numbers_are_not_shipped_as_if_known():
    packs = {p["fuel"]: p for p in builtin_packs()}
    for p in packs.values():
        cmds = {(e["header"], e["command"]) for e in p["pids"]}
        assert not cmds & {("18DA10F1", x) for x in ("221891", "221892", "221893", "221894", "223813", "2218E2")}
    assert {"223810", "22380C", "222003"} <= {e["command"] for e in packs["benzine"]["pids"]} & {e["command"] for e in packs["diesel"]["pids"]}


def block(length=210, **at):
    b = bytearray(length)
    b[11:21] = b"OUTPUT-SIT"
    for k, v in at.items():
        b[int(k[1:]) - 1] = v
    return bytes(b)


def test_more_bytes_of_the_settings_block_are_explained():
    v = FunctionsManager().import_proxi(block(b74=0x0A, b88=0xB4, b123=0x08, b112=0x20).hex(), 1)
    rows = {r["byte"]: r for r in v["rows"]}
    say = lambda n: {m["name_nl"]: m["reading_nl"] for m in rows[n]["meanings"]}
    assert say(88)["Rijstandknop (DNA)"] == "Gewoon (D, N en A), gezien op een Stelvio" and say(112)["Geluid: wat het scherm aanstuurt"] == "Versterker van de fabriek"
    assert list(say(74)) == ["Stoel schuift naar achter bij het uitstappen"]             # only bit 3 has a meaning with more than one source
    assert any("bit 1" in h["topic_nl"] for h in rows[74]["hints"]) and any("lengte" in h["topic_nl"] for h in rows[106]["hints"])
    assert not v["warnings"]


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


def test_the_recording_of_a_real_car_fits_the_signal_file():
    from autocan import dbc
    db = dbc.load("fca_giorgio")
    msg = db.get_message_by_frame_id(0x416)
    parts = [msg.decode(f) for f in frames()]
    assert bytes(int(parts[0][f"VIN_0_{i}"]) for i in range(1, 8)) == b"ZARGAEE"
    lights = db.get_message_by_frame_id(0x545)
    assert lights.decode(bytes([0, 0, 0, 0, 0x80, 0, 0, 0]))["HEADLIGHTS_ON"] == 1 and lights.decode(bytes(8))["HEADLIGHTS_ON"] == 0


@pytest.mark.parametrize("did", [0x1003, 0x18E4, 0x3807, 0x194E])
def test_the_simulated_diesel_can_answer_the_list(did):
    from autocan.sim import giorgio_petrol
    assert did in giorgio_petrol.DIESEL
