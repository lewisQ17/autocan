"""The long frame buffer, the id and byte filters, the bus load from real frame lengths and the interval per id."""
from __future__ import annotations

import json
import random

import pytest

from autocan.can.buffer import FrameBuffer
from autocan.can.busstats import BusStats, classic_bits, crc15, fd_bits, stuff_bits
from autocan.can.filters import FilterSets, IdFilter, byte_pattern
from autocan.core.model import CanFrame
from autocan.session.dbcman import DbcManager
from autocan.session.errors import BadRequest
from autocan.session.monitor import MonitorAggregator
from can_helpers import area, call, connect, sess, until


def fr(i, arb=0x100, data=None, bus=0, **kw):
    return CanFrame(arb, bytes([i & 0xFF, 2]) if data is None else data, ts=1000 + i * 0.01, bus=bus, **kw)


# ---- buffer ---------------------------------------------------------------------------------------
def test_buffer_holds_100k_and_stays_bounded():
    b = FrameBuffer()
    assert b.capacity >= 100_000
    small = FrameBuffer(1000)
    for i in range(2500):
        small.add(fr(i, data=bytes(64) if i % 10 == 0 else None, fd=i % 10 == 0))
    assert len(small) == 1000 and small.first == 1500 and small.head == 2500
    assert len(small._data) == 8000 and len(small._long) == 100          # long frames that were overwritten are gone too
    p = small.page(limit=3)
    assert [f["n"] for f in p["frames"]] == [2497, 2498, 2499]
    assert p["frames"][-1]["d"] == bytes([2499 & 0xFF, 2]).hex() and p["frames"][-1]["dt"] == 10.0


def test_pages_backwards_and_forwards_with_filters():
    b = FrameBuffer(1000)
    for i in range(300):
        b.add(fr(i, arb=0x100 + i % 3, bus=i % 2, data=bytes([i % 4, 7])))
    f = {"ids": IdFilter("101"), "bus": 0, "pattern": byte_pattern("02 ??")}
    new = b.page(limit=4, **f)["frames"]
    assert len(new) == 4 and all(x["id"] == 0x101 and x["b"] == 0 and x["d"] == "0207" for x in new)
    old = b.page(before=new[0]["n"], limit=4, **f)["frames"]
    assert old[-1]["n"] < new[0]["n"]
    again = b.page(after=old[-1]["n"], limit=4, **f)["frames"]
    assert again == new
    assert b.page(before=0)["frames"] == []


def test_clear_and_frozen_copy():
    b = FrameBuffer(100)
    for i in range(50):
        b.add(fr(i, extended=True, arb=0x18DA10F1, rx=i % 2 == 0))
    ice = b.snapshot()
    b.clear()
    b.add(fr(99))
    assert len(b) == 1 and len(ice) == 50
    got = ice.select(lo=10, hi=12)
    assert [f.data[0] for f in got] == [10, 11, 12] and got[1].rx is False and got[0].extended


async def test_stream_freeze_and_save_a_piece(client):
    await connect(client, send=False)
    await until(lambda: len(area(client).buffer) > 200)
    page = await call(client, "GET", "/stream?limit=20")
    assert len(page["frames"]) == 20 and page["capacity"] >= 100_000
    ice = await call(client, "POST", "/stream/freeze", {"on": True})
    one = page["frames"][0]
    a = await call(client, "GET", f"/stream?frozen=1&ids={one['id']:X}&limit=5")
    await until(lambda: area(client).buffer.head > ice["head"] + 50)
    assert await call(client, "GET", f"/stream?frozen=1&ids={one['id']:X}&limit=5") == a          # nothing moves
    lo, hi = page["frames"][0]["n"], page["frames"][9]["n"]
    res = await call(client, "POST", "/stream/save", {"frozen": True, "from": lo, "to": hi, "note": "stukje"})
    assert res["frames"] == 10
    from autocan.session import recorder
    back = list(recorder.iter_frames(recorder.resolve(res["name"])))
    assert [f.data.hex() for f in back] == [f["d"] for f in page["frames"][:10]]
    assert res["name"] in [x["name"] for x in (await call(client, "GET", "/api/recordings"))["items"]]
    await call(client, "POST", "/stream/freeze", {"on": False})
    await call(client, "GET", "/stream?frozen=1", status=404)
    await call(client, "POST", "/api/monitor/stop", {})
    await call(client, "POST", "/api/monitor/clear", {})
    assert (await call(client, "GET", "/stream"))["frames"] == []


