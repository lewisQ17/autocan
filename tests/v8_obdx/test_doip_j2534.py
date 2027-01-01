import asyncio

import pytest

from autocan.adapters import doip
from autocan.adapters.j2534 import J2534Adapter, J2534LegacyAdapter
from autocan.core.model import AdapterError, Blocked, DiagRequest, NoData
from autocan.protocols.obd import Obd
from tests.v7_j2534.fake_passthru import FakePassThru

VIN = "WTEST000000000001"


class FakeCar(asyncio.DatagramProtocol):
    """A tiny DoIP gateway with one ECU (logical address 0x1010) on loopback."""

    def __init__(self, activation=0x10):
        self.activation, self.alive = activation, []

    def connection_made(self, transport):
        self.udp = transport

    def datagram_received(self, data, addr):
        if doip.unpack_header(data[:8])[0] == doip.VEHICLE_REQ:
            self.udp.sendto(doip.pack(doip.VEHICLE_RES, VIN.encode() + b"\x10\x10" + b"E" * 6 + b"G" * 6 + b"\0"), addr)

    async def serve(self, reader, writer):
        try:
            while True:
                kind, n = doip.unpack_header(await reader.readexactly(8))
                p = await reader.readexactly(n)
                if kind == doip.ACTIVATE_REQ:
                    writer.write(doip.pack(doip.ACTIVATE_RES, p[:2] + b"\x10\x10" + bytes([self.activation]) + bytes(4)))
                    writer.write(doip.pack(doip.ALIVE_REQ))
                elif kind == doip.ALIVE_RES:
                    self.alive.append(p)
                elif kind == doip.DIAG:
                    tester, target, data = p[:2], p[2:4], p[4:]
                    writer.write(doip.pack(doip.DIAG_ACK, target + tester + b"\0"))
                    answer = {b"\x22\xf1\x90": b"\x62\xf1\x90" + VIN.encode(), b"\x01\x0c": b"\x41\x0c\x0b\xb8"}.get(data)
                    if answer:
                        writer.write(doip.pack(doip.DIAG, b"\x10\x10" + tester + b"\x7f" + data[:1] + b"\x78"))
                        writer.write(doip.pack(doip.DIAG, b"\x10\x10" + tester + answer))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()


@pytest.fixture
async def car():
    made = []

    async def start(**kw):
        fake = FakeCar(**kw)
        server = await asyncio.start_server(fake.serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: fake, local_addr=("127.0.0.1", port))
        made.append((server, udp))
        return fake, port
    yield start
    for server, udp in made:
        udp.close()
        server.close()


async def test_doip_discovery_activation_diag_and_alive_check(car):
    fake, port = await car()
    found = await doip.discover(f"127.0.0.1:{port}", wait=0.2)
    assert found[0]["vin"] == VIN and found[0]["logical_address"] == 0x1010
    ad = doip.DoipAdapter(f"127.0.0.1:{port}")
    info = await ad.connect()
    assert info.extra["logical_address"] == 0x1010
    one = await ad.request(DiagRequest(payload=b"\x22\xf1\x90", tx_id=0x1010, timeout=1.0))
    assert one[0].payload[3:].decode() == VIN and one[0].rx_id == 0x1010
    assert (await Obd(ad).read_pid(0x0C)) == {0x1010: b"\x0b\xb8"}
    with pytest.raises(NoData):
        await ad.request(DiagRequest(payload=b"\x22\x00\x01", tx_id=0x1010, timeout=0.2))
    assert fake.alive == [b"\x0e\x00"]
    await ad.close()
    assert not ad.connected


async def test_doip_refused_activation(car):
    _, port = await car(activation=0x00)
    with pytest.raises(AdapterError, match="00"):
        await doip.DoipAdapter(f"127.0.0.1:{port}").connect()


def test_not_a_doip_header():
    with pytest.raises(ValueError):
        doip.unpack_header(b"HTTP/1.1")


