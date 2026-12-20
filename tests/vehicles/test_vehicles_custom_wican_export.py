"""C1/E4: WiCAN-style expressions and profile import, init/header/reply id per module, export (Torque CSV + AutoCAN JSON),
and one request on the bus for several values that read the same answer. The profiles in these tests are invented for the test
(the format is described in docs/research/datasources.md section 5); no WiCAN data is bundled."""
import asyncio
import csv
import io
import json

import pytest

from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus
from autocan.vehicles.addressing import AddressError, resolve_text, with_reply
from autocan.vehicles.atinit import parse_at_init
from autocan.vehicles.commands import build_request, command_from_expression
from autocan.vehicles.custom_export import to_autocan_json, to_torque_csv
from autocan.vehicles.custom_pids import CustomPidStore, entry_to_command
from autocan.vehicles.expr import ExprError, compile_expr
from autocan.vehicles.importers import parse_import
from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore
from autocan.vehicles.poller import MfrPoller
from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle
from vehicles_fakes import FakeAdapter

ANSWER = bytes([0x62, 0xA1, 0xB2, 0x00, 0x80, 0x00])      # a service-22 answer, B0 = 0x62


def ev(text, answer=ANSWER):
    return compile_expr(text).evaluate(answer[3:], answer)


# ---- expressions -------------------------------------------------------------------------------------
def test_wican_style_byte_references():
    assert ev("B0-40") == 0x62 - 40
    assert ev("[B4:B5]/98") == pytest.approx(0x8000 / 98)
    assert ev("B4*256+B5") == 0x8000 and ev("[B4:B5]/512") == 64.0
    assert ev("(B0>>1)&1") == 1


def test_signed_bytes_and_ranges():
    assert ev("S4", bytes([0, 0, 0, 0, 0xFF])) == -1 and ev("S4", bytes([0, 0, 0, 0, 0x7F])) == 127
    assert ev("[S4:S5]", bytes([0, 0, 0, 0, 0xFF, 0xFE])) == -2 and ev("[S4:S5]", bytes([0, 0, 0, 0, 0x01, 0x00])) == 256
    assert ev("[S4:S5]/10", bytes([0, 0, 0, 0, 0x80, 0x00])) == -3276.8


def test_refused_forms_have_plain_reasons():
    for text, word in (("B0:3", "Bitkiezers"), ("[B0:S1]", "Meng"), ("B64", "onbekend"), ("S64", "onbekend"), ("[B1:B9]", "bytes"),
                       ("[220011]*2", "PID's")):
        with pytest.raises(ExprError) as e:
            compile_expr(text)
        assert word in str(e.value), (text, str(e.value))
    with pytest.raises(ExprError):
        ev("B9", ANSWER)                      # too short an answer is "onbekend", never a guess


# ---- init / header / reply id ----------------------------------------------------------------------------
def test_at_init_only_uses_header_and_reply_id_and_never_a_request():
    a = parse_at_init("ATSP6;ATST96;ATSH6B4;ATFCSH6B4;ATFCSD300000;ATFCSM1;ATCRA694;")
    assert (a.header, a.rax) == ("6B4", "694") and "ATSP6" in a.unused and "ATFCSM1" in a.unused
    assert parse_at_init("ATSHA12").header == "A12"
    assert parse_at_init("").header is None
    for bad in ("22F190", "ATSH7E0;2701", "2E0001", "AT", "ATSH7E0 ; hallo"):
        with pytest.raises(AddressError):
            parse_at_init(bad)


def test_reply_id_overrides_the_default_and_is_checked():
    assert with_reply(resolve_text("6B4"), "694").rx_id == 0x694
    assert with_reply(resolve_text("6B4"), "").rx_id == 0x6BC
    assert with_reply(resolve_text("DA10F1"), "18DAF110").rx_id == 0x18DAF110
    assert with_reply(resolve_text("7DF"), "7E8").functional is False
    for tx, rax in (("6B4", "12"), ("6B4", "800"), ("6B4", "XYZ"), ("DA10F1", "694")):
        with pytest.raises(AddressError):
            with_reply(resolve_text(tx), rax)


