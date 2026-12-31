"""DBC editor model: checks in words, writing, round trip; and the multiplexed export of automatic decoding."""
import cantools
import pytest

from autocan.analyse import dbcmodel
from autocan.decode import export
from autocan.session.errors import BadRequest

SRC = '''VERSION ""
BU_: ECM GW
BO_ 256 ENGINE: 8 ECM
 SG_ RPM : 7|16@0+ (0.25,0) [0|16000] "rpm" GW
 SG_ SEL M : 16|4@1+ (1,0) [0|0] "" GW
 SG_ A m1 : 24|8@1- (1,-40) [-40|87] "C" GW
 SG_ B m2 : 24|8@1+ (1,0) [0|0] "" GW
CM_ SG_ 256 RPM "toeren";
VAL_ 256 SEL 1 "een" 2 "twee" ;
'''


def sig(name, start, length, **kw):
    return {"name": name, "start": start, "length": length, "order": "little", "signed": False, "factor": 1, "offset": 0, **kw}


def model(*signals, **kw):
    return {"name": "t", "messages": [{"id": 0x100, "x": False, "name": "M", "length": 8, "signals": list(signals), **kw}]}


def test_copy_round_trip_keeps_everything_shown():
    db = cantools.database.load_string(SRC, database_format="dbc")
    m = dbcmodel.model_of(db, "src")
    assert dbcmodel.check(m) == ([], [])
    back = cantools.database.load_string(dbcmodel.render(m, db), database_format="dbc")
    assert dbcmodel.model_of(back, "src") == m
    msg = back.messages[0]
    assert msg.senders == ["ECM"] and msg.get_signal_by_name("RPM").receivers == ["GW"]


def test_new_model_decodes():
    m = model(sig("T", 0, 8, offset=-40, unit="C", comment="koel", choices=[[0, "uit"]]))
    db = cantools.database.load_string(dbcmodel.render(m), database_format="dbc")
    assert db.decode_message(0x100, bytes([90, 0, 0, 0, 0, 0, 0, 0]))["T"] == 50


@pytest.mark.parametrize("m,word", [
    (model(sig("A", 0, 8), sig("B", 4, 8)), "dezelfde bits"),
    (model(sig("A", 60, 8)), "buiten het bericht"),
    (model(sig("A", 0, 8, factor=0)), "factor"),
    (model(sig("A", 0, 8, min=5, max=1)), "groter dan"),
    (model(sig("A", 0, 2, choices=[[9, "x"]])), "waardetabel"),
    (model(sig("A", 0, 8, mux=[1])), "keuzesignaal"),
    (model(sig("1A", 0, 8)), "naam"),
    (model(id=0x800), "ID past niet"),
])
def test_errors_in_words(m, word):
    errors, _ = dbcmodel.check(m)
    assert errors and word in errors[0]


def test_range_warning_and_broken_model():
    errors, warnings = dbcmodel.check(model(sig("A", 0, 4, min=0, max=100)))
    assert not errors and "buiten" in warnings[0]
    with pytest.raises(BadRequest):
        dbcmodel.check({"messages": [{"name": "x"}]})


def field(start, length, **kw):
    return {"start": start, "len": length, "order": "little", "signed": False, "kind": "waarde", "scale": 1.0, "offset": 0.0,
            "unit": "", "meaning_nl": None, "confidence": 0.8, "source": "dbc:x", "name": kw.pop("name"), **kw}


def test_export_writes_multiplexed_fields():
    msg = {"bus": 0, "id": 0x100, "x": False, "name": "M", "dlc": 8, "fields": [
        field(0, 4, name="SEL", kind="constant"),
        field(8, 8, name="A", mux=True, mux_ids=[1], mux_by=[0, 4, "little"]),
        field(8, 8, name="B", mux=True, mux_ids=[2, 3], mux_by=[0, 4, "little"])]}
    text = export.to_dbc([msg])
    db = cantools.database.load_string(text, database_format="dbc", strict=False)
    m = db.messages[0]
    assert m.get_signal_by_name("SEL").is_multiplexer
    assert m.get_signal_by_name("A").multiplexer_ids == [1] and m.get_signal_by_name("B").multiplexer_ids == [2, 3]
    assert m.decode(bytes([3, 9, 0, 0, 0, 0, 0, 0]))["B"] == 9


async def test_a_copy_of_a_file_with_overlaps_can_still_be_saved(tmp_path, monkeypatch):
    """Overlaps that were already in the copied file are warnings; a new one still blocks."""
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    from aiohttp.test_utils import TestClient, TestServer

    from autocan.server.app import SESSION_KEY, UI_TOKEN_KEY, make_app
    over = 'VERSION ""\nBU_:\nBO_ 256 M: 8 X\n SG_ A : 0|8@1+ (1,0) [0|0] "" X\n SG_ B : 4|8@1+ (1,0) [0|0] "" X\n'
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ui = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": f"http://127.0.0.1:{c.port}"}
        await c.server.app[SESSION_KEY].dbc.load_upload("over.dbc", over.encode())
        model = (await (await c.get("/api/v8/analyse/dbc?name=over")).json())["model"]
        res = await (await c.post("/api/v8/analyse/dbc/check", json={"model": model}, headers=ui)).json()
        assert res["errors"] == [] and res["warnings"] and res["text"]
        model["messages"][0]["signals"].append(sig("C", 0, 4))
        res = await (await c.post("/api/v8/analyse/dbc/check", json={"model": model}, headers=ui)).json()
        assert res["errors"] and res["text"] is None
