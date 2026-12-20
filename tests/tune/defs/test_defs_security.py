import json

import pytest

from autocan.tune.defs import DefError, load_def
from autocan.tune.defs import _common
from autocan.tune.model import DataType

import defs_samples as S

BASE = b'<XDFFORMAT><XDFHEADER><deftitle>t</deftitle></XDFHEADER></XDFFORMAT>'


@pytest.mark.parametrize("xml", [
    b'<?xml version="1.0"?><!DOCTYPE XDFFORMAT><XDFFORMAT/>',
    b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaa">]><XDFFORMAT>&a;</XDFFORMAT>',
    b'<!DOCTYPE roms [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><roms><rom>&xxe;</rom></roms>',
    b'<!DOCTYPE x SYSTEM "http://example.invalid/x.dtd"><XDFFORMAT/>',
    b'<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]><XDFFORMAT>&lol2;</XDFFORMAT>',
    b'<!DOCTYPE x [<!ENTITY % p SYSTEM "http://example.invalid/p"> %p;]><XDFFORMAT/>',
    b'<!DOCTYPE x [<!NOTATION n SYSTEM "x">]><XDFFORMAT/>',
])
def test_doctype_and_entities_refused(xml):
    with pytest.raises(DefError, match="DOCTYPE"):
        load_def(xml, "evil.xdf")


def test_utf16_doctype_refused():
    xml = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY a "b">]><XDFFORMAT>&a;</XDFFORMAT>'.encode("utf-16")
    with pytest.raises(DefError, match="DOCTYPE"):
        load_def(xml, "evil.xdf")


def test_undefined_entity_reference_is_plain_error():
    with pytest.raises(DefError, match="ongeldig"):
        load_def(b"<XDFFORMAT>&nope;</XDFFORMAT>", "x.xdf")


def test_predefined_entities_still_work():
    d = load_def(b'<XDFFORMAT><XDFHEADER><deftitle>a &amp; b &lt; c</deftitle></XDFHEADER></XDFFORMAT>', "x.xdf")
    assert d.name == "a & b < c"


def test_deep_nesting_refused():
    xml = b"<XDFFORMAT>" + b"<a>" * 5000 + b"</a>" * 5000 + b"</XDFFORMAT>"
    with pytest.raises(DefError, match="diep"):
        load_def(xml, "x.xdf")


def test_too_many_elements_refused(monkeypatch):
    monkeypatch.setattr(_common, "MAX_XML_ELEMENTS", 50)
    with pytest.raises(DefError, match="te veel"):
        load_def(b"<XDFFORMAT>" + b"<a/>" * 100 + b"</XDFFORMAT>", "x.xdf")


def test_size_cap_all_formats():
    big = b" " * (_common.MAX_DEF_BYTES + 1)
    for head in (b"<XDFFORMAT>", b"{", b"/begin MODULE"):
        with pytest.raises(DefError, match="te groot"):
            load_def(head + big, "x")


def test_two_root_elements_and_garbage():
    with pytest.raises(DefError):
        load_def(b"<XDFFORMAT/><XDFFORMAT/>", "x.xdf")
    with pytest.raises(DefError):
        load_def(b"<XDFFORMAT", "x.xdf")
    with pytest.raises(DefError):
        load_def(b"<\x00XDFFORMAT/>", "x.xdf")


def test_not_bytes():
    with pytest.raises(DefError):
        load_def("<XDFFORMAT/>", "x.xdf")             # type: ignore[arg-type]


HOSTILE_EXPR = ["__import__('os').system('true')", "X.__class__", "open('/etc/passwd')", "(lambda: 1)()", "exec('1')",
                "X;X", "X if X else 1"]


@pytest.mark.parametrize("expr", HOSTILE_EXPR)
def test_hostile_scale_in_xdf_skips_table(expr):
    x = S.XDF.replace(b'equation="X*0.1"', b'equation="' + expr.encode().replace(b'"', b"&quot;") + b'"')
    d = load_def(x, "x.xdf")
    assert 0x200 not in {t.address for t in d.tables}
    assert any("Boost target" in w and "overgeslagen" in w for w in d.warnings)


@pytest.mark.parametrize("expr", HOSTILE_EXPR)
def test_hostile_scale_in_json_rejected(expr):
    d = {"format": "autocan-caldef", "version": 1, "tables": [{"name": "A", "address": 1, "scale": expr}]}
    with pytest.raises(DefError):
        load_def(json.dumps(d).encode(), "x.json")


def test_hostile_scale_in_romraider_and_a2l_skipped():
    x = S.ROMRAIDER.replace(b'expression="x*0.1"', b'expression="__import__(1)"')
    d = load_def(x, "x.xml", rom_id="BASE")
    assert "Basis boost" not in {t.name for t in d.tables}
    a = S.A2L.replace(b'"X1/2-10"', b'"__import__(X1)"')
    d = load_def(a, "x.a2l", base_address=S.A2L_BASE)
    assert "ch_curve" not in {t.name for t in d.tables}


def test_huge_table_dimensions_refused_everywhere():
    x = S.XDF.replace(b'mmedrowcount="3" mmedcolcount="4"', b'mmedrowcount="900000" mmedcolcount="900000"')
    assert 0x200 not in {t.address for t in load_def(x, "x.xdf").tables}
    r = S.ROMRAIDER.replace(b'sizex="4" sizey="3"', b'sizex="900000" sizey="900000"')
    assert all(t.rows * t.cols < 1000 for t in load_def(r, "x.xml").tables)


def test_pathological_long_expression_in_definition():
    x = S.XDF.replace(b'equation="X*0.1"', b'equation="' + b"X+" * 5000 + b'X"')
    assert 0x200 not in {t.address for t in load_def(x, "x.xdf").tables}


def test_warning_list_is_capped():
    tables = b"".join(b'<XDFTABLE><title>T%d</title><XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x1" mmedtypeflags="0x80"/></XDFAXIS></XDFTABLE>' % i
                      for i in range(500))
    d = load_def(b"<XDFFORMAT>" + tables + b"</XDFFORMAT>", "x.xdf")
    assert len(d.warnings) <= _common.MAX_WARNINGS + 2 and any("andere waarschuwingen" in w for w in d.warnings)


def test_definition_never_reads_files(tmp_path, monkeypatch):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET")
    xml = f'<!DOCTYPE x [<!ENTITY a SYSTEM "file://{secret}">]><XDFFORMAT><XDFHEADER><deftitle>&a;</deftitle></XDFHEADER></XDFFORMAT>'.encode()
    with pytest.raises(DefError):
        load_def(xml, "x.xdf")
    a2l = (b'/include "' + str(secret).encode() + b'"\n/begin MODULE M "" /end MODULE')
    d = load_def(a2l, "x.a2l")
    assert d.name == "M" and any("niet gevolgd" in w for w in d.warnings)
