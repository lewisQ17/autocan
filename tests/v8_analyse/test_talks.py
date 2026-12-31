"""Passive ISO-TP reassembly and request/answer pairing."""
from autocan.analyse.talks import Talks


def feed(talks, frames, extended=False):
    for i, (ident, data) in enumerate(frames):
        talks.feed(0, ident, extended, bytes.fromhex(data), i * 0.01)
    return list(talks.messages)


def test_normal_11_bit_multi_frame_and_pairing():
    got = feed(Talks(), [(0x7E0, "0322F19000000000"), (0x7E8, "101462F190314C30"), (0x7E0, "3000000000000000"),
                         (0x7E8, "2142334334354636"), (0x7E8, "2237383930313233")])
    q, a = got
    assert q["dir"] == "req" and q["service"] == "Gegevens lezen (DID)" and q["detail"].startswith("0xF190")
    assert a["len"] == 20 and a["reply_to"] == q["seq"] and a["ms"] == 10.0
    assert bytes.fromhex(a["data"])[3:6] == b"1L0"


def test_negative_response_and_pending():
    q, wait, a = feed(Talks(), [(0x7E0, "0210030000000000"), (0x7E8, "037F107800000000"), (0x7E8, "065003003201F400")])
    assert wait["dir"] == "neg" and "0x78" in wait["detail"] and a["reply_to"] == q["seq"]


def test_functional_obd_with_two_answers_and_29_bit():
    got = feed(Talks(), [(0x7DF, "02010C0000000000"), (0x7E8, "04410C1AF8000000"), (0x7E9, "04410C1AF8000000")])
    assert [m["reply_to"] for m in got] == [None, 1, 1] and got[0]["service"] == "Actuele waarden (OBD)"
    got = feed(Talks(), [(0x18DA10F1, "023E00"), (0x18DAF110, "027E00")], extended=True)
    assert got[1]["reply_to"] == got[0]["seq"]


def test_extended_and_mixed_addressing():
    q, a = feed(Talks(), [(0x6F1, "120322F190000000"), (0x612, "F10562F1904142")])
    assert q["addr"] == 0x12 and q["sid"] == 0x22 and a["addr"] == 0xF1 and a["reply_to"] == q["seq"]
    q, a = feed(Talks(), [(0x18CE10F1, "AA023E00"), (0x18CEF110, "AA027E00")], extended=True)
    assert q["addr"] == 0xAA and a["reply_to"] == q["seq"]


def test_wrong_sequence_and_broadcast_are_not_messages():
    talks = Talks()
    assert feed(talks, [(0x7E8, "101462F190314C30"), (0x7E8, "2342334334354636")]) == [] and talks.errors == 1
    assert feed(Talks(), [(0x640, "05A1B2C3D4E5F600")]) == [], "an unknown service id outside the diagnosis range"
    marked = Talks(extra={0x500})
    marked.feed(0, 0x500, False, bytes.fromhex("021003"), 0)
    assert len(marked.messages) == 1


def test_can_fd_single_frame():
    talks = Talks()
    talks.feed(0, 0x7E8, False, bytes([0, 12, 0x62, 0xF1, 0x90]) + bytes(9) + bytes(2), 0)
    assert talks.messages[0]["len"] == 12
