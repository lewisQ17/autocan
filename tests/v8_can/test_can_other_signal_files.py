"""ARXML, KCD and SYM files load like a DBC: converted once, compared field by field, and what does not fit is named."""
import gzip
from pathlib import Path

import aiohttp
import cantools
import pytest

from autocan.session.dbcconvert import to_dbc
from autocan.session.errors import BadRequest

KCD = """<?xml version="1.0" encoding="UTF-8"?>
<NetworkDefinition xmlns="http://kayak.2codeornot2code.org/1.0"><Document name="x"/><Bus name="Motor">
<Message id="0x1F0" length="8" name="Toeren"><Signal name="Snelheid" offset="0" length="16"><Value slope="0.01" unit="km/h"/></Signal>
<Signal name="Temp" offset="16" length="8" endianess="big"><Value slope="1" intercept="-40" unit="°C" type="signed"/></Signal></Message>
<Message id="0x18FEF100" format="extended" length="8" name="Truck"><Signal name="Een_heel_lange_naam_voor_een_signaal_van_een_truck"
 offset="0" length="4"><LabelSet><Label name="aan" value="1"/></LabelSet></Signal></Message></Bus></NetworkDefinition>"""
SYM = """FormatVersion=6.0 // Do not edit this line!
Title="test"

{ENUMS}
Enum=Stand(0="uit", 1="aan")

{SIGNALS}
Sig="Druk" unsigned 16 /u:"bar" /f:0.1 /o:-1
Sig="Schakel" unsigned 1 /e:Stand

{SENDRECEIVE}
["Bericht"]
ID=100h
Len=8
Sig="Druk" 0
Sig="Schakel" 16
"""
ARXML = gzip.decompress((Path(__file__).parent / "data" / "cantools-system-4.2.arxml.gz").read_bytes())


def read(made: bytes):
    return cantools.database.load_string(made.decode("cp1252"), database_format="dbc", strict=False)


@pytest.mark.parametrize(("text", "suffix", "messages"), [(KCD.encode(), ".kcd", 2), (SYM.encode("cp1252"), ".sym", 1), (ARXML, ".arxml", 7)])
def test_every_value_is_the_same_after_the_conversion(text, suffix, messages):
    made, _left_out = to_dbc(text, suffix)
    before = cantools.database.load_string(text.decode("cp1252" if suffix == ".sym" else "utf-8"), database_format=suffix[1:], strict=False)
    after = read(made)
    originals = {(m.frame_id, m.is_extended_frame): m for m in before.messages}
    assert len(after.messages) == messages
    for m in after.messages:
        old = originals[m.frame_id, m.is_extended_frame]
        for raw in (bytes(m.length), bytes([0xA5, 0x5A] * 32)[:m.length], bytes(range(1, m.length + 1))):
            try:
                expected = old.decode(raw, decode_choices=False)
            except Exception:  # noqa: BLE001 - a multiplexer value that the file does not describe
                continue
            assert m.decode(raw, decode_choices=False) == expected, (m.name, raw.hex())


def test_a_message_that_a_dbc_can_not_hold_is_named_and_left_out():
    assert to_dbc(ARXML, ".arxml")[1] == ["OneToContainThemAll"]


def test_a_file_that_refers_elsewhere_is_refused():
    bomb = KCD.replace("<NetworkDefinition", '<!DOCTYPE x [<!ENTITY a "b">]><NetworkDefinition', 1)
    for raw in (bomb.encode(), bomb.encode("utf-16")):
        with pytest.raises(BadRequest, match="veiligheidsredenen"):
            to_dbc(raw, ".kcd")


async def upload(c, name, raw):
    form = aiohttp.FormData()
    form.add_field("file", raw, filename=name)
    base = str(c.make_url("/")).rstrip("/")
    page = await (await c.get("/")).text()
    token = page.split('autocan-ui-token" content="', 1)[1].split('"', 1)[0]
    r = await c.post("/api/dbc/load", data=form, headers={"X-AutoCAN-UI": token, "Origin": base})
    return r.status, await r.json()


async def test_loading_shows_the_signals_and_survives_a_restart(client):
    from autocan.session.dbcman import DbcManager
    status, out = await upload(client, "motor.kcd", KCD.encode())
    assert status == 200 and out["left_out"] == [] and "motor" in [x["name"] for x in out["loaded"]]
    fresh = DbcManager()
    await fresh.restore()
    name, signals = fresh.decode(0x1F0, False, bytes.fromhex("1027 3200000000 00".replace(" ", "")))
    assert name == "Toeren" and [(s["name"], s["text"]) for s in signals] == [("Snelheid", "100 km/h"), ("Temp", "10 °C")]
    status, out = await upload(client, "x.arxml", ARXML)
    assert status == 200 and out["left_out"] == ["OneToContainThemAll"]
    status, out = await upload(client, "kapot.kcd", b"<geen xml")
    assert status == 400 and "kapot.kcd" in out["error"]
    assert (await upload(client, "x.exe", b"MZ"))[0] == 400
