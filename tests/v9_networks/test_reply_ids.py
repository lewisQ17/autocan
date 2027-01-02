"""The comfort, brake and dashboard computers of Volkswagen, Renault and Peugeot answer at their own ids: a full scan has to find them."""
import pytest

from autocan.core.model import DiagResponse, NoData
from autocan.protocols.uds import discover_ecus


class Car:
    """Answers only when it is asked at the right id AND the answer is awaited at the right id, like an adapter with a filter."""
    def __init__(self, pairs):
        self.pairs, self.asked = pairs, set()

    async def request(self, req):
        if req.tx_id is None:
            raise NoData("stil")
        self.asked.add((req.tx_id, bool(req.extended)))
        rx = req.rx_id if req.rx_id is not None else req.tx_id + 8
        if req.extended or self.pairs.get(req.tx_id) != rx or req.payload != b"\x3e\x00":
            raise NoData("stil")
        return [DiagResponse(rx_id=rx, payload=b"\x7e\x00", ts=0)]


@pytest.mark.parametrize("make,pairs", [
    ("Volkswagen", {0x7E0: 0x7E8, 0x70E: 0x778, 0x713: 0x77D, 0x714: 0x77E, 0x746: 0x7B0}), ("Škoda", {0x710: 0x77A}), ("Renault", {0x745: 0x765, 0x7E0: 0x7E8}),
    ("Nissan", {0x743: 0x763}), ("Peugeot", {0x752: 0x652, 0x6AD: 0x68D, 0x730: 0x710}), ("Ford", {0x726: 0x72E}), (None, {0x70E: 0x778, 0x745: 0x765})])
async def test_found_with_the_right_answer_id(make, pairs):
    got = await discover_ecus(Car(pairs), include_29bit=False, make=make)
    assert {e["tx_id"]: e["rx_id"] for e in got} == pairs


async def test_other_makes_hear_nothing_new():
    plain, psa = Car({}), Car({})
    await discover_ecus(plain, include_29bit=False, make="Ford")
    await discover_ecus(psa, include_29bit=False, make="Citroën")
    assert min(t for t, _ in plain.asked) == 0x700 and {t for t, _ in psa.asked - plain.asked} == set(range(0x6A0, 0x6C0))
    for make in (None, "Volkswagen", "Dacia", "Opel"):
        car = Car({})
        await discover_ecus(car, include_29bit=False, make=make)
        assert car.asked == plain.asked, make
    assert 0x7DF not in {t for t, _ in psa.asked}


async def test_an_answer_to_everybody_makes_no_ghost():
    """0x72E answers 0x726 on a Ford, and could be 0x70E + 0x20 on a Renault: with an unknown make only asking one by one tells."""
    class Loud(Car):
        async def request(self, req):
            if req.tx_id is None and not req.extended:
                return [DiagResponse(rx_id=0x72E, payload=b"\x7e\x00", ts=0)]
            return await super().request(req)
    for make in (None, "Renault", "Ford"):
        got = await discover_ecus(Loud({0x726: 0x72E}), include_29bit=False, make=make)
        assert {e["tx_id"]: e["rx_id"] for e in got} == {0x726: 0x72E}, make


async def test_two_questions_never_wait_for_one_answer_at_the_same_time():
    """0x70E answers at 0x778, and that is also where 0x770 would answer."""
    import asyncio
    waiting, both = set(), []

    class Slow(Car):
        async def request(self, req):
            rx = req.rx_id if req.rx_id is not None else (req.tx_id or 0) + 8
            if not req.extended and req.tx_id is not None:
                if rx in waiting:
                    both.append(hex(rx))
                waiting.add(rx)
                await asyncio.sleep(0)
                waiting.discard(rx)
            return await super().request(req)
    for make in ("Volkswagen", None):
        got = await discover_ecus(Slow({0x70E: 0x778, 0x7E0: 0x7E8}), include_29bit=False, make=make)
        assert {e["tx_id"]: e["rx_id"] for e in got} == {0x70E: 0x778, 0x7E0: 0x7E8} and not both


async def test_a_busy_computer_asks_again_and_a_quiet_one_does_not():
    import asyncio
    import collections
    import time
    asked = collections.Counter()
    late = 0x7E0                                                      # the very first question, when a program that just started still loads things

    class Busy(Car):
        async def request(self, req):
            if req.extended or req.tx_id is None:
                raise NoData("stil")
            asked[req.tx_id, req.rx_id] += 1
            if req.tx_id == late and asked[req.tx_id, req.rx_id] == 1:
                time.sleep(0.15)                                      # the program stands still, and the question runs out
                await asyncio.sleep(0.001)
                raise NoData("te laat")
            return await super().request(req)
    got = await discover_ecus(Busy({late: 0x7E8}), include_29bit=False, make="Ford")
    assert [e["tx_id"] for e in got] == [late] and asked[late, None] == 2
    assert sum(asked.values()) < 300                                  # not everything twice
