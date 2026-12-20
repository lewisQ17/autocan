"""Innovate ISP2 serial stream (spec "Innovate Serial Protocol 2 (ISP2) specification (preliminary)", 5/3/2004, Seriallog-2.pdf).
Packets are SIMULATED from the bit layout of that spec; nothing was tested on a real LC-1/LM-1. AutoCAN only listens."""
import inspect

import pytest

from autocan.session.signals import SignalBus
from autocan.tune.pro import sensors as sx

HDR_LC1 = bytes.fromhex("B282")


def hub(**extra):
    bus = SignalBus()
    h = sx.SensorHub(bus)
    h.set_channels([{"id": "iv", "type": "innovate_isp2", "address": "/dev/null", **extra}])
    return bus, h, h.channels["iv"]


def lc1(func=0, af=147, lam=491):
    return {"func": func, "af": af, "l": lam}


# ------------------------------------------------------------------ spec vectors
def test_vector_lc1_normal():
    pkt = bytes.fromhex("B2824313036B")
    assert sx.sim_isp2_packet(lc1=[lc1()]) == pkt
    p = sx.Isp2Parser()
    out = p.feed(pkt)
    assert len(out) == 1 and out[0]["sensor_data"] is True
    c = out[0]["channels"][0]
    assert c["kind"] == "lc1" and c["func"] == 0 and c["af"] == 147 and c["l"] == 491
    assert c["lambda"] == pytest.approx(0.991) and c["afr"] == pytest.approx(14.5677, abs=1e-4)


def test_vector_lc1_warming_up_has_no_lambda():
    pkt = bytes.fromhex("B2825313036B")
    assert sx.sim_isp2_packet(lc1=[lc1(func=4)]) == pkt
    c = sx.Isp2Parser().feed(pkt)[0]["channels"][0]
    assert c["func"] == 4 and c["lambda"] is None and c["afr"] is None and c["l"] == 491


def test_header_length_bit7():
    # length 7 -> b1 = 0x87, b0 bit0 = 0 ; length 128 -> b0 bit0 = 1
    assert sx.sim_isp2_header(7)[1] == 0x87 and sx.sim_isp2_header(7)[0] == 0xB2
    assert sx.sim_isp2_header(130) == bytes([0xB3, 0x82])
    assert sx.sim_isp2_header(2, recording=True, can_log=True) == bytes([0xFA, 0x82])


def test_multichannel_two_lc1():
    pkt = sx.sim_isp2_packet(lc1=[lc1(), lc1(af=147, lam=500)])
    assert pkt[:2] == bytes.fromhex("B284")
    out = sx.Isp2Parser().feed(pkt)[0]
    assert [c["l"] for c in out["channels"]] == [491, 500]


def test_lm1_packet_length_8_and_first_channel():
    pkt = sx.sim_isp2_packet(lm1={"func": 0, "af": 147, "l": 491, "bv": 400, "mb": 3, "aux": [0, 256, 512, 768, 1023]}, lc1=[lc1(lam=500)])
    assert pkt[:2] == bytes.fromhex("B28A")          # 8 + 2 words
    out = sx.Isp2Parser().feed(pkt)[0]
    assert [c["kind"] for c in out["channels"]] == ["lm1", "lc1"]
    assert out["channels"][0]["lambda"] == pytest.approx(0.991)
    assert out["battery_v"] == pytest.approx(400 * 5 * 3 / 1023)
    assert out["lm1_aux"] == [0, 256, 512, 768, 1023]
    assert sx.sim_isp2_packet(lm1={"func": 0, "af": 147, "l": 491})[:2] == bytes.fromhex("B288")


def test_multiplier_rule():
    # no LM-1: the first LC-1's multiplier applies to all LC-1
    out = sx.Isp2Parser().feed(sx.sim_isp2_packet(lc1=[lc1(af=147), lc1(af=100, lam=491)]))[0]
    assert out["channels"][1]["afr"] == pytest.approx(out["channels"][0]["afr"])
    # LM-1 present: its multiplier applies to all LC-1
    out = sx.Isp2Parser().feed(sx.sim_isp2_packet(lm1={"func": 0, "af": 140, "l": 491}, lc1=[lc1(af=147)]))[0]
    assert out["channels"][1]["afr"] == pytest.approx((491 + 500) * 140 / 10000)


