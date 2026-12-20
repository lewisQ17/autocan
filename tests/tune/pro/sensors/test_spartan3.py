"""14Point7 Spartan 3 CAN output (manual of 2021, section 10): id 0x400 11-bit, DLC 4, lambda u16 /1000 big endian, sensor temp byte x10 C,
status byte undisclosed (never interpreted). Frames are SIMULATED from that description; nothing was tested on a real Spartan."""
import pytest

from autocan.core.model import CanFrame
from autocan.session.signals import SignalBus
from autocan.tune.pro import sensors as sx


def hub():
    bus = SignalBus()
    return bus, sx.SensorHub(bus)


def fr(hexs: str, arb_id: int = 0x400, extended: bool = False) -> CanFrame:
    return CanFrame(arb_id=arb_id, data=bytes.fromhex(hexs), extended=extended, bus=0)


@pytest.mark.parametrize("hexs,lam,temp", [("03E84E00", 1.000, 780), ("03974E00", 0.919, 780), ("04B05000", 1.200, 800)])
def test_research_vectors(hexs, lam, temp):
    d = sx.decode_spartan3_can(fr(hexs))
    assert d["lambda_raw"] == pytest.approx(lam) and d["sensor_temp_c"] == temp
    assert d["state"] == "ok" and d["lambda"] == pytest.approx(lam) and d["status_byte"] == 0


def test_status_byte_is_kept_raw_not_interpreted():
    d = sx.decode_spartan3_can(fr("03E84E5A"))
    assert d["status_byte"] == 0x5A and d["state"] == "ok"


def test_not_this_frame_is_none():
    assert sx.decode_spartan3_can(fr("03E84E00", arb_id=0x401)) is None
    assert sx.decode_spartan3_can(fr("03E84E00", extended=True)) is None      # the Spartan uses 11-bit ids
    assert sx.decode_spartan3_can(fr("03E84E")) is None                       # DLC 3
    assert sx.decode_spartan3_can(fr("03E84E0000")) is None                   # DLC 5
    assert sx.decode_spartan3_can(CanFrame(0x400, b"\x03\xe8\x4e\x00", extended=False, error=True)) is None
    assert sx.decode_spartan3_can(fr("03E84E00", arb_id=0x123), arb_id=0x123)["lambda"] == pytest.approx(1.0)   # id is configurable


def test_warmup_never_gives_a_lambda():
    d = sx.decode_spartan3_can(fr("03E80A00"))                                 # sensor 100 C
    assert d["state"] == "opwarmen" and d["lambda"] is None
    assert sx.STATE_NL["opwarmen"]


def test_publish_ok_then_warmup_then_out_of_range():
    bus, h = hub()
    h.set_channels([{"id": "sp", "type": "spartan3_can"}])
    h.feed_frame(sx.sim_spartan3_frame(0.9))
    assert bus.get("ext_lambda").value == pytest.approx(0.9) and bus.get("ext_afr").value == pytest.approx(0.9 * 14.7, abs=1e-3)
    assert bus.get("ext_lsu_temp_c").value == 780
    ch = h.channels["sp"]
    assert ch.state == "ok" and ch.ok == 1
    h.feed_frame(sx.sim_spartan3_frame(0.9, temp_c=300))                       # warm-up: no new lambda, old one removed from the channel view
    assert ch.state == "opwarmen" and "ext_lambda" not in ch.last and ch.ok == 1
    h.feed_frame(sx.sim_spartan3_frame(3.0))                                   # out of range: dropped, never clamped
    assert ch.state == "geen_geldig_signaal" and ch.rejected == 1 and bus.get("ext_lambda") is None
    h.feed_frame(sx.sim_spartan3_frame(0.1))
    assert ch.rejected == 2


def test_resync_garbage_between_good_frames():
    bus, h = hub()
    h.set_channels([{"id": "sp", "type": "spartan3_can", "arb_id": 0x400}])
    ch = h.channels["sp"]
    h.feed_frame(CanFrame(0x400, b"\x03\xe8\x4e", extended=False))             # truncated: counted bad
    h.feed_frame(CanFrame(0x400, b"\x03\xe8\x4e\x00", extended=False, error=True))
    h.feed_frame(CanFrame(0x7DF, b"\x02\x01\x0c\x00", extended=False))         # other traffic
    assert ch.bad_frames == 1 and ch.ok == 0
    h.feed_frame(sx.sim_spartan3_frame(1.05))
    assert ch.ok == 1 and bus.get("ext_lambda").value == pytest.approx(1.05)


def test_second_sensor_index_and_bus_filter():
    bus, h = hub()
    h.set_channels([{"id": "a", "type": "spartan3_can", "bus": 1, "index": 2}])
    h.feed_frame(sx.sim_spartan3_frame(0.95, bus=0))
    assert bus.get("ext_lambda_2") is None
    h.feed_frame(sx.sim_spartan3_frame(0.95, bus=1))
    assert bus.get("ext_lambda_2").value == pytest.approx(0.95) and bus.get("ext_lsu_temp_c_2").value == 780


def test_validation_and_to_json():
    _, h = hub()
    for bad in ({"id": "a", "type": "spartan3_can", "arb_id": 0x800}, {"id": "a", "type": "spartan3_can", "arb_id": -1}):
        with pytest.raises(sx.SensorError):
            h.set_channels([bad])
    c = h.set_channels([{"id": "a", "type": "spartan3_can"}])[0]
    j = c.to_json(live=True)
    assert j["arb_id"] == 0x400 and j["extended"] is False and j["state"] is None


def test_registry_honest():
    st = {p["id"]: p for p in sx.PROTOCOLS}
    assert st["spartan3_can"]["status"] == "ingebouwd" and st["spartan3_can"]["bron"].startswith("https://")
    assert st["spartan_serial"]["status"] == "onbekend" and "baud" in st["spartan_serial"]["uitleg_nl"]
    assert st["innovate_mts"]["status"] == "onbekend" and "Innovate" in st["innovate_mts"]["uitleg_nl"]
    assert "spartan" not in st
    with pytest.raises(sx.SensorError):
        hub()[1].set_channels([{"id": "a", "type": "spartan_serial"}])


def test_sim_roundtrip_rounding():
    d = sx.decode_spartan3_can(sx.sim_spartan3_frame(0.8765, temp_c=785))
    assert d["lambda_raw"] == pytest.approx(0.877, abs=1e-9) or d["lambda_raw"] == pytest.approx(0.876, abs=1e-9)
    assert d["sensor_temp_c"] in (780, 790)
