"""Fault codes: byte decoding, descriptions, status, search (autocan.kb.dtc)."""
import pytest

from autocan.kb import dtc


def test_obd_bytes():
    assert dtc.from_obd_bytes(b"\x03\x01") == "P0301"
    assert dtc.from_obd_bytes(bytes([0xC1, 0x00])) == "U0100"
    assert dtc.from_obd_bytes(bytes([0x41, 0x23])) == "C0123"
    assert dtc.from_obd_bytes(bytes([0x81, 0x23])) == "B0123"
    assert dtc.from_obd_bytes(bytes([0x42, 0x0F])) == "C020F"
    assert dtc.from_obd_bytes(bytes([0x01, 0x71])) == "P0171"
    with pytest.raises(ValueError):
        dtc.from_obd_bytes(b"\x01")


def test_roundtrip():
    for code in ("P0301", "U0100", "C0123", "B3A07", "P2BAD", "P34C8"):
        assert dtc.from_obd_bytes(dtc.to_obd_bytes(code)) == code


def test_uds_bytes():
    assert dtc.from_uds_bytes(bytes([0x03, 0x01, 0x1F])) == ("P0301", 0x1F)
    code, ftb = dtc.from_uds_bytes(bytes([0xC1, 0x00, 0x87]))
    assert code == "U0100" and ftb == 0x87
    with pytest.raises(ValueError):
        dtc.from_uds_bytes(b"\x01\x02")


def test_ftb_text():
    assert "kortgesloten naar massa" in dtc.ftb_text(0x11)
    assert dtc.ftb_text(None) == "" and dtc.ftb_text(0xF5).startswith("Fabrikantspecifiek")
    info = dtc.describe("P0301", ftb=0x1F)
    assert info.ftb == 0x1F and "wisselend" in info.ftb_text and "wisselend" in info.explain_nl.lower()


def test_status_text():
    st = dtc.status_text(0x09)
    assert len(st) == 8
    assert [s for _, s in st] == [True, False, False, True, False, False, False, False]
    assert all(isinstance(t, str) and t for t, _ in st)
    assert dtc.status_text(0xFF)[7][1] is True
    assert "motorlampje" in dtc.status_text(0x80)[7][0]
    assert dtc.status_summary(0x09) == "Actief nu"
    assert dtc.status_summary(0x88) == "Bevestigd, nu niet actief, motorlampje aan"


def test_describe_curated():
    i = dtc.describe("p0420")
    assert i.code == "P0420" and i.system == "Aandrijving" and i.generic and i.curated
    assert i.title_en.startswith("Catalyst System Efficiency") and "Katalysator" in i.title_nl
    assert i.causes_nl and i.severity == "let op"
    assert dtc.describe("P0300").severity == "ernstig"
    assert dtc.describe("P0442").severity == "info"
    assert dtc.describe("U0100").system == "Netwerk" and dtc.describe("U0100").severity == "ernstig"
    j = i.to_json()
    assert set(j) >= {"code", "system", "generic", "title_en", "title_nl", "explain_nl", "causes_nl", "severity", "ftb_text", "source"}


def test_describe_generic_uncurated():
    i = dtc.describe("P0A80")
    assert i.generic and not i.curated and i.title_nl and i.title_en
    assert "automatisch" in i.source
    c = dtc.describe("C0510")  # generic chassis code
    assert c.system == "Chassis" and c.generic


def test_describe_manufacturer_specific_is_honest():
    i = dtc.describe("P1234", make="Fiat")
    assert not i.generic and "Fabrikant" in i.title_nl
    assert "fabrikant" in i.explain_nl.lower() and "Fiat" in i.explain_nl
    assert i.causes_nl and i.severity == "let op"
    # no invented meaning: English title is the neutral placeholder
    assert i.title_en == "Manufacturer specific code"
    assert not dtc.describe("U1000").generic and not dtc.describe("B2001").generic
    assert not dtc.describe("P3010").generic and dtc.describe("P3410").generic


def test_describe_invalid_never_raises():
    for bad in ("", "XYZ", "P9999", "P03", None, "1234", "P0G01"):
        i = dtc.describe(bad)  # type: ignore[arg-type]
        assert i.title_nl and i.severity == "info"


def test_structure_subsystem():
    assert "ontstekingssysteem" in dtc.subsystem("P0301")
    assert "transmissie" in dtc.subsystem("P0700")
    assert "hybride" in dtc.subsystem("P0A80")


def test_dataset_coverage_and_dutch_titles():
    n = dtc.count_generic()
    assert n > 9000
    data = dtc._load()
    assert sum(1 for c in data if c.startswith("P0")) > 3000
    for code, (en, nl) in data.items():
        assert en and nl and nl[0].isupper() or not nl[0].isalpha(), code
        assert dtc.is_generic_code(code), code
    # curated codes all resolve to dataset or valid structure
    from autocan.kb.dtc_curated import CURATED
    assert len(CURATED) >= 150
    for code, (title, explain, causes, sev) in CURATED.items():
        assert dtc.is_generic_code(code) and title and explain and causes and sev in ("info", "let op", "ernstig"), code


def test_dutch_titles_have_little_leftover_english():
    # sanity: the automatic translation should not leave common english technical words behind
    data = dtc._load()
    bad = [c for c, (_, nl) in data.items() if any(w in nl.split() for w in ("Circuit", "Sensor", "Control", "Module", "Pump"))]
    assert len(bad) < 20, bad[:10]


def test_search():
    r = dtc.search("misfire")
    codes = [x.code for x in r]
    assert "P0300" in codes and "P0301" in codes
    r = dtc.search("P030", limit=5)
    assert len(r) == 5 and all(x.code.startswith("P030") for x in r)
    assert dtc.search("katalysator")[0].code in ("P0420", "P0430") or any(x.code == "P0420" for x in dtc.search("katalysator"))
    assert dtc.search("P0420")[0].code == "P0420"
    assert dtc.search("") == [] and dtc.search("zzzznonsense") == []
    assert len(dtc.search("sensor", limit=7)) == 7
    assert any(x.code == "U0100" for x in dtc.search("lost communication ecm"))
