"""ODX-D, PDX and CDD: names, values, units and fault texts. Real sample files of public projects (data/SOURCES.md) and own ones."""
import gzip
import io
import zipfile
from pathlib import Path

import pytest
from aiohttp import FormData

from autocan.session.errors import BadRequest, NotFound
from autocan.v9.files import diagdesc

DATA = Path(__file__).parent / "data"
D = "/api/v9/files/desc"


def const(name, value, bits=8, byte=None):
    at = "" if byte is None else f"<BYTE-POSITION>{byte}</BYTE-POSITION>"
    return (f'<PARAM xsi:type="CODED-CONST"><SHORT-NAME>{name}</SHORT-NAME>{at}<CODED-VALUE>{value}</CODED-VALUE>'
            f'<DIAG-CODED-TYPE BASE-DATA-TYPE="A_UINT32" xsi:type="STANDARD-LENGTH-TYPE"><BIT-LENGTH>{bits}</BIT-LENGTH></DIAG-CODED-TYPE></PARAM>')


def dop(ident, typ, bits, method, unit="", order=""):
    return (f'<DATA-OBJECT-PROP ID="{ident}"><SHORT-NAME>{ident}</SHORT-NAME>{method}<DIAG-CODED-TYPE BASE-DATA-TYPE="{typ}"{order}'
            f' xsi:type="STANDARD-LENGTH-TYPE"><BIT-LENGTH>{bits}</BIT-LENGTH></DIAG-CODED-TYPE><PHYSICAL-TYPE BASE-DATA-TYPE="A_FLOAT64"/>'
            + (f'<UNIT-REF ID-REF="{unit}"/>' if unit else "") + "</DATA-OBJECT-PROP>")


LINEAR = ('<COMPU-METHOD><CATEGORY>LINEAR</CATEGORY><COMPU-INTERNAL-TO-PHYS><COMPU-SCALES><COMPU-SCALE><COMPU-RATIONAL-COEFFS><COMPU-NUMERATOR>'
          '<V>{o}</V><V>{f}</V></COMPU-NUMERATOR><COMPU-DENOMINATOR><V>{d}</V></COMPU-DENOMINATOR></COMPU-RATIONAL-COEFFS></COMPU-SCALE>'
          '</COMPU-SCALES></COMPU-INTERNAL-TO-PHYS></COMPU-METHOD>')
SAME = "<COMPU-METHOD><CATEGORY>IDENTICAL</CATEGORY></COMPU-METHOD>"
TEXTS = ('<COMPU-METHOD><CATEGORY>TEXTTABLE</CATEGORY><COMPU-INTERNAL-TO-PHYS><COMPU-SCALES>'
         '<COMPU-SCALE><LOWER-LIMIT>0</LOWER-LIMIT><UPPER-LIMIT>0</UPPER-LIMIT><COMPU-CONST><VT>uit</VT></COMPU-CONST></COMPU-SCALE>'
         '<COMPU-SCALE><LOWER-LIMIT>1</LOWER-LIMIT><UPPER-LIMIT>1</UPPER-LIMIT><COMPU-CONST><VT>aan</VT></COMPU-CONST></COMPU-SCALE>'
         '</COMPU-SCALES></COMPU-INTERNAL-TO-PHYS></COMPU-METHOD>')


def value(name, ref, byte, bit=None):
    return (f'<PARAM xsi:type="VALUE"><SHORT-NAME>{name}</SHORT-NAME><LONG-NAME>{name} lang</LONG-NAME><BYTE-POSITION>{byte}</BYTE-POSITION>'
            + (f"<BIT-POSITION>{bit}</BIT-POSITION>" if bit is not None else "") + f'<DOP-REF ID-REF="{ref}"/></PARAM>')


