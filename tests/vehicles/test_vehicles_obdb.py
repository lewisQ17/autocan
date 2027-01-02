"""The bundled OBDb data pack and the decoder, with real OBDb examples (docs/research/datasources.md section 1)."""
import gzip
import json
from pathlib import Path

import pytest

from autocan.vehicles.commands import build_request, commands_from_signalset
from autocan.vehicles.fmtdecode import decode_fmt, extract_raw
from autocan.vehicles.obdb import DATA, ObdbBundle, pick_file

B = ObdbBundle()


def alfa_commands(year=2018):
    sel, _ = B.select("alfaromeo", "Tonale", year)
    assert sel and sel[0].layer == "obdb_make"
    return commands_from_signalset(sel[0].sset, year=year, source="obdb:Alfa-Romeo", layer="obdb_make")


def test_bundle_is_there_and_licensed():
    s = B.stats()
    assert s["makes"] >= 50 and s["models"] >= 500 and s["signals"] > 200_000 and s["license"] == "CC-BY-SA-4.0"
    lic = (DATA / "LICENSE").read_text()
    assert "Attribution-ShareAlike 4.0" in lic
    assert (DATA / "NOTICE.md").exists()


def test_a_model_without_values_of_its_own_gets_the_make_set():
    """The Giulia has a set of its own since December 2026 (78 commands); the Tonale has a file without any command."""
    assert "Tonale" in {m for mk in B.makes() if mk.key == "alfaromeo" for m in mk.empty_models}
    assert B.find_model("alfaromeo", "Tonale") == ("Tonale", True) and B.find_model("alfaromeo", "Giulia") == ("Giulia", False)
    assert len(alfa_commands()) > 1000


def test_atf_temperature_22_04fe_real_signal():
    """OBDb Alfa-Romeo: hdr 7E1, rax 7E9, cmd 22 04FE, ATF_T len 8, mul 1.8, add -40, fahrenheit.
    The forum PID for the same value is A-40 degrees C (giuliaforums); both give 50 C for raw 0x5A."""
    cmd = next(c for c in alfa_commands() if c.key == "7E1.7E9.2204FE")
    sig = next(s for s in cmd.signals if s.id.startswith("alfaromeo_atf_t"))
    assert sig.fmt["unit"] == "fahrenheit"
    req = build_request(cmd)
    assert req.payload == bytes.fromhex("2204FE") and req.tx_id == 0x7E1 and req.rx_id == 0x7E9 and not req.extended
    answer = bytes.fromhex("6204FE5A")
    data = cmd.response_data(answer)
    assert data == b"\x5a"
    d = sig.decode(data, answer)
    assert d.ok and d.unit == "°C" and d.value == pytest.approx(50.0)
    # raw 0 would be -40 F, below the signal's own min (-30 F): the car's "no value", so it stays unknown instead of a number
    assert decode_fmt(sig.fmt, b"\x00").state == "buiten_bereik" and decode_fmt(sig.fmt, b"\x1E").value == pytest.approx(-10.0)


def test_29bit_shorthand_command_from_the_real_file():
    cmd = next(c for c in alfa_commands() if c.key == "DA18.18.22F158")        # ALFAROMEO_MODEL_YEAR
    req = build_request(cmd)
    assert req.extended and req.tx_id == 0x18DA18F1 and req.rx_id == 0x18DAF118
    d = cmd.signals[0].decode(bytes([0x12]))                                   # add 2000: 18 + 2000 = 2018
    assert d.value == 2018


def test_soc_22d410_matches_the_wican_formula():
    """OBDb 6B4/694 22D410 div 512 = WiCAN fiat/600e `[B4:B5]/512`: two sources, same formula (research section 1)."""
    cmd = next(c for c in alfa_commands() if c.key == "6B4.694.22D410")
    assert cmd.signals[0].decode(bytes([0x80, 0x00])).value == 64
    from autocan.vehicles.expr import compile_expr
    assert compile_expr("[B4:B5]/512").evaluate(b"", bytes([0x62, 0xD4, 0x10, 0x00, 0x80, 0x00])) == 64


def _saej1979_rpm():
    g = json.load(gzip.open(DATA / "makes" / "_saej1979.json.gz", "rt"))
    cmd = next(c for c in g["sets"]["default"]["commands"] if c.get("cmd") == {"01": "0C"})
    return cmd["signals"][0]["fmt"]


def _frame_payload(frame_hex: str) -> tuple[int, bytes]:
    """`18DAF11804410C0F20` -> (0x18DAF118, 41 0C 0F 20): 29-bit id, one ISO-TP single-frame length byte, payload."""
    arb, n = int(frame_hex[:8], 16), int(frame_hex[8:10], 16)
    return arb, bytes.fromhex(frame_hex[10:10 + 2 * n])


def test_rpm_responses_from_the_obdb_test_case_DB33_010C():
    """OBDb Alfa-Romeo-Giulia tests/test_cases/2018/commands/DB33.010C.yaml: three ECUs answer the functional 010C:
       18DAF11004410C0EEE, 18DAF11704410C0EF2, 18DAF11804410C0F20 and the test expects RPM 968.
    968 is the answer of ECU 18 (0x0F20 / 4); ECU 10's frame (0x0EEE / 4 = 955.5) is the one the research note quotes, so a profile
    must read the reply of the ECU it asked (rax 18), never 'any' reply."""
    fmt = _saej1979_rpm()
    got = {}
    for frame in ("18DAF11004410C0EEE", "18DAF11704410C0EF2", "18DAF11804410C0F20"):
        arb, payload = _frame_payload(frame)
        assert payload[:2] == b"\x41\x0C"
        got[arb & 0xFF] = decode_fmt(fmt, payload[2:])
    assert got[0x18].value == 968 and got[0x18].unit == "tpm"
    assert got[0x10].value == pytest.approx(955.5)
    # the 2nd and 3rd test cases of the same file
    assert decode_fmt(fmt, bytes.fromhex("0F00")).value == 960 and decode_fmt(fmt, bytes.fromhex("0F14")).value == 965
    # 0x0000 is "no value" for the nullmax rule? no: nullmax 16383.5 only; 0 rpm is a real value (engine off)
    assert decode_fmt(fmt, b"\x00\x00").value == 0


