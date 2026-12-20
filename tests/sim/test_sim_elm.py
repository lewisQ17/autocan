"""ELM327 emulator over plain TCP sockets: output formats per the ELM327 datasheet."""
from __future__ import annotations

import asyncio

import pytest

from autocan.sim import ElmEmulator, SimBus, VirtualCar
from autocan.sim.ecus import VIN


class Client:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.r = reader
        self.w = writer

    async def cmd(self, text: str, timeout: float = 4.0) -> str:
        self.w.write(text.encode() + b"\r")
        await self.w.drain()
        data = await asyncio.wait_for(self.r.readuntil(b">"), timeout)
        return data.decode()

    async def lines(self, text: str) -> list[str]:
        """Response lines without echo and prompt (requires ATE0)."""
        out = await self.cmd(text)
        return [ln for ln in out.replace("\n", "").split("\r") if ln and ln != ">"]

    async def close(self) -> None:
        self.w.close()
        try:
            await asyncio.wait_for(self.w.wait_closed(), 1.0)
        except (ConnectionError, asyncio.TimeoutError):
            pass


async def make(extended: bool = False, broadcast: bool = False):
    car = VirtualCar(extended=extended, broadcast=broadcast)
    bus = SimBus(car)
    await car.start()
    emu = ElmEmulator(bus, port=0, reset_delay=0.01)
    port = await emu.start()
    r, w = await asyncio.open_connection("127.0.0.1", port)
    return car, emu, Client(r, w)


@pytest.fixture
async def elm():
    car, emu, c = await make()
    yield c
    await c.close()
    await emu.stop()
    await car.stop()


async def test_reset_banner_identify_and_echo(elm):
    assert await elm.cmd("ATZ") == "ATZ\r\r\rELM327 v2.1\r\r>"
    assert await elm.cmd("ATI") == "ATI\rELM327 v2.1\r\r>"
    assert await elm.cmd("AT@1") == "AT@1\rOBDII to RS232 Interpreter\r\r>"
    assert await elm.cmd("at e0") == "at e0\rOK\r\r>"                  # case and spaces ignored
    assert await elm.cmd("ATRV") in ("12.3V\r\r>", "12.4V\r\r>", "12.5V\r\r>")
    assert await elm.cmd("ATXYZ") == "?\r\r>"
    assert await elm.cmd("STDI") == "?\r\r>"                            # STN command: plain ELM says '?'
    assert await elm.cmd("01G0") == "?\r\r>"
    assert await elm.cmd("ATL1") == "OK\r\n\r\n>"
    assert await elm.cmd("ATL0") == "OK\r\r>"


async def test_searching_and_protocol_description(elm):
    await elm.cmd("ATE0")
    assert await elm.lines("ATDP") == ["AUTO"]
    lines = await elm.lines("0100")
    assert lines[0] == "SEARCHING..."
    assert sorted(lines[1:]) == ["41 00 80 08 00 10", "41 00 BF BF A8 13"]
    assert await elm.lines("ATDP") == ["AUTO, ISO 15765-4 (CAN 11/500)"]
    assert await elm.lines("ATDPN") == ["A6"]
    lines = await elm.lines("0100")                                     # no second search
    assert lines[0].startswith("41 00")


