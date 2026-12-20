"""External sensors: AEM X-Series decode (frame built from the AEM manual layout), user-described CAN/serial frames, DBC analog map.
All sensors here are SIMULATED; nothing was tested on a real wideband."""
import asyncio

import pytest

from autocan.core.model import CanFrame
from autocan.core.transport_base import Transport
from autocan.session.signals import SignalBus
from autocan.tune.pro import sensors as sx


def hub():
    bus = SignalBus()
    return bus, sx.SensorHub(bus)


def test_aem_decode_values():
    f = sx.sim_aem_frame(0.8765, o2_pct=-1.234, volts=13.8)
    d = sx.decode_aem_xseries(f)
    assert d["lambda"] == pytest.approx(0.8765) and d["o2_pct"] == pytest.approx(-1.234) and d["volts"] == pytest.approx(13.8)
    assert sx.decode_aem_xseries(CanFrame(0x180, f.data, extended=False)) is None      # 11-bit is not AEMnet
    assert sx.decode_aem_xseries(CanFrame(0x180, b"\x00\x01", extended=True)) is None  # too short


def test_aem_publishes_lambda_afr_and_drops_implausible():
    bus, h = hub()
    h.set_channels([{"id": "wb", "type": "aem_xseries", "stoich": 14.7}])
    h.feed_frame(sx.sim_aem_frame(0.85))
    assert bus.get("ext_lambda").value == pytest.approx(0.85)
    assert bus.get("ext_afr").value == pytest.approx(0.85 * 14.7, abs=1e-3)
    assert bus.get("ext_lambda").source == "extern"
    h.feed_frame(sx.sim_aem_frame(6.5))                    # free-air / error value: dropped, not clamped
    assert bus.get("ext_lambda").value == pytest.approx(0.85)
    ch = h.channels["wb"]
    assert ch.rejected == 1 and ch.ok == 1
    h.feed_frame(sx.sim_aem_frame(0.9, arb_id=0x181))      # other id: ignored by this channel
    assert bus.get("ext_lambda").value == pytest.approx(0.85)


def test_second_sensor_uses_suffix_keys():
    bus, h = hub()
    h.set_channels([{"id": "wb1", "type": "aem_xseries"}, {"id": "wb2", "type": "aem_xseries", "arb_id": 0x181, "index": 2}])
    h.feed_frame(sx.sim_aem_frame(0.9))
    h.feed_frame(sx.sim_aem_frame(1.1, arb_id=0x181))
    assert bus.get("ext_lambda").value == pytest.approx(0.9) and bus.get("ext_lambda_2").value == pytest.approx(1.1)


def test_can_fields_egt_and_bus_filter():
    bus, h = hub()
    h.set_channels([{"id": "egt", "type": "can_fields", "arb_id": 0x600, "extended": False, "bus": 1, "fields": [
        {"role": "egt", "offset": 0, "width": 2, "scale": 0.1, "index": 1},
        {"role": "egt", "offset": 2, "width": 2, "scale": 0.1, "index": 2, "big_endian": False}]}])
    data = (6500).to_bytes(2, "big") + (7200).to_bytes(2, "little")
    h.feed_frame(CanFrame(0x600, data, extended=False, bus=0))
    assert bus.get("egt_1") is None                         # wrong bus
    h.feed_frame(CanFrame(0x600, data, extended=False, bus=1))
    assert bus.get("egt_1").value == pytest.approx(650.0) and bus.get("egt_2").value == pytest.approx(720.0)
    h.feed_frame(CanFrame(0x600, (20000).to_bytes(2, "big") + b"\x00\x00", extended=False, bus=1))   # 2000 C: implausible
    assert bus.get("egt_1").value == pytest.approx(650.0)