def test_bit_extraction_msb_first_like_obdb():
    # SAEJ1979 MIL: bix 0 len 1; DTC_CNT: bix 1 len 7 on the answer 01 01 -> A = 0x83: MIL on, 3 codes
    assert extract_raw(b"\x83", 0, 1) == 1 and extract_raw(b"\x83", 1, 7) == 3
    # Alfa GEAR: bix 4 len 4 = low nibble
    assert extract_raw(b"\x51", 4, 4) == 1 and extract_raw(b"\x51", 0, 4) == 5
    assert extract_raw(b"\xFF\xFE", 0, 16, sign=True) == -2
    assert extract_raw(b"\x01\x02", 0, 16, blsb=True) == 0x0201
    assert extract_raw(b"\x01", 0, 16) is None                                  # too short stays unknown


def test_map_and_null_and_range_rules():
    gear = {"bix": 4, "len": 4, "map": {"1": {"description": "First gear", "value": "1"}, "13": {"description": "Park", "value": "PARK"}}}
    assert decode_fmt(gear, b"\x0D").text == "Park" and decode_fmt(gear, b"\x0D").value == "PARK"
    assert decode_fmt(gear, b"\x0F").value is None                              # unmapped stays unknown
    cur = {"len": 4, "max": 15, "nullmin": 0, "nullmax": 13, "unit": "scalar"}
    assert decode_fmt(cur, b"\x00").state == "leeg" and decode_fmt(cur, b"\xD0").state == "leeg" and decode_fmt(cur, b"\x30").value == 3
    tp = {"len": 8, "max": 100, "mul": 0.398, "unit": "psi"}
    assert decode_fmt(tp, b"\xFF").state == "buiten_bereik" and decode_fmt(tp, b"\x64").state == "ok"
    assert decode_fmt({"len": 1, "max": 1, "unit": "noyes"}, b"\x80").text == "ja"
    assert decode_fmt({"len": 8}, b"").state == "te_kort"
    assert decode_fmt({"nope": 1}, b"\x00").state == "onbekend"                 # broken fmt never raises


def test_unit_conversion_to_metric():
    assert decode_fmt({"len": 8, "max": 300, "unit": "milesPerHour"}, b"\x64").value == pytest.approx(160.9344)
    assert decode_fmt({"len": 8, "max": 300, "unit": "psi"}, b"\x64").unit == "kPa"


def test_year_files_follow_the_obdb_loader_rule():
    names = {"default", "2005-2018", "0000-2004", "2010-2012"}
    assert pick_file(names, 2011)[0] == "2010-2012"            # narrowest range wins
    assert pick_file(names, 2015)[0] == "2005-2018" and pick_file(names, 2003)[0] == "0000-2004"
    assert pick_file(names, 2023)[0] == "default"
    name, note = pick_file(names, None)
    assert name == "default" and "onbekend" in note


def test_real_year_files_in_the_bundle():
    sel, notes = B.select("ford", "Ranger", 2010)
    assert sel[0].file == "2005-2018" and any("2005-2018" in n for n in notes)
    sel, _ = B.select("ford", "Ranger", 2022)
    assert sel[0].file == "default"
    sel, _ = B.select("audi", "A4", 2017)
    assert sel[0].file == "2017-2017"


def test_command_year_filter_applies_only_with_a_known_year():
    sset = {"commands": [{"hdr": "7E0", "rax": "7E8", "cmd": {"22": "0001"}, "filter": {"from": 2020},
                          "signals": [{"id": "X", "name": "x", "fmt": {"len": 8, "max": 1, "unit": "scalar"}}]}]}
    assert commands_from_signalset(sset, year=2018, source="t", layer="obdb_model") == []
    got = commands_from_signalset(sset, year=2021, source="t", layer="obdb_model")
    assert len(got) == 1 and not got[0].year_uncertain
    unk = commands_from_signalset(sset, year=None, source="t", layer="obdb_model")
    assert len(unk) == 1 and unk[0].year_uncertain


def test_make_matching_handles_vin_style_names():
    assert B.find_make("Alfa Romeo") == "alfaromeo" and B.find_make("Fiat (Brazilië)") == "fiat"
    assert B.make_name("vauxhallopel") == "Opel"
    assert B.find_make("Opel / Vauxhall") == "vauxhallopel" and B.find_make("Škoda") == "skoda"
    assert B.find_make("Chrysler / Jeep / Dodge") == "chrysler" and B.find_make("Banana Motors") is None
    assert B.find_model("jeep", "grand cherokee")[0] == "Grand Cherokee"


def test_every_bundled_make_loads_and_converts_without_error():
    """Smoke over the whole pack: every command either builds a request (read services only) or says why it cannot."""
    total = unsupported = 0
    for mk in B.makes():
        if not mk.has_fallback and not mk.models:
            continue
        sel, _ = B.select(mk.key, mk.models[0] if mk.models else None, None)
        for s in sel:
            for c in commands_from_signalset(s.sset, year=None, source="t", layer=s.layer):
                total += 1
                if c.unsupported:
                    unsupported += 1
                    continue
                assert c.service in (0x01, 0x21, 0x22) and build_request(c).payload[0] in (0x01, 0x21, 0x22)
    assert total > 5000 and unsupported < total * 0.1
