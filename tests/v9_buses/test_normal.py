"""Learning what is normal and seeing what is different: every kind of difference, and nothing on the same traffic."""
import json

from autocan.can import baseline

KEY, FAST, SLOW = (0, 0x100, False), (0, 0x200, False), (0, 0x300, False)


def traffic(n=400, period=0.01, start=0.0):
    """100: a counter in the low half of byte 1 and a changing byte; 200: a value; 300: once per second, constant."""
    a = [(start + i * period, bytes([0x40, i % 16, i * 7 % 256])) for i in range(n)]
    b = [(start + i * period * 2, bytes([0x01, i % 200])) for i in range(n // 2)]
    c = [(start + i * 0.1, bytes([0xAA] * 8)) for i in range(60)]
    return {KEY: a, FAST: b, SLOW: c}


def found(now, normal=None, seconds=4.0):
    rows = normal or baseline.learn(traffic().items())
    return [(f["kind"], f["id"]) for f in baseline.compare(json.loads(json.dumps(rows)), now.items(), seconds)["findings"]]


def test_the_same_traffic_is_clean():
    assert found(traffic(start=50.0)) == [] and found({k: v[37:300] for k, v in traffic().items()}) == []


def test_every_kind_of_difference():
    t = traffic()
    t[(0, 0x555, False)] = [(0.1, b"\1")]
    assert found(t) == [("new", 0x555)]
    t = traffic()
    t[KEY] = [(ts, d + b"\0") for ts, d in t[KEY]]
    assert ("length", 0x100) in found(t)
    t = traffic()
    t[FAST] = sorted(t[FAST] + [(ts + 0.004, bytes([0x01, 250])) for ts, _d in t[FAST]])          # somebody talks along
    assert ("double", 0x200) in found(t) and ("new", 0x200) not in found(t)
    t = traffic()
    t[KEY] = [(ts, bytes([d[0], (i // 2) % 16, d[2]])) for i, (ts, d) in enumerate(t[KEY])]
    assert ("counter", 0x100) in found(t)
    t = traffic(period=0.03)
    assert set(found(t)) == {("slow", 0x100), ("slow", 0x200)}
    t = traffic()
    t[SLOW] = [(ts, bytes([0xAB] * 8)) for ts, _d in t[SLOW]]
    assert found(t) == [("bits", 0x300)]
    del t[SLOW]
    assert found(t) == [("gone", 0x300)] and found(t, seconds=1.0) == [], "too short to say it is gone"


def test_this_is_normal_too():
    other = traffic()
    other[SLOW] = [(ts, bytes([0xAB] * 8)) for ts, _d in other[SLOW]]
    other[(0, 0x555, False)] = [(i * 0.1, b"\1") for i in range(30)]
    rows = baseline.merge(baseline.learn(traffic().items()), baseline.learn(other.items()))
    assert found(other, rows) == [] and found(traffic(), rows) == [("gone", 0x555)]
    other[SLOW] = [(ts, bytes([0xAF] * 8)) for ts, _d in other[SLOW]]
    assert found(other, rows) == [("bits", 0x300)], "only the bit that differed is free now"


def lines(t, extra=()):
    rows = [(ts, k[1], d) for k, frames in t.items() for ts, d in frames] + list(extra)
    return "time,id,data\n" + "\n".join(f"{ts:.4f},{i:X},{d.hex()}" for ts, i, d in sorted(rows)) + "\n"


async def recording(rig, name, text):
    return (await rig.upload("/api/v8/analyse/import", name, text))["name"]


async def finished(rig):
    st = await rig.get("normal")
    return st if st["job"] and st["job"]["state"] != "busy" else None


async def test_recordings_end_to_end(rig, until):
    good, bad = await recording(rig, "goed.csv", lines(traffic())), await recording(rig, "fout.csv", lines(traffic(), [(1.0, 0x555, b"\1")]))
    await rig.post("normal/compare", {"recording": bad}, status=400)                        # nothing learned yet
    await rig.post("normal/learn", {"recording": good}, human=False, status=403)
    await rig.post("normal/learn", {"recording": good})
    st = await until(lambda: finished(rig))
    assert st["saved"]["ids"] == 3 and st["job"]["state"] == "done"
    await rig.post("normal/compare", {"recording": bad})
    st = await until(lambda: finished(rig))
    assert [(f["kind"], f["id"]) for f in st["job"]["findings"]] == [("new", 0x555)] and "toestel" in st["job"]["findings"][0]["text"]
    await rig.post("normal/learn", {"recording": bad, "add": True})
    await until(lambda: finished(rig))
    await rig.post("normal/compare", {"recording": bad})
    assert (await until(lambda: finished(rig)))["job"]["findings"] == []
    assert (await rig.post("normal", method="DELETE"))["saved"] is None


async def test_live_finds_a_box_that_talks_along_and_sends_nothing(rig, until, monkeypatch):
    await rig.post("normal/learn", {"seconds": 5}, status=400)                              # the monitor is off
    await rig.s.connect({"kind": "simulator", "options": {"parked": True}})
    await rig.s.monitor_start({})
    monkeypatch.setattr(baseline.Collector, "__init__", lambda self, s, real=baseline.Collector.__init__: real(self, 1.5))
    before = len(rig.s.agg.observers)
    await rig.post("normal/learn", {"seconds": 60})
    st = await until(lambda: finished(rig))
    assert st["job"]["error"] is None and st["saved"]["ids"] > 10
    got = []
    rig.attach(got.append)
    await rig.post("normal/compare", {"seconds": 60})
    await until(lambda: rig.s.agg.total and (rig.say(0x6AB, b"\1\2"), True)[1])
    st = await until(lambda: finished(rig))
    assert 0x6AB in [f["id"] for f in st["job"]["findings"] if f["kind"] == "new"]
    assert not [f for f in got if f.arb_id < 0x700] and len(rig.s.agg.observers) == before
