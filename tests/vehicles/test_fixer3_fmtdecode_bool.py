"""v3 fixer: a yes/no signal's value agrees with its text (yesno raw 0 = ja = True)."""
import pytest

from autocan.vehicles.fmtdecode import decode_fmt


@pytest.mark.parametrize("unit,raw,text,value", [("yesno", 0, "ja", True), ("yesno", 1, "nee", False),
                                                 ("onoff", 0, "aan", True), ("onoff", 1, "uit", False),
                                                 ("noyes", 0, "nee", False), ("noyes", 1, "ja", True),
                                                 ("offon", 0, "uit", False), ("offon", 1, "aan", True)])
def test_value_follows_the_text(unit, raw, text, value):
    d = decode_fmt({"len": 1, "unit": unit}, bytes([raw << 7]))
    assert d.ok and d.text == text and d.value is value