# ---- filters --------------------------------------------------------------------------------------
CASES = json.loads("""[["", 0, 256, false, true], ["7E8, 100-1FF", 0, 256, false, true], ["7E8,100-1FF", 0, 512, false, false], ["!3C0", 0, 960, false, false],
 ["!3C0", 0, 961, false, true], ["100-1FF !180", 0, 384, false, false], ["1:3C0", 0, 960, false, false], ["1:3C0", 1, 960, false, true],
 ["100x", 0, 256, false, false], ["0x100", 2, 256, true, true], ["1ff-100", 0, 300, false, true]]""")


@pytest.mark.parametrize("text,bus,arb,ext,want", CASES)
def test_id_filter(text, bus, arb, ext, want):
    assert IdFilter(text).passes(bus, arb, ext) is want


@pytest.mark.parametrize("text", ["zz", "100-", "1:2:3", "!", "123456789"])
def test_bad_filters_are_refused(text):
    with pytest.raises(BadRequest):
        IdFilter(text)
    with pytest.raises(BadRequest):
        byte_pattern("0")


def test_filter_sets_survive_a_restart_and_a_damaged_file(tmp_path):
    p = tmp_path / "can" / "filters.json"
    s = FilterSets(p)
    s.save({"name": "Deuren", "filter": "3B5, !3C0"})
    s.save({"name": "Deuren", "filter": "3B5"})
    assert FilterSets(p).list() == [{"name": "Deuren", "filter": "3B5"}]
    with pytest.raises(BadRequest):
        s.save({"name": "Leeg", "filter": ""})
    p.write_text("{kapot")
    assert FilterSets(p).list() == [] and (tmp_path / "can" / "filters.json.corrupt").exists()


async def test_filter_routes(client):
    await call(client, "POST", "/filters", {"name": "A b", "filter": "100-1FF"})
    assert (await call(client, "GET", "/filters"))["items"][0]["name"] == "A b"
    assert (await call(client, "DELETE", "/filters/A%20b"))["items"] == []


# ---- frame length ---------------------------------------------------------------------------------
def slow_bits(arb: int, ext: bool, data: bytes) -> int:
    """The same count, written out bit by bit from the standard."""
    def b(v, n):
        return [(v >> k) & 1 for k in range(n - 1, -1, -1)]
    bits = [0] + (b(arb >> 18, 11) + [1, 1] + b(arb & 0x3FFFF, 18) + [0, 0, 0] if ext else b(arb, 11) + [0, 0, 0]) + b(len(data), 4)
    for x in data:
        bits += b(x, 8)
    crc = 0
    for x in bits:
        top = x ^ (crc >> 14)
        crc = (crc << 1) & 0x7FFF
        if top:
            crc ^= 0x4599
    bits += b(crc, 15)
    n, last, run = 0, None, 0
    for x in bits:
        run = run + 1 if x == last else 1
        last = x
        n += 1
        if run == 5:
            n, last, run = n + 1, 1 - x, 1
    return n + 13


def test_frame_length_on_the_wire():
    rnd = random.Random(3)
    for _ in range(400):
        ext = rnd.random() < 0.5
        data = bytes(rnd.choice((0, 255, rnd.randrange(256))) for _ in range(rnd.randrange(9)))
        arb = rnd.randrange(1 << (29 if ext else 11))
        assert classic_bits(arb, ext, data) == slow_bits(arb, ext, data)
    assert 111 <= classic_bits(0x123, False, bytes(8)) <= 111 + 24        # 47 + 64 bits and at most 24 stuff bits
    assert crc15(0, 19) == 0 and stuff_bits(0, 34) == 6


