import pytest

from autocan.functions import proxi as px
from autocan.session.errors import BadRequest

from func_fixtures import as_text, fabricated_proxi


# ---- tolerant parser ----------------------------------------------------------------------------------
@pytest.mark.parametrize("style", ["spaced", "rows", "addr", "0x", "solid"])
def test_parser_reads_every_style_to_the_same_bytes(style):
    data = fabricated_proxi(0)
    res = px.parse_dump(as_text(data, style))
    assert res["data"] == data


def test_parser_handles_label_crlf_and_mixed_case():
    res = px.parse_dump("PROXI dump:\r\nab CD 0x0f\r\n\r\nEf 01\r\n")
    assert res["data"] == bytes([0xAB, 0xCD, 0x0F, 0xEF, 0x01])


def test_parser_ignores_text_lines_and_says_so():
    res = px.parse_dump("Kopieer dit niet\n00 11 22\nvolgende regel zonder bytes")
    assert res["data"] == b"\x00\x11\x22"
    assert any("genegeerd" in w for w in res["warnings"])


def test_parser_refuses_half_bytes_instead_of_guessing():
    with pytest.raises(BadRequest) as e:
        px.parse_dump("00 11 2 33")
    assert "half byte" in str(e.value)
    with pytest.raises(BadRequest):
        px.parse_dump("00 11 ABC")


@pytest.mark.parametrize("bad", [None, "", "   \n ", "geen hex hier", 123])
def test_parser_refuses_empty_or_hexless_input(bad):
    with pytest.raises(BadRequest):
        px.parse_dump(bad)


def test_parser_size_limits():
    with pytest.raises(BadRequest):
        px.parse_dump("00 " * (px.MAX_BYTES + 1))
    with pytest.raises(BadRequest):
        px.parse_dump("0" * (px.MAX_CHARS + 1))


def test_parser_warns_when_address_column_does_not_start_at_zero():
    res = px.parse_dump("0010: 00 01 02 03\n0014: 04 05")
    assert any("begint niet bij 0000" in w for w in res["warnings"])


# ---- index base evidence -------------------------------------------------------------------------------
def test_output_sit_at_12_means_base_0():
    r = px.resolve_index_base(fabricated_proxi(0))
    assert r["base"] == 0 and "output_sit" in r["method"] and r["derived_from_claim"] is True
    assert any("forumbewering" in e for e in r["evidence"])


def test_output_sit_at_11_means_base_1():
    r = px.resolve_index_base(fabricated_proxi(1))
    assert r["base"] == 1


def test_without_any_evidence_base_stays_unknown():
    data = fabricated_proxi(0, output_sit=False, overrides={88: 0x00})
    r = px.resolve_index_base(data)
    assert r["base"] is None and r["method"] is None and r["conflict"] is False


def test_output_sit_elsewhere_says_nothing():
    data = bytearray(200)
    data[40:50] = b"OUTPUT-SIT"
    r = px.resolve_index_base(bytes(data))
    assert r["base"] is None and any("positie 40" in e for e in r["evidence"])


def test_conflicting_evidence_gives_no_base():
    data = bytearray(fabricated_proxi(0, overrides={88: 0x00}))
    data[87] = 0xAC                       # race value only plausible when counting from 1
    r = px.resolve_index_base(bytes(data))
    assert r["base"] is None and r["conflict"] is True


def test_user_choice_wins_but_contradiction_is_reported():
    r = px.resolve_index_base(fabricated_proxi(0), user_base=1)
    assert r["base"] == 1 and r["method"] == "gekozen door gebruiker"
    assert any("wijst naar 0" in e for e in r["evidence"])
    with pytest.raises(BadRequest):
        px.resolve_index_base(b"\x00", user_base=2)
    with pytest.raises(BadRequest):
        px.resolve_index_base(b"\x00", user_base=True)


def test_bits_text_counts_bit_zero_on_the_right():
    assert px.bits_text(0x12) == "00010010"
    assert px.set_bits(0x12) == [1, 4]


# ---- v3 fixer: hexdump -C (address without a colon) ---------------------------------------------------------------------
def test_hexdump_c_address_column_is_not_read_as_data():
    from autocan.functions.proxi import parse_dump
    text = ("00000000  4f 55 54 50 55 54 2d 53  49 54 00 00 00 00 00 00  |OUTPUT-SIT......|\n"
            "00000010  01 02 03 04 05 06 07 08  09 0a 0b 0c 0d 0e 0f 10  |................|\n")
    r = parse_dump(text)
    assert len(r["data"]) == 32 and r["data"][:10] == b"OUTPUT-SIT" and r["data"][16:18] == b"\x01\x02"
    assert r["warnings"] == []


def test_bare_address_without_gutter_needs_enough_byte_columns_and_short_hex_stays_data():
    from autocan.functions.proxi import parse_dump
    assert parse_dump("0000  4f 55 54 50 55 54")["data"].hex() == "4f5554505554"
    assert parse_dump("4f55 5455 54")["data"].hex() == "4f55545554"          # a pasted solid-ish line is still data
    assert parse_dump("1234 5678")["data"].hex() == "12345678"


# ---- what each setting means (recipes/alfa_romeo.json, byte_readings) ---------------------------------------------------------------
# Values of a real 2024 Giulia 2.0 as its owner published them (forum.alfaholicy.org, thread 166807); every other byte is left at zero.
REAL_2024 = {31: 0x40, 58: 0x43, 59: 0x58, 63: 0x8B, 66: 0x50, 74: 0xAF, 88: 0xCC, 90: 0x39, 107: 0x9D, 108: 0x07, 115: 0x1D, 118: 0x10, 132: 0xF9,
             144: 0xD1, 148: 0x20, 156: 0x00, 157: 0x01, 159: 0xC0, 161: 0x03, 163: 0x18, 166: 0xAF, 167: 0x4D, 173: 0x01, 177: 0x40, 202: 0x01}


def test_a_real_2024_giulia_is_explained_in_plain_words():
    from autocan.functions.manager import FunctionsManager
    block = bytearray(210)
    block[11:21] = b"OUTPUT-SIT"
    for byte, v in REAL_2024.items():
        block[byte - 1] = v
    view = FunctionsManager().import_proxi(block.hex(" "))
    assert view["index_base"]["base"] == 1
    said = {m["name_nl"]: m["reading_nl"] for r in view["rows"] for m in r["meanings"]}
    assert said["Uitvoering van de auto"] == "Giulia, 2.0 benzine 280 pk, automaat, vierwielaandrijving, sperdifferentieel, Europa"
    assert said["Type accu"] == "H8, AGM" and said["Losse versterker van de fabriek"] == "Ja"
    assert said["Parkeersensoren"] == "Voor en achter" and said["Rijstrookhulp"] == "Waarschuwen en bijsturen"
    assert said["Schakelpaddles"].startswith("Europees") and "betekenis niet bekend" in said["Land"]


def test_a_reading_that_makes_no_sense_is_refused(tmp_path):
    import json
    from autocan.functions import recipes as rc
    good = {"byte": 5, "mask": "0f", "name_nl": "x", "values": {"01": "a"}, "confidence": "een_bron", "source": "https://example.org/x"}
    for bad in ({"mask": "00"}, {"values": {"10": "buiten het masker"}}, {"confidence": "zeker"}, {"source": "een vriend"}, {"values": {}}, {"byte": 0}):
        p = tmp_path / "g.json"
        p.write_text(json.dumps({"schema": 1, "items": [], "byte_readings": [{**good, **bad}]}), encoding="utf-8")
        with pytest.raises(rc.RecipeError):
            rc.load_group(p)
