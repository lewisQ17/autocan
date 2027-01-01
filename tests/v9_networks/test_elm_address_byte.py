"""An ELM327 reaching modules behind an address byte (AT CEA / AT CER), against the emulator with that command added."""
import re

import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import CanFrame, DiagRequest, NoData, Unsupported
from autocan.protocols.uds import Uds
from autocan.sim import elm_emulator
from autocan.sim.bus import SimBus
from autocan.sim.car import VirtualCar
from autocan.v9.networks.sim import add_modules


class CeaBus:
    """Between the emulated chip and the bus: what the datasheet says AT CEA does ("Using CAN Extended Addresses"), flow control excepted."""

    def __init__(self, bus, session):
        self._bus, self._s = bus, session

    def __getattr__(self, name):
        return getattr(self._bus, name)

    def send(self, frame, origin=None):
        s = self._s
        own_fc = s.s.fc_data and frame.data[:len(s.s.fc_data)] == s.s.fc_data
        if s.cea is not None and not own_fc:
            frame = CanFrame(frame.arb_id, (bytes([s.cea]) + frame.data)[:8], bus=0, extended=frame.extended)
        self._bus.send(frame, origin=origin)

    def subscribe(self, fn):
        s = self._s

        def strip(frame):
            if s.cea is None:
                fn(frame)
            elif frame.data and frame.data[0] == s.cer:
                fn(CanFrame(frame.arb_id, frame.data[1:], bus=0, extended=frame.extended))
        return self._bus.subscribe(strip)


class CeaSession(elm_emulator.ElmSession):
    log: list = []
    has_cea, has_cer = True, True

    def __init__(self, *a):
        super().__init__(*a)
        self.cea, self.cer = None, 0xF1
        self.bus = CeaBus(self.bus, self)

    async def _at(self, a):
        type(self).log.append(a)
        if m := re.fullmatch(r"CEA([0-9A-F]{2})?", a):
            if not self.has_cea:
                return ["?"]
            self.cea = int(m[1], 16) if m[1] else None
            return ["OK"]
        if m := re.fullmatch(r"(CER|TA)([0-9A-F]{2})", a):
            if m[1] == "CER" and not self.has_cer:
                return ["?"]
            self.cer = int(m[2], 16)
            return ["OK"]
        return await super()._at(a)

    def _with_header(self, frame, data):
        return super()._with_header(frame, data if self.cea is None else bytes([self.cer]) + data)      # headers on: shown raw


@pytest.fixture
async def elm(monkeypatch):
    monkeypatch.setattr(elm_emulator, "ElmSession", CeaSession)
    CeaSession.log, CeaSession.has_cea, CeaSession.has_cer = [], True, True
    car = VirtualCar(broadcast=False)
    car.extras = add_modules(car, {"ext_module": True})
    await car.start()
    await car.extras.start()
    emu = elm_emulator.ElmEmulator(SimBus(car), port=0)
    port = await emu.start()
    ad = Elm327Adapter(f"127.0.0.1:{port}", {"transport": "tcp"})
    await ad.connect()
    yield ad, car
    await ad.close()
    await emu.stop()
    await car.extras.stop()
    await car.stop()


async def test_long_answers_from_two_modules_and_back_to_a_plain_one(elm):
    ad, car = elm
    assert await Uds(ad, 0x6F1, address_ext=0x12).read_did(0xF190) == car.vin.encode()
    assert await Uds(ad, 0x6F1, address_ext=0x60).read_did(0xF197) == b"INSTRUMENTEN SIMULATIE"
    assert await Uds(ad, 0x7E0).read_did(0xF190) == car.vin.encode()
    log = [x for x in CeaSession.log if x.startswith(("CEA", "CER", "FCSD"))]
    assert log == ["CEA12", "CERF1", "FCSD12300000", "CEA60", "CERF1", "FCSD60300000", "CEA", "FCSD300000"]
    with pytest.raises(NoData):
        await Uds(ad, 0x6F1, address_ext=0x33).read_did(0xF190)


async def test_older_chip_and_chip_without_it(elm):
    ad, car = elm
    CeaSession.has_cer = False
    assert await Uds(ad, 0x6F1, address_ext=0x12).read_did(0xF187) == b"6T000012" and "TAF1" in CeaSession.log
    with pytest.raises(Unsupported):
        await ad.request(DiagRequest(bytes(7), tx_id=0x6F1, address_ext=0x12))
    CeaSession.has_cea = False
    with pytest.raises(Unsupported, match="CAN-adapter"):
        await Uds(ad, 0x6F1, address_ext=0x60).read_did(0xF187)
