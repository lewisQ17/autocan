"""ELM327: raw send_frame honours listen-only; 0x10 is only auto-repeated for the harmless sessions (finding C)."""
import pytest

from autocan.adapters.elm327 import _repeatable
from autocan.core.model import Blocked, CanFrame, DiagRequest

from test_elm_adapter import car, connect
from fake_elm import FakeElm


@pytest.mark.parametrize("payload,ok", [
    ("1001", True), ("1003", True), ("1081", True), ("1083", True),
    ("1002", False), ("1004", False), ("1082", False), ("1000", False), ("10", False), ("1005", False),
    ("22F190", True), ("3E00", True), ("0100", True),
    ("2EF19001", False), ("2701", False), ("3101FF00", False), ("1101", False), ("34", False), ("", False),
])
def test_only_harmless_services_and_sessions_may_be_repeated(payload, ok):
    assert _repeatable(bytes.fromhex(payload)) is ok


async def test_send_frame_is_refused_while_the_bus_is_listen_only_and_nothing_goes_out():
    fake = car(FakeElm())
    a = await connect(fake)
    assert a.info.buses[0].listen_only
    fake.sent.clear()
    with pytest.raises(Blocked) as ei:
        await a.send_frame(CanFrame(0x321, b"\x01\x02"))
    assert "luistermodus" in str(ei.value) and "OBD 6/14" in str(ei.value)
    assert fake.sent == []
    await a.configure_bus(0, listen_only=False)
    fake.sent.clear()
    await a.send_frame(CanFrame(0x321, b"\x01\x02"))
    assert "0102" in fake.sent
    await a.configure_bus(0, listen_only=True)
    with pytest.raises(Blocked):
        await a.send_frame(CanFrame(0x321, b"\x01\x02"))
    await a.close()


async def test_obd_requests_still_work_while_the_bus_is_listen_only():
    fake = car(FakeElm())
    a = await connect(fake)
    assert a.info.buses[0].listen_only
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == b"\x41\x0c\x1a\xf8"
    await a.close()
