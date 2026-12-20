"""Regression tests from the review round: id-width switch must not leak, write services are never re-sent."""
import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import AdapterError, DiagRequest, NoData
from autocan.protocols.obd import Obd
from fake_elm import FakeEcu, FakeElm
from test_elm_adapter import car, connect


async def test_other_id_width_request_does_not_stick():
    """A 29-bit request on an 11-bit car (no ECU answers) must not leave the adapter on the 29-bit protocol."""
    fake = car(FakeElm())
    a = await connect(fake)
    before = await Obd(a).read_pid(0x0C)
    with pytest.raises(AdapterError):
        await a.request(DiagRequest(b"\x3e\x00", tx_id=0x18DA10F1, extended=True, timeout=0.2))
    assert fake.cur_proto == 7                          # the temporary switch happened
    after = await Obd(a).read_pid(0x0C)                  # default request goes back to the car's own width
    assert after == before
    assert fake.cur_proto == 6
    assert "11 bit" in a.info.protocol
    await a.close()


async def test_manual_29bit_probe_then_default_requests_and_monitor_use_native_width():
    fake = car(FakeElm())
    a = await connect(fake)
    with pytest.raises(AdapterError):
        await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x18DA10F1, extended=True, timeout=0.2))
    assert fake.cur_proto == 7
    got = []
    await a.start_monitor(got.append)
    assert fake.cur_proto == 6                           # monitor starts on the car's own protocol
    await a.stop_monitor()
    await a.close()


async def test_write_service_is_not_sent_twice_after_lost_reply():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["2EF19001"] = ["__HANG__"]               # reply to the first transmission is lost
    with pytest.raises(AdapterError):
        await a.request(DiagRequest(b"\x2e\xf1\x90\x01", tx_id=0x7E0, timeout=0.2))
    assert fake.sent.count("2EF19001") == 1              # never re-transmitted
    assert a.connected
    res = await a.request(DiagRequest(b"\x01\x0c", timeout=0.2))     # chip was resynced and still works
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    await a.close()


async def test_read_service_is_still_retried_after_lost_reply():
    fake = car(FakeElm())
    a = await connect(fake)
    fake.script["22F190"] = ["__HANG__"]
    res = await a.request(DiagRequest(b"\x22\xf1\x90", tx_id=0x7E0, timeout=0.2))
    assert res[0].payload.startswith(b"\x62\xf1\x90")
    assert fake.sent.count("22F190") == 2
    await a.close()