def mk(**kw):
    base = dict(header="6B4", command_id="22A1B2", expr_text="[B4:B5]/512", name="Test", unit="%", vmin=None, vmax=None, source="t")
    base.update(kw)
    return command_from_expression(**base)


def test_command_takes_header_and_reply_id_from_the_entry_or_its_init():
    c = mk(rax="694")
    assert c.address.tx_id == 0x6B4 and c.address.rx_id == 0x694 and c.key == "6B4.694.22A1B2"
    d = mk(header="", init="ATSH6B4;ATCRA694;ATSP6")
    assert d.key == c.key
    e = mk(header="7E0", init="ATSH6B4;ATCRA694")                         # what is typed in the header field wins over the init
    assert e.address.tx_id == 0x7E0
    assert build_request(c).rx_id == 0x694 and build_request(c).payload == bytes.fromhex("22A1B2")


def test_header_is_needed_for_22_but_mode_01_defaults_to_the_functional_address():
    with pytest.raises(AddressError):
        mk(header="")
    c = mk(header="", command_id="0105", expr_text="A-40")
    assert c.address.tx_id == 0x7DF and c.address.functional


def test_init_field_can_never_carry_a_request():
    with pytest.raises(AddressError):
        mk(init="2E0001FF")
    with pytest.raises(AddressError):
        mk(init="ATSH7E0;27 01")


# ---- WiCAN profile import ----------------------------------------------------------------------------------
PROFILE = {"car_model": "Test: Auto A", "init": "ATSP6;ATST96;ATSH79B;ATFCSH79B;ATFCSD300000;ATFCSM1;",
           "pids": [{"pid": "22A1B21", "pid_init": "ATSH6B4;ATFCSH6B4;ATCRA694;",
                     "parameters": {"LAADNIVEAU": "[B4:B5]/512", "TEMP": "B3-40", "SIGNED": "[S4:S5]/10"}},
                    {"pid": "22C0D01", "parameters": {"SPANNING": "[B4:B5]/16"}},        # no pid_init: the file's init (ATSH79B) counts
                    {"pid": "015B2", "parameters": {"ACCU": "B3/2.55"}}]}


def wican(obj=None, name="profiel.json"):
    return parse_import(name, json.dumps(obj or PROFILE).encode())


def test_wican_profile_becomes_values_with_header_reply_id_and_init():
    res = wican()
    assert res.format == "wican-profiel" and len(res.entries) == 5 and not res.skipped
    by = {e["name"]: e for e in res.entries}
    assert (by["LAADNIVEAU"]["header"], by["LAADNIVEAU"]["rax"], by["LAADNIVEAU"]["command"]) == ("6B4", "694", "22A1B2")
    assert by["LAADNIVEAU"]["init"].startswith("ATSH6B4") and by["LAADNIVEAU"]["expression"] == "[B4:B5]/512"
    assert by["SPANNING"]["header"] == "79B" and "rax" not in by["SPANNING"] and by["SPANNING"]["command"] == "22C0D0"
    assert by["ACCU"]["command"] == "015B" and by["ACCU"]["header"] == "79B"            # the file's init applies to every pid without its own
    assert all(e["confidence"] == "unverified" and e["source"].startswith("wican-profiel:Test: Auto A") for e in res.entries)
    assert all(entry_to_command(e) for e in res.entries)
    joined = " ".join(res.notes)
    assert "B0" in joined and "niet vast" in joined and "ATSP6" in joined and "laatste cijfer" in joined


def test_wican_values_of_one_pid_share_one_request(tmp_path):
    store = CustomPidStore(tmp_path / "c.json")
    added, skipped = store.add_many(wican().entries)
    assert len(added) == 5 and not skipped
    f = facts_from_vehicle({"vin": None, "vin_info": {}, "ecus": []}, {})
    prof = ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p"), store.commands).resolve(f)
    mine = [c for c in prof.commands if c.key == "6B4.694.22A1B2"]
    assert len(mine) == 1 and [s.name for s in mine[0].signals] == ["LAADNIVEAU", "TEMP", "SIGNED"]
    assert len({s.id for s in mine[0].signals}) == 3
    assert sum(1 for c in prof.commands if c.layer == "import") == 3        # three requests for five values


