"""Trucks: a DBC that decodes whoever sends, conversations, identification, freeze frames and the address claim."""
from autocan.analyse.talks import Talks, localized
from autocan.core.model import CanFrame
from autocan.obdx import j1939 as j
from autocan.session.dbcman import DbcManager
from autocan.sim import j1939_truck

DBC = '''VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 2364540158 EEC1: 8 ECU
 SG_ EngineSpeed : 24|16@1+ (0.125,0) [0|8031.875] "rpm" ECU
 SG_ Mode : 0|4@1+ (1,0) [0|15] "" ECU
BO_ 2566842622 LANG: 20 ECU
 SG_ Level : 0|8@1+ (1,0) [0|255] "%" ECU
BA_DEF_ BO_  "VFrameFormat" ENUM  "StandardCAN","ExtendedCAN","reserved","J1939PG";
BA_DEF_ "ProtocolType" STRING ;
BA_DEF_DEF_ "VFrameFormat" "J1939PG";
BA_DEF_DEF_ "ProtocolType" "";
BA_ "ProtocolType" "J1939";
'''


async def manager(tmp_path, monkeypatch, text=DBC):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    m = DbcManager()
    await m.load_upload("truck.dbc", text.encode())
    return m


async def test_a_message_of_another_sender_or_priority_is_decoded(tmp_path, monkeypatch):
    m = await manager(tmp_path, monkeypatch)
    data = bytes.fromhex("f0ffff401fffffff")                       # 1000 rpm
    name, sigs = m.decode(0x18F00421, True, data)                  # the file says priority 3 from FE
    speed = {s["name"]: s for s in sigs}["EngineSpeed"]
    assert name == "EEC1_SA21" and speed["value"] == 1000.0 and speed["text"] == "1000 rpm"
    assert m.message_name(0x0CF004FE, True) == "EEC1" and m.decode(0x0CF004FE, True, data)[0] == "EEC1"
    assert m.message(0x18F00421, True).name == "EEC1", "graphs and recordings find the signal too"
    assert m.decode(0x18F00521, True, data) is None and m.decode(0x421, False, data) is None


async def test_a_value_that_is_not_there_is_not_a_number(tmp_path, monkeypatch):
    m = await manager(tmp_path, monkeypatch)
    for raw, text in (("ffff", "niet beschikbaar"), ("00fe", "fout")):
        speed = {s["name"]: s for s in m.decode(0x0CF004FE, True, bytes.fromhex("f0ffff" + raw + "ffffff"))[1]}["EngineSpeed"]
        assert speed["value"] is None and speed["text"] == text
    assert m.has_gaps(0x18F00421, True) and not m.has_gaps(0x18F00521, True) and not m.has_gaps(0x421, False)


async def test_an_ordinary_file_matches_exactly_until_the_user_says_so(tmp_path, monkeypatch):
    plain = "\n".join(x for x in DBC.splitlines() if not x.startswith("BA_"))
    m = await manager(tmp_path, monkeypatch, plain)
    assert m.loaded()[-1]["j1939"] is False and m.decode(0x18F00421, True, bytes(8)) is None
    await m.set_option("truck", j1939=True)
    assert m.decode(0x18F00421, True, bytes(8))[0] == "EEC1_SA21"
    again = DbcManager()
    await again.restore()
    assert again.decode(0x18F00421, True, bytes(8))[0] == "EEC1_SA21", "the choice survives a restart"


def frames(pgn, data, sa=0, da=j.GLOBAL):
    """A BAM transfer as single frames."""
    n = (len(data) + 6) // 7
    yield j.make_id(j.PGN_TP_CM, sa, da, 7), bytes([j.CM_BAM, len(data) & 255, len(data) >> 8, n, 255]) + pgn.to_bytes(3, "little")
    for i in range(n):
        yield j.make_id(j.PGN_TP_DT, sa, da, 7), (bytes([i + 1]) + data[i * 7:i * 7 + 7]).ljust(8, b"\xff")


def heard(items, talks=None):
    talks = talks or Talks()
    for i, (arb, data) in enumerate(items):
        talks.on_frame(CanFrame(arb_id=arb, data=data, ts=i * 0.01, extended=True))
    return [localized(m) for m in talks.messages]


def test_conversations_put_trucks_together_and_pair_question_and_answer():
    vin = b"1XKAD49X0BJ123456*"
    got = heard([(j.make_id(j.PGN_REQUEST, 0xF9), j.PGN_VIN.to_bytes(3, "little"))] + list(frames(j.PGN_VIN, vin)))
    assert [m["dir"] for m in got] == ["req", "res"] and got[1]["reply_to"] == got[0]["seq"]
    assert got[0]["service"] == "Chassisnummer" and got[0]["detail"] == "van F9 aan iedereen"
    assert got[1]["detail"].endswith("1XKAD49X0BJ123456") and got[1]["len"] == 18


def test_a_fault_list_that_repeats_is_shown_once_until_it_changes():
    dm1 = bytes.fromhex("04ff6e000003")
    other = bytes.fromhex("04ff64000103")
    one = (j.make_id(j.PGN_DM1, 0), dm1.ljust(8, b"\xff"))
    got = heard([one, one, one, (one[0], other.ljust(8, b"\xff"))])
    assert [m["detail"] for m in got] == ["van 00 aan iedereen. SPN 110 FMI 0", "van 00 aan iedereen. SPN 100 FMI 1"]


async def test_a_long_message_uses_the_users_own_file(tmp_path, monkeypatch):
    _in_use = await manager(tmp_path, monkeypatch)
    got = heard(frames(0xFEE8, bytes([42]) + bytes(19), sa=3))
    assert got and "LANG" in got[0]["service"] and "Level: 42 %" in got[0]["detail"]


