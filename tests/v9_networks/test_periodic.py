"""UDS 2A: values the module sends by itself."""
import asyncio

import pytest

from autocan.protocols import periodic
from autocan.protocols.uds import Uds
from autocan.sim.ecus import EcuSpec, SimEcu, neg

ECU = {"key": "760", "tx_id": 0x760, "rx_id": 0x768, "extended": False, "bus": 0}


class Sender(SimEcu):
    """Knows F201 and F202, and sends them every 10 ms after 2A 03."""

    def __init__(self, car, accept=True, really=True):
        super().__init__(car, EcuSpec(key="P", name="P", address=0x60, tx11=0x760, ext=False), extended=False)
        self.accept, self.really, self.n, self.requests, self.loop = accept, really, 0, [], None

    async def handle_uds(self, p, functional):
        self.requests.append(p.hex())
        if p[0] == 0x22:
            did = p[1] << 8 | p[2]
            return {0xF201: b"\x62\xf2\x01\0\0", 0xF202: b"\x62\xf2\x02\x07", 0xF18C: b"\x62\xf1\x8c" + b"SERIENUMMER" * 9}.get(did, neg(0x22, 0x31))
        if p[0] == 0x2A and self.accept:
            if self.loop:
                self.loop.cancel()
                self.loop = None
            if p[1] == 3 and self.really:
                self.loop = asyncio.create_task(self._send(p[2:]))
            return b"\x6a"
        return neg(p[0], 0x11)

    async def _send(self, ids):
        while True:
            self.n += 1
            for i in ids:
                data = self.n.to_bytes(2, "big") if i == 1 else b"\x07"
                self._tx(bytes([1 + len(data), i]) + data)
            await asyncio.sleep(0.01)


@pytest.fixture
async def module(sim):
    made = []

    async def make(**kw):
        ad = await sim()
        m = Sender(ad.car, **kw)
        ad.car._physical[(0x760, False)] = m
        m.start()
        made.append(m)
        return ad, m
    yield make
    for m in made:
        if m.loop:
            m.loop.cancel()
        await m.stop()


LENGTHS = {0xF201: 2, 0xF202: 1}


async def test_values_run_without_asking_and_stop_on_leaving(module, monkeypatch):
    monkeypatch.setattr(periodic, "LEAVE_S", 0.4)
    ad, m = await module()
    r = periodic.PeriodicReader()
    first = await r.read(ad, ECU, [0xF201, 0xF202], LENGTHS)
    for _ in range(5):
        await asyncio.sleep(0.05)
        later = await r.read(ad, ECU, [0xF201, 0xF202], LENGTHS)
    assert int.from_bytes(later[0xF201], "big") > int.from_bytes(first[0xF201], "big") and later[0xF202] == b"\x07"
    assert m.requests == ["2a030102"]                         # one question for all those values, and never 2C
    await asyncio.sleep(1.0)
    assert m.requests[-1] == "2a04" and m.loop is None and ad.unasked == {}


async def test_a_long_answer_is_not_cut_in_two_by_running_values(module):
    ad, m = await module()
    r = periodic.PeriodicReader()
    await r.read(ad, ECU, [0xF201], LENGTHS)
    for _ in range(5):
        assert await Uds(ad, 0x760).read_did(0xF18C) == b"SERIENUMMER" * 9
    await r.stop()
    assert m.requests[-1] == "2a04"


@pytest.mark.parametrize("kw", [{"accept": False}, {"really": False}])
async def test_refusing_or_silent_module_is_asked_once_and_then_read_normally(module, kw, monkeypatch):
    monkeypatch.setattr(periodic, "FIRST_VALUE_S", 0.2)
    ad, m = await module(**kw)
    r = periodic.PeriodicReader()
    assert await r.read(ad, ECU, [0xF201], LENGTHS) == {} == await r.read(ad, ECU, [0xF201], LENGTHS)
    assert sum(x.startswith("2a03") for x in m.requests) == 1


async def test_only_the_ready_made_identifiers(module):
    ad, m = await module()
    r = periodic.PeriodicReader()
    assert await r.read(ad, ECU, [0xF40C, 0x2001], {0xF40C: 2, 0x2001: 2}) == {} and m.requests == []
    assert await r.read(ad, ECU, [0xF201], {}) == {} and m.requests == []      # length not known yet: first the ordinary way
