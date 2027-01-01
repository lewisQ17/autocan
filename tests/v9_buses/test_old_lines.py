"""J1708/J1587 of old trucks and the SENT signal of a sensor."""
import random
import time

import pytest

from autocan.session.errors import BadRequest
from autocan.v9.buses import j1708, sent


def msg(*data):
    return bytes(data) + bytes([-sum(data) & 0xFF])


SPEED = msg(128, 84, 100, 190, 0x40, 0x1F, 110, 212)                 # 80.5 km/h, 2000 rpm, 100 °C
FAULTS = msg(128, 194, 5, 110, 0x20, 84, 0xE3, 7)                    # coolant FMI 0 active; speed FMI 3, no longer active, seen 7 times


def module(net):
    return net.status()["modules"][0]


def test_values_faults_and_split_messages():
    net = j1708.Network()
    for m in (SPEED, FAULTS, msg(136, 84, 0)):
        net.feed(m, 1.0)
    first = module(net)
    assert first["name_nl"] == "Motor" and {v["pid"]: v["value"] for v in first["values"]} == {84: 80.47, 190: 2000.0, 110: 100.0}
    assert [(f["id"], f["fmi"], f["active"], f["count"]) for f in first["faults"]] == [(110, 0, True, None), (84, 3, False, 7)]
    assert first["faults"][0]["fmi_nl"] == "waarde veel te hoog" and first["faults"][0]["label_nl"] == "Koelvloeistoftemperatuur"
    vin = b"1XKAD49X0BJ123456"
    net.feed(msg(128, 192, 16, 237, 0x01, 17, *vin[:13]), 2.0)
    net.feed(msg(128, 192, 6, 237, 0x11, *vin[13:]), 2.1)
    assert net.status()["vin"] == vin.decode()
    net.feed(b"\x80\x54\x10\x00", 3.0)
    assert net.status()["bad"] == 1, "a wrong check byte does not count"


def test_lengths_follow_the_number():
    assert j1708.parameters(bytes([255, 84, 1])) == [(340, b"\1")] and j1708.parameters(bytes([254, 1, 2, 3])) == [(254, b"\1\2\3")]
    for bad in ([190, 1], [194, 5, 1], [194]):
        with pytest.raises(ValueError):
            j1708.parameters(bytes(bad))


def test_a_stream_without_gaps_is_cut_in_the_right_places():
    stream = SPEED + FAULTS + msg(130, 84, 90) + SPEED[:4]
    frames, rest = j1708.split(stream)
    assert frames == [SPEED, FAULTS, msg(130, 84, 90)] and rest == SPEED[:4]
    assert j1708.split(b"\x11\x22" + SPEED, last=True) == ([SPEED], b""), "noise in front is skipped"


@pytest.mark.parametrize("text,checked", [
    ("80 54 64 BE 40 1F 6E D4 " + f"{SPEED[-1]:02X}\n", True), (f"(1690000000.123456) j1708 {SPEED.hex()}\n", True), (f"1.5,{SPEED.hex(',')}\n", True),
    (SPEED[:-1].hex() + "\n", False), (SPEED.hex(" ") + " ; speed\n", True)])
def test_log_files(text, checked):
    res = j1708.read_log(text.encode())
    assert res["checked"] is checked and res["count"] == 1 and res["modules"][0]["values"][0]["value"] == 80.47


def test_a_file_without_messages():
    with pytest.raises(BadRequest):
        j1708.read_log(b"hallo\n")


class Port:
    def __init__(self, parts):
        self.parts, self.closed = list(parts), False

    def read(self, n):
        time.sleep(0.005)
        if not self.parts:
            return b""
        got = self.parts.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    def close(self):
        self.closed = True


async def test_reading_a_port_only_reads(until):
    port = Port([SPEED[:3], SPEED[3:] + FAULTS, b"", b"\x99", b"", OSError("weg")])
    rd = j1708.Reader("x", lambda: port)
    rd.start()
    await until(lambda: rd.error)
    assert rd.net.count == 2 and port.closed and not hasattr(port, "write") and not rd.running