def test_ordinary_29_bit_traffic_of_a_car_is_no_truck():
    got = heard([(0x17F00010, bytes(8)), (0x1B000010, bytes(8)), (0x12DD5462, bytes(8)), (0x18EB0300, bytes(8))])
    assert got == []


def test_freeze_frames_and_readiness():
    rec = bytes.fromhex("6e000003" + "00" + "32" + "401f" + "50" + "7d" + "0050" + "aabb")
    frozen = j.decode_dm4(bytes([len(rec)]) + rec)
    assert frozen[0]["dtc"]["spn"] == 110 and frozen[0]["rest"] == "AA BB"
    assert {v["spn"]: v["value"] for v in frozen[0]["values"]} == {102: 100, 190: 1000.0, 92: 80, 110: 85, 84: 80.0}
    assert j.decode_dm4(b"\x00") == [] and j.decode_dm4(b"\x0c\x01\x02") == []
    tests = j.decode_dm5(bytes([2, 1, 0x14, 0x17, 0x01, 0x04, 0x01, 0x00]))
    assert tests["active"] == 2 and tests["obd"] and {t["label_nl"]: t["done"] for t in tests["tests"]} == {
        "Overslagen": False, "Brandstofsysteem": True, "Onderdelen": True, "Katalysator": False, "Roetfilter": True}
    assert j.decode_dm5(bytes([0, 0, 5, 7, 1, 0, 0, 0]))["tests"] == [], "a machine without on-board tests"


def test_failure_mode_and_part_in_words():
    fault = j.decode_dm(bytes.fromhex("04ff6e000003"))["dtcs"][0]
    assert fault["fmi_nl"] == "waarde veel te hoog" and fault["label_nl"] == "Koelvloeistoftemperatuur"
    assert j.spn_name(103) == "Toerental turbo" and j.spn_name(520192) is None


class Answering(j1939_truck.Truck):
    """The simulated truck that also knows who it is."""

    def receive(self, f):
        super().receive(f)
        _, pgn, sa, da = j.split_id(f.arb_id)
        if pgn == j.PGN_CLAIM:
            self.sent.append(f)
            if self.rival and sa == j.TOOL_ADDRESS:
                self.car.transmit(CanFrame(arb_id=j.make_id(j.PGN_CLAIM, sa), data=bytes(7) + b"\0", extended=True))
        if pgn != j.PGN_REQUEST:
            return
        self.sent.append(f)
        said = {j.PGN_VIN: b"1XKAD49X0BJ123456*", j.PGN_COMPONENT: b"MERK*D13*12345*7*", j.PGN_SOFTWARE: b"\x02V1.2*CAL-9*",
                j.PGN_ECU: b"PN1*SN2**ENGINE*MAKER*", j.PGN_DM4: bytes.fromhex("0c6e00000300" + "32401f507d0050"),
                j.PGN_DM5: bytes([1, 1, 0x14, 0x17, 1, 0, 1, 0])}.get(int.from_bytes(f.data[:3], "little"))
        if said and len(said) > 8:
            self._announce(int.from_bytes(f.data[:3], "little"), said, j.CM_BAM)
            self._packets(said)
        elif said:
            self._tx(int.from_bytes(f.data[:3], "little"), said)


async def trucking(rig, rival=False):
    await rig.connect(j1939=True)
    truck = rig.car.truck
    truck.__class__, truck.rival = Answering, rival
    rig.s.settings.update({"allow_send": True})
    return truck


async def test_identification_freeze_frames_and_tests_end_to_end(rig, until):
    truck = await trucking(rig)
    await rig.post("j1939/ask", {"what": "ident"}, human=False, status=403)
    await rig.post("j1939/ask", {"what": "x"}, status=400)
    await rig.post("j1939/ask", {"what": "ident"})
    await rig.post("j1939/ask", {"what": "frozen"})

    async def done():
        st = await rig.get("/api/v8/obdx/j1939")
        return st if st["vin"] and st["ident"] and len(st["ident"][0]["rows"]) == 10 and st["frozen"] and st["tests"] else None
    st = await until(done)
    rows = {(r["label_nl"], r["value"]) for r in st["ident"][0]["rows"]}
    assert st["vin"] == "1XKAD49X0BJ123456" and {("Merk", "MERK"), ("Software", "CAL-9"), ("Soort", "ENGINE")} <= rows
    assert st["frozen"][0]["records"][0]["values"][1]["value"] == 1000.0 and st["tests"][0]["tests"][0]["done"] is False
    claims = [f for f in truck.sent if j.split_id(f.arb_id)[1] == j.PGN_CLAIM]
    assert truck.sent[0] is claims[0] and len(claims) == 1, "the address comes first, and only once per connection"


async def test_gives_way_when_somebody_has_the_better_right(rig):
    truck = await trucking(rig, rival=True)
    await rig.post("j1939/ask", {"what": "ident"})
    claims = [j.split_id(f.arb_id)[2] for f in truck.sent if j.split_id(f.arb_id)[1] == j.PGN_CLAIM]
    asked = {j.split_id(f.arb_id)[2] for f in truck.sent if j.split_id(f.arb_id)[1] == j.PGN_REQUEST}
    assert claims == [j.TOOL_ADDRESS, j.SECOND_ADDRESS] and asked == {j.SECOND_ADDRESS}


async def test_nothing_is_asked_when_sending_is_off(rig):
    await rig.connect(j1939=True)
    await rig.post("j1939/ask", {"what": "ident"}, status=403)
