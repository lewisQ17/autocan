"""Relative compression on made traces of a starter motor: current, voltage, sound and engine speed; files and refusals."""
import io
import math
import random
import struct
import wave

import pytest

from autocan.session.errors import BadRequest
from autocan.v9.health import crank


def measure(*a):
    return crank.tell(crank.analyse(*a))


def trace(kind="stroom", n=4, weak=None, size=1.0, hz=1000.0, seconds=6.0, rpm=240.0, order=None, noise=0.03, starts=True, seed=5):
    """(t, v, mark of cylinder 1, firing order). Quiet, inrush, steady cranking, and at the end the engine that fires up."""
    order = order or [int(x) for x in crank.ORDERS[n].split("-")]
    rnd = random.Random(seed)
    beat = 120 / rpm / n
    t, v, m = [], [], []
    for i in range(int((seconds + 2) * hz)):
        now = i / hz
        x, mark = 0.0, 0.0
        if 1 <= now < 1 + seconds:
            p = (now - 1) / beat
            k, frac = int(p), p % 1
            amp = size if order[k % n] == weak else 1.0
            x = 90 + 500 * math.exp(-(now - 1) * 8) + 60 * amp * math.sin(math.pi * frac) ** 2 + 4 * math.sin(2 * math.pi * 11.3 * p)
            mark = 5.0 if order[k % n] == 1 and 0.48 < frac < 0.58 else 0.0
        elif starts and now >= 1 + seconds:
            x = 5 + 10 * math.sin(now * 150)
        x += rnd.gauss(0, noise * 60)
        v.append({"stroom": x, "spanning": 12.6 - x * 0.008, "toerental": 0 if x < 30 else 300 - 0.4 * x, "geluid": x * 20}[kind])
        t.append(now)
        m.append(mark)
    return t, v, m


@pytest.mark.parametrize("kind", ["stroom", "spanning", "geluid"])
@pytest.mark.parametrize("n", [3, 4, 6])
def test_even_and_uneven(kind, n):
    t, v, _ = trace(kind, n)
    good = measure(t, v, kind, n)
    assert good["verdict"] == "goed" and abs(good["rpm"] - 240) < 12 and len(good["cylinders"]) == n
    t, v, m = trace(kind, n, weak=2, size=0.55)
    res = measure(t, v, kind, n, m, crank.ORDERS[n])
    low = min(res["cylinders"], key=lambda r: r["percent"])
    assert res["verdict"] == "slecht" and low["cylinder"] == 2 and 45 < low["percent"] < 66 and "Cilinder 2 haalt" in res["text"]


def test_a_slightly_low_cylinder_is_a_warning():
    t, v, m = trace(weak=3, size=0.80)
    res = measure(t, v, "stroom", 4, m, "1-3-4-2")
    assert res["verdict"] == "let op" and min(res["cylinders"], key=lambda r: r["percent"])["cylinder"] == 3


def test_without_a_mark_only_the_place_in_the_order_is_known():
    t, v, _ = trace(weak=2, size=0.55)
    res = measure(t, v, "stroom", 4)
    assert all(r["cylinder"] is None for r in res["cylinders"]) and "slag in de volgorde" in res["text"] and "tweede signaal" in res["missing"][0]
    t, v, m = trace(weak=2, size=0.55)
    twice = [5.0 if a else 0.0 for a in m]
    half = int(0.25 * 1000)                                     # a coil that also fires one turn later
    twice = [max(a, twice[i - half]) if i >= half else a for i, a in enumerate(twice)]
    res = measure(t, v, "stroom", 4, twice, "1-3-4-2")
    assert res["cylinders"][0]["cylinder"] is None and "twee cilinders tegelijk" in res["missing"][0]