async def test_routes(rig):
    st = await rig.upload("j1708/file", "log.txt", SPEED.hex(" "))
    assert st["modules"][0]["values"][0]["label_nl"] == "Snelheid"
    await rig.post("j1708/start", {"port": "/etc/passwd"}, status=400)
    await rig.post("j1708/start", {"port": "x"}, human=False, status=403)
    assert (await rig.get("j1708"))["running"] is False


# ---- SENT --------------------------------------------------------------------------------------------------------------------------------
def signal(frames, tick=3e-6, pause=0, legacy=False, noise=0.0):
    """Falling edges of (status, six nibbles)."""
    rnd, at, out = random.Random(1), 0.001, [0.001]
    for status, data in frames:
        ticks = [56, 12 + status] + [12 + n for n in data] + [12 + sent.crc(list(data), legacy)]
        if pause:
            ticks.append(pause - sum(ticks))
        for n in ticks:
            at += n * tick * (1 + rnd.uniform(-noise, noise))
            out.append(at)
    return out


def as_csv(edges, sep=",", high="1", low="0", head="Time,Channel 0"):
    rows = [head, f"0.0{sep}{high}"]
    for e in edges:
        rows += [f"{e:.9f}{sep}{low}", f"{e + 15e-6:.9f}{sep}{high}"]
    text = "\n".join(rows)
    return (text.replace(".", ",") if sep == ";" else text).encode()


FRAMES = [(0, (i >> 8 & 15, i >> 4 & 15, i & 15, 5, 10, 0)) for i in range(0, 4096, 41)]


@pytest.mark.parametrize("kw", [{}, {"pause": 320}, {"legacy": True}, {"tick": 90e-6, "noise": 0.004}])
def test_sent_values_check_and_tick(kw):
    res = sent.decode(signal(FRAMES, **kw))
    assert [sent.channels(f["data"]) for f in res["frames"]] == [(i, 0x0A5) for i in range(0, 4096, 41)]
    assert res["bad"] == 0 and res["legacy"] is bool(kw.get("legacy")) and abs(res["tick_us"] / (kw.get("tick", 3e-6) * 1e6) - 1) < 0.02


def test_sent_in_the_middle_and_a_damaged_message():
    edges = signal(FRAMES)
    assert len(sent.decode(edges[4:])["frames"]) == len(FRAMES) - 1
    wrong = list(FRAMES)
    edges = signal(wrong)
    at = 9 * 10 + 3
    edges[at:] = [e + 3e-6 for e in edges[at:]]                          # one nibble one tick too long
    res = sent.decode(edges)
    assert res["bad"] == 1 and [f["ok"] for f in res["frames"]].count(False) == 1


def test_sent_slow_channel():
    value = [3, 0xA, 7]
    bits = [int(b) for n in value + [sent.crc(value)] for b in f"{n:04b}"]
    res = sent.decode(signal([((i == 0) << 3 | b << 2, (1, 2, 3, 4, 5, 6)) for i, b in enumerate(bits)] + [(8, (1, 2, 3, 4, 5, 6))]))
    assert [(s["id"], s["value"]) for s in res["slow"]] == [(3, 0xA7)]


async def test_sent_file_end_to_end(rig):
    for data in (as_csv(signal(FRAMES)), as_csv(signal(FRAMES), ";", "4,9", "0,2", "tijd;volt")):
        res = await rig.upload("sent", "druk.csv", data)
        assert res["count"] == len(FRAMES) and res["a"][1] == 41 and res["b"][0] == 0x0A5
    csv = await (await rig.c.get("/api/v9/buses/sent.csv")).text()
    assert csv.splitlines()[2].endswith(",0,0295A0,41,165,ok")
    for bad in (b"", b"a,b\n1,2\n", b"\n".join(b"%d,1" % i for i in range(50)), as_csv([i * 1e-5 for i in range(100)])):
        await rig.upload("sent", "x.csv", bad, status=400)