def test_fd_frame_length_splits_over_two_rates():
    slow, fast = fd_bits(0x123, False, b"\x55" * 64, True)
    assert slow == 17 + 13 and fast == 5 + 512 + 4 + 21 + 7       # alternating bits: nothing to stuff
    assert fd_bits(0x123, False, bytes(64), True)[1] > fast + 90
    whole, zero = fd_bits(0x123, False, b"\x55" * 64, False)
    assert zero == 0 and abs(whole - slow - fast) <= 1


class _Ad:
    def __init__(self, buses, kind="gvret"):
        from autocan.core.model import AdapterInfo, Capability
        self.kind = kind
        self.info = AdapterInfo(kind, "x", "tcp", "x", capabilities={Capability.SNIFF}, buses=buses)


class _Sess:
    def __init__(self, ad):
        self.monitor_running, self.monitor_filters, self.monitor_bus = True, None, None
        self.conn = type("C", (), {"connected_adapter": lambda _s: ad})()


def test_bus_load_is_bits_over_bitrate_and_unknown_stays_unknown():
    from autocan.core.model import BusInfo
    now = [10.0]
    st = BusStats(clock=lambda: now[0])
    s = _Sess(_Ad([BusInfo(0, "A", 500_000), BusInfo(1, "B", None), BusInfo(2, "C", 125_000)]))
    st.tick()
    n = 1000
    for i in range(n):
        for bus in range(3):
            st.add(fr(i, bus=bus, data=b"\x12\x34"))
    st.add(CanFrame(0, b"", bus=2, error=True))
    now[0] += 1.0
    st.tick()
    a, b, c = st.summary(s)
    bits = classic_bits(0x100, False, b"\x12\x34")
    assert a["load_pct"] == pytest.approx(100 * n * bits / 500_000, abs=0.1) and a["fps"] == 1000.0
    assert b["load_pct"] is None and b["why"] == "bitrate"
    assert c["errors"] == 1 and c["load_pct"] == pytest.approx(100 * n * bits / 125_000, abs=0.1)
    s.monitor_filters = [(1, 1)]
    assert st.summary(s)[0]["load_pct"] is None                  # only part of the traffic is seen


async def test_load_of_the_simulated_buses(client):
    await connect(client, send=False)

    async def ready():
        got = (await call(client, "GET", "/stats"))["buses"]
        return got if got[0]["load_pct"] else None
    got = await until(ready)
    assert 0 < got[0]["load_pct"] < 60 and got[0]["errors"] == 0
    assert sess(client).can_area.stats.load_pct(sess(client), 0) is not None


# ---- interval per id --------------------------------------------------------------------------------
def test_interval_per_id(home):
    agg = MonitorAggregator(DbcManager())
    for ts, rx in ((1.0, True), (1.1, True), (1.15, False), (1.3, True)):
        agg.on_frame(CanFrame(0x100, b"\x01", ts=ts, rx=rx))
    got = agg.row_intervals(0, 0x100, False)
    assert got == {"n": 2, "min_ms": 100.0, "avg_ms": 150.0, "max_ms": 200.0}       # our own frame at 1.15 does not count
    agg._last_arrival -= 5                                                          # the monitor stood still for a while
    agg.on_frame(CanFrame(0x100, b"\x01", ts=9.0))
    assert agg.row_intervals(0, 0x100, False)["max_ms"] == 200.0
    assert agg.row_intervals(0, 0x101, False) is None


async def test_interval_route(client):
    await connect(client, send=False)
    await until(lambda: (sess(client).agg.row_intervals(1, 0x3C0, False) or {}).get("n", 0) > 3)
    got = (await call(client, "GET", f"/row?bus=1&id={0x3C0}&x=0"))["interval"]
    assert got["min_ms"] <= got["avg_ms"] <= got["max_ms"] and 60 < got["avg_ms"] < 160


async def test_agents_may_look_but_not_change(client):
    await connect(client, send=False)
    await call(client, "GET", "/stats", headers={})
    for method, path in (("POST", "/send/start"), ("POST", "/stream/freeze"), ("PUT", "/door"), ("POST", "/filters"), ("DELETE", "/filters/x"),
                         ("POST", "/play/start"), ("POST", "/fuzz/start"), ("POST", "/bisect/start"), ("POST", "/send/stop")):
        await call(client, method, path, {}, status=403, headers={})