def test_fast_engine_speed_from_can_works_and_obd_speed_is_refused():
    t, v, _ = trace("toerental", hz=100, weak=2, size=0.5)
    res = measure(t, v, "toerental", 4)
    assert res["verdict"] in ("let op", "slecht") and res["rate"] == 100
    assert measure(*trace("toerental", hz=100)[:2], "toerental", 4)["verdict"] == "goed"
    t, v, _ = trace("toerental", hz=8)
    with pytest.raises(BadRequest, match=r"8,0 waarden per seconde.*minstens 67.*Gewone OBD-waarden zijn daar te traag"):
        measure(t, v, "toerental", 4)
    t, v, _ = trace("toerental", hz=100)
    held = [v[i - i % 12] for i in range(len(v))]                # many messages, a new number eight times per second
    with pytest.raises(BadRequest):
        measure(t, held, "toerental", 4)


def test_nothing_to_find_is_said():
    t = [i / 1000 for i in range(8000)]
    rnd = random.Random(1)
    with pytest.raises(BadRequest, match="Geen startpoging gevonden"):
        measure(t, [rnd.gauss(0, 1) for _ in t], "stroom", 4)
    with pytest.raises(BadRequest):
        measure(t, [5.0] * len(t), "stroom", 4)
    t, v, _ = trace(seconds=1.2)
    with pytest.raises(BadRequest):
        measure(t, v, "stroom", 4)
    t, v, _ = trace()
    for kind, n in (("volt", 4), ("stroom", 7)):
        with pytest.raises(BadRequest):
            measure(t, v, kind, n)


def wav(cols, rate, width=2):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(len(cols))
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(x)) for row in zip(*cols) for x in row))
    return b.getvalue()


def test_sound_card_file_with_a_second_channel():
    t, v, m = trace("geluid", hz=8000, weak=2, size=0.55, noise=0.01)
    data = wav([[x - 2400 for x in v], [a * 2000 for a in m]], 8000)
    t, v, m = crank.read_file("start.wav", data)
    res = measure(t, v, "geluid", 4, m, "1-3-4-2")
    assert res["verdict"] == "slecht" and min(res["cylinders"], key=lambda r: r["percent"])["cylinder"] == 2
    for bad in (b"RIFF1234WAVEfmt ", data[:30], b"RIFF"):
        with pytest.raises(BadRequest):
            crank.read_file("x.wav", bad)


def test_scope_table_with_units_and_decimal_comma():
    t, v, m = trace(weak=2, size=0.55)
    text = "Tijd (ms);Stroom (A);Bobine 1\n" + "\n".join(f"{a * 1000:.3f};{b:.3f};{c:.1f}".replace(".", ",") for a, b, c in zip(t, v, m))
    t2, v2, m2 = crank.read_file("scoop.csv", text.encode())
    assert abs(t2[1000] - 1.0) < 1e-6 and m2 and measure(t2, v2, "stroom", 4, m2)["verdict"] == "slecht"
    for bad in (b"", b"a,b\n1,2\n", b"\x00\xff" * 500, b"2,1\n1,1\n" * 30):
        with pytest.raises(BadRequest):
            crank.read_file("x.csv", bad)


def test_wrong_firing_order_is_refused():
    t, v, m = trace()
    with pytest.raises(BadRequest, match="ontstekingsvolgorde"):
        measure(t, v, "stroom", 4, m, "1-3-4")


def test_no_cylinder_is_named_from_an_assumed_firing_order():
    """A 2.9 V6 fires 1-6-3-4-2-5: with the usual order of other six cylinders the wrong one would be named."""
    t, v, mark = trace(n=6, weak=4, size=0.7, rpm=250.0, order=[1, 6, 3, 4, 2, 5])
    bare = crank.tell(crank.analyse(t, v, "stroom", 6, mark, None))
    assert all(r["cylinder"] is None for r in bare["cylinders"]) and "ontstekingsvolgorde" in bare["missing"][0]
    full = crank.analyse(t, v, "stroom", 6, mark, "1-6-3-4-2-5")
    assert min(full["cylinders"], key=lambda r: r["percent"])["cylinder"] == 4
