"""Health of the drive battery: read at the end of a deep scan, judged by the purchase check. Simulated cars and invented figures only."""
import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import DiagResponse
from autocan.extras.purchase import PurchaseCheck
from autocan.server.app import make_app
from autocan.session.signals import SignalBus
from autocan.vehicles import traction
from autocan.vehicles.manager import VehicleManager


def profile(tmp_path, **choice):
    m = VehicleManager(tmp_path, SignalBus(), lambda: None, lambda: None, None, None)
    m.set_choice(choice)
    return m.profile()


class Car:
    """Answers the health question of a make with fixed bytes and remembers what was asked."""
    connected = True

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    async def request(self, req):
        self.asked.append(bytes(req.payload))
        a = self.answers.get(bytes(req.payload))
        return [] if a is None else [DiagResponse(rx_id=req.rx_id, payload=a)]


def test_only_the_whole_pack_and_only_what_can_be_sent(tmp_path):
    vw = traction.candidates(profile(tmp_path / "vw", make="Volkswagen", model="ID.3", year=2022))
    assert [c.payload.hex() for c in vw] == ["2251e0"]
    leaf = traction.candidates(profile(tmp_path / "leaf", make="Nissan", model="Leaf", year=2018))
    assert leaf and all(c.service in (0x21, 0x22) for c in leaf)                  # reading services only
    bmw = traction.candidates(profile(tmp_path / "bmw", make="BMW", model="i3", year=2018))   # one header for many modules: the address byte must come along
    assert [(c.payload.hex(), c.address.address_ext) for c in bmw] == [("226335", 0x07)]


@pytest.mark.parametrize(("found", "soh", "values"), [
    ([91.2], 91.2, [91.2]), ([91.2, 91.24, 93.0], 91.2, [91.2, 93.0]), ([71.0, 94.0], None, [71.0, 94.0]),
    ([0.0, 255.0], None, []), ([], None, []), ([88.0, 0.0], 88.0, [88.0])])
def test_figures_are_never_averaged_and_impossible_ones_do_not_count(found, soh, values):
    assert traction.judge(found) == {"soh": soh, "values": values}


async def test_the_value_of_the_make_is_read(tmp_path):
    prof = profile(tmp_path, make="Volkswagen", model="ID.3", year=2022)
    cmd = traction.candidates(prof)[0]
    sig = next(s for s in cmd.signals if s.suggested == traction.METRIC)
    raw = next(d for d in (hi.to_bytes(2, "big") * 8 for hi in range(0, 65536, 7))
               if (v := sig.decode(d, b"\x62\x51\xe0" + d)).ok and 85 <= v.value <= 95)
    car = Car({b"\x22\x51\xe0": b"\x62\x51\xe0" + raw})
    res = await traction.read(car, prof, {"values": []})
    assert res["basis"] == "merk" and res["values"] and set(car.asked) == {b"\x22\x51\xe0"}
    silent = await traction.read(Car({}), prof, {"values": []})
    assert silent["soh"] is None and silent["basis"] is None


async def test_the_standard_value_goes_first_and_then_nothing_is_asked(tmp_path):
    car = Car({})
    res = await traction.read(car, profile(tmp_path, make="Volkswagen", model="ID.3"), {"values": [{"key": traction.STANDARD_KEY, "value": 83.1}]})
    assert (res["soh"], res["basis"], car.asked) == (83.1, "standaard", [])


@pytest.mark.parametrize(("battery", "state", "words"), [
    ({"soh": 91.0, "values": [91.0], "basis": "merk"}, "goed", "91 %"),
    ({"soh": 76.0, "values": [76.0], "basis": "merk"}, "let_op", "versleten"),
    ({"soh": 64.0, "values": [64.0], "basis": "merk"}, "slecht", "minder ver"),
    ({"soh": None, "values": [71.0, 94.0], "basis": "merk"}, "onbekend", "tegenspreken"),
    ({"soh": None, "values": [], "basis": None}, "onbekend", "gaf de gezondheid")])
def test_what_the_buyer_reads(battery, state, words):
    res = PurchaseCheck(lambda: {"scanned_at": 1.0, "traction_battery": battery}).run()
    f = next(x for x in res["findings"] if x["id"] == "traction_battery")
    assert f["state"] == state and words in f["detail_nl"]
    assert bool(f["ask_nl"]) == (state != "goed")


def test_a_petrol_car_gets_no_line_about_it():
    res = PurchaseCheck(lambda: {"scanned_at": 1.0, "ecus": []}).run()
    assert "traction_battery" not in [x["id"] for x in res["findings"]]


@pytest.mark.parametrize(("car", "expected"), [("ev", 91), ("golf", None)])
async def test_a_deep_scan_of_the_simulated_car(tmp_path, monkeypatch, car, expected):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        page = await (await c.get("/")).text()
        head = {"X-AutoCAN-UI": page.split('autocan-ui-token" content="', 1)[1].split('"', 1)[0], "Origin": str(c.make_url("/")).rstrip("/")}
        r = await c.post("/api/connect", json={"kind": "simulator", "transport": "virtual", "address": car, "options": {"car": car}}, headers=head)
        assert r.status == 200, await r.text()
        job = await (await c.post("/api/scan", json={"deep": True}, headers=head)).json()
        for _ in range(900):
            state = await (await c.get(f"/api/jobs/{job['id']}")).json()
            if state["state"] != "running":
                break
            await asyncio.sleep(0.1)
        assert state["state"] == "done", state
        res = await (await c.get("/api/purchase-check")).json()
        f = [x for x in res["findings"] if x["id"] == "traction_battery"]
        assert ([round(x["facts"]["soh"]) for x in f] or [None]) == [expected], res["findings"]