async def test_vin_headers_off_and_on(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP6")
    vin_hex = " ".join(f"{b:02X}" for b in VIN.encode())
    lines = await elm.lines("0902")
    assert lines[0] == "014"
    assert lines[1] == "0: 49 02 01 " + vin_hex[:8]
    assert lines[2] == "1: " + vin_hex[9:9 + 20]
    assert lines[3] == "2: " + vin_hex[30:]
    await elm.cmd("ATH1")
    lines = await elm.lines("0902")
    assert lines == ["7E8 10 14 49 02 01 " + vin_hex[:8],
                     "7E8 21 " + vin_hex[9:9 + 20],
                     "7E8 22 " + vin_hex[30:]]
    lines = await elm.lines("0100")
    assert "7E8 06 41 00 BF BF A8 13 AA" in lines and "7E9 06 41 00 80 08 00 10 AA" in lines
    await elm.cmd("ATS0")
    lines = await elm.lines("0100")
    assert "7E8064100BFBFA813AA" in lines
    await elm.cmd("ATD1")
    await elm.cmd("ATS1")
    assert "7E8 8 06 41 00 BF BF A8 13 AA" in await elm.lines("0100")


async def test_physical_header_count_digit_and_no_data(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP6")
    assert await elm.lines("ATSH7E0") == ["OK"]
    lines = await elm.lines("0100")
    assert lines == ["41 00 BF BF A8 13"]
    lines = await elm.lines("01001")                                    # response count digit
    assert lines == ["41 00 BF BF A8 13"]
    assert await elm.lines("010A") == ["7F 01 31"]                       # physical unsupported PID
    await elm.cmd("ATSH7DF")
    assert await elm.lines("010A") == ["NO DATA"]
    assert await elm.lines("ATSH7E5") == ["OK"]
    assert await elm.lines("0100") == ["NO DATA"]


async def test_caf0_raw_frames_and_flow_control(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP6")
    await elm.cmd("ATSH7E0")
    await elm.cmd("ATCAF0")
    lines = await elm.lines("020902")
    assert lines[0].startswith("10 14 49 02 01")
    assert len(lines) == 3 and lines[1].startswith("21 ") and lines[2].startswith("22 ")
    await elm.cmd("ATCFC0")
    lines = await elm.lines("020902")                                   # no FC sent: only the FF
    assert len(lines) == 1 and lines[0].startswith("10 14")


async def test_user_flow_control(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP6")
    assert await elm.lines("ATFCSM1") == ["?"]                          # header/data needed first
    await elm.cmd("ATFCSH7E0")
    await elm.cmd("ATFCSD300000")
    assert await elm.lines("ATFCSM1") == ["OK"]
    assert (await elm.lines("0902"))[0] == "014"


async def test_response_pending_is_shown(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP6")
    await elm.cmd("ATSH7E0")
    assert await elm.lines("04") == ["7F 04 78", "44"]
    assert await elm.lines("03") == ["43 00"]
    assert await elm.lines("0A") == ["4A 01 04 20"]


async def test_bare_cr_repeats_last_command(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP6")
    await elm.cmd("ATSH7E0")
    first = await elm.lines("010D")
    again = await elm.lines("")
    assert first[0].startswith("41 0D") and again[0].startswith("41 0D")


async def test_29bit_car_and_receive_filter():
    car, emu, c = await make(extended=True)
    try:
        await c.cmd("ATE0")
        lines = await c.lines("0100")
        assert lines[0] == "SEARCHING..."
        assert await c.lines("ATDPN") == ["A7"]
        await c.cmd("ATH1")
        lines = await c.lines("0100")
        assert "18 DA F1 10 06 41 00 BF BF A8 13 AA" in lines
        assert any(ln.startswith("18 DA F1 18 06 41 00") for ln in lines)
        await c.cmd("ATCRA18DAF118")
        lines = await c.lines("0100")
        assert lines and all(ln.startswith("18 DA F1 18") for ln in lines)
        await c.cmd("ATCRA")
        assert await c.lines("ATSHDA40F1") == ["OK"]                    # BCM, UDS
        await c.cmd("ATH0")
        assert await c.lines("22F197") == ["019", "0: 62 F1 97 42 4F 44", "1: 59 43 4F 4D 50 55 54",
                                           "2: 45 52 20 53 49 4D 55", "3: 4C 41 54 49 45"]
        await c.cmd("ATS0")
        assert await c.lines("3E00") == ["7E00"]
    finally:
        await c.close()
        await emu.stop()
        await car.stop()


async def test_fixed_wrong_protocols(elm):
    await elm.cmd("ATE0")
    await elm.cmd("ATSP8")                                              # 250 kbit/s on a 500 kbit/s car
    assert await elm.lines("0100") == ["CAN ERROR"]
    await elm.cmd("ATSP3")
    assert await elm.lines("0100") == ["BUS INIT: ...ERROR"]
    await elm.cmd("ATSP1")
    assert await elm.lines("0100") == ["NO DATA"]
    await elm.cmd("ATSPA8")                                             # auto, starting at 8
    lines = await elm.lines("0100")
    assert lines[0] == "SEARCHING..." and lines[1].startswith("41 00")
    assert await elm.lines("ATDP") == ["AUTO, ISO 15765-4 (CAN 11/500)"]


async def test_monitor_all_streams_until_a_byte_arrives():
    car, emu, c = await make(broadcast=True)
    try:
        await c.cmd("ATE0")
        await c.cmd("ATH1")
        c.w.write(b"ATMA\r")
        await c.w.drain()
        got = b""
        while got.count(b"\r") < 100:
            got += await asyncio.wait_for(c.r.read(4096), 2.0)
        lines = [ln for ln in got.decode().split("\r") if ln]
        assert any(ln.startswith("0DE ") for ln in lines)               # EPS_1 from the Giorgio DBC
        assert any(ln.startswith("1E 36 00 1E ") for ln in lines) or len(lines) > 50
        c.w.write(b"x")
        await c.w.drain()
        rest = await asyncio.wait_for(c.r.readuntil(b">"), 3.0)
        assert rest.endswith(b"STOPPED\r\r>")
        # back in command mode: the stopping byte was discarded
        assert (await c.cmd("ATI")).endswith("ELM327 v2.1\r\r>")
        # monitor with a receive address filter
        await c.cmd("ATCRA0FC")
        c.w.write(b"ATMA\r")
        await c.w.drain()
        got = b""
        while got.count(b"\r") < 10:
            got += await asyncio.wait_for(c.r.read(4096), 2.0)
        lines = [ln for ln in got.decode().split("\r") if ln and ln != "ATMA"]
        assert lines[:9] and all(ln.startswith("0FC ") for ln in lines[:9])
        c.w.write(b"\r")
        await c.w.drain()
        rest = await asyncio.wait_for(c.r.readuntil(b">"), 3.0)
        assert b"STOPPED" in rest
    finally:
        await c.close()
        await emu.stop()
        await car.stop()


async def test_monitor_buffer_full_when_client_does_not_read(monkeypatch):
    from autocan.sim import elm_emulator
    monkeypatch.setattr(elm_emulator, "BUFFER_FULL_BYTES", 2000)
    car, emu, c = await make(broadcast=True)
    try:
        await c.cmd("ATE0")
        session = next(iter(emu._sessions))
        # simulate a client that stopped reading: the socket send buffer reports a backlog
        session.writer.transport.get_write_buffer_size = lambda: 10_000
        c.w.write(b"ATMA\r")
        await c.w.drain()
        data = b""
        while not data.endswith(b">"):
            data += await asyncio.wait_for(c.r.read(65536), 5.0)
        assert data.endswith(b"BUFFER FULL\r\r>")
        assert (await c.cmd("ATI")).endswith("ELM327 v2.1\r\r>")
    finally:
        await c.close()
        await emu.stop()
        await car.stop()


async def test_interrupt_running_request():
    car, emu, c = await make()
    try:
        await c.cmd("ATE0")
        await c.cmd("ATSP6")
        await c.cmd("ATSH7E0")
        await c.cmd("ATSTFF")
        await c.cmd("ATAT0")                                            # wait the full ~1 s window
        c.w.write(b"0100\r")
        await c.w.drain()
        await asyncio.sleep(0.2)
        c.w.write(b"x")
        await c.w.drain()
        out = await asyncio.wait_for(c.r.readuntil(b">"), 2.0)
        assert b"STOPPED" in out
    finally:
        await c.close()
        await emu.stop()
        await car.stop()


async def test_two_clients_and_disconnect_mid_request():
    car = VirtualCar(broadcast=False)
    bus = SimBus(car)
    await car.start()
    emu = ElmEmulator(bus, port=0)
    port = await emu.start()
    try:
        r1, w1 = await asyncio.open_connection("127.0.0.1", port)
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        a, b = Client(r1, w1), Client(r2, w2)
        await a.cmd("ATE0")
        await b.cmd("ATE0")
        a.w.write(b"0902\r")
        await a.w.drain()
        await a.close()                                                 # vanish mid-request
        lines = await b.lines("0100")
        assert any(ln.startswith("41 00") for ln in lines)
        await b.close()
        for _ in range(40):
            if not emu._sessions:
                break
            await asyncio.sleep(0.05)
        assert not emu._sessions
    finally:
        await emu.stop()
        await car.stop()
