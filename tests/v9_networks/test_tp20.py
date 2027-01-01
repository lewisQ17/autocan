"""VW TP2.0 against a module written apart from the client, and against the example of the public description."""
import asyncio

import pytest

from autocan.core.model import AdapterError, CanFrame, NoData
from autocan.protocols import tp20
from autocan.protocols.kwp import Kwp


def test_times():
    assert tp20.seconds(0x8A) == pytest.approx(0.1) and tp20.seconds(0x32) == pytest.approx(0.005) and tp20.seconds(0xFF) == pytest.approx(6.3)


class Script:
    """Plays one side of a written-out exchange; fails on any other frame from us."""

    def __init__(self, steps):
        self.steps, self.q, self.ids = steps, asyncio.Queue(), set()
        self._play()

    def _play(self):
        while self.steps and self.steps[0][0] != "us":
            _, arb, data = self.steps.pop(0)
            self.q.put_nowait(CanFrame(arb, bytes.fromhex(data)))

    def listen(self, *ids):
        self.ids = set(ids)

    async def send(self, arb, data):
        assert self.steps, f"niet verwacht: {arb:X} {data.hex()}"
        want = self.steps.pop(0)
        assert (arb, data.hex()) == (want[1], want[2].replace(" ", "").lower())
        self._play()

    async def recv(self, timeout):
        try:
            return await asyncio.wait_for(self.q.get(), min(timeout, 0.3))
        except TimeoutError:
            return None


async def test_the_exchange_of_the_public_description():
    us, ecu = "us", "ecu"
    s = Script([(us, 0x200, "01 C0 00 10 00 03 01"), (ecu, 0x201, "00 D0 00 03 40 07 01"),
                (us, 0x740, "A0 0F 8A FF 32 FF"), (ecu, 0x300, "A1 0F 8A FF 4A FF"),
                (us, 0x740, "10 00 02 10 89"), (ecu, 0x300, "B1"), (ecu, 0x300, "10 00 02 50 89"), (us, 0x740, "B1"),
                (us, 0x740, "11 00 02 21 01"), (ecu, 0x300, "B2"), (ecu, 0x300, "21 00 1A 61 01 01 00 00"),
                (ecu, 0x300, "22 27 00 00 22 00 80 1A"), (ecu, 0x300, "23 32 4B 25 02 7A 25 00"),
                (ecu, 0x300, "14 00 25 00 00 25 00 00"), (us, 0x740, "B5"), (us, 0x740, "A8"), (ecu, 0x300, "A8")])
    ch = tp20.Channel(s, 0x01)
    await ch.connect()
    await ch.write(b"\x10\x89")
    assert await ch.read(1) == b"\x50\x89"
    await ch.write(b"\x21\x01")
    assert (await ch.read(1)).hex() == "61010100002700002200801a324b25027a25000025000025 0000".replace(" ", "")
    await ch.close()
    assert not s.steps


async def test_reads_identification_codes_and_measured_values(sim):
    ad = await sim(tp20=True)
    async with tp20.Tp20(ad) as link:
        k = Kwp(link, 0x01, vag=True)
        assert await k.start_session()
        assert {"9B": "SIM906032AB 0001SIMULATIE"}.items() <= {i["id"]: i["text"] for i in await k.identification()}.items()
        assert await k.dtcs() == [{"code": "465A", "status": "23"}, {"code": "4071", "status": "A3"}]
        block = await k.block(1)
        assert [(v["name_nl"], v["value"]) for v in block["values"][:2]] == [("Toerental", 840.0), ("Temperatuur", 90.0)]
        assert block["values"][4]["value"] is None and block["values"][4]["raw"] == "25 00 00"       # an unconfirmed kind stays raw
        await k.clear()
        assert await k.dtcs() == []
    assert ad._extras.tp20[0].log[-1] == "> 300 a8"                                                  # said goodbye


@pytest.mark.parametrize("lose", [{1}, {2}, {3}, {4}, {5, 6}, {8}, {9}, {10}, {11}, {7, 12}])
async def test_every_lost_packet_is_made_good(sim, lose):
    ad = await sim(tp20=True, lose=lose)
    async with tp20.Tp20(ad) as link:
        k = Kwp(link, 0x01, vag=True)
        p = await k.request(b"\x1a\x9b")
        assert p[2:] == b"SIM906032AB 0001SIMULATIE"
        assert len((await k.request(b"\x21\x01"))) == 26


async def test_small_blocks_and_alive_test(sim, monkeypatch):
    monkeypatch.setattr(tp20, "KEEP_ALIVE_S", 0.1)
    ad = await sim(tp20=True, tp20_block=2)
    async with tp20.Tp20(ad) as link:
        k = Kwp(link, 0x01, vag=True)
        assert len(await k.request(b"\x21\x01")) == 26
        with pytest.raises(AdapterError):
            await k.request(bytes([0x21]) + bytes(40))           # a long question goes in blocks of two and is answered too
        await asyncio.sleep(0.5)
        assert len(await k.request(b"\x21\x01")) == 26
    log = ad._extras.tp20[0].log
    assert "< a3" in log and sum("c0" in x[4:8] for x in log) == 1          # kept alive, never opened a second time


async def test_finds_modules_and_leaves_them_closed(sim):
    ad = await sim(tp20=True)
    assert await tp20.find_modules(ad) == [0x01, 0x07]
    assert all(m.log[-2:] == [f"< a8", "> 300 a8"] for m in ad._extras.tp20)
    async with tp20.Tp20(ad) as link:
        with pytest.raises(NoData):
            await Kwp(link, 0x33, vag=True).request(b"\x10\x89")


@pytest.mark.parametrize("answer, sent_after", [("00 D8 00 03 40 07 01", 0), ("00 D0 00 03 40 01 01", 0), ("00 D0 00 03 40 17 01", 0)])
async def test_a_refusal_or_an_odd_address_stops_there(answer, sent_after):
    """A module that names id 140 (a brake message) as its own address must not make us write there."""
    s = Script([("us", 0x200, "01 C0 00 10 00 03 01"), ("ecu", 0x201, answer)])
    with pytest.raises(AdapterError):
        await tp20.Channel(s, 0x01).connect()


async def test_a_module_that_never_stops_is_cut_off():
    s = Script([])
    ch = tp20.Channel(s, 0x01)
    ch.open = True
    for i in range(200):
        s.q.put_nowait(CanFrame(0x300, bytes([0x20 | i & 0x0F]) + (b"\x00\x10" if not i else b"\xaa\xaa") + bytes(5)))
    with pytest.raises(AdapterError, match="meer dan"):
        await ch.read(0.5)