class Legacy(FakePassThru):
    """Answers on a K-line/J1850 channel: header F1-addressed, from source 0x10."""

    def __init__(self):
        super().__init__()
        self.queue, self.sent, self.inits = [], [], []

    def PassThruIoctl(self, chan, ioctl_id, inp, out):
        if ioctl_id in (0x04, 0x05):
            self.inits.append(ioctl_id)
        return super().PassThruIoctl(chan, ioctl_id, inp, out)

    def PassThruWriteMsgs(self, chan, msgs, p_num, timeout):
        data = bytes(msgs[0].Data[:msgs[0].DataSize])
        self.sent.append(data)
        body = data[3:]
        if body == b"\x03":
            self.queue.append(bytes.fromhex("486b10" "43042000000000"))
        elif body == b"\x01\x0c":
            self.queue.append(bytes.fromhex("486b10" "410c0bb8"))
        return 0

    def PassThruReadMsgs(self, chan, msgs, p_num, timeout):
        num = p_num._obj
        if not self.queue:
            num.value = 0
            return 0x10
        data = self.queue.pop(0)
        for i, b in enumerate(data):
            msgs[0].Data[i] = b
        msgs[0].DataSize, msgs[0].RxStatus = len(data), 0
        num.value = 1
        return 0


@pytest.mark.parametrize("name,proto,baud,init,head", [
    ("iso9141", 3, 10400, [0x04], "686af1"), ("iso14230", 4, 10400, [0x05], "c233f1"),
    ("j1850vpw", 1, 10400, [], "686af1"), ("j1850pwm", 2, 41600, [], "616af1")])
async def test_j2534_legacy_channels(monkeypatch, tmp_path, name, proto, baud, init, head):
    from autocan.adapters import j2534
    lib = Legacy()
    monkeypatch.setattr(j2534, "resolve_library", lambda a, o: ("x.so", "Test"))
    monkeypatch.setattr(j2534, "load_library", lambda p: lib)
    ad = J2534Adapter("Test", {"protocol": name})
    assert isinstance(ad, J2534LegacyAdapter)
    await ad.connect()
    assert lib.connected_with == {"protocol": proto, "flags": 0, "baud": baud}
    values = await Obd(ad).read_pid(0x0C) if True else None
    assert values == {0x10: b"\x0b\xb8"}
    assert lib.sent[0].hex() == head + "010c" and lib.inits == init
    assert await Obd(ad).read_dtcs(0x03) == {0x10: ["P0420"]}
    await ad.close()
    assert ("disconnect", 3) in lib.calls and ("close", 7) in lib.calls


@pytest.mark.parametrize("payload", ["2EF19041", "14FFFFFF", "1101", "3101FF00", "2701", "2803", "8502", "34004400000000000010", "3D", "1002", "1060", "2F1234", "04", "08", ""])
async def test_doip_only_reads(car, payload):
    """The guard cannot classify a DoIP address, so nothing that can change a module may leave over it, whoever asks."""
    _, port = await car()
    ad = doip.DoipAdapter(f"127.0.0.1:{port}")
    await ad.connect()
    sent = []
    ad._write = lambda kind, p: sent.append((kind, p))
    with pytest.raises(Blocked):
        await ad.request(DiagRequest(payload=bytes.fromhex(payload), tx_id=0x1010, timeout=0.2))
    del ad._write
    await ad.close()
    assert not sent


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1:13400", "0.0.0.0"])
async def test_doip_connects_only_to_the_own_network(address):
    with pytest.raises(AdapterError, match="eigen netwerk"):
        await doip.DoipAdapter(address).connect()


async def test_doip_does_not_pick_one_of_several_cars(monkeypatch):
    async def two(*_a, **_k):
        return [{"address": "192.168.0.10", "vin": "A"}, {"address": "192.168.0.11", "vin": "B"}]
    monkeypatch.setattr(doip, "discover", two)
    with pytest.raises(AdapterError, match="192.168.0.11"):
        await doip.DoipAdapter("").connect()
