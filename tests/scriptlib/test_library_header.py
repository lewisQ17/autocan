import pytest

from autocan.script import parse
from autocan.script.library.header import (CATEGORIES, Header, category_id, clean_text, parse_header, parse_requirements)

FULL = """# beschrijving: Doet iets nuttigs.
# categorie: Motor beschermen
# moeilijkheid: Gevorderd
# vereist: motor:Diesel, merk:Alfa Romeo|Fiat, actie:Spiegels omlaag, toerental
# let-op: Eerste punt.
# let-op: Tweede punt.
# bron: https://example.org/a
script "X"
als snelheid > 1
  melding "x"
"""


def test_full_header():
    h = parse_header(FULL)
    assert h.beschrijving == "Doet iets nuttigs."
    assert h.categorie == "motor_beschermen" and h.moeilijkheid == "gevorderd"
    kinds = [(r.kind, r.value) for r in h.vereist]
    assert kinds == [("motor", "diesel"), ("merk", "alfa romeo|fiat"), ("actie", "spiegels_omlaag"), ("signaal", "toerental")]
    assert h.let_op == ("Eerste punt.", "Tweede punt.") and h.bron == ("https://example.org/a",)
    assert h.present and not h.problems
    parse(FULL)                                          # headers are plain comments to the script language


def test_no_header_is_unknown_not_invented():
    h = parse_header('script "X"\nals snelheid > 1\n  melding "x"\n')
    assert h == Header() and not h.present
    assert h.categorie == "overig" and h.moeilijkheid == "onbekend"


def test_only_the_leading_comment_block_counts():
    text = 'script "X"\n# beschrijving: te laat\nals snelheid > 1\n  melding "x"\n'
    assert parse_header(text).beschrijving == ""
    assert parse_header("# beschrijving: wel\n\n\n# bron: ja\nscript \"X\"\n").bron == ("ja",)


def test_first_single_value_wins_and_values_are_cleaned():
    h = parse_header("# beschrijving: een\n# beschrijving: twee\n# let-op: a\x00b\x1b[31m  c\n")
    assert h.beschrijving == "een"
    assert "\x00" not in h.let_op[0] and "\x1b" not in h.let_op[0]
    long = parse_header("# beschrijving: " + "x" * 5000).beschrijving
    assert len(long) <= 700


@pytest.mark.parametrize("raw,expected", [("motor", "motor_beschermen"), ("Motor beschermen", "motor_beschermen"),
                                          ("track-en-fun", "track"), ("logboek", "opnames"), ("raar", "overig"), (None, "overig")])
def test_category_aliases(raw, expected):
    assert category_id(raw) == expected


def test_all_documented_categories_exist():
    assert [c for c, _ in CATEGORIES] == ["motor_beschermen", "accu", "brandstof", "onderhoud", "rijstijl", "track", "opnames", "comfort", "diesel", "elektrisch", "merk"]


def test_bad_values_become_problems_not_errors():
    h = parse_header("# moeilijkheid: kinderlijk\n# vereist: motor:stoom, ???, actie:ok\n")
    assert h.moeilijkheid == "onbekend"
    assert len(h.problems) >= 2 and [(r.kind, r.value) for r in h.vereist] == [("actie", "ok")]


def test_garbage_input_never_raises():
    for bad in (None, 5, b"x", "", "﻿# beschrijving: bom\n", "#:\n# :x\n#a:b\n" * 100):
        assert isinstance(parse_header(bad), Header)    # type: ignore[arg-type]
    assert parse_header("﻿# beschrijving: bom\n").beschrijving == "bom"


def test_requirement_limit():
    reqs, probs = parse_requirements(",".join(f"s{i}" for i in range(100)))
    assert len(reqs) == 24 and probs


def test_clean_text():
    assert clean_text("a\n\tb   c") == "a b c"