def test_dbc_analog_linear_map_and_stop():
    bus, h = hub()
    h.set_channels([{"id": "nb", "type": "dbc_analog", "source_key": "dbc.ANALOG1.CH0", "role": "lambda",
                     "volt_lo": 0.0, "volt_hi": 5.0, "val_lo": 0.68, "val_hi": 1.36}])
    bus.publish("dbc.ANALOG1.CH0", 2.5, "V", "dbc")
    assert bus.get("ext_lambda").value == pytest.approx(1.02)
    h.stop_all()
    bus.publish("dbc.ANALOG1.CH0", 5.0, "V", "dbc")
    assert bus.get("ext_lambda").value == pytest.approx(1.02)     # stopped: no new value
    h.start_all()
    bus.publish("dbc.ANALOG1.CH0", 5.0, "V", "dbc")
    assert bus.get("ext_lambda").value == pytest.approx(1.36)


SERIAL = {"id": "ser", "type": "serial_frame", "address": "/dev/null", "sync": "A5", "length": 6, "checksum": "sum8",
          "fields": [{"role": "lambda", "offset": 1, "width": 2, "scale": 0.001},
                     {"role": "egt", "offset": 3, "width": 2, "scale": 1.0, "index": 1}]}


def test_serial_parser_resync_checksum_and_split_chunks():
    bus, h = hub()
    (ch,) = h.set_channels([SERIAL])
    good = sx.sim_serial_frame(ch, {0: 0.9, 1: 700})
    bad = bytearray(good)
    bad[2] ^= 0xFF
    stream = b"\x00\x11" + good[:3]
    assert h.feed_serial("ser", stream) == 0
    assert h.feed_serial("ser", good[3:] + bytes(bad) + good) == 2
    assert bus.get("ext_lambda").value == pytest.approx(0.9) and bus.get("egt_1").value == pytest.approx(700)
    assert h.channels["ser"].bad_frames >= 1


class FakeTransport(Transport):
    kind = "fake"

    def __init__(self, chunks):
        super().__init__("fake")
        self.chunks, self._open = list(chunks), False

    async def open(self):
        self._open = True

    async def close(self):
        self._open = False

    async def write(self, data):
        pass

    async def read(self, max_bytes=4096, timeout=None):
        if self.chunks:
            return self.chunks.pop(0)
        await asyncio.sleep(0.01)
        return b""

    @property
    def is_open(self):
        return self._open


async def test_serial_reader_uses_transport():
    bus, h = hub()
    (ch,) = h.set_channels([SERIAL])
    fr = sx.sim_serial_frame(ch, {0: 1.05, 1: 500})
    h.start_serial("ser", FakeTransport([fr[:2], fr[2:]]))
    for _ in range(50):
        await asyncio.sleep(0.02)
        if bus.get("ext_lambda"):
            break
    h.stop_all()
    assert bus.get("ext_lambda").value == pytest.approx(1.05)


def test_validation_errors_and_honest_registry():
    _, h = hub()
    for bad in ({"id": "X", "type": "aem_xseries"}, {"id": "a", "type": "innovate_mts"},
                {"id": "a", "type": "aem_xseries", "arb_id": 0x200},
                {"id": "a", "type": "serial_frame", "address": "x", "sync": "zz", "length": 4, "fields": [{"role": "egt", "offset": 1}]},
                {"id": "a", "type": "can_fields", "arb_id": 1, "fields": [{"role": "custom", "offset": 0, "key": "foo"}]}):
        with pytest.raises(sx.SensorError):
            h.set_channels([bad])
    st = {p["id"]: p for p in sx.PROTOCOLS}
    assert st["innovate_mts"]["status"] == "onbekend" and st["spartan_serial"]["status"] == "onbekend"
    assert st["aem_xseries"]["bron"].startswith("https://")


def test_datalog_columns_for_ext_keys():
    extra, units = sx.log_columns(2, 2)
    assert extra["ext_lambda_2"] == "ext_lambda_2" and extra["egt_2"] == "egt_2" and units["egt_1"] == "°C"
    from autocan.tune.datalog import EXTRA_COL_RE
    assert all(EXTRA_COL_RE.match(c) for c in extra)
