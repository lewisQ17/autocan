"""Boats: values of one frame, messages over several frames, recognised by themselves in live traffic."""
from autocan.analyse.talks import Talks, localized
from autocan.core.model import CanFrame
from autocan.v9.buses import n2k


def can(pgn, sa=1, prio=3):
    return prio << 26 | pgn << 8 | sa


def packets(pgn, data, seq=2, sa=1):
    parts = [bytes([seq << 5, len(data)]) + data[:6]] + [bytes([seq << 5 | i + 1]) + data[6 + i * 7:13 + i * 7] for i in range((len(data)) // 7)]
    return [(can(pgn, sa), p.ljust(8, b"\xff")) for p in parts if len(p) > 1]


RPM = bytes.fromhex("00401fffff7fffff")                          # 2000 rpm, no boost pressure, no trim
ENGINE = bytes.fromhex("00" "b004" "f40c" "8c7e" "7805" "6400" "a0860100" "ffff" "ffff" "ff" "0200" "0000" "32" "7f")
get = lambda found: {s["name"]: s["value"] for s in found[1]}    # noqa: E731


def test_values_and_what_is_not_there():
    assert get(n2k.decode(127488, RPM)) == {"Instance": "Single Engine or Dual Engine Port", "Speed": 2000.0}
    v = get(n2k.decode(127489, ENGINE))
    assert v["Oil pressure"] == 120.0 and round(v["Temperature"], 2) == 50.81 and v["Alternator Potential"] == 14.0
    assert v["Discrete Status 1"] == "Over Temperature" and v["Engine Load"] == 50 and "Coolant Pressure" not in v and "Engine Torque" not in v
    pos = {s["name"]: s["text"] for s in n2k.decode(129025, (518767104).to_bytes(4, "little") + (-10000000).to_bytes(4, "little", signed=True))[1]}
    assert pos == {"Latitude": "51,8767104 °", "Longitude": "-1 °"}
    time = {s["name"]: s["value"] for s in n2k.decode(126992, bytes.fromhex("0000") + (20000).to_bytes(2, "little") + (432000000).to_bytes(4, "little"))[1]}
    assert time["Date"] == "2024-10-04" and time["Time"] == "12:00:00"
    assert n2k.decode(1, b"") is None and n2k.decode(127489, b"\x00")[1][0]["name"] == "Instance", "a cut message gives what is there"


def test_repeated_parts_and_text():
    sats = bytes.fromhex("01ff02" "0a" "1027" "204e" "7411" "00000000" "f2" "0b" "1027" "204e" "7411" "00000000" "f2")
    v = get(n2k.decode(129540, sats))
    assert v["PRN 1"] == 10 and v["PRN 2"] == 11 and "PRN 3" not in v
    info = bytes.fromhex("3408" "0b27") + b"MODEL 7".ljust(32, b"\xff") + b"v1".ljust(32, b"\0") + b"A".ljust(32, b"@") + b"SN42".ljust(32) + b"\x01\x02"
    assert get(n2k.decode(126996, info))["Model ID"] == "MODEL 7"


def test_fast_packets_survive_a_mix_and_drop_what_is_incomplete():
    f = n2k.FastPackets()
    a, b = packets(127489, ENGINE), packets(127489, ENGINE, seq=3, sa=2)
    got = [f.feed((0, arb), d, 0.0) for pair in zip(a, b) for arb, d in pair]
    assert [g for g in got if g] == [ENGINE, ENGINE]
    assert all(f.feed((0, arb), d, 0.0) is None for arb, d in a[:1] + a[2:]), "a missing frame gives nothing"


def test_conversations_show_whole_messages_once_it_is_sure():
    talks = Talks()
    feed = [(can(127488), RPM), (can(127250), bytes(8)), (can(128267), bytes(8))] + packets(127489, ENGINE) + packets(127489, ENGINE, seq=4)
    for i, (arb, d) in enumerate(feed):
        talks.on_frame(CanFrame(arb_id=arb, data=d, ts=i * 0.01, extended=True))
    got = [localized(m) for m in talks.messages]
    assert len(got) == 1 and got[0]["service"] == "Engine Parameters, Dynamic" and "Oil pressure: 120 kPa" in got[0]["detail"]
    alone = Talks()
    for arb, d in packets(127489, ENGINE):
        alone.on_frame(CanFrame(arb_id=arb, data=d, ts=0.0, extended=True))
    assert not alone.messages, "one look-alike message is no boat"


async def test_a_boat_is_recognised_and_its_values_appear(rig, until):
    await rig.connect()
    for arb, d in [(can(127488), RPM), (can(127250), bytes(8)), (can(128267), bytes(8))] + packets(127489, ENGINE):
        rig.say(arb, d, ext=True)
    await until(lambda: rig.s.dbc.is_loaded("nmea2000"))
    rig.say(can(127488, 7), RPM, ext=True)
    for arb, d in packets(127489, ENGINE, seq=5):
        rig.say(arb, d, ext=True)

    def rows():
        found = {r["id"]: r for r in rig.s.agg.table() if r["x"]}
        return found if found.get(can(127488, 7), {}).get("signals") and found[can(127489)].get("signals") else None
    found = await until(rows)
    assert found[can(127488, 7)]["msg"] == "Engine Parameters, Rapid Update_SA07"
    assert {s["name"]: s["value"] for s in found[can(127489)]["signals"]}["Oil pressure"] == 120.0
    assert (await rig.get("live"))["boat"] is True
    await rig.post("/api/dbc/nmea2000", method="DELETE")
    rig.say(can(127488, 7), RPM, ext=True)
    assert not rig.s.dbc.is_loaded("nmea2000"), "who takes it off the list does not get it back"


async def test_a_graph_of_one_frame_values_uses_the_same_scale(tmp_path, monkeypatch):
    from autocan.session.dbcman import DbcManager
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    m = DbcManager()
    await m.load_bundled("nmea2000")
    speed = next(s for s in m.message(can(127488, 9, 6), True).signals if s.name == "Speed")
    assert (speed.start, speed.length, speed.scale, speed.unit) == (8, 16, 0.25, "rpm")
