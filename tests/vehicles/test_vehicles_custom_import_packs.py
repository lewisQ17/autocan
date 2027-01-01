"""Custom PID store, importers (Torque CSV, Car Scanner CSV/.csp, OBDb JSON, pack) and car packs."""
import json

import pytest

from autocan.session.errors import BadRequest, NotFound
from autocan.vehicles.custom_pids import CustomPidStore, entry_to_command
from autocan.vehicles.importers import parse_import
from autocan.vehicles.packs import EXAMPLE, PackStore, pack_match, validate_pack
from vehicles_fakes import CARSCANNER, TORQUE

def test_torque_csv_imports_good_rows_and_explains_the_bad_ones():
    r = parse_import("pids.csv", TORQUE)
    assert r.format == "torque-csv"
    assert [e["name"] for e in r.entries] == ["ATF temp", "Coolant"]
    assert r.entries[0]["unit"] == "°C" and r.entries[0]["confidence"] == "unverified" and r.entries[0]["source"].startswith("torque-csv:")
    assert r.entries[1]["header"] == "7DF"                                   # standard mode 01 without header: functional request
    why = {s["name"]: s["reason"] for s in r.skipped}
    assert "naam" in why["Transmission Temperature(Method 3)"]               # header 'TCM' is a name, not an address
    assert "Torque-eigen" in why["Weird"] or "LOOKUP" in why["Weird"].upper()
    assert "andere PID" in why["Virtual"]
    assert "alleen" in why["Writer"] and "01, 21 en 22" in why["Writer"]     # a write service is refused at import


def test_car_scanner_csv_from_the_danardi_layout():
    r = parse_import("custompids.csv", CARSCANNER)
    assert r.format == "carscanner-csv" and len(r.entries) == 2 and not r.skipped
    dpf = r.entries[0]
    assert dpf["header"] == "DA10F1" and dpf["command"] == "2218E4" and dpf["max"] == "100.0"
    cmd = entry_to_command(dpf)
    assert cmd.address.tx_id == 0x18DA10F1 and cmd.address.rx_id == 0x18DAF110 and cmd.payload == bytes.fromhex("2218E4")
    assert cmd.signals[0].decode(bytes([0x0A, 0x00])).value == pytest.approx(39.0, abs=0.1)
    # the community formula reaches 1000 while its own max says 100: the out-of-range answer stays unknown instead of a wrong number
    assert cmd.signals[0].decode(bytes([0x80, 0x00])).state == "buiten_bereik"


def test_car_scanner_csp_json_is_found_wherever_it_sits():
    csp = {"version": 1, "pages": [{"items": [{"NM": "DPF", "SNM": "D", "HDR": "DA10F1", "CMD": "2218E4", "FR": "A", "UN": "%",
                                               "MIN": 0, "MAX": 100},
                                              {"NM": "bad", "HDR": "TCM", "CMD": "0105", "FR": "A"}]}]}
    r = parse_import("x.csp", json.dumps(csp).encode())
    assert r.format == "carscanner-csp" and len(r.entries) == 1 and len(r.skipped) == 1 and r.entries[0]["name"] == "DPF"
    with pytest.raises(BadRequest):
        parse_import("x.csp", b'{"nothing": 1}')


def test_obdb_json_import_keeps_the_fmt():
    sset = {"commands": [{"hdr": "7E1", "rax": "7E9", "cmd": {"22": "04FE"}, "freq": 1, "signals": [
        {"id": "ALFAROMEO_ATF_T", "name": "Transmission temperature", "path": "Transmission",
         "fmt": {"len": 8, "max": 300, "min": -30, "mul": 1.8, "add": -40, "unit": "fahrenheit"}}]},
        {"hdr": "7E0", "eax": "111", "cmd": {"22": "0001"}, "signals": [{"id": "E", "name": "e", "fmt": {"len": 8, "max": 1, "unit": "scalar"}}]}]}
    r = parse_import("alfa.json", json.dumps(sset).encode())
    assert r.format == "obdb-json" and len(r.entries) == 1 and len(r.skipped) == 1 and "eax" in r.skipped[0]["reason"]
    cmd = entry_to_command(r.entries[0])
    assert cmd.signals[0].decode(b"\x5a").value == pytest.approx(50.0)


def test_pack_json_is_detected_and_garbage_is_refused():
    r = parse_import("pack.json", EXAMPLE.read_bytes())
    assert r.format == "autocan-pack" and r.pack["id"] == "voorbeeld-alfa-giulia"
    for junk in (b"", b"\x00\x01\x02", b"hello world", b"a,b,c\n1,2,3\n", b"{not json"):
        with pytest.raises(BadRequest):
            parse_import("junk", junk)
    with pytest.raises(BadRequest):
        parse_import("big.csv", b"x" * (6 * 1024 * 1024))


