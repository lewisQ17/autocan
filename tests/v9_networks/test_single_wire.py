"""GM's single wire bus on an STN adapter (OBDLink): protocol numbers 61 to 64, scan and GMLAN fault codes over it."""
import sys
from pathlib import Path

import pytest

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import BusInfo, Blocked, CanFrame, DiagRequest, Unsupported
from autocan.protocols import gmlan
from autocan.session import scan

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "elm"))
from fake_elm import FakeEcu, FakeElm  # noqa: E402

from .conftest import every_id


class SwElm(FakeElm):
    """Adds the single wire bus: one GM module on 241 that streams its codes on 541."""
    dtcs = ["541 81 92 34 01 12 00 00 00", "541 81 C1 00 00 10 00 00 00", "541 81 00 00 00 12 00 00 00"]
    on_wire = False

    def _at(self, raw, cmd):
        if cmd.startswith("STP") and cmd[3:].isdigit():
            self.on_wire = cmd in ("STP61", "STP62", "STP63", "STP64")
            self.cur_proto, self.auto = (6 if int(cmd[3:]) % 2 else 7), False
            return self._reply(raw, ["OK"])
        if cmd.startswith(("ATSP", "ATTP")):
            self.on_wire = False
        if cmd == "STCSWM3":
            return self._reply(raw, ["OK"])
        return super()._at(raw, cmd)

    def _obd(self, raw, cmd):
        if cmd.startswith("03A981"):
            return self._reply(raw, self.dtcs if self.on_wire and not self.caf and self.cra == "541" and self.sh == "241" else ["NO DATA"])
        self.ecus = self.gm if self.on_wire else self.obd
        return super()._obd(raw, cmd)


@pytest.fixture
async def gm():
    fake = SwElm(banner="ELM327 v1.4b", sti="STN2120 v4.0.1", stdi="OBDLink MX r3")
    fake.obd = [FakeEcu(0x7E0, 0x7E8, False, {b"\x01\x00": b"\x41\x00\xbe\x3e\xa8\x13"})]
    fake.gm = [FakeEcu(0x241, 0x641, False, {b"\x3e": b"\x7e", b"\x1a\x97": b"\x5a\x97BCM SIM", b"\x1a\xcb": b"\x5a\xcb\x00\xcb\x21\x49"}, False)]
    a = Elm327Adapter("fake", {}, transport=fake)
    await a.connect()
    yield a, fake
    await a.close()


async def test_bus_exists_with_the_right_numbers(gm):
    a, fake = gm
    assert [(b.index, b.name, b.bitrate) for b in a.info.buses][2] == (2, "OBD 1 (SW-CAN)", 33333)
    r = await a.request(DiagRequest(b"\x1a\x97", tx_id=0x241, rx_id=0x641, bus=2, expect_multiple=False))
    assert r[0].payload[2:] == b"BCM SIM" and {"STP63", "STCSWM3"} <= set(fake.sent)


async def test_scan_goes_there_by_itself_for_a_gm_car_only(gm, job, monkeypatch):
    a, fake = gm
    monkeypatch.setattr(gmlan, "LISTEN_S", 0.05)
    assert await scan._find_gmlan(a, job, "Fiat", (0,), set(), every_id) == [] and "STP61" not in fake.sent
    monkeypatch.setattr(gmlan, "MODULE_IDS", range(0x241, 0x243))
    found = await scan._find_gmlan(a, job, "Opel", (2,), set(), every_id)
    assert [(m["bus"], m["tx_id"]) for m in found] == [(2, 0x241)]
    assert [i["text"] for i in found[0]["ident"]] == ["BCM SIM", "13312329"]
    e = scan.new_ecu(0x241, 0x641, False, 2, "uds")
    e["protocol"] = "gmlan"
    assert [d["code"] for d in await scan.read_uds_dtcs(a, e, "Opel")] == ["B1234", "U0100"]


async def test_half_a_list_is_asked_again_and_then_refused(gm):
    a, fake = gm
    fake.dtcs = SwElm.dtcs[:2]
    with pytest.raises(Exception, match="niet volledig"):
        await gmlan.read_dtcs(a, 0x241, 2, timeout=0.2)
    assert sum(x.startswith("03A981") for x in fake.sent) == 2


async def test_nothing_else_can_be_sent_this_way(gm):
    a, fake = gm
    for data in (b"\x01\x04\0\0\0\0\0\0", b"\x03\x3b\x90\x00\0\0\0\0", b"\x03\xa9\x81"):
        with pytest.raises(Blocked):
            await a.loose(0x241, data, 0x541, 2)
    with pytest.raises(Unsupported):
        await a.request(DiagRequest(b"\x3e", tx_id=0x241, bus=3))


async def test_own_can_adapter_at_33_3_without_a_vin(sim, job):
    """On that bus the VIN cannot be asked, but only GM has one of this speed."""
    ad = await sim(gmlan=True)
    ad.info.buses = [BusInfo(0, "can0", 33333, listen_only=False)]
    assert {m["tx_id"] for m in await scan._find_gmlan(ad, job, None, (0,), set(), every_id)} == {0x241, 0x243}
    ad.info.buses = [BusInfo(0, "can0", 500000, listen_only=False)]
    assert await scan._find_gmlan(ad, job, None, (0,), set(), every_id) == []