def service(name, request, response=""):
    return (f'<DIAG-SERVICE ID="S.{name}"><SHORT-NAME>{name}</SHORT-NAME><LONG-NAME>{name} lang</LONG-NAME><REQUEST-REF ID-REF="Q.{name}"/>'
            f'<POS-RESPONSE-REFS><POS-RESPONSE-REF ID-REF="P.{name}"/></POS-RESPONSE-REFS></DIAG-SERVICE>',
            f'<REQUEST ID="Q.{name}"><SHORT-NAME>Q</SHORT-NAME><PARAMS>{request}</PARAMS></REQUEST>',
            f'<POS-RESPONSE ID="P.{name}"><SHORT-NAME>P</SHORT-NAME><PARAMS>{response}</PARAMS></POS-RESPONSE>')


def odx(top=""):
    parts = [service("Meting", const("sid", 0x22, byte=0) + const("did", 0xF40C, 16, 1),
                     const("sid", 0x62, byte=0) + const("did", 0xF40C, 16, 1) + value("Toerental", "D.rpm", 3) + value("Temp", "D.temp", 5)
                     + value("Lamp", "D.lamp", 6, 3) + value("Naam", "D.text", 7)),
             service("Start", const("sid", 0x31, byte=0) + const("sub", 1, byte=1) + const("rid", 0x0203, 16, 2)),
             service("Schrijf", const("sid", 0x2E, byte=0) + const("did", 0xF190, 16, 1)),
             service("Slot", const("sid", 0x27, byte=0) + const("sub", 1, byte=1))]
    dops = (dop("D.rpm", "A_UINT32", 16, LINEAR.format(o=0, f=1, d=4), "U.rpm") + dop("D.temp", "A_INT32", 8, LINEAR.format(o=-40, f=2, d=1), "U.c")
            + dop("D.lamp", "A_UINT32", 1, TEXTS) + dop("D.text", "A_ASCIISTRING", 24, SAME))
    return (f'<?xml version="1.0"?>{top}<ODX MODEL-VERSION="2.2.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><DIAG-LAYER-CONTAINER ID="C">'
            f'<SHORT-NAME>C</SHORT-NAME><BASE-VARIANTS><BASE-VARIANT ID="B"><SHORT-NAME>MOTOR</SHORT-NAME><LONG-NAME>Motorcomputer</LONG-NAME>'
            f'<DIAG-DATA-DICTIONARY-SPEC><DTC-DOPS><DTC-DOP ID="D.dtc"><SHORT-NAME>dtc</SHORT-NAME><DTCS><DTC ID="T1"><SHORT-NAME>a</SHORT-NAME>'
            f'<TROUBLE-CODE>{0x010217}</TROUBLE-CODE><DISPLAY-TROUBLE-CODE>P0102-17</DISPLAY-TROUBLE-CODE><TEXT>Luchtmassameter, spanning te hoog</TEXT></DTC>'
            f'</DTCS></DTC-DOP></DTC-DOPS><DATA-OBJECT-PROPS>{dops}</DATA-OBJECT-PROPS><UNIT-SPEC><UNITS><UNIT ID="U.rpm"><SHORT-NAME>rpm</SHORT-NAME>'
            f'<DISPLAY-NAME>1/min</DISPLAY-NAME></UNIT><UNIT ID="U.c"><SHORT-NAME>c</SHORT-NAME><DISPLAY-NAME>°C</DISPLAY-NAME></UNIT></UNITS></UNIT-SPEC>'
            f'</DIAG-DATA-DICTIONARY-SPEC><DIAG-COMMS>{"".join(p[0] for p in parts)}</DIAG-COMMS><REQUESTS>{"".join(p[1] for p in parts)}</REQUESTS>'
            f'<POS-RESPONSES>{"".join(p[2] for p in parts)}</POS-RESPONSES></BASE-VARIANT></BASE-VARIANTS></DIAG-LAYER-CONTAINER></ODX>').encode()