def test_store_persists_validates_and_never_stores_what_it_cannot_run(tmp_path):
    st = CustomPidStore(tmp_path / "v" / "custom.json")
    e = st.add({"name": "ATF temp", "header": "7E1", "command": "2204FE", "expression": "A-40", "unit": "°C"})
    assert e["id"] == "atf_temp" and e["confidence"] == "unverified" and e["source"] == "eigen"
    assert st.add({"name": "ATF temp", "header": "7E1", "command": "2204FF", "expression": "A"})["id"] == "atf_temp_2"
    for bad in ({"name": "x", "header": "7E1", "command": "2E0001", "expression": "A"},
                {"name": "x", "header": "7E1", "command": "2204FE", "expression": "__import__('os')"},
                {"name": "x", "header": "TCM", "command": "2204FE", "expression": "A"},
                {"name": "", "header": "7E1", "command": "2204FE", "expression": "A"},
                {"name": "x", "header": "7E1", "command": "2204FE", "expression": "A", "confidence": "verifiedd"},
                {"name": "x", "header": "7E1", "command": "2204FE", "expression": "A", "min": "abc"}, "text", None):
        with pytest.raises(BadRequest):
            st.add(bad)
    again = CustomPidStore(tmp_path / "v" / "custom.json")
    assert [p["id"] for p in again.list()] == ["atf_temp", "atf_temp_2"]
    assert [c.signals[0].id for c in again.commands()] == ["cp_atf_temp", "cp_atf_temp_2"]
    again.delete("atf_temp")
    with pytest.raises(NotFound):
        again.delete("atf_temp")
    assert again.update("atf_temp_2", {"expression": "A-41"})["expression"] == "A-41"
    with pytest.raises(BadRequest):
        again.update("atf_temp_2", {"expression": "A+"})


def test_corrupt_store_is_set_aside_not_crashed(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{broken", encoding="utf-8")
    assert CustomPidStore(p).list() == [] and (tmp_path / "c.json.corrupt").exists()


def test_add_many_reports_per_row(tmp_path):
    st = CustomPidStore(tmp_path / "c.json")
    added, skipped = st.add_many(parse_import("t.csv", TORQUE).entries + [{"name": "bad", "header": "7E0", "command": "0105", "expression": "A+"}])
    assert len(added) == 2 and len(skipped) == 1


# ---- packs -------------------------------------------------------------------------------------
def good_pack(**over):
    p = json.loads(EXAMPLE.read_text())
    p.update(over)
    return p


def test_example_pack_is_valid_and_matches_only_the_right_car():
    p = validate_pack(good_pack())
    assert pack_match(p, "Alfa Romeo", "Giulia", 2019, None) == "ja"
    assert pack_match(p, "Alfa Romeo", "Giulia", 2030, None) == "nee"
    assert pack_match(p, "Alfa Romeo", None, 2019, None) == "misschien"       # unknown model: never 'ja'
    assert pack_match(p, "Fiat", "Panda", 2019, None) == "nee" and pack_match(p, None, None, None, None) == "misschien"
    p["match"]["engines"] = ["2.2 MultiJet"]
    assert pack_match(p, "Alfa Romeo", "Giulia", 2019, None) == "misschien"
    assert pack_match(p, "Alfa Romeo", "Giulia", 2019, "2.2 multijet 180") == "ja"
    assert pack_match(p, "Alfa Romeo", "Giulia", 2019, "2.0 turbo petrol") == "nee"


@pytest.mark.parametrize("mutate,needle", [
    (lambda p: p["pids"][0].pop("source"), "source"),
    (lambda p: p["pids"][0].update(confidence="great"), "confidence"),
    (lambda p: p["dtcs"]["P0420"].pop("confidence"), "confidence"),
    (lambda p: p["dtcs"].update(XYZ={"source": "x", "confidence": "likely"}), "foutcode"),
    (lambda p: p["recipes"].append({"id": "r"}), "source"),
    (lambda p: p["actions"].append({"id": "a", "source": "forum"}), "confidence"),
    (lambda p: p["scripts"].append("script"), "object"),
    (lambda p: p["match"].pop("make"), "make"),
    (lambda p: p.update(id="Bad Id!"), "id"),
    (lambda p: p["pids"].append({"name": "x", "header": "7E1", "command": "2E0001", "expression": "A", "source": "s",
                                 "confidence": "likely"}), "01, 21 en 22"),
])
def test_pack_validation_refuses_unlabelled_or_unsafe_content(mutate, needle):
    p = good_pack()
    mutate(p)
    with pytest.raises(BadRequest) as e:
        validate_pack(p)
    assert needle in str(e.value)


def test_pack_store_roundtrip_and_pid_commands(tmp_path):
    st = PackStore(tmp_path / "packs")
    st.add(good_pack())
    assert PackStore(tmp_path / "packs").get("voorbeeld-alfa-giulia")["name"].startswith("Voorbeeld")
    pack = st.get("voorbeeld-alfa-giulia")
    ja = st.commands(pack, "ja")
    maybe = st.commands(pack, "misschien")
    assert {s.confidence for c in ja for s in c.signals} == {"likely", "unverified"}
    assert {s.confidence for c in maybe for s in c.signals} == {"uncertain", "unverified"}   # capped when the match is only 'maybe'
    st.delete("voorbeeld-alfa-giulia")
    with pytest.raises(NotFound):
        st.get("voorbeeld-alfa-giulia")
    assert not list((tmp_path / "packs").glob("*.json"))


def test_pack_store_quarantines_a_broken_file(tmp_path):
    d = tmp_path / "packs"
    d.mkdir()
    (d / "bad.json").write_text('{"id": "x"}', encoding="utf-8")
    assert PackStore(d).all() == [] and (d / "bad.json.corrupt").exists()


def test_a_pack_with_pids_enters_the_profile_chain(tmp_path):
    from autocan.vehicles.obdb import ObdbBundle
    from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle
    st = PackStore(tmp_path / "packs")
    st.add(good_pack())
    r = ProfileResolver(ObdbBundle(), st)
    p = r.resolve(facts_from_vehicle({"vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2019}}, {"model": "Giulia"}))
    assert p.packs == [{"id": "voorbeeld-alfa-giulia", "name": good_pack()["name"], "matches": "ja"}]
    assert "import" in [c["kind"] for c in p.source_chain]