def test_lambda_formula_extremes():
    for lam_word, lam in ((0, 0.5), (1022, 1.522), (8191, 8.691)):
        c = sx.Isp2Parser().feed(sx.sim_isp2_packet(lc1=[lc1(lam=lam_word)]))[0]["channels"][0]
        assert c["lambda"] == pytest.approx(lam)


# ------------------------------------------------------------------ stream behaviour
def test_resync_after_garbage_and_mid_stream_start():
    p = sx.Isp2Parser()
    good = sx.sim_isp2_packet(lc1=[lc1()])
    assert len(p.feed(b"\x00\x13\x7f\x01" + good[3:] + good)) == 1      # starts mid packet: the tail is skipped
    assert len(p.feed(b"\x55\x55\x55" + good + b"\x01\x02" + good)) == 2


def test_split_reads_every_boundary():
    good = sx.sim_isp2_packet(lc1=[lc1()]) * 2
    for cut in range(1, len(good)):
        p = sx.Isp2Parser()
        assert len(p.feed(good[:cut]) + p.feed(good[cut:])) == 2, cut


def test_command_response_packet_is_skipped():
    resp = sx.sim_isp2_packet(response_words=3)          # D/S = 0: n words follow, not sensor data
    assert resp[0] & 0x10 == 0
    p = sx.Isp2Parser()
    out = p.feed(resp + sx.sim_isp2_packet(lc1=[lc1()]))
    assert len(out) == 1 and out[0]["channels"][0]["l"] == 491 and p.bad == 0


def test_garbage_inside_packet_counts_bad_and_resyncs():
    p = sx.Isp2Parser()
    bad = bytes.fromhex("B2824313036B")[:3] + b"\xff\xff\xff"     # second word is not an lc1 pair
    out = p.feed(bad + sx.sim_isp2_packet(lc1=[lc1()]))
    assert len(out) == 1 and p.bad >= 1


def test_buffer_cap():
    p = sx.Isp2Parser()
    p.feed(b"\x00" * 100000)
    assert len(p.buf) <= sx.SERIAL_BUF_MAX
    q = sx.Isp2Parser(max_buf=16)
    q.feed(bytes([0xA2, 0xFF]) + b"\x00" * 100)                       # a response header promising 255 words that never come
    assert len(q.buf) <= 16 and q.bad >= 1
    assert len(q.feed(sx.sim_isp2_packet(lc1=[lc1()]))) == 1           # and the stream recovers


def test_aux_words_raw_counts():
    out = sx.Isp2Parser().feed(sx.sim_isp2_packet(lc1=[lc1()], aux=[1023, 5]))[0]
    assert out["aux"] == [1023, 5] and len(out["channels"]) == 1


# ------------------------------------------------------------------ func states
@pytest.mark.parametrize("func,state,text,lam", [
    (0, "ok", "Meet", True),
    (1, "o2_niveau", "O2-niveau", False),
    (2, "kalibratie_bezig", "vrije-lucht-kalibratie bezig", False),
    (3, "kalibratie_nodig", "vrije-lucht-kalibratie nodig", False),
    (4, "opwarmen", "opwarmen (49,1 %)", False),
    (5, "verwarmingskalibratie", "verwarmingskalibratie", False),
    (6, "foutcode", "foutcode 491 (betekenis niet gedocumenteerd)", False),
    (7, "gereserveerd", "gereserveerd", False),
])
def test_func_states(func, state, text, lam):
    bus, h, ch = hub()
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1(func=0)]))      # a good lambda first
    assert "ext_lambda" in ch.last
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1(func=func)]))
    j = ch.to_json(live=True)
    assert j["state"] == state and text in j["state_nl"]
    assert ("ext_lambda" in ch.last) is lam               # no stale lambda in the channel view
    if func == 1:
        assert bus.get("ext_o2_pct").value == pytest.approx(49.1)


def test_publish_and_counters_two_sensors_with_battery():
    bus, h, ch = hub()
    n = h.feed_serial("iv", sx.sim_isp2_packet(lm1={"func": 0, "af": 147, "l": 491, "bv": 300, "mb": 2, "aux": [1023, 0, 0, 0, 0]},
                                               lc1=[lc1(lam=600)]))
    assert n == 1 and ch.ok == 1
    assert bus.get("ext_lambda").value == pytest.approx(0.991)
    assert bus.get("ext_lambda_2").value == pytest.approx(1.1)
    assert bus.get("ext_afr").value == pytest.approx(14.5677, abs=1e-3)
    assert bus.get("ext_isp2_volt").value == pytest.approx(300 * 5 * 2 / 1023, abs=1e-3)
    assert bus.get("ext_isp2_aux1_raw").value == 1023
    assert ch.last["isp2_aux1_volt_bij_10bit"] == pytest.approx(5.0)
    h.feed_serial("iv", b"\x00\x01")
    assert ch.bad_frames == 0