def pdx(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in files.items():
            z.writestr(name.replace("_", "."), raw)
    return out.getvalue()


ANSWER = bytes([0x2E, 0xE0, 65, 0b1000]) + b"ABC"


@pytest.mark.parametrize("raw", [odx(), pdx(a_odx=odx(), index_xml=b"<CATALOG/>")])
def test_odx_gives_names_values_units_and_fault_texts(raw):
    got = diagdesc.parse(raw, "a.odx")
    e, = got["ecus"]
    assert e["name"] == "Motorcomputer" and got["left_out"] == 2                 # writing and the lock are not taken over
    assert e["routines"] == {"0203": "Start lang"} and list(e["dids"]) == ["F40C"]
    assert e["dtcs"] == {"010217": {"code": "P0102-17", "text": "Luchtmassameter, spanning te hoog"}}
    rows = diagdesc.decode(e["dids"]["F40C"], ANSWER)
    assert [(r["name"], r["value"], r["text"], r["unit"]) for r in rows] == [
        ("Toerental lang", 3000, None, "1/min"), ("Temp lang", 90, None, "°C"), ("Lamp lang", 1, "aan", ""), ("Naam lang", None, "ABC", "")]
    short = diagdesc.decode(e["dids"]["F40C"], ANSWER[:2])
    assert short[0]["value"] == 3000 and short[1]["text"] == "niet in het antwoord"


def test_the_public_example_package():
    """somersault.pdx of odxtools: two variants that inherit from one base, addresses in the communication settings."""
    docs = diagdesc._zip_docs((DATA / "odx" / "somersault.pdx").read_bytes())
    o = diagdesc._Odx([r for r in map(diagdesc.parse_xml, docs) if r.tag == "ODX"])
    layers = {x.value("SHORT-NAME"): x for x in o.layers}
    assert {"somersault_lazy", "somersault_assiduous"} <= set(layers)
    chain = o.chain(layers["somersault_lazy"])
    assert o.address(chain) == (0x7B, 0x1C8) and len(chain) > 1
    with pytest.raises(BadRequest, match="geen waarden"):                       # its services are its own inventions, none reads a value
        diagdesc.parse((DATA / "odx" / "somersault.pdx").read_bytes())


@pytest.mark.parametrize("name,least", [("example.cdd", 15), ("example-diddatarefs.cdd", 2)])
def test_cdd_gives_the_same_raw_values_as_an_independent_reader(name, least):
    import cantools
    raw = gzip.decompress((DATA / "cdd" / f"{name}.gz").read_bytes())
    db = cantools.database.load_string(raw.decode("iso-8859-1"), database_format="cdd")
    e = diagdesc.parse(raw, name)["ecus"][0]
    checked = 0
    for did in db.dids:
        item = e["dids"].get(f"{did.identifier:04X}") or e["dids"].get(f"{did.identifier:02X}")
        if item is None:
            continue
        assert len(item["fields"]) == len(did.datas), did.name
        data = bytes((i * 37 + 11) % 256 for i in range(did.length))
        want = did.decode(data, decode_choices=False, scaling=False)
        for f, d in zip(item["fields"], did.datas):
            v = diagdesc._raw(f, data)[0]
            if f["type"] in ("uint", "int") and v is not None:
                v = v - (1 << f["bits"]) if f["type"] == "int" and v >> (f["bits"] - 1) else v
                assert v == want[d.name], (did.name, d.name)
                checked += 1
    assert checked >= least


def test_hostile_files():
    with pytest.raises(BadRequest, match="DOCTYPE"):
        diagdesc.parse(odx('<!DOCTYPE ODX [<!ENTITY a "x"><!ENTITY b "&a;&a;">]>'), "a.odx")
    with pytest.raises(BadRequest):
        diagdesc.parse(b'<!DOCTYPE CANDELA SYSTEM "x" [<!ENTITY a SYSTEM "file:///etc/passwd">]><CANDELA>&a;</CANDELA>')
    for raw in (b"", b"PK\x03\x04" + bytes(50), b"<ODX/>", b"<a>", pdx(a_odx=b"<ODX>" + b"<A>" * 9000), pdx(a_txt=b"x"), odx()[:-40]):
        with pytest.raises(BadRequest):
            diagdesc.parse(raw, "a.pdx")


def test_a_zip_bomb_stops(monkeypatch):
    monkeypatch.setattr(diagdesc, "MAX_XML", 1_000_000)
    with pytest.raises(BadRequest, match="te groot"):
        diagdesc.parse(pdx(a_odx=b"<ODX>" + b" " * 5_000_000 + b"</ODX>"), "a.pdx")


def test_references_in_a_circle_stop():
    raw = odx().replace(b"<DATA-OBJECT-PROPS>", b'<STRUCTURES><STRUCTURE ID="X"><SHORT-NAME>X</SHORT-NAME><PARAMS><PARAM xsi:type="VALUE"><SHORT-NAME>x'
                        b'</SHORT-NAME><BYTE-POSITION>0</BYTE-POSITION><DOP-REF ID-REF="X"/></PARAM></PARAMS></STRUCTURE></STRUCTURES><DATA-OBJECT-PROPS>')
    raw = raw.replace(b'<DOP-REF ID-REF="D.rpm"/>', b'<DOP-REF ID-REF="X"/>')
    assert diagdesc.parse(raw)["ecus"][0]["dids"]["F40C"]["fields"]


# ---- the collection and its routes ------------------------------------------------------------------------------------------------
def test_which_description_belongs_to_which_computer(tmp_path):
    c = diagdesc.Descriptions(tmp_path)
    head = c.add(odx(), "motor.odx")
    assert c.of("m1") is None and c.dtc("m1", "010217") is None
    c.link("m1", head["id"], 0)
    again = diagdesc.Descriptions(tmp_path)                                      # still there after a restart
    assert again.dtc("m1", "010217")["text"].startswith("Lucht") and again.dtc("m1", "999999") is None
    with pytest.raises(NotFound):
        again.link("m1", head["id"], 7)
    again.remove(head["id"])
    assert again.items() == {"files": [], "links": {}} and not list((tmp_path / "descriptions").glob(f"{head['id']}*"))


async def test_description_routes(client):
    form = FormData()
    form.add_field("file", odx(), filename="motor.odx")
    assert (await client.post(D, data=form)).status == 403
    form = FormData()
    form.add_field("file", odx(), filename="motor.odx")
    head = await (await client.post(D, data=form, headers=client.ui)).json()
    assert head["ecus"][0]["dids"] == 1
    r = await client.post(D + "/link", json={"module": "can0:7E0", "file": head["id"], "ecu": 0}, headers=client.ui)
    assert r.status == 200
    e = (await (await client.get(D + "/module?key=can0:7E0")).json())["ecu"]
    assert e["dids"] == [{"did": "F40C", "name": "Meting lang", "fields": 4, "uds": True}] and e["chosen"]
    r = await client.post(D + "/decode", json={"module": "can0:7E0", "values": {"F40C": ANSWER.hex(), "F190": "00"}}, headers=client.ui)
    got = (await r.json())["values"]
    assert got["F40C"]["rows"][0]["value"] == 3000 and got["F190"] is None
    assert (await client.post(D + "/decode", json={"module": "x", "values": {}}, headers=client.ui)).status == 404
    assert (await client.delete(f"{D}/{head['id']}", headers=client.ui)).status == 200
    assert (await (await client.get(D + "/module?key=can0:7E0")).json())["ecu"] is None


def test_structures_inside_structures_stop():
    import time
    k = 40
    ref = lambda to: "".join(f'<PARAM xsi:type="VALUE"><SHORT-NAME>p{i}</SHORT-NAME><BYTE-POSITION>0</BYTE-POSITION><DOP-REF ID-REF="{to}"/></PARAM>' for i in range(k))  # noqa: E731
    boxes = "".join(f'<STRUCTURE ID="S{n}"><SHORT-NAME>s{n}</SHORT-NAME><PARAMS>{ref(f"S{n + 1}") if n < 6 else ""}</PARAMS></STRUCTURE>' for n in range(7))
    raw = odx().replace(b"<UNIT-SPEC>", b"<STRUCTURES>" + boxes.encode() + b"</STRUCTURES><UNIT-SPEC>", 1).replace(b'ID-REF="D.rpm"', b'ID-REF="S0"')
    t = time.monotonic()
    with pytest.raises(BadRequest, match="te vaak"):
        diagdesc.parse(raw, "a.odx")
    assert time.monotonic() - t < 20