async def test_one_request_on_the_bus_gives_every_value(tmp_path):
    store = CustomPidStore(tmp_path / "c.json")
    store.add_many(wican().entries)
    f = facts_from_vehicle({"vin": None, "vin_info": {}, "ecus": []}, {})
    prof = ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p"), store.commands).resolve(f)
    cmd = next(c for c in prof.commands if c.key == "6B4.694.22A1B2")
    ad = FakeAdapter({(0x6B4, bytes.fromhex("22A1B2")): bytes.fromhex("62A1B2") + bytes([0x70, 0x80, 0x00])})
    bus = SignalBus()
    p = MfrPoller(lambda: ad, bus, pace=0.0, request_timeout=0.05)
    await p.start([cmd])
    for _ in range(200):
        if all(bus.get(s.key) is not None for s in cmd.signals):
            break
        await asyncio.sleep(0.01)
    await p.stop()
    assert all(bus.get(s.key) is not None for s in cmd.signals)
    assert len(ad.sent) >= 1 and all(r.payload == bytes.fromhex("22A1B2") for r in ad.sent)
    first_cycle = [r for r in ad.sent][:1]
    assert len(first_cycle) == 1                                               # one frame asked, three readings published
    assert bus.get(cmd.signals[0].key).value == pytest.approx(0x8000 / 512)   # B4:B5 = 0x80 0x00 (data A,B = 0x70 0x80, so B4..B5 = 0x80, 0x00)


def test_wican_refuses_what_it_cannot_use_with_plain_reasons():
    bad = {"car_model": "Test", "init": "ATSP6;",
           "pids": [{"pid": "2E0001", "pid_init": "ATSH7E0", "parameters": {"SCHRIJF": "A"}},               # a write: refused
                    {"pid": "22A1B21", "pid_init": "ATSH7E0;22F190", "parameters": {"BOOS": "A"}},            # a request in the init
                    {"pid": "22A1B21", "pid_init": "ATSH7E0", "parameters": {"LOOKUP": "LOOKUP(A)", "BIT": "B0:3", "OK": "B3-40"}},
                    {"pid": "ZZZ", "parameters": {"RAAR": "A"}},
                    {"pid": "22A1B21", "parameters": {"ZONDERHEADER": "A"}},                              # mode 22 without an address
                    {"pid": "22A1B21"}],
           "filters": [{"frame_id": "0x284", "parameters": {"SPEED": "[B4:B5]/98"}}]}
    res = wican(bad)
    assert [e["name"] for e in res.entries] == ["OK"]
    reasons = {s["name"]: s["reason"] for s in res.skipped}
    assert "01, 21 en 22" in reasons["SCHRIJF"] and "AT-instelling" in reasons["BOOS"] and "lookup" in reasons["LOOKUP"].lower()
    assert "Bitkiezers" in reasons["BIT"] and "hexadecimale" in reasons["RAAR"] and "header" in reasons["ZONDERHEADER"].lower()
    assert any("passieve" in s["reason"] for s in res.skipped) and any("geen parameters" in s["reason"] for s in res.skipped)


def test_wican_plain_messages_for_unreadable_files():
    with pytest.raises(BadRequest, match="ongeldig"):
        parse_import("x.json", b'{"pids": [')
    with pytest.raises(BadRequest, match="herkent de vorm niet"):
        parse_import("x.json", b'{"pids": [{"naam": "x"}]}')
    with pytest.raises(BadRequest, match="geen bekend formaat"):
        parse_import("x.json", b'{"hallo": 1}')
    with pytest.raises(BadRequest, match="init"):
        wican({"init": "22F190", "pids": [{"pid": "22A1B21", "parameters": {"A": "A"}}]})