def test_index_offsets_and_range_rejection():
    bus, h, ch = hub(index=3)
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1(lam=491), lc1(lam=8191)]))      # lambda 8.69: implausible, dropped and counted
    assert bus.get("ext_lambda_3").value == pytest.approx(0.991) and bus.get("ext_lambda_4") is None
    assert ch.rejected == 1


def test_validation_and_to_json():
    _, h = hub()[:2]
    with pytest.raises(sx.SensorError):
        h.set_channels([{"id": "a", "type": "innovate_isp2"}])      # address required
    c = h.set_channels([{"id": "a", "type": "innovate_isp2", "address": "/dev/ttyUSB0"}])[0]
    j = c.to_json()
    assert j["options"]["baud"] == 19200 and j["transport"] == "serial" and j["address"] == "/dev/ttyUSB0"


def test_registry_and_read_only():
    st = {p["id"]: p for p in sx.PROTOCOLS}
    assert st["innovate_isp2"]["status"] == "ingebouwd" and "web.archive.org" in st["innovate_isp2"]["bron"]
    assert "ISP1" in st["innovate_isp2"]["uitleg_nl"] and "luistert" in st["innovate_isp2"]["uitleg_nl"]
    src = inspect.getsource(sx.Isp2Parser) + inspect.getsource(sx.SensorHub._feed_isp2)
    assert ".write(" not in src and "send" not in src.lower()


async def test_serial_reader_uses_transport_and_never_writes():
    from tests.tune.pro.sensors.test_sensors import FakeTransport
    bus, h, ch = hub()
    pkt = sx.sim_isp2_packet(lc1=[lc1()])
    t = FakeTransport([pkt[:3], pkt[3:]])
    t.written = []

    async def rec(data):
        t.written.append(data)
    t.write = rec
    h.start_serial("iv", t)
    import asyncio
    for _ in range(50):
        if ch.ok:
            break
        await asyncio.sleep(0.01)
    h.stop_all()
    assert ch.ok == 1 and t.written == []


# ------------------------------------------------------------------ stale values / link age
def test_non_ok_func_drops_lambda_from_bus_too():
    bus, h, ch = hub()
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1()]))
    assert bus.get("ext_lambda") is not None and bus.get("ext_afr") is not None
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1(func=3)]))
    assert bus.get("ext_lambda") is None and bus.get("ext_afr") is None


def test_warming_up_keeps_link_age_current():
    t = [100.0]
    bus = SignalBus()
    h = sx.SensorHub(bus, clock=lambda: t[0])
    h.set_channels([{"id": "iv", "type": "innovate_isp2", "address": "/dev/null"}])
    ch = h.channels["iv"]
    t[0] = 200.0
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1(func=4)]))
    assert ch.last_t == 200.0 and ch.ok == 0
    assert ch.to_json(live=True)["age_s"] is not None


def test_absent_battery_and_aux_are_removed():
    bus, h, ch = hub()
    h.feed_serial("iv", sx.sim_isp2_packet(lm1={"func": 0, "af": 147, "l": 491, "bv": 300, "mb": 2, "aux": [1023, 0, 0, 0, 0]},
                                           lc1=[lc1()], aux=[7]))
    assert "ext_isp2_volt" in ch.last and "ext_isp2_aux6_raw" in ch.last
    h.feed_serial("iv", sx.sim_isp2_packet(lm1={"func": 0, "af": 147, "l": 491, "bv": 300, "mb": 0, "aux": [5, 0, 0, 0, 0]}))
    assert "ext_isp2_volt" not in ch.last and bus.get("ext_isp2_volt") is None
    h.feed_serial("iv", sx.sim_isp2_packet(lc1=[lc1()]))
    for k in range(1, 7):
        assert f"ext_isp2_aux{k}_raw" not in ch.last and bus.get(f"ext_isp2_aux{k}_raw") is None
        assert f"isp2_aux{k}_volt_bij_10bit" not in ch.last