def test_wican_without_any_usable_value_reports_every_reason():
    res = wican({"pids": [{"pid": "22A1B21", "pid_init": "ATSH7E0", "parameters": {"X": "LOOKUP(A)", "Y": "{A:7}"}}]})
    assert not res.entries and len(res.skipped) == 2 and not any("B0" in n for n in res.notes)   # no index warning when nothing was imported


# ---- export ---------------------------------------------------------------------------------------------------
ENTRIES = [
    {"id": "atf", "name": "ATF temp", "header": "7E1", "command": "2204FE", "expression": "A-40", "unit": "°C", "min": -40, "max": 215,
     "source": "eigen", "confidence": "unverified", "added": "2026-11-09"},
    {"id": "soc", "name": "SOC", "header": "6B4", "rax": "694", "init": "ATSH6B4;ATCRA694;", "command": "22A1B2",
     "expression": "[B4:B5]/512", "unit": "%", "source": "wican-profiel:Test", "confidence": "unverified"},
    {"id": "kt", "name": "Koelwater", "command": "0105", "expression": "A-40", "unit": "°C"},
    {"id": "obdb1", "name": "Uit OBDb", "obdb": {"hdr": "7E1", "rax": "7E9", "cmd": {"22": "04FE"}, "fmt": {"len": 8, "unit": "scalar"}, "path": ""}},
]


def test_autocan_json_export_round_trips_losing_nothing():
    text = to_autocan_json(ENTRIES)
    data = json.loads(text)
    assert data["format"] == "autocan-custom-pids" and len(data["pids"]) == 4 and all("id" not in p and "added" not in p for p in data["pids"])
    res = parse_import("export.json", text.encode())
    assert res.format == "autocan-eigen-waarden" and len(res.entries) == 4 and not res.skipped
    soc = next(e for e in res.entries if e["name"] == "SOC")
    assert (soc["header"], soc["rax"], soc["init"], soc["expression"]) == ("6B4", "694", "ATSH6B4;ATCRA694;", "[B4:B5]/512")
    assert [entry_to_command(e).key for e in res.entries] == [entry_to_command(e).key for e in ENTRIES]


def test_torque_export_has_the_torque_columns_and_names_what_it_leaves_out():
    text, skipped = to_torque_csv(ENTRIES)
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["Name", "ShortName", "ModeAndPID", "Equation", "Min Value", "Max Value", "Units", "Header"]
    assert rows[1] == ["ATF temp", "ATF temp", "2204FE", "A-40", "-40", "215", "°C", "7E1"]
    assert rows[2][2:4] == ["0105", "A-40"] and rows[2][7] == ""                      # 7DF is Torque's "no header"
    assert [s["name"] for s in skipped] == ["SOC", "Uit OBDb"]
    assert "Torque" in skipped[0]["reason"] and "OBDb" in skipped[1]["reason"]
    again = parse_import("torque.csv", text.encode())
    assert again.format == "torque-csv" and len(again.entries) == 2 and not again.skipped
    assert again.entries[0]["expression"] == "A-40" and again.entries[0]["header"] == "7E1"


def test_a_name_that_looks_like_a_spreadsheet_formula_is_defused_in_the_csv():
    text, _ = to_torque_csv([{"id": "x", "name": "=1+1", "header": "7E0", "command": "220001", "expression": "A"}])
    assert list(csv.reader(io.StringIO(text)))[1][0] == "'=1+1"


def test_torque_export_leaves_out_byte_index_formulas_like_b0():
    """`B0` is a byte index (AutoCAN / WiCAN), not Torque's letter B followed by a zero: it must not be written as a Torque formula."""
    ok = {"id": "a", "name": "Goed", "header": "7E0", "command": "220001", "expression": "A*256+B"}
    bad = [{"id": f"b{i}", "name": f"Index {i}", "header": "7E0", "command": "220001", "expression": e} for i, e in enumerate(("B0", "B1*2", "(S0+1)/2"))]
    text, skipped = to_torque_csv([ok, *bad])
    assert len(skipped) == 3 and all("Torque" in s["reason"] for s in skipped)
    assert "Goed" in text and "Index" not in text
